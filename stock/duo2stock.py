"""Import this phone's own stock files from its stock partitions.

OpenDuo needs files that only Microsoft and Qualcomm may distribute: the DSP,
modem, WiFi, Bluetooth, GPU and video firmware, the touch heat processor with
the Android runtime it runs in, the sensor DSP's configuration with this
phone's own calibration, the camera modules' register tables and the power
profile. None of them is in the image. Installing OpenDuo replaces only
Android's user data partition, so every stock partition is still on the
phone, and this module reads them from there (read only):

    modem_<slot>      FAT: the DSP images, WLAN firmware, modem configuration,
                      the fingerprint reader's trusted application (fpcrel)
    bluetooth_<slot>  FAT: the Bluetooth patch and NVM files
    dsp_<slot>        ext4: the sensor DSP's FastRPC skeletons
    super             Android's dynamic partitions (vendor, system, system_ext
                      of each slot), described by its LP metadata
    persist           ext4: the sensor registry Android generated on THIS phone

The slot is the one Android last booted (the "active" bit of boot_a/boot_b in
the GPT), the other one if the active one does not hold a usable set. super
is Virtual A/B: a logical partition can be spread over several extents, so
vendor, system and system_ext are copied into one file each (a work
directory on the root file system, removed afterwards) and read with
debugfs; the FAT partitions are read with mtools. Their sha256 is compared
with the images of the stock release OpenDuo is tested with (2023.501.541);
another release is used too, with a warning.

The recipes are the ones of the host-side scripts (scripts/collect-firmware.sh,
build-touch-runtime.sh, build-sensors-runtime.sh, build-camera-tables.sh,
build-power-profile.sh): the same inputs give the same files.
"""

import contextlib
import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
import time
import zipfile

LP_SECTOR = 512
LP_RESERVED = 4096
LP_GEOMETRY_MAGIC = 0x616C4467
LP_HEADER_MAGIC = 0x414C5030
LP_LINEAR = 0

# The stock release OpenDuo is developed and tested with: the size and sha256
# of each partition image in Microsoft's OTA package for it (the same bytes
# the phone holds once the update is merged). Hashes only: no vendor file.
KNOWN_RELEASE = "2023.501.541"
KNOWN = {
    "modem": (194424832, "7679740d97f4a179c996833b71437998d66d4cff20fb9bfc0cd3148c22d7e23f"),
    "bluetooth": (1159168, "4e744ace9b46d2e371e9b87dc233de79522b8c6b90927d7a0cf3e130c8f94131"),
    "dsp": (67108864, "3c48baaf64feebbda779cd0ee2d4c9735fd041ce281455a254fbf0e7bc19a8e7"),
    "vendor": (1631506432, "14d3afa645688495521232ca7c50084af7a14a86389f2715c57a4bce8e4dc631"),
    "system": (1211584512, "921a781d0d6745a3ddffe2cfaf2d97b265559714f8b0d918e72984cfb86b3714"),
    "system_ext": (541798400, "31e98b8787a834501457c272781854c5fcccfcb0e5175cd0b950bed700c564cc"),
}
SUPER_PARTS = ("vendor", "system", "system_ext")
RAW_PARTS = ("modem", "bluetooth", "dsp")

# Where the parts go on the phone (the paths the units and drivers read).
FIRMWARE = "usr/lib/firmware"
TOUCH = "opt/duo2-touch"
SENSORS = "usr/share/qcom/sm8350/Microsoft/surfaceduo2"
POWER = "opt/duo2-power-profile"
STATE = "var/lib/duo2-stock"
# The fingerprint reader's trusted application (FPC's "fpcrel", in the modem
# partition's image/ directory), its pieces as they are: fprintd's driver
# joins them when it loads the TA into TrustZone (fingerprint/README.md).
FINGERPRINT_TA = "fpcrel"
# Its own directory, not the firmware tree: the TA is no kernel firmware
# (fprintd's driver reads it, FP_DUO2_FPC), and openduo-stock's postinst
# imports it during an update, while duo2-update's check after an upgrade
# takes any change under /usr/lib/firmware as a fault (docs/UPDATES.md).
FINGERPRINT = "opt/duo2-fingerprint-ta"
# Where the installed TA came from (under STATE, JSON): the slot, the sha256
# of that slot's modem partition and of each TA file (None: that modem has
# no TA). Only the ACTIVE slot's TA is the one its TrustZone and Android
# run; a new active slot or modem (an Android update) imports it again
# (fingerprint_current), and a modem without a TA is not copied again.
FINGERPRINT_STATE = "fingerprint"

# The Surface pen's AutoBond key (touch/README.md, duo2-pend): 16 bytes of
# the stock touch-pen HAL's data, the constant its convertPenIdToBTMac hashes
# with the pen's id into the pen's Bluetooth address. Taken only from the HAL
# build OpenDuo knows (its sha256; the key's address in it), into a root-only
# file (0600) that duo2-pend reads; never into a package, a log or the import's
# record (only that it is there).
PEN_HAL = "bin/hw/vendor.surface.touchpen@1.3-service"  # in the vendor image
PEN_HAL_SHA256 = "da1358dbe6aff00989824f1b5448e08f5867bf192d3db56eb84595e6710f5710"
PEN_KEY_VADDR = 0x42C30
PEN_KEY = "var/lib/duo2-pen/autobond.key"
# the vendor image whose HAL is not the known build (in STATE): not tried again
PEN_KEY_STATE = "penkey-unknown-hal"

# The camera modules in the vendor image: module, sensor model, the file the
# device tree names (scripts/build-camera-tables.sh).
CAMERA_MODULES = (
    ("sony_uw_imx481", "0x0481", "imx481-uw"),
    ("sony_front_imx481", "0x0481", "imx481-front"),
    ("sony_tele_imx481", "0x0481", "imx481-tele"),
    ("sony_imx563", "0x0563", "imx563-wide"),
)


class StockError(Exception):
    """A step that cannot go on (the message says why, for the log)."""


class UnknownHal(StockError):
    """The touch-pen HAL is not the build OpenDuo knows: the same vendor image always
    says so."""


def log(msg):
    print(msg, flush=True)


# --- GPT -------------------------------------------------------------------


def gpt_entries(path, sector):
    """The GPT of the disk at path: {name: (first_lba, last_lba, attributes)}."""
    with open(path, "rb") as f:
        f.seek(sector)
        hdr = f.read(92)
        if hdr[:8] != b"EFI PART":
            raise StockError("%s: no GPT" % path)
        lba, count, size = struct.unpack_from("<QII", hdr, 72)
        f.seek(lba * sector)
        table = f.read(count * size)
    out = {}
    for i in range(count):
        e = table[i * size : (i + 1) * size]
        if e[:16] == b"\0" * 16:
            continue
        first, last, attr = struct.unpack_from("<QQQ", e, 32)
        name = e[56:128].decode("utf-16-le").split("\0", 1)[0]
        out[name] = (first, last, attr)
    return out


def slot_active(attr):
    """Qualcomm's A/B bits in a GPT entry's attributes: bit 50 = active."""
    return bool((attr >> 50) & 1)


def active_slot(bylabel="/dev/disk/by-partlabel"):
    """The slot Android last booted, or StockError when not exactly one is."""
    attrs = boot_attrs(bylabel)
    active = [s for s in ("a", "b") if s in attrs and slot_active(attrs[s])]
    if len(active) != 1:
        raise StockError("no single active slot (boot_a, boot_b)")
    return active[0]


def slot_order(attrs):
    """attrs: {"a": attributes of boot_a, "b": ...}. The active slot first."""
    active = [s for s in ("a", "b") if s in attrs and slot_active(attrs[s])]
    if len(active) == 1:
        return active + [s for s in ("a", "b") if s != active[0]]
    return ["a", "b"]


def boot_attrs(bylabel="/dev/disk/by-partlabel", sysblock="/sys/class/block"):
    """The GPT attributes of boot_a and boot_b, read from their disk."""
    out = {}
    for s in ("a", "b"):
        dev = os.path.realpath(os.path.join(bylabel, "boot_" + s))
        name = os.path.basename(dev)
        try:
            disk = os.path.basename(os.path.dirname(os.path.realpath(os.path.join(sysblock, name))))
            with open(os.path.join(sysblock, disk, "queue", "logical_block_size")) as f:
                sector = int(f.read())
        except (OSError, ValueError):
            continue
        for pname, (_first, _last, attr) in gpt_entries("/dev/" + disk, sector).items():
            if pname == "boot_" + s:
                out[s] = attr
    return out


# --- super (LP metadata) ----------------------------------------------------


def lp_partitions(f, slot_index):
    """Read the LP metadata of super (an open file of the super partition):
    {name: [(byte offset, byte length), ...]} for metadata slot slot_index
    (0 = slot a, 1 = slot b). Checksums are checked."""
    f.seek(LP_RESERVED)
    geo = f.read(4096)
    magic, size = struct.unpack_from("<II", geo, 0)
    if magic != LP_GEOMETRY_MAGIC:
        raise StockError("super: no LP geometry")
    want = geo[8:40]
    check = bytearray(geo[:size])
    check[8:40] = b"\0" * 32
    if hashlib.sha256(check).digest() != want:
        raise StockError("super: LP geometry checksum")
    max_size, slots, _block = struct.unpack_from("<III", geo, 40)
    if slot_index >= slots:
        raise StockError("super: no metadata slot %d" % slot_index)
    f.seek(LP_RESERVED + 2 * 4096 + slot_index * max_size)
    meta = f.read(max_size)
    magic, _major, _minor, hsize = struct.unpack_from("<IHHI", meta, 0)
    if magic != LP_HEADER_MAGIC:
        raise StockError("super: no LP metadata in slot %d" % slot_index)
    header = bytearray(meta[:hsize])
    want = bytes(header[12:44])
    header[12:44] = b"\0" * 32
    if hashlib.sha256(header).digest() != want:
        raise StockError("super: LP header checksum (slot %d)" % slot_index)
    (tsize,) = struct.unpack_from("<I", meta, 44)
    tables = meta[hsize : hsize + tsize]
    if hashlib.sha256(tables).digest() != meta[48:80]:
        raise StockError("super: LP tables checksum (slot %d)" % slot_index)
    (p_off, p_num, p_size), (e_off, e_num, e_size) = (
        struct.unpack_from("<III", meta, 80),
        struct.unpack_from("<III", meta, 92),
    )
    extents = [struct.unpack_from("<QIQI", tables, e_off + i * e_size) for i in range(e_num)]
    out = {}
    for i in range(p_num):
        e = tables[p_off + i * p_size : p_off + (i + 1) * p_size]
        name = e[:36].split(b"\0", 1)[0].decode()
        _attr, first, num, _group = struct.unpack_from("<IIII", e, 36)
        spans = []
        for sectors, kind, start, source in extents[first : first + num]:
            if kind != LP_LINEAR or source != 0:
                raise StockError("super: %s has an extent this tool cannot read" % name)
            spans.append((start * LP_SECTOR, sectors * LP_SECTOR))
        out[name] = spans
    return out


def copy_spans(src, spans, dst):
    """Copy the extents of a logical partition into one file (dst None: only read
    them); their sha256."""
    h = hashlib.sha256()
    with open(dst, "wb") if dst else contextlib.nullcontext() as out:
        for off, length in spans:
            src.seek(off)
            while length:
                b = src.read(min(length, 8 << 20))
                if not b:
                    raise StockError("super: short read")
                h.update(b)
                if out is not None:
                    out.write(b)
                length -= len(b)
    return h.hexdigest()


def hash_prefix(path, length):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while length:
            b = f.read(min(length, 8 << 20))
            if not b:
                return None
            h.update(b)
            length -= len(b)
    return h.hexdigest()


# --- ELF (the touch runtime's dependency closure) ---------------------------


def elf_needed(path):
    """The DT_NEEDED names of a 64-bit little-endian ELF."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise StockError("%s: not a 64-bit little-endian ELF" % path)
    phoff = struct.unpack_from("<Q", data, 0x20)[0]
    phsize, phnum = struct.unpack_from("<HH", data, 0x36)
    loads, dynamic = [], None
    for i in range(phnum):
        ptype, _flags, off, vaddr, _paddr, filesz = struct.unpack_from(
            "<IIQQQQ", data, phoff + i * phsize
        )
        if ptype == 1:
            loads.append((vaddr, off, filesz))
        elif ptype == 2:
            dynamic = (off, filesz)
    if dynamic is None:
        return []

    def to_off(addr):
        for vaddr, off, filesz in loads:
            if vaddr <= addr < vaddr + filesz:
                return addr - vaddr + off
        raise StockError("%s: address 0x%x outside the file" % (path, addr))

    needed, strtab = [], None
    off, size = dynamic
    for i in range(size // 16):
        tag, val = struct.unpack_from("<qQ", data, off + i * 16)
        if tag == 0:
            break
        if tag == 1:
            needed.append(val)
        elif tag == 5:
            strtab = to_off(val)
    if strtab is None:
        return []
    names = []
    for n in needed:
        end = data.index(b"\0", strtab + n)
        names.append(data[strtab + n : end].decode())
    return names


def mdt_pieces(path):
    """The segment files a split image's NAME.mdt needs: (NAME.bNN, size)
    for every program header with data in the file, as the loader joins
    them (fingerprint/fpc_tee.c ta_join)."""
    with open(path, "rb") as f:
        data = f.read(4096)
    if data[:4] != b"\x7fELF" or len(data) < 64 or data[4] != 2 or data[5] != 1:
        raise StockError("%s: not a 64-bit little-endian ELF" % path)
    phoff = struct.unpack_from("<Q", data, 0x20)[0]
    phsize, phnum = struct.unpack_from("<HH", data, 0x36)
    if phsize < 56 or phoff + phnum * phsize > len(data):
        raise StockError("%s: program headers outside the .mdt" % path)
    name = os.path.basename(path)[: -len(".mdt")]
    pieces = []
    for i in range(phnum):
        filesz = struct.unpack_from("<Q", data, phoff + i * phsize + 32)[0]
        if filesz:
            pieces.append(("%s.b%02d" % (name, i), filesz))
    return pieces


# --- the stock images --------------------------------------------------------


class Images:
    """The six stock images of one slot, as paths debugfs and mtools read.

    On the phone (from_device) the FAT and dsp partitions are read in place
    and the super partitions are copied into work/; from_dir takes the
    images of an unpacked OTA package (the host, and the tests)."""

    def __init__(self, paths, persist, slot, hashes):
        self.paths = paths
        self.persist = persist
        self.slot = slot
        self.hashes = hashes  # name -> sha256 (None: not checked)

    def release(self):
        """The known release when every image matches it, else None."""
        for name, (_size, digest) in KNOWN.items():
            if self.hashes.get(name) != digest:
                return None
        return KNOWN_RELEASE

    @classmethod
    def from_dir(cls, d, persist, check=True):
        paths = {n: os.path.join(d, n + ".img") for n in RAW_PARTS + SUPER_PARTS}
        for p in paths.values():
            if not os.path.exists(p):
                raise StockError("no %s" % p)
        hashes = {}
        if check:
            for n, p in paths.items():
                size, _ = KNOWN[n]
                hashes[n] = hash_prefix(p, size) if os.path.getsize(p) == size else None
        return cls(paths, persist, None, hashes)

    @classmethod
    def from_device(cls, slot, work, bylabel="/dev/disk/by-partlabel", copy=True):
        """Copy super's partitions of the slot into work/ (copy=False: only
        hash them) and hash the raw ones."""
        paths, hashes = {}, {}
        for n in RAW_PARTS:
            p = os.path.join(bylabel, "%s_%s" % (n, slot))
            if not os.path.exists(p):
                raise StockError("no partition %s_%s" % (n, slot))
            paths[n] = p
            hashes[n] = hash_prefix(p, KNOWN[n][0])
        with open(os.path.join(bylabel, "super"), "rb") as f:
            parts = lp_partitions(f, {"a": 0, "b": 1}[slot])
            for n in SUPER_PARTS:
                spans = parts.get("%s_%s" % (n, slot))
                if not spans:
                    raise StockError("super: no %s_%s" % (n, slot))
                total = sum(length for _off, length in spans)
                dst = os.path.join(work, n + ".img") if copy else os.devnull
                log("  %s_%s: %d MiB in %d extent(s)" % (n, slot, total >> 20, len(spans)))
                hashes[n] = copy_spans(f, spans, dst)
                paths[n] = dst
        persist = os.path.join(bylabel, "persist")
        return cls(paths, persist, slot, hashes)


# --- tools -------------------------------------------------------------------


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        raise StockError("%s: %s" % (" ".join(cmd[:3]), (r.stderr or r.stdout).strip()[-400:]))
    return r.stdout


def debugfs(image, request):
    """debugfs -R on an image or a partition (read only: no -w)."""
    return run(["debugfs", "-R", request, image], stdin=subprocess.DEVNULL)


def fat_copy(image, dest):
    """mcopy -s the FAT's /image directory into dest/."""
    os.makedirs(dest, exist_ok=True)
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
    run(["mcopy", "-s", "-n", "-i", image, "::image", dest + "/"], env=env)


def need(path):
    if not os.path.exists(path):
        raise StockError("missing after extraction: %s" % path)
    return path


def chmod_tree(top):
    """u=rwX,go=rX, as the host recipes leave their trees."""
    for d, _dirs, files in os.walk(top):
        os.chmod(d, 0o755)
        for f in files:
            p = os.path.join(d, f)
            if os.path.islink(p):
                continue
            mode = os.stat(p).st_mode
            os.chmod(p, 0o755 if mode & 0o111 else 0o644)


# --- the parts ---------------------------------------------------------------


def build_firmware(img, work, helpers, out):
    """/lib/firmware's tree (scripts/collect-firmware.sh on the extracted
    partitions), plus the camera tables."""
    stock = os.path.join(work, "stock")
    fat_copy(img.paths["modem"], os.path.join(stock, "modem"))
    fat_copy(img.paths["bluetooth"], os.path.join(stock, "bt"))
    os.makedirs(os.path.join(stock, "vendor"), exist_ok=True)
    debugfs(img.paths["vendor"], "rdump /firmware %s" % os.path.join(stock, "vendor"))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    run(["bash", os.path.join(helpers, "scripts", "collect-firmware.sh"), stock, out])


def build_fingerprint(work, dest):
    """The fingerprint TA from the modem partition build_firmware extracted:
    the .mdt and every piece it names, each of the size it says (a partial
    TA is not installed), 0644, into DEST (the TA's own directory)."""
    src = os.path.join(work, "stock", "modem", "image")
    mdt = os.path.join(src, FINGERPRINT_TA + ".mdt")
    if not os.path.exists(mdt):
        raise StockError("no %s.mdt in the modem partition's image/" % FINGERPRINT_TA)
    pieces = mdt_pieces(mdt)
    for name, size in pieces:
        p = os.path.join(src, name)
        if not os.path.exists(p) or os.path.getsize(p) != size:
            raise StockError("%s: missing or not %d bytes" % (name, size))
    os.makedirs(dest, exist_ok=True)
    os.chmod(dest, 0o755)
    for name in [FINGERPRINT_TA + ".mdt"] + [n for n, _size in pieces]:
        shutil.copyfile(os.path.join(src, name), os.path.join(dest, name))
        os.chmod(os.path.join(dest, name), 0o644)
    return 1 + len(pieces)


def build_camera(img, work, helpers, fwdir):
    w = os.path.join(work, "camera")
    os.makedirs(w, exist_ok=True)
    dst = os.path.join(fwdir, "qcom", "sm8350", "microsoft")
    os.makedirs(dst, exist_ok=True)
    made = []
    for module, model, name in CAMERA_MODULES:
        src = os.path.join(w, module + ".bin")
        debugfs(
            img.paths["vendor"], "dump /lib64/camera/com.qti.sensormodule.%s.bin %s" % (module, src)
        )
        if not os.path.getsize(need(src)):
            raise StockError("camera: %s is empty" % module)
        out = os.path.join(dst, name + ".bin")
        run(
            [
                "python3",
                "-I",
                os.path.join(helpers, "scripts", "camx-sensor-tables.py"),
                model,
                src,
                out,
            ]
        )
        os.chmod(out, 0o644)
        made.append(name)
    return made


def vndk_version(props):
    """ro.vndk.version where the vendor states it, else its SDK level."""
    found = {}
    for text in props:
        for line in text.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                found.setdefault(k.strip(), v.strip())
    v = found.get("ro.vndk.version") or found.get("ro.vendor.build.version.sdk")
    if not v:
        raise StockError("touch: the vendor image states no VNDK version")
    return v


def build_touch(img, work, daemon_dir, out):
    """/opt/duo2-touch (scripts/build-touch-runtime.sh): Microsoft's heat
    processor, the stock linker and the libraries it needs, resolved the way
    Android's linker resolves a vendor library; duo2-touchd and the liblog
    shim are the touch package's."""
    w = os.path.join(work, "touch")
    for d in ("vendor", "system/bin", "vndk", "apex"):
        os.makedirs(os.path.join(w, d), exist_ok=True)
    daemon = need(os.path.join(daemon_dir, "duo2-touchd"))
    shim = need(os.path.join(daemon_dir, "liblog-stderr.so"))
    v, s, x = img.paths["vendor"], img.paths["system"], img.paths["system_ext"]
    props = []
    for name in ("build.prop", "default.prop"):
        p = os.path.join(w, "vendor", name)
        debugfs(v, "dump /%s %s" % (name, p))
        if os.path.exists(p):
            with open(p, errors="replace") as f:
                props.append(f.read())
    debugfs(v, "rdump /lib64 %s" % os.path.join(w, "vendor"))
    debugfs(s, "rdump /system/lib64 %s" % os.path.join(w, "system"))
    debugfs(s, "dump /system/bin/bootstrap/linker64 %s" % os.path.join(w, "system/bin/linker64"))
    ver = vndk_version(props)
    log("  vendor VNDK version: %s" % ver)
    apex = os.path.join(w, "apex", "vndk.apex")
    debugfs(x, "dump /apex/com.android.vndk.v%s.apex %s" % (ver, apex))
    with zipfile.ZipFile(need(apex)) as z:
        z.extract("apex_payload.img", os.path.join(w, "apex"))
    debugfs(
        os.path.join(w, "apex", "apex_payload.img"), "rdump /lib64 %s" % os.path.join(w, "vndk")
    )
    search = [
        need(os.path.join(w, "system/lib64/bootstrap")),
        need(os.path.join(w, "vendor/lib64")),
        need(os.path.join(w, "vndk/lib64")),
        need(os.path.join(w, "system/lib64")),
    ]
    lib = os.path.join(out, "lib64")
    os.makedirs(lib)
    shutil.copyfile(need(os.path.join(w, "system/bin/linker64")), os.path.join(out, "linker64"))
    shutil.copyfile(daemon, os.path.join(out, "duo2-touchd"))
    shutil.copyfile(shim, os.path.join(out, "liblog-stderr.so"))
    shutil.copyfile(
        need(os.path.join(w, "vendor/lib64/c1/libsurfacetouch_c1.so")),
        os.path.join(lib, "libsurfacetouch_c1.so"),
    )
    while True:
        added = False
        for f in sorted(os.listdir(lib)) + ["../duo2-touchd"]:
            p = os.path.join(lib, f)
            if f != "../duo2-touchd" and not f.endswith(".so"):
                continue
            for n in elf_needed(p):
                if os.path.exists(os.path.join(lib, n)):
                    continue
                src = next(
                    (os.path.join(d, n) for d in search if os.path.isfile(os.path.join(d, n))), None
                )
                if not src:
                    raise StockError(
                        "touch: no %s in the stock images (needed by %s)" % (n, os.path.basename(p))
                    )
                shutil.copyfile(src, os.path.join(lib, n))
                added = True
        if not added:
            break
    for f in os.listdir(lib):
        os.chmod(os.path.join(lib, f), 0o644)
    os.chmod(os.path.join(out, "linker64"), 0o755)
    os.chmod(os.path.join(out, "duo2-touchd"), 0o755)
    os.chmod(os.path.join(out, "liblog-stderr.so"), 0o644)
    os.chmod(out, 0o755)
    os.chmod(lib, 0o755)
    return len(os.listdir(lib))


def sns_version(data):
    """The N of the "version=N" line of an sns_reg_config or sns_reg_version
    file (bytes), or None. Android writes sns_reg_version with a trailing
    NUL byte."""
    for line in data.replace(b"\0", b"\n").splitlines():
        key, sep, value = line.partition(b"=")
        if sep and key.strip().lower() == b"version" and value.strip().isdigit():
            return int(value.strip())
    return None


def check_registry(vendor_config, persist_config, persist_version):
    """Raise StockError unless the persist registry belongs to the vendor's
    sns_reg_config. What the SLPI reads is the vendor's config and the
    registry's sns_reg_version (both served read-only: a mismatch would
    make it rebuild the registry, which it cannot), not the copy of the
    config Android keeps beside the registry. Android rebuilds the registry
    and its sns_reg_version on a config update without always refreshing
    that copy (a phone's copy said version=1 beside a version=2 registry:
    OpenDuo issue #1). So an identical copy passes, and otherwise the
    vendor config's version must be the registry's."""
    if vendor_config == persist_config:
        return
    want, have = sns_version(vendor_config), sns_version(persist_version)
    if want is None or want != have:
        raise StockError(
            "sensors: the persist registry was built from another sns_reg_config than the"
            " vendor image's (config version %s, registry version %s)" % (want, have)
        )
    log(
        "  sensors: the registry's copy of sns_reg_config is older (version %s); the"
        " registry itself is version %d, as the vendor's config"
        % (sns_version(persist_config), have)
    )


def build_sensors(img, work, out):
    """What hexagonrpcd serves to the sensor DSP
    (scripts/build-sensors-runtime.sh: the header there explains each file)."""
    x = os.path.join(work, "sensors")
    for d in ("vendor", "persist", "dsp"):
        os.makedirs(os.path.join(x, d), exist_ok=True)
    debugfs(img.paths["vendor"], "rdump /etc/sensors %s" % os.path.join(x, "vendor"))
    debugfs(img.paths["dsp"], "rdump /sdsp %s" % os.path.join(x, "dsp"))
    debugfs(img.persist, "rdump /sensors/registry %s" % os.path.join(x, "persist"))
    for d in ("vendor/sensors/config", "persist/registry/registry", "dsp/sdsp"):
        need(os.path.join(x, d))
    a = os.path.join(x, "vendor/sensors/sns_reg_config")
    b = os.path.join(x, "persist/registry/sns_reg_config")
    v = os.path.join(x, "persist/registry/sns_reg_version")
    with open(need(a), "rb") as fa, open(need(b), "rb") as fb, open(need(v), "rb") as fv:
        check_registry(fa.read(), fb.read(), fv.read())
    t = out
    os.makedirs(os.path.join(t, "sensors"))
    os.makedirs(os.path.join(t, "dsp"))
    shutil.copytree(os.path.join(x, "vendor/sensors/config"), os.path.join(t, "sensors/config"))
    shutil.copyfile(a, os.path.join(t, "sensors/sns_reg.conf"))
    shutil.copyfile(
        os.path.join(x, "persist/registry/sns_reg_version"),
        os.path.join(t, "sensors/sns_reg_version"),
    )
    shutil.copytree(
        os.path.join(x, "persist/registry/registry"), os.path.join(t, "sensors/registry")
    )
    shutil.copytree(os.path.join(x, "dsp/sdsp"), os.path.join(t, "dsp/sdsp"))
    facts = {
        "socinfo/soc_id": "415",
        "socinfo/revision": "2.1",
        "socinfo/hw_platform": "MTP",
        "socinfo/platform_subtype_id": "12",
        "socinfo/platform_subtype": "Unknown",
        "socinfo/platform_version": "65536",
        "sysfs-platform/soc/soc:surface_util/surface_product_id/surface_product_id": "2",
        "sensors/properties": "ro.build.version.release=12",
    }
    for rel, value in facts.items():
        p = os.path.join(t, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(value + "\n")
    chmod_tree(t)
    return len(os.listdir(os.path.join(t, "sensors/registry")))


def build_power(img, work, helpers, out):
    """Microsoft's power profile (scripts/build-power-profile.sh): the vendor
    overlay that carries one wins over framework-res."""
    w = os.path.join(work, "power")
    os.makedirs(os.path.join(w, "overlay"), exist_ok=True)
    listing = debugfs(img.paths["vendor"], "ls -p /overlay")
    for line in listing.splitlines():
        parts = line.split("/")
        if len(parts) > 5 and parts[5].endswith(".apk"):
            debugfs(
                img.paths["vendor"],
                "dump /overlay/%s %s" % (parts[5], os.path.join(w, "overlay", parts[5])),
            )
    src = None
    for a in sorted(os.listdir(os.path.join(w, "overlay"))):
        p = os.path.join(w, "overlay", a)
        try:
            with zipfile.ZipFile(p) as z:
                if "res/xml/power_profile.xml" not in z.namelist():
                    continue
        except zipfile.BadZipFile:
            continue
        if src:
            raise StockError("power: more than one overlay has a power profile")
        src = p
    if not src:
        src = os.path.join(w, "framework-res.apk")
        debugfs(img.paths["system"], "dump /system/framework/framework-res.apk %s" % src)
    xml = run(
        [
            "python3",
            "-I",
            os.path.join(helpers, "scripts", "axml2xml.py"),
            need(src),
            "res/xml/power_profile.xml",
        ]
    )
    if "<device" not in xml:
        raise StockError("power: no power profile in %s" % os.path.basename(src))
    os.makedirs(out)
    with open(os.path.join(out, "power_profile.xml"), "w") as f:
        f.write(xml)
    os.chmod(os.path.join(out, "power_profile.xml"), 0o644)
    os.chmod(out, 0o755)


# --- install -----------------------------------------------------------------


def elf_offset(data, vaddr, size):
    """The file offset of [vaddr, vaddr + size) in a 64-bit little-endian ELF
    (its PT_LOAD segments), or StockError."""
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise StockError("not a 64-bit little-endian ELF")
    phoff = struct.unpack_from("<Q", data, 0x20)[0]
    phentsize, phnum = struct.unpack_from("<HH", data, 0x36)
    for i in range(phnum):
        p_type, _flags, off, va, _pa, filesz, _memsz, _align = struct.unpack_from(
            "<IIQQQQQQ", data, phoff + i * phentsize
        )
        if p_type == 1 and va <= vaddr and vaddr + size <= va + filesz:
            return off + vaddr - va
    raise StockError("the address %#x is in no loaded segment" % vaddr)


def pen_key_from_hal(data):
    """The AutoBond key out of the touch-pen HAL's bytes: only from the known
    build (its sha256)."""
    if hashlib.sha256(data).hexdigest() != PEN_HAL_SHA256:
        raise UnknownHal("not the touch-pen HAL build OpenDuo knows (sha256 differs)")
    off = elf_offset(data, PEN_KEY_VADDR, 16)
    key = bytes(data[off : off + 16])
    if len(key) != 16 or key == bytes(16):
        raise StockError("no key at its place in the HAL")
    return key


def write_key(key, path):
    """A root-only key file (0600), written whole (a temporary, then renamed). The
    temporary is made anew (a stale one may be wider, or a link) and is 0600 before the
    key goes in."""
    os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
    tmp = path + ".new"
    try:
        os.unlink(tmp)
    except FileNotFoundError:
        pass
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(tmp, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, key)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    fsync_path(os.path.dirname(path), directory=True)


def build_penkey(vendor, work, out):
    """The pen's AutoBond key from a vendor image (a file, or "super?offset=N")
    into out (0600)."""
    hal = os.path.join(work, "touchpen-hal")
    debugfs(vendor, "dump /%s %s" % (PEN_HAL, hal))
    try:
        with open(need(hal), "rb") as f:
            key = pen_key_from_hal(f.read())
    finally:
        try:
            os.unlink(hal)
        except OSError:
            pass
    write_key(key, out)
    return 1


def vendor_spans(f, s):
    """The extents of vendor_<s> in super (an open file)."""
    spans = lp_partitions(f, {"a": 0, "b": 1}[s]).get("vendor_%s" % s)
    if not spans:
        raise StockError("super: no vendor_%s" % s)
    return spans


def vendor_sha256(s, bylabel="/dev/disk/by-partlabel"):
    """The sha256 of vendor_<s>, read in place from super (no copy)."""
    with open(os.path.join(bylabel, "super"), "rb") as f:
        return copy_spans(f, vendor_spans(f, s), None)


def pen_key_unknown_hal(root, bylabel="/dev/disk/by-partlabel"):
    """(True, why) when the active slot's vendor image is the one an earlier import
    found an unknown touch-pen HAL in: nothing to try again (no copy, no warning on
    every upgrade). Reads that vendor image in place only when there is such a record."""
    try:
        with open(os.path.join(root, STATE, PEN_KEY_STATE)) as f:
            state = json.load(f)
    except (OSError, ValueError):
        return False, "no record"
    if not isinstance(state, dict):
        return False, "no record"
    s = active_slot(bylabel)
    if state.get("slot") != s:
        return False, "the active slot is %s, the record is of %s" % (s, state.get("slot"))
    if vendor_sha256(s, bylabel) != state.get("vendor_sha256"):
        return False, "vendor_%s changed" % s
    return True, "vendor_%s's touch-pen HAL is not a build OpenDuo knows" % s


def record_unknown_hal(root, s, digest):
    st = os.path.join(root, STATE)
    os.makedirs(st, exist_ok=True)
    tmp = os.path.join(st, PEN_KEY_STATE + ".tmp")
    with open(tmp, "w") as f:
        json.dump({"slot": s, "vendor_sha256": digest}, f, sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, os.path.join(st, PEN_KEY_STATE))


def pen_key_import(root, slot=None, bylabel="/dev/disk/by-partlabel"):
    """Only the pen's AutoBond key, from the vendor image of the ACTIVE slot
    (or SLOT): for a phone imported before it was part of the import (the
    stock package runs it with --if-missing). A vendor partition in one
    extent of super is read in place (debugfs at its offset); one in several
    is copied first. An unknown HAL is recorded with the vendor image's sha256
    (pen_key_unknown_hal: not tried again for that image). Returns the slot."""
    s = slot or active_slot(bylabel)
    st = os.path.join(root, STATE)
    os.makedirs(st, exist_ok=True)
    work = tempfile.mkdtemp(prefix="penkey.", dir=st)
    digest = None
    try:
        sup = os.path.join(bylabel, "super")
        with open(sup, "rb") as f:
            spans = vendor_spans(f, s)
            if len(spans) == 1:
                vendor = "%s?offset=%d" % (os.path.realpath(sup), spans[0][0])
            else:
                need_space = sum(n for _o, n in spans) + (256 << 20)
                if free_bytes(st) < need_space:
                    raise StockError(
                        "vendor_%s is in %d extents and there is no room to copy it"
                        % (s, len(spans))
                    )
                vendor = os.path.join(work, "vendor.img")
                digest = copy_spans(f, spans, vendor)
        try:
            build_penkey(vendor, work, os.path.join(root, PEN_KEY))
        except UnknownHal:
            record_unknown_hal(root, s, digest or vendor_sha256(s, bylabel))
            raise
        try:
            os.unlink(os.path.join(st, PEN_KEY_STATE))
        except FileNotFoundError:
            pass
        log("  the pen's AutoBond key from vendor_%s: /%s" % (s, PEN_KEY))
        return s
    finally:
        shutil.rmtree(work, ignore_errors=True)


def pen_key_present(root):
    try:
        return os.path.getsize(os.path.join(root, PEN_KEY)) == 16
    except OSError:
        return False


def replace_dir(new, dest):
    """Put the tree new/ at dest, the old one removed (rename, then delete)."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    old = dest + ".old"
    shutil.rmtree(old, ignore_errors=True)
    if os.path.lexists(dest):
        os.rename(dest, old)
    shutil.move(new, dest)
    shutil.rmtree(old, ignore_errors=True)


def merge_firmware(new, dest, manifest):
    """Copy the firmware tree into dest (other packages' files stay: the
    regulatory database, for one). The files of an earlier import that this
    one does not have any more are removed (the manifest lists them)."""
    files = []
    for d, _dirs, names in os.walk(new):
        for n in names:
            files.append(os.path.relpath(os.path.join(d, n), new))
    old = []
    if os.path.exists(manifest):
        with open(manifest) as f:
            old = [line.strip() for line in f if line.strip()]
    for rel in sorted(set(old) - set(files)):
        p = os.path.join(dest, rel)
        if os.path.lexists(p):
            os.remove(p)
    for rel in sorted(files):
        s, t = os.path.join(new, rel), os.path.join(dest, rel)
        os.makedirs(os.path.dirname(t), exist_ok=True)
        if os.path.lexists(t):
            os.remove(t)
        if os.path.islink(s):
            os.symlink(os.readlink(s), t)
        else:
            shutil.copy2(s, t)
    for d, dirs, _names in os.walk(dest):
        for n in dirs:
            os.chmod(os.path.join(d, n), 0o755)
    with open(manifest + ".tmp", "w") as f:
        f.write("".join(r + "\n" for r in sorted(files)))
    os.replace(manifest + ".tmp", manifest)
    return len(files)


# --- the whole import ----------------------------------------------------------


REQUIRED = ("firmware", "touch", "sensors")
OPTIONAL = ("camera", "power", "fingerprint", "penkey")


def build_all(img, work, helpers, daemon_dir, stage, skip=()):
    """Every part into stage/ (a tree laid out like the root), but SKIP's
    (each a warning). Returns (made, warnings); raises on a required part."""
    made, warnings = {}, []
    fw = os.path.join(stage, FIRMWARE)
    steps = [
        ("firmware", lambda: build_firmware(img, work, helpers, fw)),
        ("camera", lambda: build_camera(img, work, helpers, fw)),
        ("fingerprint", lambda: build_fingerprint(work, os.path.join(stage, FINGERPRINT))),
        ("touch", lambda: build_touch(img, work, daemon_dir, os.path.join(stage, TOUCH))),
        ("sensors", lambda: build_sensors(img, work, os.path.join(stage, SENSORS))),
        ("power", lambda: build_power(img, work, helpers, os.path.join(stage, POWER))),
        ("penkey", lambda: build_penkey(img.paths["vendor"], work, os.path.join(stage, PEN_KEY))),
    ]
    for name, fn in steps:
        log("== %s" % name)
        if name in skip:
            warnings.append("%s: %s" % (name, skip[name]))
            log("  skipped: %s" % skip[name])
            continue
        try:
            made[name] = fn()
        except (StockError, OSError, subprocess.SubprocessError, zipfile.BadZipFile) as e:
            if name in REQUIRED:
                raise StockError("%s: %s" % (name, e)) from e
            warnings.append("%s: %s" % (name, e))
            log("  skipped: %s" % e)
    return made, warnings


def install(stage, root, made):
    st = os.path.join(root, STATE)
    os.makedirs(st, exist_ok=True)
    n = merge_firmware(
        os.path.join(stage, FIRMWARE),
        os.path.join(root, FIRMWARE),
        os.path.join(st, "firmware.list"),
    )
    log("  %d firmware files in /%s" % (n, FIRMWARE))
    for rel, part in (
        (TOUCH, "touch"),
        (SENSORS, "sensors"),
        (POWER, "power"),
        (FINGERPRINT, "fingerprint"),
    ):
        if part in made:
            replace_dir(os.path.join(stage, rel), os.path.join(root, rel))
            log("  /%s" % rel)
    if "fingerprint" not in made and remove_fingerprint(root):
        # not this slot's TA, or the modem has none: an earlier one goes
        log("  /%s removed" % FINGERPRINT)
    if "penkey" in made:
        with open(os.path.join(stage, PEN_KEY), "rb") as f:
            write_key(f.read(), os.path.join(root, PEN_KEY))
        log("  /%s" % PEN_KEY)


def write_state(root, img, made, warnings):
    st = os.path.join(root, STATE)
    os.makedirs(st, exist_ok=True)
    data = {
        "imported": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "slot": img.slot,
        "stock_release": img.release() or "unknown",
        "parts": sorted(made),
        "warnings": warnings,
    }
    with open(os.path.join(st, "imported.tmp"), "w") as f:
        json.dump(data, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(os.path.join(st, "imported.tmp"), os.path.join(st, "imported"))
    return data


def free_bytes(path):
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize


def import_from(img, root, helpers, daemon_dir, work_parent, keep_work=False, skip=None):
    """Build every part from img and install it under root."""
    work = tempfile.mkdtemp(prefix="work.", dir=work_parent)
    try:
        stage = os.path.join(work, "stage")
        os.makedirs(stage)
        made, warnings = build_all(img, work, helpers, daemon_dir, stage, skip or {})
        log("== install")
        install(stage, root, made)
        return write_state(root, img, made, warnings)
    finally:
        if not keep_work:
            shutil.rmtree(work, ignore_errors=True)


def device_import(
    root, helpers, daemon_dir, slot=None, keep_work=False, bylabel="/dev/disk/by-partlabel"
):
    """The phone: try the active slot, then the other one (all but the
    fingerprint TA, which only the active slot's, or SLOT's, may give)."""
    attrs = boot_attrs(bylabel)
    order = [slot] if slot else slot_order(attrs)
    active = [x for x in ("a", "b") if x in attrs and slot_active(attrs[x])]
    work_parent = os.path.join(root, STATE)
    os.makedirs(work_parent, exist_ok=True)
    need_space = sum(KNOWN[n][0] for n in SUPER_PARTS) + (1 << 30)
    if free_bytes(work_parent) < need_space:
        raise StockError(
            "only %d MiB free on the root file system, %d MiB needed (has it grown to its partition?)"
            % (free_bytes(work_parent) >> 20, need_space >> 20)
        )
    errors = []
    for s in order:
        log("== slot %s" % s)
        images_dir = tempfile.mkdtemp(prefix="images.", dir=work_parent)
        try:
            img = Images.from_device(s, images_dir, bylabel)
            rel = img.release()
            if rel:
                log("  the stock images of %s" % rel)
            else:
                bad = [n for n, (_size, d) in KNOWN.items() if img.hashes.get(n) != d]
                log(
                    "  WARNING: not the stock release OpenDuo is tested with (%s; differs: %s)"
                    % (KNOWN_RELEASE, ", ".join(bad))
                )
            ta_slot = slot or (s if active == [s] else None)
            skip = {} if ta_slot else {"fingerprint": "not the active slot's TA"}
            state = import_from(img, root, helpers, daemon_dir, work_parent, keep_work, skip)
            if ta_slot:
                try:
                    record_fingerprint(root, s, bylabel, "fingerprint" in state["parts"])
                except (StockError, OSError) as e:
                    log("  the fingerprint TA's record: %s" % e)
            return state
        except (StockError, OSError) as e:
            log("  slot %s: %s" % (s, e))
            errors.append("slot %s: %s" % (s, e))
        finally:
            if not keep_work:
                shutil.rmtree(images_dir, ignore_errors=True)
    raise StockError("; ".join(errors))


def fsync_path(path, directory=False):
    fd = os.open(path, os.O_RDONLY | (os.O_DIRECTORY if directory else 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sha256_file(path, copy_to=None):
    """sha256 of a file or a partition, read whole (and copied to copy_to)."""
    h = hashlib.sha256()
    out = open(copy_to, "wb") if copy_to else None
    try:
        with open(path, "rb") as f:
            while True:
                b = f.read(8 << 20)
                if not b:
                    break
                h.update(b)
                if out:
                    out.write(b)
    finally:
        if out:
            out.close()
    return h.hexdigest()


def ta_hashes(d):
    """{file: sha256} of the TA's .mdt and pieces in d; StockError when not whole."""
    pieces = mdt_pieces(os.path.join(d, FINGERPRINT_TA + ".mdt"))
    for name, size in pieces:
        p = os.path.join(d, name)
        if not os.path.isfile(p) or os.path.getsize(p) != size:
            raise StockError("%s: missing or not %d bytes" % (name, size))
    names = [FINGERPRINT_TA + ".mdt"] + [n for n, _size in pieces]
    return {n: sha256_file(os.path.join(d, n)) for n in names}


def read_fingerprint_state(root):
    try:
        with open(os.path.join(root, STATE, FINGERPRINT_STATE)) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write_fingerprint_state(root, slot, modem, ta):
    st = os.path.join(root, STATE)
    os.makedirs(st, exist_ok=True)
    data = {
        "imported": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "slot": slot,
        "modem_sha256": modem,
        "ta": ta,
    }
    tmp = os.path.join(st, FINGERPRINT_STATE + ".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1, sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, os.path.join(st, FINGERPRINT_STATE))
    return data


def record_fingerprint(root, slot, bylabel="/dev/disk/by-partlabel", made=True):
    """After a whole import from a slot: where the TA came from (made) or
    that this modem has none."""
    modem = sha256_file(os.path.join(bylabel, "modem_%s" % slot))
    ta = ta_hashes(os.path.join(root, FINGERPRINT)) if made else None
    return write_fingerprint_state(root, slot, modem, ta)


def fingerprint_current(root, bylabel="/dev/disk/by-partlabel"):
    """(True, why) when the installed TA is the active slot's (or that
    modem has none): nothing to import. Reads the modem partition (no copy)."""
    state = read_fingerprint_state(root)
    if not state:
        return False, "no record of where the TA came from"
    s = active_slot(bylabel)
    if state.get("slot") != s:
        return False, "the active slot is %s, the TA is from %s" % (s, state.get("slot"))
    dev = os.path.join(bylabel, "modem_%s" % s)
    if sha256_file(dev) != state.get("modem_sha256"):
        return False, "modem_%s changed" % s
    ta = state.get("ta")
    if ta is None:
        return True, "modem_%s has no fingerprint TA" % s
    d = os.path.join(root, FINGERPRINT)
    try:
        if ta_hashes(d) != ta:
            return False, "the installed TA differs from modem_%s's" % s
    except (StockError, OSError):
        return False, "the installed TA is not whole"
    return True, "the TA of modem_%s" % s


def fingerprint_present(root):
    """The TA's .mdt and every piece it names, each of its size, under root."""
    d = os.path.join(root, FINGERPRINT)
    try:
        pieces = mdt_pieces(os.path.join(d, FINGERPRINT_TA + ".mdt"))
    except (StockError, OSError):
        return False
    for name, size in pieces:
        p = os.path.join(d, name)
        if not os.path.isfile(p) or os.path.getsize(p) != size:
            return False
    return True


def remove_fingerprint(root):
    """The installed TA (its directory); how many files went."""
    d = os.path.join(root, FINGERPRINT)
    try:
        n = len(os.listdir(d))
    except OSError:
        return 0
    shutil.rmtree(d)
    fsync_path(os.path.dirname(d), directory=True)
    return n


def fingerprint_import(root, slot=None, bylabel="/dev/disk/by-partlabel"):
    """Only the fingerprint reader's TA, from the modem partition of the
    ACTIVE slot (or SLOT, when given): never the other slot's, whose TA may
    be another release than the TrustZone and Android that run. For a
    phone imported before the TA was part of the import, and after an
    Android update (the stock package runs it on an upgrade unless
    fingerprint_current: README.md). The partition is read into a scratch
    copy first (mtools reads that, not the device). Returns (slot, files);
    raises StockError when the slot has no whole TA: nothing is installed
    then (the phone has no reader), and that is recorded, so the same modem
    is not copied again."""
    s = slot or active_slot(bylabel)
    st = os.path.join(root, STATE)
    os.makedirs(st, exist_ok=True)
    work = tempfile.mkdtemp(prefix="fingerprint.", dir=st)
    try:
        dev = os.path.join(bylabel, "modem_%s" % s)
        if not os.path.exists(dev):
            raise StockError("no partition modem_%s" % s)
        img = os.path.join(work, "modem.img")
        modem = sha256_file(dev, copy_to=img)
        src = os.path.join(work, "stock", "modem", "image")
        os.makedirs(src)
        stage = os.path.join(work, "stage")
        try:
            env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
            run(["mcopy", "-n", "-i", img, "::image/%s.*" % FINGERPRINT_TA, src + "/"], env=env)
            n = build_fingerprint(work, stage)
        except (StockError, subprocess.SubprocessError) as e:
            # The TA of an earlier modem is not this TrustZone's: it goes.
            removed = remove_fingerprint(root)
            write_fingerprint_state(root, s, modem, None)
            if removed:
                log("  the earlier modem's TA removed: %d files" % removed)
            raise StockError("modem_%s: %s" % (s, e)) from e
        # Every file on the disk before the new directory takes the old
        # one's place: an interruption leaves the old TA, none, or the new
        # one whole; fingerprint_current finds which (its sha256s).
        for name in os.listdir(stage):
            fsync_path(os.path.join(stage, name))
        fsync_path(stage, directory=True)
        dest = os.path.join(root, FINGERPRINT)
        replace_dir(stage, dest)
        fsync_path(os.path.dirname(dest), directory=True)
        write_fingerprint_state(root, s, modem, ta_hashes(dest))
        log("  the fingerprint TA from modem_%s: %d files in /%s" % (s, n, FINGERPRINT))
        return s, n
    finally:
        shutil.rmtree(work, ignore_errors=True)


def device_check(bylabel="/dev/disk/by-partlabel"):
    """Read only: which slot, and do its images match the known release."""
    attrs = boot_attrs(bylabel)
    out = {"active": [s for s in ("a", "b") if s in attrs and slot_active(attrs[s])], "slots": {}}
    for s in slot_order(attrs):
        try:
            img = Images.from_device(s, None, bylabel, copy=False)
            out["slots"][s] = {
                "release": img.release() or "unknown",
                "matches": sorted(n for n, (_size, d) in KNOWN.items() if img.hashes.get(n) == d),
            }
        except (StockError, OSError) as e:
            out["slots"][s] = {"error": str(e)}
    return out
