"""Settings > Battery > Charging (pure, tests/test_settings.py).

"Limit charging to 90 %": the firmware's charge hold ("Long Life"),
power/duo2-charge-hold's. Its state is readable by anyone in the battery's
charge_types ("[Standard] Long_Life": the brackets mark the one in force);
the switch is `sudo -n duo2-charge-hold on|off`, which also remembers it
across boots.

"Charge the connected device": USB-C reverse charging. With a USB PD
partner on the cable the Duo starts as the sink; writing `source` to the
port's power_role makes a USB PD power-role swap (through UCSI) and the
other device charges. The switch only shows while a USB PD partner is
connected (port0-partner says it supports USB Power Delivery: a USB stick in
host mode has no power-role swap), looked at every 3 s while the Battery page
is open, and the swap ends by itself when the cable is pulled. The root part
is `duo-settings-helper usb-power-role source|sink`, which writes nothing but
that one file, and only with a PD partner."""

import os

from .system import HELPER

CHARGE_TYPES = "/sys/class/power_supply/qcom-battmgr-bat/charge_types"
HOLD = "/usr/local/sbin/duo2-charge-hold"
PORT = "/sys/class/typec/port0"
PARTNER = "/sys/class/typec/port0-partner"


def _read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def hold_state(path=None):
    """'on', 'off' or None (this kernel has no charge hold)."""
    text = _read(path or CHARGE_TYPES)
    if text is None:
        return None
    if "[Long_Life]" in text or "[Long Life]" in text:
        return "on"
    if "[Standard]" in text:
        return "off"
    return None


def hold_argv(on):
    return ["sudo", "-n", HOLD, "on" if on else "off"]


def power_role(port=None):
    """'source', 'sink' or None, from power_role ("source [sink]": the
    brackets mark the current one)."""
    text = _read(os.path.join(port or PORT, "power_role"))
    if text is None:
        return None
    for role in ("source", "sink"):
        if "[%s]" % role in text:
            return role
    return None


def pd_partner(partner=None):
    """Is a USB PD partner on the cable? The typec partner's
    supports_usb_power_delivery ("yes"), or a USB PD revision of it (UCSI
    leaves that at 0.0, so only a set one counts)."""
    partner = partner or PARTNER
    if not os.path.isdir(partner):
        return False
    if _read(os.path.join(partner, "supports_usb_power_delivery")) in ("yes", "1"):
        return True
    return _read(os.path.join(partner, "usb_power_delivery_revision")) not in (None, "", "0.0")


def role_argv(source):
    return ["sudo", "-n", HELPER, "usb-power-role", "source" if source else "sink"]
