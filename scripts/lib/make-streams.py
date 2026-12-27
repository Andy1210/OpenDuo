#!/usr/bin/env python3
"""Streams with rare structures for "decoder-stress streams", and what a software
decoder makes of them.

    scripts/lib/make-streams.py DIR VP9-RESIZE...

Test patterns of ffmpeg, 640x360, 120 pictures, through libx264, libx265 and
libvpx: the same tools give the same files. VP9-RESIZE is the command that runs
scripts/lib/vp9-resize.c. In DIR:

    idr.h264        a key picture (IDR) every 30, B pictures
    opengop.h264    only the first one is an IDR, then recovery points with
                    B pictures before them that need the group before
    refresh.h264    no key picture after the first: a column of intra blocks
                    moves through the pictures
    cra.hevc        CRA pictures with RASL pictures behind them
    loop.ivf        VP9, a key picture every 30
    intraonly.ivf   VP9 that begins with an intra-only picture, as a cut stream
                    can; key pictures at 40 and 80
    resize.ivf      VP9 that changes its size three times, no key picture there
    cut.ts          opengop.h264 as MPEG-TS, cut in the middle of a group

Each but the last is named NAME-WIDTHxHEIGHT.EXTENSION and has a .ref beside it
(decoder-stress.c), checked here: a line for every picture, all pictures
different.
"""

import bisect
import json
import os
import subprocess
import sys
import zlib

W, H, N = 640, 360, 120
SIZES = ((640, 360), (480, 270), (320, 180), (640, 360))  # of resize.ivf, 30 each
X264 = "aud=1:scenecut=0:b-adapt=0:threads=1:log-level=error:"
X265 = "aud=1:scenecut=0:b-adapt=0:repeat-headers=1:pools=1:frame-threads=1:log-level=error:"
VP9 = "-c:v libvpx-vp9 -deadline realtime -cpu-used 8 -auto-alt-ref 0 -lag-in-frames 0 -threads 1".split()
MADE = {
    "idr.h264": ["-c:v", "libx264", "-x264-params", X264 + "keyint=30:min-keyint=30:bframes=3"],
    "opengop.h264": [
        "-c:v",
        "libx264",
        "-x264-params",
        X264 + "keyint=30:min-keyint=30:bframes=3:open-gop=1",
    ],
    "refresh.h264": [
        "-c:v",
        "libx264",
        "-x264-params",
        X264 + "keyint=30:bframes=0:intra-refresh=1",
    ],
    "cra.hevc": [
        "-c:v",
        "libx265",
        "-x265-params",
        X265 + "keyint=30:min-keyint=30:bframes=3:open-gop=1",
    ],
    "loop.ivf": [*VP9, "-g", "30"],
    "intraonly.ivf": [*VP9, "-g", "40", "-error-resilient", "1"],
}


def run(*cmd, **kw):
    return subprocess.run(cmd, check=True, stdout=subprocess.PIPE, **kw).stdout


def ffmpeg(*args, **kw):
    return run("ffmpeg", "-nostdin", "-v", "error", "-y", *args, **kw)


def pattern(w, h):
    return ["-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate=30,format=yuv420p"]


class Bits:
    def __init__(self, data):
        self.data, self.at, self.out = data, 0, []

    def get(self, n):
        v = 0
        for _ in range(n):
            v = v << 1 | self.data[self.at >> 3] >> (7 - (self.at & 7)) & 1
            self.at += 1
        return v

    def put(self, n, v):
        self.out += [v >> (n - 1 - i) & 1 for i in range(n)]

    def copy(self, n):
        v = self.get(n)
        self.put(n, v)
        return v


def intra_only(frame):
    """A VP9 key frame (profile 0, error resilient) as a hidden intra-only frame.

    Both kinds are coded alike behind the uncompressed header, and in an error
    resilient stream nothing else depends on which it was.
    """
    b = Bits(frame)
    if b.get(8) != 0b10000011 or b.get(24) != 0x498342:
        raise ValueError("no shown, error resilient key frame of profile 0")
    # frame_type 1, show_frame 0, error_resilient_mode 1, intra_only 1
    b.put(9, 0b100001011)
    b.put(24, 0x498342)
    if b.get(3) == 7:  # color_space, not in an intra-only frame of profile 0
        raise ValueError("RGB")
    b.get(1)  # color_range
    b.put(8, 0xFF)  # refresh_frame_flags: all, as a key frame does
    width = b.copy(16) + 1
    b.copy(16)
    if b.copy(1):  # render_and_frame_size_different
        b.copy(32)
    b.copy(2)  # frame_context_idx
    b.copy(9)  # loop filter: level, sharpness
    if b.copy(1) and b.copy(1):
        for bits in (6, 6, 6, 6, 6, 6):  # ref_deltas, mode_deltas
            if b.copy(1):
                b.copy(bits + 1)
    b.copy(8)  # base_q_idx
    for _ in range(3):
        if b.copy(1):
            b.copy(5)
    if b.copy(1):
        raise ValueError("segmentation")
    blocks = (width + 63) // 64
    log2, most = 0, 1
    while 64 << log2 < blocks:
        log2 += 1
    while blocks >> most >= 4:
        most += 1
    while log2 < most - 1 and b.copy(1):
        log2 += 1
    if b.copy(1):  # tile_rows_log2
        b.copy(1)
    if not b.copy(16):  # header_size_in_bytes
        raise ValueError("no compressed header")
    b.out += [0] * (-len(b.out) % 8)
    head = bytes(int("".join(map(str, b.out[i : i + 8])), 2) for i in range(0, len(b.out), 8))
    return head + frame[(b.at + 7) // 8 :]


def ivf_frames(data):
    at, frames = 32, []
    while at < len(data):
        n = int.from_bytes(data[at : at + 4], "little")
        frames.append((at, data[at + 12 : at + 12 + n]))
        at += 12 + n
    return frames


def annexb_frames(data, hevc):
    """As split_annexb() of decoder-stress.c: a picture begins at a delimiter"""
    at, starts, frames = 0, [], []
    while (at := data.find(b"\0\0\1", at)) >= 0:
        kind = data[at + 3] >> 1 & 63 if hevc else data[at + 3] & 31
        if kind == (35 if hevc else 9):
            starts.append(at - 1 if at and not data[at - 1] else at)
        at += 3
    for a, b in zip(starts, starts[1:] + [len(data)]):
        frames.append((a, data[a:b]))
    return frames


def can_start(frame, ext):
    if ext == "ivf":
        return not frame[0] & 0x0C or not frame[0] & 0x02  # a key frame, or the hidden one
    # The encoders repeat the parameter sets where a decoder can start: SPS
    kind, i = 33 if ext == "hevc" else 7, -1
    while (i := frame.find(b"\0\0\1", i + 1)) >= 0:
        if (frame[i + 3] >> 1 & 63 if ext == "hevc" else frame[i + 3] & 31) == kind:
            return True
    return False


def reference(path, frames, ext, sizes, hidden=0):
    """What a software decoder shows: [(place on the screen, CRC, start)] in stream order"""
    probe = json.loads(
        run(*"ffprobe -v error -of json -show_entries frame=pkt_pos,width,height".split(), path)
    )["frames"]
    raw = ffmpeg("-i", path, "-autoscale", "0", "-pix_fmt", "nv12", "-fps_mode", "passthrough",
                 "-f", "rawvideo", "-")  # fmt: skip
    starts = [pos for pos, _ in frames]
    lines = [(-1, 0, int(can_start(f, ext))) for _, f in frames]
    at, seen = 0, set()
    for shown, p in enumerate(probe):
        w, h = p["width"], p["height"]
        size = w * h + 2 * ((w + 1) // 2) * ((h + 1) // 2)
        crc, n = (
            zlib.crc32(raw[at : at + size]),
            bisect.bisect(starts, int(p["pkt_pos"]) + 1) - 1,
        )  # +1: a leading zero
        at += size
        if (w, h) != sizes(shown) or lines[n][0] >= 0 or crc in seen:
            raise ValueError(f"{path}: picture {shown} is not what was encoded")
        seen.add(crc)
        lines[n] = (shown, crc, lines[n][2])
    if at != len(raw) or len(seen) != N - hidden or len(frames) != N:
        raise ValueError(
            f"{path}: {len(seen)} pictures of {len(frames)}, {len(raw) - at} bytes left"
        )
    with open(path + ".ref", "w", encoding="ascii") as f:
        f.writelines(f"{shown} {crc:08x} {start}\n" for shown, crc, start in lines)
    return lines


def main():
    out, resize = sys.argv[1], sys.argv[2:]
    os.makedirs(out, exist_ok=True)
    for name, args in MADE.items():
        stem, ext = name.split(".")
        path = os.path.join(out, f"{stem}-{W}x{H}.{ext}")
        ffmpeg(*pattern(W, H), "-frames:v", str(N), *args, path)
        with open(path, "rb") as f:
            data = f.read()
        frames = ivf_frames(data) if ext == "ivf" else annexb_frames(data, ext == "hevc")
        whole = reference(path, frames, ext, lambda _: (W, H))
        if stem == "intraonly":
            first = intra_only(frames[0][1])
            with open(path, "wb") as f:
                f.write(data[:32] + len(first).to_bytes(4, "little") + data[36:44] + first)
                f.write(data[44 + len(frames[0][1]) :])
            with open(path, "rb") as f:
                frames = ivf_frames(f.read())
            changed = reference(path, frames, ext, lambda _: (W, H), hidden=1)
            if [c for _, c, _ in changed[1:]] != [c for _, c, _ in whole[1:]]:
                raise ValueError("the intra-only frame is not the key frame it was")
        if stem == "opengop":
            stream = os.path.join(out, "whole.ts")
            ffmpeg(*pattern(W, H), "-frames:v", str(N), *args, stream)
            with open(stream, "rb") as f:
                ts = f.read()
            os.remove(stream)
            with open(os.path.join(out, "cut.ts"), "wb") as f:
                f.write(ts[len(ts) * 2 // 5 // 188 * 188 :])

    part = N // len(SIZES)
    raw = b"".join(
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size={w}x{h}:rate=30,format=yuv420p,trim=start_frame={i * part}",
            "-frames:v",
            str(part),
            "-f",
            "rawvideo",
            "-",
        )  # fmt: skip
        for i, (w, h) in enumerate(SIZES)
    )
    path = os.path.join(out, f"resize-{W}x{H}.ivf")
    with open(path, "wb") as f:
        f.write(run(*resize, *(f"{w}x{h}x{part}" for w, h in SIZES), input=raw))
    with open(path, "rb") as f:
        frames = ivf_frames(f.read())
    reference(path, frames, "ivf", lambda n: SIZES[n // part])


if __name__ == "__main__":
    main()
