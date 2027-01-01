"""What a screen recording is made of (pure; tests/test_recording.py): the
GStreamer pipelines the recorder (../record) tries, best first.

The video core encodes where GStreamer has its element (docs/hardware/video.md:
a third of the load of the best of the others); without it, or when it does
not start, a software encoder takes a smaller picture. The sound is what the
phone plays (the default output's monitor), not the microphone.
"""

BITS = 10_000_000
# (element, what stands between it and the file, the longest side it is
# given, None: the panel in full size)
VIDEO = (
    ("v4l2h264enc", "extra-controls=c,video_bitrate=%d,video_gop_size=60" % BITS
     + " ! video/x-h264,level=(string)4.2", None),
    ("openh264enc", "bitrate=6000000 gop-size=60 complexity=low usage-type=screen", 1280),
    ("x264enc", "bitrate=6000 speed-preset=ultrafast tune=zerolatency key-int-max=60", 1280),
)  # fmt: skip
AUDIO = ("avenc_aac", "voaacenc", "fdkaacenc")
MONITOR = "@DEFAULT_MONITOR@"
LOW_DISK = 500 * 1024 * 1024  # stops here


def size(panel, longest):
    """A panel's (w, h), in any unit, as a picture with sides up to `longest`,
    both whole blocks of 16 (what encoders want)."""
    w, h = panel
    scale = longest / max(w, h)
    return tuple(max(16, int(side * scale + 0.5) // 16 * 16) for side in (w, h))


def pipelines(have, panel, fd, node, path, sound=True):
    """[(encoder, gst-launch text)] of the encoders there are. `have(name)`:
    whether GStreamer has an element; `panel`: the stream's (w, h), or
    None (then only what takes a panel in full size)."""
    out = []
    audio = next((a for a in AUDIO if have(a)), None) if sound and have("pulsesrc") else None
    for name, settings, longest in VIDEO:
        if not have(name) or (longest and not panel):
            continue
        if longest:
            caps = "video/x-raw,format=I420,framerate=30/1,width=%d,height=%d" % size(
                panel, longest
            )
        else:
            caps = "video/x-raw,format=NV12,framerate=30/1,width=[16,4096,16],height=[16,4096,16]"
        text = (
            "pipewiresrc fd=%d path=%d do-timestamp=true keepalive-time=1000 always-copy=true "
            "! queue max-size-buffers=4 max-size-time=0 max-size-bytes=0 "
            "! videoconvert ! videoscale ! videorate ! %s ! %s %s ! h264parse ! queue "
            "! mp4mux name=mux ! filesink name=file buffer-mode=unbuffered"
            % (fd, node, caps, name, settings)
        )
        if audio:
            text += (
                " pulsesrc name=sound device=%s ! queue ! audioconvert ! audioresample "
                "! audio/x-raw,rate=48000,channels=2 ! %s ! queue ! mux." % (MONITOR, audio)
            )
        out.append((name, text))
    return out
