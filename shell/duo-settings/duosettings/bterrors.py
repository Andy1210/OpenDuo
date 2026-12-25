"""What a failed Bluetooth request means for the user: BlueZ's error of Pair,
Connect, Disconnect or RemoveDevice -> a sentence that says what to do. The
technical name goes to the log only. Pure (tests/test_bterrors.py).

BlueZ gives a name (org.bluez.Error.AuthenticationRejected) and a text; a
failed connection is often only `Failed` with the reason in the text
(br-connection-page-timeout, or strerror's "Host is down")."""

import collections
import gettext
import re

_ = gettext.gettext

Failure = collections.namedtuple("Failure", "name message")
TIMED_OUT = Failure("TimedOut", "no answer in time")  # our own limit for the call
REFUSED_HERE = Failure("RefusedHere", "the user said no")  # in the agent's question

HEADINGS = {
    "pair": _("Pairing failed"),
    "connect": _("Could not connect"),
    "disconnect": _("Could not disconnect"),
    "forget": _("Could not forget the device"),
}


def parse(message):
    """GDBus's "GDBus.Error:org.bluez.Error.Failed: br-connection-refused" -> Failure."""
    m = re.match(r"GDBus\.Error:([\w.]+): ?(.*)", message or "", re.DOTALL)
    return Failure(m[1], m[2]) if m else Failure("", message or "")


def log_text(err):
    """For the log: the technical name and text, with no device address in it."""
    text = "%s: %s" % (err.name, err.message) if err.name else err.message
    return re.sub(r"(?i)[0-9a-f]{2}([:_][0-9a-f]{2}){5}", "XX", text)


# The kind of failure by the error's name (its last part) ...
NAMES = {
    "RefusedHere": "quiet",
    "AuthenticationRejected": "rejected",
    "AuthenticationCanceled": "interrupted",
    "AuthenticationTimeout": "no-answer",
    "AuthenticationFailed": "auth",
    "ConnectionAttemptFailed": "unreachable",
    "TimedOut": "unreachable",
    "NoReply": "unreachable",
    "AlreadyExists": "paired",
    "AlreadyConnected": "connected",
    "NotConnected": "not-connected",
    "InProgress": "busy",
    "NotReady": "off",
    "NotAvailable": "no-service",
    "NotSupported": "no-service",
    "DoesNotExist": "gone",
    "UnknownObject": "gone",
    "UnknownMethod": "gone",
    "ServiceUnknown": "no-bluez",
    "NameHasNoOwner": "no-bluez",
}
# ... or, for `Failed` and names not known here, by a part of its text.
REASONS = (
    ("key-missing", "auth"),
    ("permission denied", "auth"),
    ("not-powered", "off"),
    ("not ready", "off"),
    ("busy", "busy"),
    ("in progress", "busy"),
    ("already connected", "connected"),
    ("already-connected", "connected"),
    ("refused", "refused"),
    ("profile-unavailable", "no-service"),
    ("not-supported", "no-service"),
    ("protocol not available", "no-service"),
    ("cancel", "interrupted"),
    ("abort", "interrupted"),
    ("timeout", "unreachable"),
    ("timed out", "unreachable"),
    ("host is down", "unreachable"),
    ("no route to host", "unreachable"),
)


def kind(err):
    """What went wrong, as one word (a key of NAMES' and REASONS' values; "unknown")."""
    found = NAMES.get(err.name.rpartition(".")[2])
    if found:
        return found
    text = err.message.lower()
    return next((k for part, k in REASONS if part in text), "unknown")


def error_text(err, name, action="pair", paired=False):
    """The sentence for a Failure of `action` (HEADINGS' keys) on the device `name`, or None
    when there is nothing to tell (the user said no, or it is already as asked). paired: the
    device was paired before."""
    what = kind(err)
    if what == "quiet":
        return None
    if (action, what) in (
        ("connect", "connected"),
        ("disconnect", "not-connected"),
        ("disconnect", "gone"),
        ("forget", "gone"),
    ):
        return None
    if what == "off":
        return _("Bluetooth is off. Switch it on and try again.")
    if what == "no-bluez":
        return _("Bluetooth is not running on the phone. Restart the phone and try again.")
    if what == "busy":
        return _("Bluetooth is still busy with %s. Wait a moment and try again.") % name
    if action == "disconnect":
        return _("%s is still connected. Try again, or switch it off.") % name
    if action == "forget":
        return _("%s is still in the list. Try again in a moment.") % name
    if what == "auth" and paired:
        return (
            _("%s no longer accepts the pairing with this phone. Forget it here and pair it again.")
            % name
        )
    text = {
        "rejected": _("%s did not accept the pairing. Put it in pairing mode and try again."),
        "auth": _(
            "%s could not be paired. Put it in pairing mode and try again. "
            "If it asks for a code, check that both codes match."
        ),
        "no-answer": _("%s did not answer in time. Put it in pairing mode and try again."),
        "interrupted": _(
            "The connection to %s was interrupted. Keep it near the phone and try again."
        ),
        "unreachable": _(
            "%s cannot be reached. Check that it is on, near the phone and not connected to "
            "another device, then try again."
        ),
        "refused": _(
            "%s refused the connection. Check that it is not connected to another device. "
            "If that does not help, forget it here and pair it again."
        ),
        "paired": _("%s is already paired. Tap it under My devices to connect it."),
        "no-service": _(
            "%s offers nothing this phone can use right now. Switch it off and on, then try again."
        ),
        "gone": _(
            "%s is no longer in range. Check that it is on and near the phone, and try again when "
            "it is listed."
        ),
    }.get(what)
    if text is None:
        text = (
            _("%s could not be connected. Switch it off and on, then try again.")
            if action == "connect"
            else _("%s could not be paired. Switch it off and on, then try again.")
        )
    return text % name
