# Stock kernel vs duo2-os: what the vendor source can still give us (2026-11-16)

What Microsoft's GPL kernel for the Surface Duo 2 has that our mainline 7.3.4 + `kernel/patches`
does not, and what each gap is worth porting. References only: no vendor code is copied here; a
port would come as a proper patch with attribution.

**Sources** (none of them in git; recipes to get them again):

- Kernel: [microsoft/surface-duo-oss-kernel.msm-5..4](https://github.com/microsoft/surface-duo-oss-kernel.msm-5..4),
  branch `surfaceduo2/11/2023.501.541` (the owner's firmware version). A blobless, shallow,
  sparse clone is in `out/ms-kernel/msm-5.4` (`git clone --depth 1 --filter=blob:none --no-checkout
  --branch surfaceduo2/11/2023.501.541 …`, then `git sparse-checkout` of the directories needed;
  the whole file list is `out/ms-kernel/tree.txt`). Duo 2 DT: `arch/arm64/boot/dts/surface/duo2/`
  (it includes Qualcomm's `vendor/qcom/*` DT, which lives in
  `microsoft/surface-duo-oss-sm8350.12.devicetree`).
- Camera and audio kernels: `microsoft/surface-duo-oss-platform.vendor.opensource.camera-kernel`,
  `…audio-kernel` (same branch name).
- The stock device tree as the phone ran it: `out/stockdt/` (`vendor_boot-00` + `dtbo-09`, merged
  with `fdtoverlay` as in docs/hardware/camera.md); the list of enabled nodes was
  made from that.
- Stock userspace: `firmware/ota-2023.501.541/img/` (`vendor.img`, `system_ext.img`, read with
  `debugfs`).

Effort: **S** = days, DT or a small patch on an existing mainline driver; **M** = a new small
driver or a protocol to work out; **L** = a large driver, a DSP / firmware interface, or
upstream-blocked work. Microsoft's own files are marked "MS"; the others are Qualcomm's (or a
part vendor's) with Microsoft changes ("MSCHANGE" comments) where noted.

## The known gaps

| Gap | Stock driver (license) | Mainline today | Port effort | Risk | Value to the owner |
|---|---|---|---|---|---|
| Camera AF / OIS (LC898129, main + tele) | camera-kernel `drivers/cam_sensor_module/cam_actuator/`, `cam_ois/` (GPL-2.0): generic CCI drivers that play register lists from userspace (the camx module `.bin` files; OIS firmware by `request_firmware` `<name>.prog/.coeff`) | none for LC898129 (only names in `ipu-bridge.c`); V4L2 lens drivers exist for other VCMs (`dw9719`, `dw9768`…) | AF: **M** (a V4L2 lens subdev: power, AF mode, position; the register map is in docs/hardware/camera.md 1.2); OIS: **L** | low for AF (same CCI bus as the sensors); OIS: the calibration lives in the controller's flash, do not write it | high: the main and tele cameras are fixed-focus without it |
| ToF (ams TMF8801, CCI1 0x41) | `drivers/input/misc/tof8801/` (ams, GPL): input device + sysfs, loads `tof8801_firmware.bin` | none (IIO proximity has VL53L0X etc.) | **M** (IIO driver + its firmware patch download) | low | low: only an AF assist; worth it after AF |
| NFC (NXP SN1xx, `qcom,sn-nci` on QUP SE15 I2C 0x28; VEN gpio62, IRQ gpio87, FW-DL gpio86, CLKREQ gpio63) | `drivers/nfc/qti/` (`nfc_i2c_drv.c`, `nfc_common.c`, GPL-2.0-only; MSCHANGE: an NCI "standby enable" sequence at init): a char device for NXP's userspace NCI stack | `drivers/nfc/nxp-nci` (`nxp,nxp-nci-i2c`): PN547/PN548/PN7150 class; SN1xx (NCI 2.0) untried | **M** (DT; NCI 2.0 differences; the standby sequence) | low (do not use firmware-download mode) | medium-low: tags and cards with neard / libnfc; never payments (that needs the secure element) |
| Fingerprint (FPC1020) | `drivers/misc/fpr_FingerprintCard/fpc1020_platform_tee.c` (FPC, GPL v2): only reset, IRQ and power; the sensor's SPI belongs to TrustZone, the matcher is the `fpcrel` TA | `qcomtee` (`/dev/tee0`, arm64 defconfig) loads the stock TA and it answers; `fpc1020_tee` (patches `0150`-`0160`, in the packaged kernel `7.3.4-duo2-g7a5418847` with `efi=qcom_release_listeners`, 2026-12-17) does reset / IRQ / supply, the auth-token key and gatekeeper with TrustZone's RPMB listener; the sensor inits and captures over TrustZone's SPI; enrolment, identify and the lock screen's unlock work through fprintd ("Fingerprint: the QTEE probe" below, `fingerprint/README.md`) | **M** (done: packaged; left: the patches upstream) | medium (TrustZone; RPMB writes through TrustZone's own frames) | high |
| Charge limit | `drivers/power/supply/qti_battery_charger.c` (GPL-2.0-only, many MSCHANGEs): owner opcodes 0x81/0x83 (pack 1/2), 0x85/0x86 (get/set), property DOC (`doc_en`) | done: our patch 0120 (`qcom_battmgr`: `charge_types` Standard / Long Life) | the threshold is the firmware's: **S** (measure it) | none | medium (already usable) |
| …the rest of that driver | same file: two battery packs as their own power supplies (current, voltage, RSOC, temperature, FCC, cycle count, per pack), ship mode (`ship_mode_en`, reboot notifier), fault flags (OVP, RSOC imbalance, over-temperature), thermal zones of the pack currents, USB telemetry | `qcom_battmgr` knows one battery | **S–M** (the same opcodes as 0120) | low for reads; ship mode cuts power until a charger is plugged in | medium: per-pack health and cycle counts; ship mode for storage |
| Speaker protection | ADSP FBSP module + `wsa883x` VI sense (audio-kernel repo, GPL) + the HAL's calibration (docs/hardware/audio.md) | `wsa883x` plays; no VI-sense feedback, no protection on the q6asm/q6afe (APR) path | **L** | medium (speakers can be damaged by the wrong model) | medium: louder speakers (today a −3 dB cap) |
| USB host / OTG, USB 3 | `dwc3-msm` + `ucsi_glink` + `altmode-glink` (Qualcomm, GPL); the role comes from the ADSP over UCSI, no extcon (MSCHANGE removes it) | all there: `dwc3-qcom`, `ucsi_glink`, `pmic_glink_altmode`, the QMP USB3/DP combo PHY; our DT keeps dwc3 a fixed peripheral (bring-up), orientation gpio81 known from the DP work | **S–M** (DT: `dr_mode = "otg"`, `usb-role-switch`, the SS lanes and orientation) | medium: the USB gadget is the rescue console; try with `duo2-try` and keep the gadget working | high: keyboards, sticks, Ethernet, docks; SuperSpeed |
| Pen top button | userspace: `TouchPenService.apk` pairs the pen over Bluetooth through AutoBond (the digitizer's 0xFFF4 collection: 0x56 the phone's address, 0x6f the OOB key) and makes `surface_tail_button` (uinput, Win+F20/F19/F18); the digitizer also has a "pen tail" report 0x58 (0xFFA1) | BlueZ HID-over-GATT handles the pen's BLE HID; no kernel work | **S** (pairing; optionally AutoBond OOB from duo2-touchd; map the keys) | none | medium; the same pairing opens pen haptics (below) |
| VoLTE | userspace (IMS) | — | — | — | — |
| eSIM | userspace (lpac + the modem; `MSeSIMFwUpdateAgent` updates the eUICC) | — | — | — | — |
| Haptics extras | `drivers/input/misc/qcom-hv-haptics.c` (Qualcomm, no MSCHANGE) + `surface-duo2-haptics.dtsi` (MS): LRA 2.828 V peak, 5263 µs (190 Hz), six predefined effects (patterns) | our `qcom-spmi-haptics` (patches 0045–0048) drives the PM8350B HAP520 as an FF device | **S** (predefined patterns / FIFO, LRA auto-resonance) | low | low-medium (crisper clicks) |
| Posture, hall, hinge angle | SSC (SLPI) sensors, userspace (`sensors.ssc.so`) | done: duo-posed over libssc | — | — | — |

### `surface_util` (MS, `drivers/firmware/surface/`, GPL-2.0)

One platform device (`surface,surface_util`) with modules picked by `module-names`:

| Module | What it does | Port? |
|---|---|---|
| `ms_pen_charger` | GPIO 39 as a sysfs switch for the Pen Cover's charger | done as a draft: `kernel/drafts/pen-charger` + `power/duo2-pen-charger` (docs/hardware/touch.md) |
| `fuse_check` | secure-boot, debug-disable, anti-rollback, RPMB and SIM-lock fuse states (an SCM call; the SIM-lock fuse by `ioremap` of 0x078621c) | no (factory information; mainline reads fuses through `qfprom` nvmem if ever needed) |
| `mcfg_check` | manufacturing / ACT / RAFLA modes from the boot loader's hand-off block | no (factory) |
| `display_state` | drives GPIO 67 ("C3") and 47 ("R2") from sysfs; reads the panel's RDID / TDM version from the hand-off block | no (a factory hook; the RDID could tell panel revisions apart if that is ever needed) |
| `surface_product_id` (+ `xbl_hlos_hob.c`, `hob_mem.c`, `telemetry.c`) | the product id and other boot-loader data from `oem_smem` (0xE3400000), the hand-off block memory as a bin file | already covered for what needs it: the SSC registry's product id is answered by our hexagonrpcd patch |

### Fingerprint: the QTEE probe (2026-12-15)

Can Linux talk to the fingerprint TA at all? Yes. Tested on the phone with the kernel it runs
(7.3.4-duo2-g98ab3693e: no new kernel was needed) and `scripts/qtee-probe/` (`fpprobe`, on
libqcomtee of github.com/quic/quic-teec; `build.sh`, `squash-mdt`):

1. **Interfaces.** QTEE 5.2.0 offers both. The legacy QSEECOM SCM calls: mainline's `qcom_scm`
   logs "found qseecom with version 0x1402000" and skips it ("untested machine"). SMCInvoke
   objects: `qcom_scm` registers the `qcomtee` device, and arm64 defconfig builds `CONFIG_TEE=y`,
   `CONFIG_QCOMTEE=m` (which selects the SHM bridge mode of the TrustZone memory allocator), now
   pinned in `kernel/config/duo2.config` (the resulting .config is unchanged). Stock Android had
   both too: `CONFIG_QSEECOM=m`, `CONFIG_QCOM_SMCINVOKE=m` (`lahaina_GKI.config`), DT nodes
   `qcom,qseecom` (with `qseecom_region` / `qseecom_ta_region`) and `qcom,smcinvoke`; vendor
   `qseecomd` + `libQSEEComAPI.so` (`/dev/qseecom`) and the QTEEConnector / minkdescriptor
   libraries (SMCInvoke). The fingerprint HAL uses the legacy API.
2. **It comes up.** `/dev/tee0` (impl_id 4, QTEE). The client env from the root object's op 2
   (registerAsClient, with libqcomtee's credentials object) answers; IFeatureVersions (UID 2033)
   gives QTEE 5.2.0, IDiagnostics (143) the TrustZone heap, IAppLoader (3) and
   IQSEEComCompatAppLoader (122) open. The root object's op 5 (the driver's own
   REG_WITH_CREDENTIALS) answers 2 (invalid) on this QTEE: that is why the driver logs "QTEE version
   0.0.0" at boot (cosmetic; only its in-kernel client env fails).
3. **The TA and the HAL.** `image/fpcrel.mdt` + `fpcrel.b00`-`.b07` on `modem_a` / `modem_b`
   (FAT, `/vendor/firmware_mnt` on Android; slot b = the 2023.501.541 OTA's bytes): an AArch64
   ELF64, 2.3 MB joined. The HAL is `/vendor/bin/hw/android.hardware.biometrics.fingerprint@2.1-service`
   (FPC's TA client and HAL in one binary): `QSEECom_start_app("/vendor/firmware_mnt/image",
   "fpcrel", 128)`; every command goes through `QSEECom_send_modified_cmd`: a 64-byte request
   {u32 size, u32 address of an ION buffer (patched in at offset 4)}, the TA's status in the
   response's first word, the command itself {u32 target, u32 command, ...} in the ION buffer.
   Read from its code: get_build_info = target 12, command 1 (0x418 bytes, the string at 24); the
   auth-token key = `keymaster64` command 0x205/2, its encapsulated answer to fpcrel as target 3,
   command 5.
4. **Load and unload: works.** IQSEEComCompatAppLoader.loadFromBuffer(image, "fpcrel"): result 0,
   distinguished name "fingerprint". IQSEEComCompat.unload answers 2 (invalid) on QTEE 5.2;
   releasing the last reference unloads it (lookupTA afterwards: 23, not loaded; the TrustZone
   heap back to the same byte count).
5. **One read-only call: works.** get_build_info through IQSEEComCompat.sendRequest (the HAL's
   request, the buffer as a memory object, embedded offset 4, is64 1): TA status 0 and FPC's build
   JSON ("fpc_android_sw33.0.0", a release build of 2022-02-08). No listener was offered; nothing
   was enrolled, stored or written.

What a real port needs, after this:

- **Sensor power and IRQ: done** (2026-12-16, try boot of 7.3.4-duo2-g58cc39618): `fpc1020_tee`
  (patches `0150`-`0152`), reset gpio9, IRQ gpio27 (a wake source while open), vdd_io from S10B
  as `surface-duo2-fpc.dtsi`; `/dev/fpc1020` (root only) instead of the stock driver's sysfs files.
  After a reset the IRQ line is high and the edge is counted. Which QUP SE carries the sensor's
  SPI is still not known and does not matter so far: with only the supply and the reset from
  Linux, TrustZone's sensor init (10/0), the OTP read (10/6) and arming finger detection (10/3)
  all answer 0.
- **A daemon: groundwork** (`fingerprint/duo2-fingerprintd`, C on libqcomtee): loads fpcrel from
  the modem partition, the HAL's open sequence (sensor init, bio init, the auth-token key), the
  OTP status, finger detection with a timeout (with a finger, 2026-12-16: the interrupt comes and
  10/11 says "finger"). The capture (10/4) first returned 1 in ~25 ms: 10/11 reads the sensor's
  interrupt register with clear, and the TA's capture qualifies the touch by that same bit (read
  from the TA's sensor module); the HAL never puts 10/11 between the interrupt and 10/4, and waits
  for the finger to go up (10/2, 10/11, 10/1) before each touch. The daemon follows it now
  (`fingerprint/README.md`); the finger test is next. Then enrol, identify, template DB load /
  store (all statically visible in the HAL as `fpc_tee_*`), then the front end (a libfprint
  driver, planned in `fingerprint/README.md`). Templates come out of the TA encrypted and live in a
  file on the host side (`/data/vendor_de/0/fpdata/` on Android).
- **Listeners:** the TA imports `qsee_fts_*` (QSEE's file service; minkipc has `libfsservice`).
  `duo2-fingerprintd --fs` serves it, flattened into one root-only directory; it registered, and
  the TA sent nothing during init. It refuses Android's secure-file-system paths (`/persist`,
  `/data`, ...): OpenDuo never starts a second copy of TrustZone's SFS state. RPMB: below.
- **The auth-token key: reachable** (2026-12-16, the running kernel, no new kernel). keymaster64
  is not a QSEEComCompat app (lookupTA: 24), but the legacy QSEECOM SCM calls reach it: mainline
  `qcom_scm` exports `qcom_scm_qseecom_app_get_id()` / `_app_send()` whenever
  `CONFIG_QCOM_QSEECOM=y` (ours), whatever its machine allowlist says, so a module can use them
  without the `qcom_qseecom` device (and so without uefisecapp). `scripts/qtee-probe/kmkey/` (a
  debug module) sends the HAL's one request, `{0x205, 2}` (KEYMASTER_GET_AUTH_TOKEN_KEY,
  fingerprint) in 64 bytes with a 960-byte response: APP_LOOKUP gives app id 1, status 0, a
  152-byte encapsulated key; `fpprobe authkey` hands it to fpcrel as target 3 / command 5
  (`{3, 5, u32 length, key}`, the HAL's layout): TA status 0. Nothing else was sent to keymaster;
  no `qcom_qseecom` or uefisecapp device appeared, the efivarfs list stayed the same. Android's
  gatekeeper path (enrolment's auth token) writes failure records to secure storage: avoid.
- **Enrolment IS gated on gatekeeper** (2026-12-16, from the TA's disassembly). The TA adds a
  template only when `fpc_check_enrollment_allowance` passes: it verifies a 69-byte hardware auth
  token (from gatekeeper via 3/3) by HMAC against the auth-token key. The HAL's token-validation
  switch (3/6) that would bypass it is **refused by the release TA** (returns FPC -10, changes no
  RAM / storage / OTP), so `end_enrol` (11/3) fails with no gatekeeper token; gatekeeper stays
  forbidden and the owner must choose the authorisation path. `capture`, enrol begin/step, identify,
  list, delete and the host-file template database (target 4) are all built in the reusable
  `fpc_tee` engine; the finger-less paths were tested on the try kernel (empty-db load, `list` -> 0
  fingers). `fingerprint/README.md` has the status->event->libfprint->Android-text table, the
  libfprint driver (`fpc_duo2`, under Debian's fprintd) and Settings > Fingerprint (2026-12-16).
- **Gatekeeper and RPMB: first blocked by a listener already registered** (2026-12-16, the owner's
  go for gatekeeper under one synthetic uid and for the RPMB listener). Read-only mapping first:
  keymaster64 keeps gatekeeper's records in RPMB (TrustZone's "GK" storage partition), not in the
  secure file system, so only the RPMB listener (`0x2000`) is needed; on UFS its frames go to the
  RPMB well-known LUN `/dev/bsg/0:0:0:49476` with SECURITY PROTOCOL OUT / IN, no kernel change
  (`CONFIG_RPMB` is off and nothing else in Linux touches that LUN). `persist` was saved raw first
  (outside git); RPMB cannot be backed up. Built: `fingerprint/qtee_rpmb.c` (the listener as a
  qcomtee callback object, reporting what Android's librpmb reports, refusing key programming) and
  `fingerprint/gatekeeper.c` (CBOR enroll / verify / delete_user for uid `0x4f440001`, a random
  root-only secret). On the try kernel fpcrel's pre-enrol challenge (3/2) works, but QTEE refuses
  our `0x2000` registration with ERROR_ID_IN_USE (12) while `0xa` registers fine: the id is taken
  before Linux runs, most likely by the DuoWoA UEFI's runtime variable services. No gatekeeper
  command was sent, no RPMB frame moved. Next step is the owner's: it touches the UEFI's listeners
  and so the EFI-variable path (`fingerprint/README.md`, "Gatekeeper and the RPMB listener").
- **Gatekeeper works: the enrolment token is accepted** (2026-12-16, try kernel
  `7.3.4-duo2-gbc194a099`, not promoted). The holder of `0x2000` was the DuoWoA UEFI's `UFSDxe`
  (RPMB `0x2000` and GPT `0x2001` on boot services memory), released by Qualcomm's DXE core through
  the event group `c1e2200d-…` that the WOA UEFI's Project Mu core never signals. Four patches:
  `0153` the EFI stub signals that group before ExitBootServices (`efi=qcom_release_listeners`);
  `0154` qcom_scm serves QSEECOM listener requests (INCOMPLETE -> the handler -> response SMC
  `0x32000203`, as the UEFI's ScmDxe does); `0155` ufs-rpmb's region devices register at all (an
  upstream bug); `0156` `fpc1020_tee`'s `FPC1020_IOC_GATEKEEPER` (enroll / verify / delete_user for
  uid `0x4f440001` only) registers the RPMB listener for the call and serves it through the RPMB
  subsystem (`CONFIG_RPMB=y`, UFS region 0: 0x8000 sectors, 64 frames per transfer, as librpmb).
  keymaster64 is a legacy QSEE app: its RPMB requests come back on the legacy call as INCOMPLETE.
  On the phone: the qcomtee registration of `0x2000` answers 0 (was 12); delete_user (unused uid)
  1 RPMB read; enroll 1 read + 1 write; verify 1 write; fpcrel's 3/3 status 0 (twice, the second
  with the stored handle). The `qtee_rpmb.c` callback listener is retired. Reboot from the try
  kernel works; efivars 50 on the normal kernel (51 on a try: systemd-boot's
  `LoaderBootCountPath`).
- **Precedents** on mainline qcomtee: the Xiaomi Pad 7 Pro's `muyu-fprintd` (an FPC TA on SM8635
  through the same IQSEEComCompat calls, with the same 3/5 and 0x205/2 numbers) and the Xiaomi Pad 8
  Pro's keyboard `devauth` TA.

## Stock drivers we have no equivalent of, not in the list above

| Driver | What it is | Worth it? |
|---|---|---|
| `drivers/soc/qcom/ms-pon-hob.c` (MS, GPL v2) + MSCHANGEs in `pmic-pon-log.c`, `qcom-reboot-reason.c` | why the phone last powered on or reset: the PMIC's PON/fault history (SDAM) and the boot loader's record; custom reboot reasons (ship mode 0x21, "rnr" 0x22, kernel panic 0x23) | **S–M**, medium: a real reason for unexplained resets and freezes (the GPU hangs, see docs/hardware/display.md); read-only |
| BCL (`qcom,bcl-v5`, `qcom,msm-bcl-soc` on PM8350B; Qualcomm `bcl_pmic5.c`, `bcl_soc.c`) | battery current limiting: throttles before a brown-out at high load and low charge | **M**, medium: no mainline driver for this PMIC generation; the ADSP charger firmware covers part of it |
| `qti_battery_debug.c` (MSCHANGEs) | the ADSP battery manager's own log (ulog) | S, low (debugging the charger firmware) |
| `drivers/hwmon/qti_amoled_ecm.c` | the AMOLED panels' energy meter on PM8350B | S–M, low (display power telemetry) |
| `drivers/leds/leds-qti-flash.c` (MSCHANGE) | the flash at up to 1.8 A per LED for the dual-LED flash | S, low: our flash (patch 0133) keeps the module's 2 A for the pair |
| `drivers/misc/booting_watchdog/` (MS) | a timer that reports and stops a boot that takes too long | no (duo2-try and systemd cover it) |
| `drivers/gpio/ms_gpio_verifier.c` (MS, GPL) | checks that the secure GPIOs are configured as listed | no (a debug check) |
| `drivers/hwmon/max34417.c` (MS) + `surface-duo2-powermonitors.dtsi` | power monitors; the DT include is commented out for the retail build | no (not populated) |
| MSCHANGEs in `spi-msm-geni.c` (interruptible transfer waits), `regulator/core.c`, `soc_sleep_stats.c`, `rpmh_master_stat.c`, `socinfo.c`, `msm-poweroff.c`, `qcom-spmi-pmic.c` | logging, debug output, the OEM platform subtype, minidump mode | no |
| `drivers/hid/spi-hid/` (MS, GPL) | the digitizer's HID-over-SPI transport | already ours (BRING-UP patches 0022, 0043, 0122) |

Not kernel, but read for the owner on the way (docs/hardware/touch.md): the Duo 2's
digitizer has no HID Haptics collection, but the Slim Pen 2's own Bluetooth HID descriptor (in the
pen firmware the stock image carries) has a standard Simple Haptic Controller whose auto trigger is
tied to the pen's tip switch. The writing feel uses that controller, with the pairing the top
button needs anyway, and the digitizer's word that the pen is inking (docs/hardware/touch.md).

## Top 5 by value for the effort

1. **USB host / OTG and USB 3** (S–M, high): DT only on drivers we already run; keep the rescue
   gadget working while trying it.
2. **Camera autofocus, LC898129** (M, high): a V4L2 lens driver for AF on the main and tele
   cameras; OIS later, if ever.
3. **Slim Pen 2 over Bluetooth** (S–M, medium-high): pairing gives the top button (Win+F20/F19/F18
   as stock) and opens the pen's haptics; userspace only.
4. **The rest of Microsoft's battery protocol** (S–M, medium): per-pack status and cycle counts,
   ship mode, fault flags, on the opcodes patch 0120 already uses; plus measuring where the charge
   hold stops.
5. **NFC** (M, medium-low): `nxp-nci` on the SN1xx with the stock pins and supplies; tags only.

High value but large: speaker protection (L), fingerprint (L: the TA, the sensor's init, the
auth-token key and finger detection work; capture with a finger, enrolment's auth token and the
fprintd front end are open).
Cheap diagnostics worth adding when a reset needs explaining: the PMIC power-on / fault history.
