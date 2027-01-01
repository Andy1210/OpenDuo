"""The list of pages: which group each belongs to, the small line under its
name, and other words the search finds it by. Pure (tests/test_pagelist.py);
main.Window draws it. A page is named by its class without "Page"."""

import gettext
import unicodedata

_ = gettext.gettext

# (page, what is on it, other words for it)
GROUPS = (
    (
        ("Wifi", _("Networks, saved networks"), _("wireless internet wlan password")),
        ("Bluetooth", _("Paired devices, new ones"), _("headphones headset pair mouse")),
        ("Sim", _("Mobile data, SIM PIN, voicemail"), _("network operator roaming apn cellular")),
        ("Esim", _("Profiles on the chip"), _("sim qr code operator")),
        ("Hotspot", _("Share mobile data over Wi-Fi"), _("tethering share internet")),
    ),
    (
        (
            "Appearance",
            _("Palette, icon shape, dock"),
            _(
                "colour color theme dark light style text font size animation motion gestures swipe tour"
            ),
        ),
        ("Wallpaper", _("Home and lock screen picture"), _("background image black bing photo")),
        ("Home", _("How the app drawer lists apps"), _("launcher grid list icons")),
        ("Display", _("Scale, refresh rate, hinge gap"), _("screen brightness hz size text zoom")),
        ("Rotation", _("Auto-rotate, which panels are on"), _("orientation sensors pose fold")),
    ),
    (
        ("Sound", _("Volume, ringtone, vibration"), _("audio speaker microphone silent haptic")),
        ("Notifications", _("Do not disturb"), _("banner quiet mute calls")),
        ("Battery", _("Usage, charging limit"), _("power percent charge energy")),
    ),
    (
        ("Laptop", _("One panel as keyboard and touchpad"), _("typing desk")),
        ("ExternalDisplay", _("Desktop or mirror"), _("monitor tv usb-c hdmi screen cast")),
        ("Keyboard", _("Layouts, on-screen keyboard"), _("typing language input")),
        ("Pen", _("Buttons, feel, firmware"), _("stylus surface slim writing drawing")),
        ("Touch", _("When touches land beside the finger"), _("touchscreen calibrate")),
    ),
    (
        ("Lock", _("PIN, when the phone locks"), _("password security encryption code")),
        ("Fingerprint", _("Unlock with a finger"), _("biometric security sensor")),
        ("Privacy", _("Location and who may use it"), _("gps permission apps")),
    ),
    (
        ("Android", _("Waydroid and its apps"), _("apk store google")),
        ("DateTime", _("Time zone, 24-hour clock"), _("clock hour ntp")),
        ("Region", _("Language, number and date formats"), _("locale translation country")),
        ("Updates", _("System and apps"), _("upgrade version install")),
        ("Developer", _("ssh, accounts, tools"), _("debug terminal remote login")),
        ("About", _("Version, licences, device"), _("information legal model serial")),
    ),
)


def name_of(cls):
    return cls.__name__.removesuffix("Page")


def ordered(classes):
    """[(class, group number, subtitle, search words)] in the list's order. A
    page nobody placed comes at the end, in a group of its own."""
    by_name = {name_of(c): c for c in classes}
    out = []
    for number, group in enumerate(GROUPS):
        for name, about, words in group:
            cls = by_name.pop(name, None)
            if cls is not None:
                out.append((cls, number, about, words))
    return out + [(c, len(GROUPS), "", "") for c in classes if name_of(c) in by_name]


def _plain(text):
    """Lower case, without accents: "Hang" finds "háng"."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


def matches(query, *texts):
    """Whether every word of the query begins a word of the texts ("wi-fi"
    and "wifi" are the same)."""
    hay = _plain(" ".join(texts))
    words = hay.replace("-", "").split() + hay.replace("-", " ").split()
    return all(any(w.startswith(q) for w in words) for q in _plain(query).replace("-", "").split())


def ends(groups):
    """For the rows shown, by their groups' numbers: (first of its group,
    last of its group) each."""
    n = len(groups)
    return [
        (i == 0 or groups[i - 1] != groups[i], i == n - 1 or groups[i + 1] != groups[i])
        for i in range(n)
    ]
