"""The recorder without a phone: a test picture and a tone in the portal's and
the microphone's places, a stop after two seconds, and what ffprobe says of the
file. Needs GStreamer (good, bad, ugly, libav), its Python binding and ffprobe:

    python3 tests/record_trial.py DIR"""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
loader = importlib.machinery.SourceFileLoader("record", os.path.join(HERE, "..", "record"))
record = importlib.util.module_from_spec(importlib.util.spec_from_loader("record", loader))
loader.exec_module(record)
from gi.repository import GLib  # noqa: E402

real = record.recording.pipelines
mode = {}


class Cast:
    node, props = 1, {"size": (538, 757)}

    def remote(self):
        return os.open("/dev/null", os.O_RDONLY)


def pipelines(have, panel, fd, node, path, sound=True):
    """The real ones with sources that are here; `broken`: one that cannot
    start comes first."""
    out = []
    for name, text in real(have, panel, fd, node, path, sound):
        head = text.index("! queue")
        text = "videotestsrc is-live=true ! video/x-raw,width=538,height=757 " + text[head:]
        text = text.replace("pulsesrc name=sound device=@DEFAULT_MONITOR@", mode["sound"])
        out.append((name, text))
    if mode.get("broken") and out:
        out.insert(
            0, ("broken", out[0][1].replace("videotestsrc", "filesrc location=/none ! identity"))
        )
    return out


record.recording.pipelines = pipelines
failures = []


def trial(name, streams, **how):
    mode.clear()
    mode.update(how)
    path = os.path.join(sys.argv[1], name + ".mp4")
    r = record.Recorder(Cast(), path, True)
    GLib.timeout_add(how.get("stop", 3000), r.stop)
    written = r.run()
    found = []
    if written:
        said = subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", r.part],
            capture_output=True,
            text=True,
        )
        for s in json.loads(said.stdout or "{}").get("streams", []):
            found.append(s["codec_name"])
            print("  ", s["codec_name"], s.get("width"), s.get("height"), s.get("duration"))
            if float(s.get("duration", 0)) < 1:
                failures.append(name)
    print("%s: %s %s" % (name, found, r.error), flush=True)
    if found != streams:
        failures.append(name)


record.Gst.init(None)
TONE = "audiotestsrc is-live=true"
trial("plain", ["h264", "aac"], sound=TONE)
trial("no-sound-card", ["h264"], sound="filesrc location=/none")
trial("first-encoder-broken", ["h264", "aac"], sound=TONE, broken=True)
trial("stopped-at-once", [], sound=TONE, stop=1)
print("FAILED: %s" % failures if failures else "ok")
sys.exit(bool(failures))
