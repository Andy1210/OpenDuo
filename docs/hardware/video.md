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
  Its node stays `root:root 0600` (`72-duo2-video.rules`): browsers
  and players run as the GUI user, which must not open it. Browsers probe
  every `/dev/video*`, so never run one as root, and do not use
  `v4l2-ctl --list-devices` (it opens every node): read
  `/sys/class/video4linux/video*/name` instead.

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
  kernel before) did not come back in 68 runs. What still fails: the player can
  end with an error. In our later stress test (runs of 40 exact seeks in a paused
  1080p clip) 5 of 12 runs ended in a player error, 7 of 12 on the previous
  kernel, mostly with "error in ftb done" (most likely the firmware refuses a
  good VP9 packet). GStreamer also fails at a seek right to a change of size.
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
