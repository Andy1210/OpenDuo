# Video decoding

## Kernel and players

The SM8350 video core is driven by the mainline `iris` driver
(`qcom_iris`; the venus driver is not used) with the stock firmware
`vpu20_4v.mbn` (Gen1 HFI; `scripts/collect-firmware.sh` assembles it from
the phone's own vendor image; it is never committed). It provides
`/dev/video0` ("Iris Decoder", V4L2 stateful mem2mem: H.264, HEVC and VP9 in,
NV12 out) and `/dev/video1` ("Iris Encoder"); the numbers differ when the
camera's nodes come first (`/sys/class/video4linux/*/name` tells). There is **no AV1** in this
decoder, and 10-bit streams (VP9 profile 2, HEVC Main 10) are rejected by the
Gen1 driver.

- The node needs `dma-coherent` in the device tree (kernel patches); without
  it a 1080p H.264 playback in Celluloid cost 92 % of a core, with it 32-43 %.
- mpv/Celluloid use `v4l2m2m-copy` for H.264 and HEVC
  (`rootfs/overlay/etc/mpv/mpv.conf`, `duo2-hwdec.lua`); GStreamer's
  `v4l2h264dec`, `v4l2h265dec` and `v4l2vp9dec` rank at `primary + 1`, so
  `playbin3` picks them. Output was bit-exact against software decoding for
  H.264 and HEVC at 1080p and 2160p, and for VP9 with GStreamer.
- The core suspends (runtime PM) about 1.5 s after decoding stops, with all
  clocks, power domains and bandwidth votes released.
- **The encoder** (H.264 and HEVC) works up to 2160p with kernel patches
  `0208`-`0213`: the final kernel passed the whole short list of
  `scripts/duo2-encoder-test` on one phone (SERIES.md). Not tested: a firmware
  crash in mid-stream or during system suspend, a camera as the source, long
  runs with the final version, other SoCs. A draft of `0213` crashed the video
  firmware at the first frame; the phone was not reset, and the video core
  recovered by itself. On a kernel without them the first
  frame resets the phone: the video hardware reaches one of its buffers only
  through a secure stream the driver did not know. With `0213` a 1080p stream
  says 1080 lines instead of 1088, for a client that selects the picture size
  (GStreamer does, FFmpeg does not). Nothing installed uses the encoder.
  Its node belongs to the `video` group (`72-duo2-video.rules`), like the decoder's: every
  app can open it ("The encoder for apps" below). The rule is in the image and in the package
  `openduo-kernel-surface-duo2`, so it comes with a kernel that is made for it. Never boot a kernel without `0208`-`0272` with this
  rule. To find a node, read `/sys/class/video4linux/video*/name`.

## The encoder for apps

Apps can open the encoder. An audit of the driver (2026-12-25) found that an app could make
the hardware read and write outside its buffers, and random calls on a phone (2026-12-26) stopped the
firmware for everybody. Kernel patches `0254`-`0272` close what was found, on top of those for the
decoder ([SERIES.md](../../kernel/patches/SERIES.md), also for which calls these were). With them everything below passed on a phone (2026-12-28).

What to run on a kernel that changes them, and before this rule was released:

1. `scripts/duo2-encoder-test run` (30 to 35 minutes): sizes, the bit rate, cropping, GStreamer, two encoders, a killed client, suspend,
   resets of the V4L2 API, START after a drain;
2. `scripts/duo2-encoder-stress run harmless`, `layers`, `careless` and `nasty`, each with seeds 1 and 2: random calls
   by an unprivileged user, a log synced before each call. The last two may reset the phone;
3. `scripts/duo2-decoder-test` and `scripts/duo2-decoder-stress`: the decoder is as it was;
4. `scripts/duo2-record-test usual`, and `run screen` with somebody at the phone: recordings of a test picture, of the camera
   through PipeWire and of the screen through the portal, against software in load, heat and size.

What a client notices of the patches:

- no B frames (`V4L2_CID_MPEG_VIDEO_B_FRAMES`) and no long-term references (`V4L2_CID_MPEG_VIDEO_LTR_COUNT` and its two
  others). H.264 layers stay, up to 3 on top of the base;
- controls that are not made for it (size of the group, rate control mode, profile, layers) are refused while any queue
  runs, not only the raw one. The bit rate, a key frame and the intra refresh can change at any time;
- pictures and an end of the stream are for a session with both queues started: pictures wait until then,
  `V4L2_ENC_CMD_STOP` says -EBUSY;
- capture buffers that the encoder did not fill stay with it after a drain. They came back empty before;
- a raw buffer with a `data_offset` is refused, and so are a stream larger than its picture and a raw buffer
  without data;
- the bit rate goes by the frame rate of `VIDIOC_S_PARM`, on either queue, not by the timestamps. A client whose pictures
  come less often than it said gets fewer bits per second, not more per picture.

What it costs, on one phone (2026-12-28), in percent of one core for the whole phone, which takes 37 at rest:

| 30 frames/s, 8 Mbit/s asked for | hardware | software (x264 veryfast, x265 ultrafast) |
|---|---|---|
| 1080p test picture, H.264 | 91 %, CPU up to 52 C | 412 %, 67 C |
| 1080p test picture, HEVC | 89 %, 39 C | 431 %, 63 C |
| 720p camera, H.264 (camera alone: 105 %) | 110 %, 40 C, 40.5 MB in 40 s | 419 %, 64 C, 40.1 MB |

A panel in full size through the ScreenCast portal (1344x1888, H.264, a moving window) was recorded in hardware and in
software (openh264), 30 s each, and FFmpeg decoded both without an error. About every third start
stood still at the first picture, in software too: when the stream paused for a moment at its start,
xdg-desktop-portal-wlr 0.7.1 sent a picture it had not captured yet, marked as corrupted and with the time 0, and
`pipewiresrc` of PipeWire 1.4.2 then waited for as long as the phone was up. OpenDuo's package of it (0.7.1-2+duo2.2,
`shell/duo-screencast/xdpw/`) keeps that buffer until it has a picture: 3 of 10 recordings stood still before, 0 of 29 after. The
package also waits a frame's time when the recorder holds every buffer (a slow software encoder); before, the portal asked again at
once: 2.4 s of CPU time in 9 s and thousands of log lines, now 0.06 s and none.

Kooha (Flathub, 2.3.2, software encoders only): choose MP4 in its preferences. Its default, WebM (VP8), is slower than a
panel in full size at 30 fps (120 pictures in 5.4 s, MP4 2.9 s): it falls behind, fills the gaps with repeated pictures, falls
behind further, and Stop has to wait for that. Its freeze at Stop
was the sound: see "Short latency" in [audio.md](audio.md).

Known limits: pure random noise in HEVC at 720p30 and below comes back as empty buffers, the first picture being too
large for a buffer (which one is not known); strong noise on a picture is coded. A raw H.264 or HEVC stream does not say its
colorimetry: a Matroska file does, a receiver of the bare stream has to be told.

What stays, by design: a client that crashes the video firmware ends the sessions of
all others. All apps run as one user, so opening the node opens it to all of them, and GStreamer
would pick `v4l2h264enc` by itself (rank `primary + 1`) wherever an app leaves the choice to it; FFmpeg keeps its
software encoders unless told otherwise. A logind `uaccess` rule would open it to nobody: the GUI session has no logind seat.

## Seeking

Kernel patches `0185`-`0207` ([SERIES.md](../../kernel/patches/SERIES.md)) are
about seeks: before them a few jumps, most of all in 4K VP9, hung the player or
crashed the video firmware.

- `0185`-`0197` were contributed and tested by their author on a Surface Duo 2
  with a program that talks to the driver directly: VP9, H.264 and HEVC, 1080p
  and 4K, 1,080 random jumps, streams that change size, every picture compared
  with the software decoder's.
- `0198`-`0207` close what a review and our own tests of those found: VP9 seeks in
  GStreamer, which still broke off; seeks after the end of a video, during a
  drain and at a change of size; H.264 and HEVC for a program that restarts the
  bitstream queue first; and deadlocks between the interrupt thread and suspend.
  The firmware crash at VP9 seeks in GStreamer (5 of 8 runs of 40 seeks with the
  kernel before) did not come back in 68 runs. What was left: a player could
  end with an error at a VP9 seek, now and then in plain playback too, because the
  firmware refused a good frame. `0214` cures that (numbers in SERIES.md). GStreamer still fails at a seek right to a change of
  size.
  SERIES.md lists what was tried on the phone.
- `0197` asks for more memory bandwidth while the core runs. A 1080p30 H.264
  playback on battery with dark panels drew no more with it (892 and 923 mW)
  than without it (939 and 954 mW). 2160p was not measured.
- After a seek that stopped both queues, a client has to wait for the source
  change event before it starts the CAPTURE queue, unless it starts that queue
  first: the driver answers `-EBUSY` (the firmware would crash).
- After a seek onto an open GOP in HEVC, GStreamer 1.26 shows every picture with
  the time of the one before (33 ms at 30 fps): the decoder rightly drops the
  leading picture, and GStreamer hands its time on. The driver's times are right.

## Unusual calls to the decoder

Every app can open the decoder. An audit of the driver and random calls on a phone
(2026-12-25 and 26) found calls, none that a usual player makes, that stopped the video firmware for
all apps, made the hardware access addresses that nobody had given it (the SMMU stopped
those; none reset the phone), or used freed kernel memory. Kernel patches `0216`-`0251` close what was
found ([SERIES.md](../../kernel/patches/SERIES.md)). They are not released yet; the whole run below passed
on a phone on 2026-12-27 (`7.3.4-duo2-g96c0daeb0`), with one known limit, the last item of the next list.

What to run before they are released, on a kernel with them:

1. `scripts/duo2-decoder-test all` (about 30 minutes, two reboots): seeks, changes of size,
   streams with rare structures, several players, 200 opens and a suspend, then the short list of
   `scripts/duo2-encoder-test`;
2. `scripts/duo2-decoder-stress run decoder` with two seeds: random calls by an unprivileged
   user, a log synced before each call, the kernel's log of the whole boot checked at the end;
3. `scripts/duo2-decoder-stress run streams`: the rare streams once more with every picture
   compared, next to the same with `BASE=1` on the released kernel.

What a client notices of the patches:

- `V4L2_DEC_CMD_START` after a source change is refused with -EBUSY: the client has to
  stop and start CAPTURE. GStreamer and FFmpeg do that anyway;
- after a drain in the middle of a stream (V4L2_DEC_CMD_START), or after a restart of CAPTURE alone there,
  the pictures up to the next one that needs no other are given back without being decoded: the
  firmware has forgotten what they refer to. Before, H.264 and HEVC hung or gave wrong pictures, and
  VP9 crashed the firmware. A start is a key frame, an H.264 intra picture with a recovery point, a CRA picture;
- an H.264 or HEVC stream without such a picture (nothing but an intra refresh) goes on after 300
  pictures, the first ones wrong. A seek (OUTPUT stopped and started) helps at once. No player tried
  drains in the middle;
- a VP9 stream that changes its size without a key frame plays; it crashed the firmware before;
- after a crash of the firmware poll() and DQBUF report an error at once. A firmware
  that does not answer any more is restarted.
- known limit, older than the patches: a client that answers a drain with a restart of CAPTURE, then sends a single VP9
  picture and drains again, can wait for that picture for good (9 of 14 runs of 240 such drains by a slow
  client). Closing the file helps. The cause is not known.

What stays, by design: a client that crashes the video firmware ends the sessions of
all others, which then have to open the device again.

## Streams that change their size

- GStreamer plays them on the hardware (H.264, HEVC, VP9).
- **FFmpeg's V4L2 decoder hangs for good at the first change**, with any driver, and so
  does mpv, which uses it (FFmpeg 7.1.6, mpv 0.40; seen in both on the phone with a system
  call trace or the threads' wait states). At the source change event
  `ff_v4l2_m2m_codec_reinit()` (`libavcodec/v4l2_m2m.c`) stops the CAPTURE queue and waits,
  without a limit, until its caller has given back every picture. The caller cannot: it
  is waiting for that same call, and keeps the last pictures until new ones come. The
  driver has done its part by then: the event, the new size and the last buffer were
  there, and STREAMOFF succeeded; no further call reaches it. It cannot help either: it
  has to send that event.
- mpv has no option against it. OpenDuo leaves it so: such files are rare (a recording,
  files put together), and to avoid it all H.264 and HEVC in MPEG-TS, MPEG-PS, FLV and bare
  streams would have to be decoded in software, at about 120 % of a core at 1080p30 instead
  of 15 %. `--hwdec=no` plays such a file. Network streams are in software anyway.
- With `-stream_loop` FFmpeg's V4L2 decoder ends after the first round: FFmpeg, not the driver.

## Browsers

- **Chromium (Debian):** the V4L2 stateful decoder is compiled in but needs
  `--enable-features=PreferV4L2VideoAcceleration` and, because the GPU
  sandbox on plain Linux does not allow `/dev/videoN`, `--disable-gpu-sandbox`.
  With both, H.264 plays on the video core with no dropped frames (about
  55 % of a core against 137 % in software; the Pi's builds avoid the
  sandbox switch with a patch). VP9 plays, but with the kernels before
  patches `0185`-`0207` ending a session or changing resolution mid-stream
  crashed the Gen1 firmware (the driver restarts the core). Chromium has not
  been tried with them yet; until then use H.264.
- **Firefox ESR:** the V4L2 path exists but accepts only DRM-PRIME frames,
  which Debian's FFmpeg does not produce, so it stays in software (it needs
  the Raspberry Pi FFmpeg build and hardware WebRender).
- **Angelfish (QtWebEngine):** software only; no switch changes that.
- **YouTube serves AV1** to a browser that claims it can play it, and both
  Chromium and Firefox can in software, which leaves the hardware idle. The
  fixes are `media.av1.enabled = false` in Firefox and the small MV3 extension
  in `video/chromium-codecs` (two files, no third-party code) that answers
  "no" for `av01` (and, in the `-h264` variant, for VP9/VP8).
- `video/duo2-youtube` (+ `.desktop`) starts YouTube in an app window with its
  own profile and the extension. It is **not installed by default** (the
  owner does not want a browser with `--disable-gpu-sandbox`):
  `video/install.sh --launcher` installs it, no argument removes it. Measured
  on 1080p60 on battery: with the launcher H.264 on the video core and
  138-142 % of one core in total, against 334-347 % for AV1 in software.
- The Raspberry Pi archive's Chromium and FFmpeg builds (V4L2 decoding) were
  tried as an experiment; `duo2-youtube` uses them when they are in `/opt`.
  OpenDuo does not install them, and they would not get Debian's security
  updates.

## Test tools

`scripts/duo2-video-test` (on the development machine): `clips` makes the
test clips and copies them to the phone, `check` compares hardware and
software decoding frame by frame and plays the clips in mpv and GStreamer in
real time, `celluloid CLIP` measures a clip in Celluloid. The browser
measurements above were made with tools kept in the development repository.
