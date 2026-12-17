"""Where the lock screen's PIN and its rules live (docs/hardware/security.md): root's, not the user's.

Every app runs as the same user as the shell, so a PIN hash in
~/.config/duo-shell/lock.conf (where it was until 2026-11-07) could be read
by any app (and the few PINs there are tried offline) or deleted (the next
lock opened with a swipe). Now:

    /var/lib/duo2-lock/          root 0755
        pin                      root 0600: pbkdf2-sha256$ROUNDS$SALT$HASH (lockpad.hash_pin),
                                 or only "homekey" while the home is encrypted
                                 (homecrypt/: home.key's PIN protector checks it)
        policy                   root 0644: pin = yes|no, lock_on_blank = on|off,
                                 lock_on_close = on|off (no secret: the shell and
                                 duo-lock read it)
        tries                    root 0600: failures, until (the back-off)

and one door to it, `duo-lock-helper` (root through a sudoers rule for
exactly that file): `verify` (the PIN on stdin: right / wrong / wait), `set`
and `clear` (the CURRENT PIN first, if one is set), `policy` (a rule that
makes the phone less safe needs the current PIN too). The hash never leaves
root, and guessing through the helper is slowed by root's own back-off (five
wrong, then 30 s, doubling to 15 min), which no app can reset. Duo Settings
and `duo-lock --set-pin` go through the helper too.

Fingerprint unlock (fingerprint/README.md) follows Android's rules, kept by
the helper in /run/duo2-lock/fingerprint (root 0600, tmpfs: a restart
forgets it): the time of the last PIN entry (CLOCK_BOOTTIME, which counts
suspend) and the failed touches since the last success. A fingerprint
unlocks only with a PIN set, and not before the first PIN after a restart,
nor 72 h after the last PIN; every fifth failure in a row locks it out for
30 s, the twentieth until the PIN is entered.

The pure parts here (tests/test_lockstore.py): the policy text, the back-off,
the fingerprint's rules, what a request needs; the helper does the files.
"""

import os

STORE = "/var/lib/duo2-lock"
PIN_FILE = os.path.join(STORE, "pin")
POLICY_FILE = os.path.join(STORE, "policy")
TRIES_FILE = os.path.join(STORE, "tries")
HELPER = "/usr/local/lib/duo-shell/duo-lock-helper"

DEFAULT_POLICY = {"pin": "no", "lock_on_blank": "off", "lock_on_close": "on"}
POLICY_KEYS = ("lock_on_blank", "lock_on_close")
TRIES_BEFORE_WAIT = 5
FIRST_WAIT_S = 30
MAX_WAIT_S = 900

# The helper's exit codes.
OK, WRONG, INVALID, WAIT, NO_PIN = 0, 1, 2, 3, 4

# Fingerprint unlock (Android's BiometricService / LockoutFrameworkImpl).
FP_DIR = "/run/duo2-lock"
FP_STATE_FILE = os.path.join(FP_DIR, "fingerprint")
FP_TRIES_BEFORE_LOCKOUT = 5  # every 5th failure in a row: a timed lockout
FP_LOCKOUT_S = 30
FP_PERMANENT_AFTER = 20  # failures in a row: the PIN, until it is entered
FP_STRONG_TIMEOUT_S = 72 * 3600  # the PIN again after this long without it


def on(value):
    return str(value).strip().lower() in ("on", "yes", "true", "1")


def parse_policy(text):
    """The policy file's text -> dict (unknown keys and bad values dropped,
    defaults for the rest)."""
    policy = dict(DEFAULT_POLICY)
    for line in (text or "").splitlines():
        line = line.split("#", 1)[0].strip()
        if "=" not in line:
            continue
        key, value = (p.strip() for p in line.split("=", 1))
        if key == "pin" and value in ("yes", "no"):
            policy[key] = value
        elif key in POLICY_KEYS and value in ("on", "off"):
            policy[key] = value
    return policy


def format_policy(policy):
    lines = ["# duo2-lock (duo-lock-helper writes this; root's): the lock screen's rules"]
    for key in ("pin",) + POLICY_KEYS:
        lines.append("%s = %s" % (key, policy.get(key, DEFAULT_POLICY[key])))
    return "\n".join(lines) + "\n"


def read_policy(path=POLICY_FILE):
    """The rules as the shell and duo-lock see them (no file: the defaults,
    no PIN: a swipe unlocks)."""
    try:
        with open(path) as f:
            return parse_policy(f.read())
    except OSError:
        return dict(DEFAULT_POLICY)


def has_pin(policy):
    return policy.get("pin") == "yes"


def lock_on_blank(policy):
    """Lock when the screen goes off: only with a PIN (a swipe lock there
    would only be in the way)."""
    return has_pin(policy) and on(policy.get("lock_on_blank"))


def lock_on_close(policy):
    return on(policy.get("lock_on_close", "on"))


def wait_after(failures):
    """Seconds to wait after this many wrong PINs in a row: none for the
    first four, then 30 s, doubling with every further one, at most 15 min."""
    if failures < TRIES_BEFORE_WAIT:
        return 0
    return min(MAX_WAIT_S, FIRST_WAIT_S * 2 ** (failures - TRIES_BEFORE_WAIT))


def parse_tries(text):
    """The tries file -> (failures, until epoch seconds)."""
    failures, until = 0, 0.0
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) == 2:
            try:
                if parts[0] == "failures":
                    failures = max(0, int(parts[1]))
                elif parts[0] == "until":
                    until = max(0.0, float(parts[1]))
            except ValueError:
                pass
    return failures, until


def format_tries(failures, until):
    return "failures %d\nuntil %.3f\n" % (failures, until)


def weakens(key, value, policy):
    """Whether setting `key` to `value` makes the phone less safe (then the
    current PIN is asked for, when one is set)."""
    return key in POLICY_KEYS and on(policy.get(key)) and not on(value)


# -- fingerprint unlock ------------------------------------------------------------


def fp_parse_state(text):
    """The fingerprint state file -> {"strong": boottime of the last PIN or
    None, "failures": failed touches in a row, "until": boottime the timed
    lockout ends}."""
    state = {"strong": None, "failures": 0, "until": 0.0}
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        try:
            if parts[0] == "strong":
                state["strong"] = max(0.0, float(parts[1]))
            elif parts[0] == "failures":
                state["failures"] = max(0, int(parts[1]))
            elif parts[0] == "until":
                state["until"] = max(0.0, float(parts[1]))
        except ValueError:
            pass
    return state


def fp_format_state(state):
    lines = []
    if state.get("strong") is not None:
        lines.append("strong %.3f" % state["strong"])
    lines.append("failures %d" % state.get("failures", 0))
    lines.append("until %.3f" % state.get("until", 0.0))
    return "\n".join(lines) + "\n"


def fp_need_pin(state, now):
    """Why the PIN is needed before a fingerprint unlocks, or None:
    "restart" (no PIN since the phone started), "timeout" (none for 72 h),
    "lockout" (too many failures in a row)."""
    strong = state.get("strong")
    if strong is None or now < strong:
        return "restart"
    if now - strong >= FP_STRONG_TIMEOUT_S:
        return "timeout"
    if state.get("failures", 0) >= FP_PERMANENT_AFTER:
        return "lockout"
    return None


def fp_wait(state, now):
    """Seconds left of a timed lockout (0: none)."""
    left = state.get("until", 0.0) - now
    return int(left + 0.999) if left > 0 else 0


def fp_failed(state, now):
    """A touch that did not match: the new state, and what follows:
    ("lockout", seconds), ("need-pin", "lockout") or None."""
    state = dict(state)
    state["failures"] = state.get("failures", 0) + 1
    if state["failures"] >= FP_PERMANENT_AFTER:
        state["until"] = 0.0
        return state, ("need-pin", "lockout")
    if state["failures"] % FP_TRIES_BEFORE_LOCKOUT == 0:
        state["until"] = now + FP_LOCKOUT_S
        return state, ("lockout", FP_LOCKOUT_S)
    return state, None


def fp_matched(state):
    """A fingerprint unlocked: the failures start again."""
    state = dict(state)
    state["failures"], state["until"] = 0, 0.0
    return state


def fp_strong(state, now):
    """The PIN was entered: fingerprints unlock again for 72 h."""
    state = fp_matched(state)
    state["strong"] = now
    return state
