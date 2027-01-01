#!/usr/bin/python3
"""The recorder's words without a screen (tests/gtk_quick_menu.py)."""

import signal
import sys


def stop(*_args):
    open(sys.argv[1], "w").close()
    print("saved", flush=True)
    sys.exit(0)


signal.signal(signal.SIGINT, stop)
print("recording", flush=True)
signal.pause()
