# Fingerprint reader

The Surface Duo 2's fingerprint reader (in the power button) is an FPC1020-family sensor whose
SPI bus belongs to TrustZone. Linux only powers it, resets it and sees its interrupt; capture,
matching and template encryption happen in FPC's trusted application (TA) `fpcrel`, which ships on
the phone's modem partition (`image/fpcrel.mdt` + `.b00`-`.b07`). OpenDuo does not ship the TA: the
stock import copies it read-only from the phone's own modem partition to
`/opt/duo2-fingerprint-ta/` (stock/README.md), where fprintd's driver loads it. It is no kernel
firmware and stays out of `/usr/lib/firmware`: openduo-stock's installer imports it during an
update, and duo2-update's check after an upgrade takes any change of the firmware tree as a fault
(before the release, until the second review on 2026-12-17, it was in
`/usr/lib/firmware/qcom/sm8350/microsoft/`, and the update bringing it reported a failure).

**Status: the TA talks, the finger-less path works, gatekeeper's enrolment token is accepted, and
fprintd + Settings > Fingerprint are built on it (2026-12-16). The owner's first enrolment from
Settings failed at the token (the first RPMB command of a boot met the UFS unit attention, and
keymaster64 stopped answering until the reboot); fixed in `0157`-`0160` ("The failed enrolment of
2026-12-16", below). The next ones (six, the same evening) ran to the end: every touch, the token,
end-enrol accepted, and then the database could not be stored: the engine asked the TA for its size
with the wrong command; fixed with the HAL's exact transfer ("Template storage", below; libfprint
`+duo2.2`). The owner's enrolment from Settings worked that night, and Touch to test recognised the
finger. Since 2026-12-17 it is a product: the lock screen unlocks with it ("Unlocking the lock
screen"), a match takes about 0.2 s from the touch ("Latency"), and it comes as packages, the kernel
`7.3.4-duo2-g6e3ea18d6` included ("Packages and updates").** Tested on the phone: the known-good
kernel 7.3.4-duo2-g98ab3693e (the QTEE rows), and try boots of the `duo2-fp` kernel
(7.3.4-duo2-g58cc39618, patches `0150`-`0152`; 7.3.4-duo2-gbc194a099, patches `0150`-`0156`;
7.3.4-duo2-g82b9c7ffe, patches `0150`-`0160`; the last two with `efi=qcom_release_listeners` for
the token; not promoted):

| Step | Status |
|---|---|
| Reach QTEE through mainline `qcomtee` (`/dev/tee0`) | works |
| Load the stock TA from the modem partition, unload it | works |
| A read-only TA command (`get_build_info`) | works |
| The auth-token key: keymaster64's `KEYMASTER_GET_AUTH_TOKEN_KEY` to the TA (3/5) | works |
| Sensor supply, reset and interrupt from Linux (`fpc1020_tee`) | works (try boot) |
| The sensor over TrustZone's SPI: init (10/0), sleep (10/5), bio init (11/0), OTP read (10/6) | works (try boot): status 0 |
| Finger detection (10/3), the wait for the interrupt | works: a finger wakes `poll()`, 10/11 says "finger" |
| Capture (10/4) | works (2026-12-16, the owner's finger): status 0 in 88 ms, first touch, the HAL's sequence |
| The TA's file service (QTEE listener 0xa, `--fs`) | registers (result 0) |
| The template database: load empty (11/7), instance data (11/19), group id (11/10), finger ids (11/8) | works (2026-12-16, finger-less, empty db): all status 0, `list` returns 0 fingers |
| The template database out of the TA and back (4/6, 4/14, 4/16, 4/17, 4/15), delete (11/9) | works (2026-12-16, finger-less, `db-check`): the empty database stored (89 bytes) and pushed back, twice; delete of an id the database does not hold: FPC -1, "nothing to delete" |
| The UEFI's TrustZone listeners released before Linux (`efi=qcom_release_listeners`, patch `0153`) | works (try boot): QTEE takes a listener on 0x2000 (result 0, was 12) |
| The enrolment token: pre-enrol challenge (3/2), gatekeeper enroll / verify (uid 0x4f440001, through `fpc1020_tee` with the kernel's RPMB listener), authorize-enrol (3/3) | works (2026-12-16, try boot, finger-less): 3/3 status 0, twice (the second with the stored handle); with `0157`-`0160` also as the first RPMB access of a boot: 12 tokens accepted over two boots, with and without the file service |
| Enrolment (begin 11/1, step 11/2, end 11/3) | works up to the store (2026-12-16, the owner's finger, from Settings, six times): 12-18 touches taken, 11/3 status 0; the store then failed (fixed, "Template storage"); a stored enrolment not yet seen |
| Enrolment and storage with the owner's finger (2026-12-16, `+duo2.2`) | works: one finger enrolled from Settings, the database stored (325 KiB) |
| Identification (11/4) and the template update (11/5) | works (2026-12-16, the owner's Touch to test): recognised; 11/5 updated the template and the database was stored |
| libfprint's `fpc_duo2` driver (OpenDuo's libfprint 1:1.94.9-1+duo2.7), Debian's fprintd 1.94.5, Settings > Fingerprint, the lock screen | packaged (2026-12-17) and installed as an update; finger-less tests below ("Finger-less checks of the packages") |

Details and the evidence: [docs/STOCK-KERNEL-GAPS.md](../docs/STOCK-KERNEL-GAPS.md), "Fingerprint:
the QTEE probe".

## How the pieces talk

```
Settings > Fingerprint: GTK page over fprintd's D-Bus API (shell/duo-settings)
        |  net.reactivated.Fprint (Claim, EnrollStart, EnrollStatus, VerifyStart, List/Delete)
fprintd (Debian's) + libfprint's fpc_duo2 driver (OpenDuo's libfprint) that embeds fpc_tee
   or   duo2-fingerprintd: a thin CLI over the same engine
        |
fpc_tee (fingerprint/fpc_tee.{c,h}): the reusable engine. QTEE set-up, the sensor,
   |        capture, enrol / identify / list / delete, the template database, the file
   |        service. It reports what the finger must do through an EVENT CALLBACK.
   | /dev/tee0 (libqcomtee): loadFromBuffer("fpcrel"), sendRequest, the --fs listener
   | /dev/fpc1020 (fpc1020_tee): power, reset, the interrupt, keymaster64's auth-token key,
   |        gatekeeper (gatekeeper.c builds the commands; the kernel serves TrustZone's RPMB
   |        listener while one runs, through the RPMB subsystem's UFS device)
TrustZone (QTEE 5.2): fpcrel <-> keymaster64 (the encapsulated key), the SPI bus to the sensor
```

The engine is one C unit so the CLI and the libfprint driver share exactly the same TA logic (the
driver's package build copies `fpc_tee.{c,h}` and `gatekeeper.{c,h}` in; git has one copy).
`duo2-fingerprintd` only prints the events; the driver turns them into libfprint's
`FpDeviceRetry` / `FpDeviceError` and fprintd's `EnrollStatus` (the table below).

Every TA command has the stock HAL's shape: a 64-byte QSEECom request `{u32 size of the shared
buffer, u32 its address}` (QTEE patches the address in at offset 4), the TA's status in the
response's first word, and the command itself `{u32 target, u32 command, ...}` in the shared buffer.

## The kernel side: `fpc1020_tee`

`kernel/patches/0150`-`0164` (bring-up, not for upstream as they are; `0155` and `0157` are upstream
fixes):

- The DT node (`fingerprint`, `fpc,fpc1020`) as the stock DT has it: reset on TLMM 9 (active
  low), the interrupt on TLMM 27 (rising edge, pulled down, a wake source), the I/O supply from
  S10B (1.8 V). The SPI bus is not Linux's: TrustZone drives it and its clocks.
- `/dev/fpc1020` (root only, one opener at a time). Opening it powers the sensor and resets it with
  FPC's timing; closing it holds the sensor in reset and drops the supply. `read()` / `poll()` give
  the number of interrupts since the last read; the interrupt wakes the phone only while the device
  is open and wakeup is enabled in sysfs.
- ioctls: `FPC1020_IOC_RESET`, `FPC1020_IOC_IRQ_LEVEL`, `FPC1020_IOC_AUTH_KEY` (keymaster64's
  encapsulated key for the TA, over qcom_scm's exported legacy QSEECOM calls),
  `FPC1020_IOC_GATEKEEPER` (one gatekeeper command to keymaster64: enroll, verify or delete_user,
  for uid `0x4f440001` only, with TrustZone's RPMB listener served during it; below). The
  `qcom_qseecom` platform device, and with it uefisecapp, is never created:
  `CONFIG_QCOM_QSEECOM_UEFISECAPP` is off in `kernel/config/duo2.config`.
- `0153` (EFI stub, `efi=qcom_release_listeners`), `0154` (qcom_scm serves QSEECOM listener
  requests), `0155` (ufs-rpmb's region devices register; `CONFIG_RPMB=y`): what the gatekeeper
  ioctl needs (below). **The option must be on the kernel command line** of any kernel that runs
  gatekeeper (the try used `duo2-try --append efi=qcom_release_listeners`; promoting needs it in
  `duo2.conf`).
- `0157`-`0160`: ufs-rpmb sends a command that met a unit attention again, `fpc1020_tee` a failed
  read transfer (below), and the logging. Module parameters, root only, off at every boot:
  `qcom_scm.qseecom_trace` (every QSEECOM call and its answer) and `fpc1020_tee.rpmb_trace` (every
  RPMB request's shape: type, address, block count, result; never a frame). The fault injection
  used in the tests of 2026-12-16 is not in the series (branch `duo2-fp-inject-backup`).
- `0161`-`0164` (the first review): a gatekeeper map is read as canonical CBOR with only its
  command's keys (shortest heads, keys ascending, the right types, nothing after it, the uid within
  32 bits, the reserved field 0), else `-EINVAL` before TrustZone sees it; every keymaster64
  request (the auth-token key's too) goes out only with the RPMB listener registered, and none
  when TrustZone refuses it as taken (a boot without `efi=qcom_release_listeners`: the log says
  so); a listener TrustZone will not unregister stays allocated (and the module loaded) apart from
  the device; a region with no reliable write count refuses RPMB reads.

## The engine: `fpc_tee` and the CLI

`fingerprint/fpc_tee.{c,h}` is the reusable unit (C on libqcomtee); `fingerprint/duo2-fingerprintd.c`
is the thin CLI. `fingerprint/build.sh` compiles both into `out/fingerprint/duo2-fingerprintd`
(static aarch64; libqcomtee as `scripts/qtee-probe/build.sh` fetches it). As root, with the TA's
pieces copied read-only from the modem partition into a private directory:

```
install -d -m 700 /run/duo2-fp /var/lib/duo2-fingerprint
MTOOLS_SKIP_CHECK=1 mcopy -n -i /dev/disk/by-partlabel/modem_b "::image/fpcrel.*" /run/duo2-fp/
# (or use the imported copy: /opt/duo2-fingerprint-ta; stop fprintd first:
#  one opener of /dev/fpc1020 at a time)
duo2-fingerprintd info /run/duo2-fp                 # the HAL's open sequence, then release
duo2-fingerprintd wait-finger /run/duo2-fp 10       # arm, wait for a finger
duo2-fingerprintd wait-finger-up /run/duo2-fp 10    # wait until the sensor is free
duo2-fingerprintd --fs capture /run/duo2-fp 30 3    # the HAL's capture (the image stays in the TA)
duo2-fingerprintd list /var/lib/duo2-fingerprint    # the finger ids in the database
duo2-fingerprintd --fs db-check /run/duo2-fp /var/lib/duo2-fingerprint   # the database out of the
                                                    # TA and back, no finger (an empty one at first)
duo2-fingerprintd delete /var/lib/duo2-fingerprint ID
duo2-fingerprintd enrol /run/duo2-fp /var/lib/duo2-fingerprint [SECONDS]   # SECONDS per touch
duo2-fingerprintd identify /run/duo2-fp /var/lib/duo2-fingerprint SECONDS
duo2-fingerprintd [--fs] authorize /run/duo2-fp /var/lib/duo2-fingerprint   # the token alone, no finger
                                                    # (--fs: with the file service, as fprintd runs it)
duo2-fingerprintd gatekeeper-forget /run/duo2-fp /var/lib/duo2-fingerprint
duo2-fingerprintd [--fs] reopen /run/duo2-fp 5      # open and close 5 times in one process:
                                                    # its descriptors and threads after each
```

`list` and `delete` default the TA directory to `/run/duo2-fp`. The engine opens with the stock
HAL's order (build info, sensor init and sleep, bio init, the auth-token key 3/5, the OTP info),
serves the file service only with `--fs` (any command; in `<state dir>/ta-files`), and unloads
the TA on exit. The QTEE session (root object, client environment, loader, file service) is made
once per process and kept; only the TA is loaded and unloaded per open (`reopen` shows it). Every sensor command is logged
with its status and duration; fingerprint data is never logged. `fpc_tee_cancel()` (another
thread) ends any wait for a finger at once (-ECANCELED): fprintd's EnrollStop / VerifyStop.

**The capture** is the HAL's `fpc_tee_capture_image(…, wait for a finger)`: the finger up first
(`10/2`, `10/11`, `10/1`; the TA also calibrates finger detection once in its RAM, as at every
stock authentication), then per touch arm finger-down (`10/3`), wait for the interrupt (no `10/11`:
the TA's capture qualifies the touch by that same finger-down bit), and the capture (`10/4`). A
refused touch (status 1/3/7) makes another round; the sensor sleeps (`10/5`) after. **The finger-up
wait comes first only for an enrolment** (and the CLI's `capture`): identify (verify, the lock
screen) reads a finger that is already on the sensor, since pressing the power button to wake the
phone leaves it there (the stock HAL waits for a lifted finger first; on Android the reader is
armed while the screen is off). Identify waits for a lifted finger only after a touch it has read
(a match, a miss, a refused touch), so one long touch is not read twice; a cancelled wait leaves
nothing to lift. The engine raises `finger-needed` when the sensor is armed and `finger-down` at
the interrupt (the driver's finger status: fprintd's `finger-present`, "Reading…").
**The lift is proved twice** (since `+duo2.7`): after the HAL's finger-up report the engine arms
finger-down detection (`10/3`) and takes the finger as lifted only when it stays quiet for 150 ms;
an interrupt inside that window whose check (`10/11`) shows a finger is the same touch ("Lift
your finger", the finger-up wait again after 60 ms), one without a finger a stray wake-up. In the
enrolments of 2026-12-16 the finger-up wait alone reported "up" within 30 ms while the finger
stayed on (`10/1` status 1, which the TA's handler gives when its coverage check finds no finger
on the sensor: `fpc_sensor_check_finger_lost` 3; still on is status 0), the finger-down
interrupt came at once, and one resting touch became two or three enrol steps ~0.35 s apart.

**The event callback** (`fpc_tee.h`) is how the engine says what the finger must do: a short stable
name, mapped to one libfprint retry/error and to the English text Android shows (below). The CLI
prints `[event-name] text`; the libfprint driver raises the retry/error and the enrol progress.
`wait-finger-up` is raised once, only when the finger is still on the sensor when a touch is due
(no finger-up within 300 ms); an enrolment goes on after a refused touch (the wait for the next
touch starts again: SECONDS is per touch).

### The TA's command set (from the stock HAL)

A command is `{u32 target, u32 command, ...}`. Targets: 3 hardware auth (challenge, enrol
authorisation with a hardware auth token, the auth-token key, token validation), 4 the template
database transfer host<->TA in chunks (6 size, 14 open, 15 close, 16 read a chunk, 17 write a
chunk: "Template storage"), 5 sensor test, 6 debug, 7 FIDO, 8 navigation, 9 KPI, 10 sensor (0 init,
1 finger-up check, 2/3 arm finger-up / finger-down, 4 capture, 5 sleep, 6 OTP info, 0xb interrupt
check), 11 biometry (0 init, 1/2/3 begin/step/end enrol, 4 identify, 5 update template, 7 load
empty db, 8 finger ids, 9 delete `{u32 id}`, 10 set group id, 11 database id, 19 load instance
data; 6 and 12-18 are not commands of the release TA: its dispatcher answers them `0xe8a28366`),
12 information. The HAL's command words were read from its `.rodata` (each `{target, command}`
pair it loads before a transfer), the TA's from its dispatchers.

### Status → event → libfprint → Android text (from the HAL's disassembly)

The HAL turns the TA's sensor-capture statuses (`10/4`) and enrol-step feedback (`11/2`) into
Android `FINGERPRINT_ACQUIRED_*` codes (the jump tables in `do_enroll` / `do_authenticate`). The
engine raises the event in the middle column; a libfprint driver maps it to the retry/error in the
fourth column (the enrol-progress and done events become fprintd's `EnrollStatus`).

| TA signal | engine event | Android acquired / error | libfprint | English text |
|---|---|---|---|---|
| capture 0 (image) | `capture-good` | GOOD (0) | — (proceed) | image captured |
| capture 1 (no qualified touch / too little coverage) | `retry-insufficient` | ACQUIRED_INSUFFICIENT (2) | `FP_DEVICE_RETRY_GENERAL` | Couldn't read it. Clean the sensor and try again. |
| capture 3 (finger left) | `retry-too-fast` | ACQUIRED_TOO_FAST (5) | `FP_DEVICE_RETRY_TOO_SHORT` | You removed your finger too fast. Hold it on the sensor. |
| capture 7 (partial) | `retry-partial` | ACQUIRED_PARTIAL (1) | `FP_DEVICE_RETRY_CENTER_FINGER` | Partial fingerprint detected. Center your finger. |
| enrol step 6 (touch taken) | `enrol-progress` | GOOD + progress | `EnrollStatus` enroll-stage-passed | Keep touching the sensor. (at most N more) |
| enrol step 8 (touch taken, it added little) | `enrol-progress` | ACQUIRED_VENDOR 1000 + progress | `EnrollStatus` enroll-stage-passed | Keep touching the sensor. (at most N more) |
| enrol step 7 (partial: not used) | `retry-partial` | ACQUIRED_PARTIAL (1) | `FP_DEVICE_RETRY_CENTER_FINGER` | Partial fingerprint detected. Center your finger. |
| enrol step 9 (imager dirty / low quality: not used) | `retry-imager-dirty` | ACQUIRED_IMAGER_DIRTY (3) | `FP_DEVICE_RETRY_GENERAL` | The sensor is dirty. Clean it and try again. |
| enrol step 10 (vendor 1001: not used) | `retry-try-again` | ACQUIRED_VENDOR 1001 | `FP_DEVICE_RETRY_GENERAL` | Couldn't process it. Try again. |
| the finger still on when a touch is due | `wait-finger-up` | — | `FP_DEVICE_RETRY_REMOVE_FINGER` (enrolment; verify waits silently) | Lift your finger, then touch the sensor. |
| enrol step 0 / enrolment finished | `enrol-done` (the new finger id) | — | `EnrollStatus` enroll-completed | Fingerprint enrolled. |
| identify match (11/4 id != 0) | `match` | authenticated | verify-match | Fingerprint recognized. |
| identify no match | `no-match` | not recognized | verify-no-match | Not recognized. Try again. |
| no finger in the time limit | `timeout` | ERROR_TIMEOUT (3) | `FP_DEVICE_ERROR_GENERAL` (op returns) | No finger detected. Timed out. |
| I/O / sensor / TA error (fpc < 0) | `error-hardware` | ERROR_HW_UNAVAILABLE (1) | `FP_DEVICE_ERROR_GENERAL` | The fingerprint hardware is unavailable. (Settings: "Something went wrong. Try again.") |
| no room for templates (25 in the database, or fpc -10) | `error-no-space` | ERROR_NO_SPACE (4) | `FP_DEVICE_ERROR_DATA_FULL` | No room for another fingerprint. |
| no accepted enrolment token | `error-auth-required` | — (no Android analogue) | `FP_DEVICE_ERROR_GENERAL` | Fingerprint NOT saved: the enrolment was not authorised (no accepted gatekeeper token). (Settings: "Something went wrong. Try again.") |

`FP_DEVICE_RETRY_GENERAL` is libfprint's catch-all retry (there is no DIRTY value); the enrol
`retry-*` events still carry the precise text for the UI. The vendor codes 1000 / 1001 are inferred
(the HAL passes them straight through to Android as vendor acquired codes); the rest are read
directly from the HAL's jump tables (`enroll_notify`) and the TA's 11/2: its algorithm's verdicts 0
and 1 become 6 and 8 (both added to the template: the HAL reports progress for both), or 0 when that
touch gave the TA enough; 5 becomes 7, 2 / 4 / 6 become 9, 7 becomes 10, 3 an error. fprintd has one
result per touch, so a step-8 touch counts and its hint is only logged.

**How many touches.** 11/2 answers the most touches the TA still takes (byte 8): 23 after the first,
one less per taken touch (24 in all; a refused touch does not count). The TA ends sooner, as soon
as the touches cover enough of the finger (its coverage reaches 100 %, read in `fpc_algo_enroll`):
in the six enrolments of 2026-12-16 after 12, 12, 13, 14, 15 and 18 taken touches. The coverage is
not sent to the host (it is in the TA's enrol result, `FpcBioEnrolAdd`'s word that ends the
enrolment at 100; 11/2 answers only the touches left), so Settings shows a percentage of the most
touches: taken / (taken + at most N more), fprintd's duplicate check counted as one; it never goes
back, stays below 100 % until the fingerprint is stored, and jumps to 100 % when the TA has enough.

## Enrolling a second finger: the identify session (2026-12-17)

The owner's second fingerprint failed after one touch ("Something went wrong"): fprintd's
duplicate check (an identify, 11/4, which an empty database skips) answered no match with status
0, and the begin enrol after it (11/1) answered `0xf11fc064`. That is the TA's `fpc_bio_to_result`
of FpcBio error 100 (module 28, code -17): `FpcBioEnrolStart` refuses unless the biometry
instance is idle, and 11/4's status 0 (match or no match) leaves its identify session open
(`fpc_algo_begin_identify` + `fpc_algo_identify`; status 4 and errors end it in the TA). Only 11/5
ends it (`FpcBioIdentifyFinish`, the template update when the touch matched, `end_identify`), and
the HAL's `do_authenticate` runs 11/5 after every identify whose capture and identify status are 0;
the engine ran it only after a match. Now it runs it after every 11/4 with status 0 (a no-match
leaves the database as it is; a match may update it, then it is stored), and when that 11/5
failed, the next identify or enrolment runs it first.

## Enrolment, the auth token, and the 3/6 finding

The TA authorises a finished enrolment with a hardware auth token (HAT). `do_enroll` calls
`authorize_enrol` (**3/3**) with a 69-byte HAT that **gatekeeper** signs with the auth-token key;
the TA's `end_enrol` (**11/3**) runs `fpc_check_enrollment_allowance`, which only adds the
fingerprint to the database when a valid HAT is present: it verifies the HAT's HMAC against the
auth-token key (`fpc_check_token_integrity`), the challenge and an uptime window. The token
validation flag is turned **on** by the auth-token key install (**3/5**), which the engine already
does.

The owner asked to try the TA's token-validation switch (**3/6**, `set_token_validation_enable`)
first, to be used only if it is RAM-only for the session. **In the release TA, 3/6 is refused:** its
command case returns the FPC error `-10` (module 26 / code 10, "not supported") and touches nothing
— not session RAM, not the file service, not OTP, not secure storage (read from the TA's target-3
module at the command-6 handler; the HAL calls it only in its engineering / test path). So token
validation cannot be turned off: a gatekeeper token is the only way to a saved enrolment.

## Gatekeeper and the RPMB listener (2026-12-16)

The owner's decision of 2026-12-16 allows gatekeeper's enroll / verify / delete_user for ONE
synthetic uid that Android never uses, and the Linux-side listeners keymaster64 needs, accepting
TrustZone's own writes to RPMB through them (worst case: the dual-boot Android's lock screen /
keystore needs a factory reset); never delete-all-users, never uid 0.

**The flow** (`fpc_tee_authorize`, also run first by `enrol`): fpcrel's pre-enrol challenge
(**3/2**, `{3, 2, u64}`: the challenge comes back at offset 8, kept by the TA with its uptime);
gatekeeper's `verify(uid, challenge, handle, password)` (enroll first when there is no handle);
the 69-byte token to fpcrel (**3/3**, `{3, 3, u32 69, token}`). fpcrel checks it at once and again
at end-enrol (11/3): token version 0, the challenge, at most 10 minutes since 3/2, the HMAC over
the first 37 bytes with the auth-token key (3/5). `authorize` prints which check refused.

**Gatekeeper** (`gatekeeper.c`): inside keymaster64, the stock HAL's CBOR commands enroll
`0x21001`, verify `0x21002`, delete_user `0x21003` (`{u32 command, CBOR map}` in,
`{s32 status, u32 length, CBOR map}` out); the token is assembled field by field as the HAL does.
OpenDuo uses ONE uid, `0x4f440001`, far from Android's (users 0.., synthetic-password uids
100000 + user); delete-all-users is not even defined in the code. The password is a random
32-byte secret made once (`getrandom`), `gatekeeper.secret`, and gatekeeper's answer to enroll is
`gatekeeper.handle`, both root's (0600, `O_NOFOLLOW`, written atomically) in the state directory.
It is not a user's password: in OpenDuo's model, adding a fingerprint is authorised by the lock
screen's PIN, checked by root (`duo-lock-helper fingerprint-enrol`, which then runs fprintd's
enrolment as root; polkit gives the GUI user fprintd's verify only: `50-duo2-fprintd.rules`), and
the token only lets fpcrel save the template it just captured. Root on the phone can therefore
authorise an enrolment, as root can anyway (it owns the template file). Nothing secret (secret,
handle, token) is logged.

**After an Android factory reset** (Android's first boot deletes every gatekeeper user, ours
too): verify is refused for the stored handle. Any refusal from keymaster64 (not a failed call or
an answer that does not parse) makes the engine enroll uid `0x4f440001` again with its secret,
once, store the new handle and verify again. `gatekeeper-forget` (delete_user) treats any answer
of keymaster64, "no such user" included, as done and removes the two files; only when nothing
answers (no device, a failed call) do they stay. Not tried on the phone (it would need a deleted
gatekeeper record).

**Where gatekeeper's state lives** (from keymaster64's code, read-only): in RPMB, through
TrustZone's own storage partitions "GK" (24 sectors, one 256-byte record per uid) and "KM"; its
file in the secure file system is only a fallback when RPMB is missing, and a secure-boot device
refuses that fallback. So gatekeeper needs the **RPMB listener** and NOT the file service. Android
serves both from `qseecomd` (librpmb: RPMB; libdrmfs: the secure file system in
`/mnt/vendor/persist/data/` and `/data/vendor/tzstorage/`). OpenDuo serves no secure-file-system
path: a second copy of TrustZone's SFS state would diverge from Android's, so the `--fs` listener
refuses `/persist`, `/data`, `/mnt`, `/vendor` and `/efs` paths.

**The RPMB listener, in the kernel** (`fpc1020_tee`, patch `0156`). keymaster64 is a legacy QSEE
app (started by the UEFI's TzDxe): its RPMB requests come back on the legacy SCM call as
INCOMPLETE with the listener id, as with the UEFI's ScmDxe and Android's qseecom driver. So the
driver registers service `0x2000` the way they do (SMC `0x32000206`, a 0x23000-byte TZ-memory
buffer, as the UEFI's UFS driver registers it) only while a gatekeeper command runs, qcom_scm
(patch `0154`) calls its handler for each request and sends the response (`0x32000203`), and the
listener is unregistered (`0x32000202`) when the command returns. The requests: init `0x101`, read
`0x102`, write `0x103`, partition `0x104` (none). The frames go unchanged to the UFS RPMB unit
through the RPMB subsystem (`rpmb_route_frames`, ufs-rpmb region 0: SECURITY PROTOCOL OUT / IN,
protocol `0xEC`, `0x0001`); a write is followed by a result-register read. Init reports what
Android's librpmb and the UEFI report (TrustZone must see the same device): 0x8000 sectors (region
0: 128 x 128 KiB, = `qLogicalBlockCount` 0x10000 / 2), 64 frames per transfer
(`bRPMB_ReadWriteSize`), device type 9. Only counter reads, authenticated reads and authenticated
writes pass; key programming and anything else are refused. TrustZone MACs every frame and checks
every answer, so the listener cannot forge or alter state. The kernel logs one line per command
(its status and how many RPMB requests of each type), never a frame. RPMB cannot be backed up
(only TrustZone can read it); before any listener work the `persist` partition was saved raw
(outside git, with its sha256).

The first attempt served `0x2000` as a qcomtee callback object from user space (`qtee_rpmb.c`,
removed); with the UEFI's listener released QTEE accepts such a registration (result 0), but a
legacy app's request would not reach it, and the kernel path needs no user-space thread.

**First result on the try kernel (2026-12-16): blocked before any gatekeeper command.** 3/2 gives a
challenge (status 0). Registering the RPMB listener is refused with result 12,
`IRegisterListenerCBO` ERROR_ID_IN_USE: listener `0x2000` is already registered in this boot,
before any OpenDuo process asked (the file service `0xa` registers fine, result 0). Nothing on the
Linux side registers listeners, so the holder is most likely the DuoWoA UEFI that boots OpenDuo
(Android boots through the stock bootloader, where `qseecomd` registers `0x2000` itself): its
runtime variable services would keep TrustZone's storage listeners. If so, TrustZone would send
keymaster64's RPMB requests to the UEFI's buffer, which Linux cannot serve. So `gk_hat` was never
reached: no gatekeeper command, no RPMB frame, no secret or handle file. The owner decides the
next step.

**Who holds `0x2000` (2026-12-16, static analysis of the WOA UEFI 2611.01 FD and the phone's own
`xbl_a`, read-only).** The UEFI's `UFSDxe` (a boot-services driver) registers the RPMB listener
`0x2000` (a 0x23000-byte buffer) and the GPT listener `0x2001` (0x41000 bytes) through `ScmDxeLA`
(SMC `0x32000206`, register-listener-smcinvoke). Both buffers come from the `ShmBridgeDxeLA`
allocator: uncached pool, **EfiBootServicesData**, so after ExitBootServices they are ordinary
Linux RAM. `ScmDxeLA` deregisters every listener it holds (SMC `0x32000202`) only when the event
group `c1e2200d-ef9d-448b-b646-cd6e5d2783e9` is signalled. Qualcomm's own DxeCore (in `xbl_a`)
signals it in ExitBootServices right after the ExitBootServices group, which is why Android's
`qseecomd` finds the ids free; the WOA FD carries the same `ScmDxeLA`, `UFSDxe`, `TzDxeLA` and
`ShmBridgeDxeLA` byte for byte, but a Project Mu DxeCore that never signals that group. So both
listeners stay registered in TrustZone for the whole Linux boot, pointing at freed memory: until
they are released, a TrustZone request on `0x2000` / `0x2001` (keymaster64's RPMB records, for
one) would be written into pages Linux has reused. **Never send gatekeeper commands in this
state.** The EFI runtime does not depend on them: `VariableRuntimeDxe` is an emulated (RAM) store
with no SMC at all (no FVB provider, `VariableServicesFlag` off in `uefiplat.cfg`), and no runtime
driver makes a QSEE call; `efi=noruntime` is therefore not needed (and would cost the reboot and
the poweroff, which go through EFI on this phone). keymaster64 answers `lookupTA` with 24 also with the NUL
(12 bytes); an app that is not loaded answers 23, so 24 most likely means "not a QSEEComCompat
app": the UEFI starts keymaster64 as a legacy QSEE app, reachable only over the legacy SCM calls,
whose listener requests (result INCOMPLETE) mainline `qcom_scm` does not handle yet.

**Released, and the token accepted (2026-12-16, try kernel 7.3.4-duo2-gbc194a099).** Patch `0153`:
with `efi=qcom_release_listeners` the EFI stub signals the group `c1e2200d-…` (as EDK2's
`EfiEventGroupSignal`) before its final memory map, so ScmDxe deregisters both listeners while
boot services still own their buffers; on firmware without the group only the stub's own empty
event fires. Reboot from the try kernel works (EFI `ResetSystem`); the EFI variables are untouched
(50 on the normal kernel; a try shows 51, systemd-boot's `LoaderBootCountPath` of the counted
entry). With 7.3.4's ufs-rpmb fixed (`0155`) and the kernel listener (`0154`, `0156`):

| Step | Result |
|---|---|
| qcomtee callback listener on 0x2000 (a scratch probe, twice) | result 0 both times (before: 12): the id is free, QTEE drops a callback listener when its process ends |
| `gatekeeper-forget` (delete_user of the then unused uid) | keymaster status -1 (no such user); 1 RPMB read served |
| `authorize` (a new secret; enroll; verify; 3/3) | enroll status 0 (1 RPMB read, 1 write), verify status 0 (1 write), **3/3 status 0, accepted** |
| `authorize` again (the stored handle) | verify status 0 (1 write), 3/3 status 0 |

TrustZone sent no init request (its RPMB service was initialised in this boot through the UEFI's
listener) and no partition query. Gatekeeper's secret and handle are in the state directory
(root's, 0600).

**The failed enrolment of 2026-12-16 (evening), and the fix.** In the owner's first enrolment from
Settings (fprintd, try kernel 7.3.4-duo2-gbc194a099) the first touch went well, then gatekeeper's
verify failed: `ufs_rpmb0: Command failed with ret=2`, `gatekeeper 0x21002: -22`, and from then on
every keymaster64 command (the auth-token key 0x205/2 at each fprintd open too) failed with -22
until the reboot. Nothing was written to RPMB.

- **The RPMB failure: the power-on unit attention.** A reset or power cycle of the UFS device leaves
  a unit attention on every logical unit; the disks clear theirs, nothing clears the RPMB well known
  unit's, and 7.3.4's ufs-rpmb sends each SECURITY PROTOCOL command once, with no sense data. So the
  first RPMB command of EVERY boot fails: CHECK CONDITION, sense key 6, asc 0x29, ascq 0x01 ("power
  on occurred", read with `0157`). It hit the finger-less run too (its first command, the
  `gatekeeper-forget`, got keymaster status -1, read then as "no such user"); there it did no harm.
  Android's librpmb sends a failed command again (up to three times, with a REQUEST SENSE between:
  read from its code); `0157` does the same for a unit attention (the device does not execute a
  command it reports one for), `0160` tries a failed read transfer three times.
- **The wedge: keymaster64's first read of gatekeeper's records in a boot.** Every request got its
  listener response (`0158` logs each call): the read failed in the answer, as librpmb answers a
  failed read; keymaster64 sent the same read again (48 sectors at block 1634; it then met no unit
  attention and succeeded), and the response to THAT came back with the secure world's error -2 and
  -23. From then on the app lookup still answers (app id 1) but every command to keymaster64 gets -2
  / -19: the app is dead until the next boot, which no SCM call from Linux can undo. Reproduced on
  purpose (`inject_rpmb_failures=1`, the first gatekeeper command of a boot, with the file service):
  the same -2 / -23, then the auth-token key fails. Once gatekeeper's records are loaded in a boot,
  a failed request is harmless: an injected write failure (in the answer, and as a failed listener
  response), and three failures in a row, end in gatekeeper status -30 / -1 (keymaster64 reads the
  write counter again and repeats the write itself), and the next auth-token key and token work.
  So the first gatekeeper command of a boot must not see a failure: the unit attention was the only
  cause seen, and it is now absorbed in the kernel.

The tests (finger-less; one boot of 7.3.4-duo2-gb415817f8, `0150`-`0159`, and one of
7.3.4-duo2-g82b9c7ffe, `0150`-`0160`): the first verify of each boot met the unit attention, sent the
command again, read 48 sectors and wrote 2, 3/3 accepted; then `authorize` again and again, with and
without `--fs` (12 tokens accepted in all); fprintd Claim, EnrollStart, EnrollStop (no touch), Release;
injected failures with the records loaded (in the answer, in the listener response, two and three
in a row, with and without `--fs`): gatekeeper status -30 / -1 and the channel answers (0x205/2
status 0, the next `authorize` accepted). The injected failure of a cold first read wedges
keymaster64 as above (a reboot clears it).

## Template storage

The stock HAL keeps the TA's **encrypted** template database as a host file (`<dir>/user.db`) and
moves it over target 4 in chunks; the TA never sees the file. Read from the HAL's
`fpc_tee_{load,store}_template_db_host` and the TA's target-4 module (2026-12-16):

| Step | Command | Layout |
|---|---|---|
| Load (`set_active_group`, at the start) | no file or an empty one: 11/7 (an empty database) | |
| | 4/14 open | `{4, 14, -, u32 mode 1 (host -> TA), u32 the file's size}` |
| | 4/17 write, per chunk | `{4, 17, u32 length, the bytes}`; the TA answers the bytes still to come; at 0 it decrypts the file and replaces its database |
| | 4/15 close | `{4, 15}` |
| | then 11/19 (instance data), 11/10 (the group id) | |
| Store (after end-enrol 11/3, after each delete 11/9, after an identify whose template update 11/5 changed it) | 4/6 size | `{4, 6, u32 out}`: the encrypted size (the database + 52) |
| | 4/14 open | `{4, 14, -, u32 mode 0 (TA -> host), u32 size}` (not 0); the TA encrypts its database |
| | 4/16 read, per chunk | `{4, 16, u32 length, out: the bytes}`; the TA answers the bytes still to come |
| | 4/15 close | |

The TA keeps one transfer open at a time (4/14 again before 4/15: busy) and takes a chunk only when
its 12-byte header and the chunk fit in the shared buffer (the HAL hands it one chunk of up to
1 MiB; the engine, chunks of 4080 in its 4096-byte buffer). The HAL writes `user.db.bak` and renames
it; when the store fails it loads the old file again. **The first engine asked for the size with
4/14 and no size (the TA answers -10, "not supported") and deleted with 11/6 (not a command): every
enrolment of 2026-12-16 was accepted by the TA (11/3 status 0) and then lost at the store.** Both
are the HAL's now.

The engine: one file `templates.db` in the root-only `fs_dir` (0700, the file 0600, `O_NOFOLLOW`,
written to a temp name, fsync, renamed, the directory fsynced; the file it replaces is kept as
`templates.db.prev`, a hard link made before the rename). **Since 2026-12-17 the database moves in
ONE transfer** through its own shared buffer (up to 1 MiB, as the HAL), not in 4 KiB chunks: the
owner's one-finger database (325 KiB) goes in in 54 ms and out in 70 ms (it took 1.15 s and 1.12 s
in 82 chunks). **The TA keeps it while the device is open** (fprintd's `Claim`): it is pushed once,
and again only after a change (an enrolment, a delete, a template update, any failure); an
identify with an empty database answers "no match" without a touch. **A template update** (11/5
after an identify; the TA learns the finger) is stored after the match has been reported, keeping
the old file: when the store fails, the file stays as it was (the TA's newer copy is dropped at the
next load). When the TA refuses the file at load (4/17 or 4/15 not 0: a damaged file), the engine
moves it aside as `templates.db.refused` and loads `templates.db.prev` instead, once (tested
2026-12-17 on a copy of the owner's database with 4 bytes changed: refused, the previous file
taken, 1 finger). Only the TA's refusal does that: a failed transfer (the channel, not the file)
keeps the files as they are and fails the open. When the TA refuses both, a delete or
`clear_storage` starts from an empty database (11/7, instance data, the group id) and stores it,
so the storage can always be emptied; and every delete removes `templates.db.refused` too, so no
deleted print stays in a file. Such a delete takes every finger with it, also those fprintd still
has records of, which would never match again: the engine leaves `templates.db.reset` (empty)
beside the database, and `duo-lock-helper fingerprint-delete` (which removes any older one first)
then removes every print, fprintd's records too, and tells Settings (`removed-all`: "All
fingerprints removed"). fprintd itself would drop those records only after a touch that does not
match. An id the database does not hold is already deleted (FPC -1, as
the HAL). An empty database has a header (37 bytes, 89 encrypted) and moves like any other:
`db-check` stores it and loads it back. The file service (`--fs`, listener 0xa) is served in
parallel for anything the TA keeps there, outside Android's secure-file-system paths (it asked
for nothing during init, the token, the enrolments and the database transfers); since 2026-12-17
it serves only `<state dir>/ta-files` (root's, 0700, no symlinks), not the database's directory.

## The front end: libfprint's `fpc_duo2` driver, fprintd, Settings

- **Versions:** OpenDuo's `libfprint-2-2` / `libfprint-2-dev` / `gir1.2-fprint-2.0`
  `1:1.94.9-1+duo2.7` (trixie's 1:1.94.9-1 plus one quilt patch; `+duo2.1` stored no
  database, "Template storage"; `+duo2.2` stored it; `+duo2.3`: the database kept in the TA, the
  early match, the finger status, no device without the TA; `+duo2.4`: one QTEE session per
  process, the database and gatekeeper rules of the first review; `+duo2.5`: a delete that empties
  a refused database says so, `templates.db.reset`; `+duo2.6`: the TA's directory is
  `/opt/duo2-fingerprint-ta`; `+duo2.7`: every identify session ended (11/5), the lift between
  enrol touches proved, "Enrolling a second finger" below). `libfprint-2-2` provides
  `libfprint-2-2-fpc-duo2 (= 7)`, which the fingerprint package depends on: no Debian libfprint
  has it, so a newer Debian `libfprint-2-2` (without this driver) cannot replace it unnoticed.
  Debian's own `fprintd` 1.94.5, unchanged: fprintd keeps its polkit checks, its per-user
  storage and the `net.reactivated.Fprint` D-Bus API. Its storage is the first of its unit's
  state directories, which systemd orders by name: with the drop-in (below) that is
  `/var/lib/duo2-fingerprint/<user>/fpc_duo2/...`, beside the TA's database, not Debian's
  `/var/lib/fprint`. Not `libpam-fprintd` (below).
- **The build:** `fingerprint/libfprint/build-debs.sh` (the ModemManager pattern: trixie's source
  checked against its signed `.dsc`, arm64 under qemu, `out/libfprint-debs/`; ~15 min). It writes
  the patch `duo2-fpc_duo2-driver.patch`: `libfprint/drivers/fpc_duo2/` = `fpc_duo2.c` (this
  directory's `libfprint/`), `fpc_tee.{c,h}` and `gatekeeper.{c,h}` (copied in at build time: one
  engine in git) and libqcomtee (quic-teec, BSD-3-Clause, the commit `scripts/qtee-probe/build.sh`
  uses: `scripts/qtee-probe/pinned.sh` refuses any other checkout), plus `libfprint/meson.diff`
  (`fpc_duo2` among the default drivers). Raise `LFP_REV`'s `duo2.N` with every change of the
  driver or the engine. Licence: the engine is GPL-3.0-or-later, so the patched `libfprint-2.so`
  as a whole is under GPL-3.0-or-later (libfprint's LGPL-2.1+ allows it; fprintd, GPL-2.0+, is
  compatible); the package's `debian/copyright` says so and carries libqcomtee's BSD-3-Clause
  notice. The release workflow publishes it only with `build_libfprint`, and refuses to publish a
  suite that would have no `libfprint-2-2-fpc-duo2`.
- **The driver** (`fpc_duo2.c`, ~600 lines in libfprint's own GNU code style, not clang-format's):
  an `FpDevice` (match on sensor; features from its
  vfuncs: verify, identify, storage list / delete / clear) that runs every engine call on a worker
  thread and hands the engine's events back to fprintd's main context in order. Open loads the TA
  and closes unloads it: fprintd opens on `Claim`, closes on `Release`. The QTEE session under it
  (the root object, the client environment with its credentials, the loader and the file
  service) is made once per fprintd process and kept: libqcomtee frees a callback object only
  with its tee context, so making them at every open left a `/dev/tee0` descriptor and a thread
  per `Claim` (until 2026-12-17). A
  print carries only the TA's finger id (`fpi-data` `(u)`); enrolment asks the TA for the new id
  (the one the database did not have before). The events map as the table above says; enrolment
  progress counts only the touches the TA took (11/2 statuses 6 and 8), and `nr-enroll-stages`
  is the most it takes, 24 from the start (followed if a TA says otherwise: the taken touches +
  its "at most N more"); the completion comes when the TA has enough, usually well before (see
  "How many touches"). A failure of the engine is `FP_DEVICE_ERROR_GENERAL` (fprintd:
  `unknown-error`), not `PROTO` (fprintd: `disconnected`): the reader is still there and the next
  operation loads everything again. Verify / identify take one touch per
  libfprint action (a retry ends the action, fprintd starts it again by itself). Cancel
  (`EnrollStop` / `VerifyStop`) is `fpc_tee_cancel()`. The wait for a touch is 120 s while
  enrolling, an hour for verify (fprintd's client stops it); the device is "always on" for
  libfprint's temperature model.
- **How fprintd finds it:** libfprint has no bus for a TrustZone sensor, so the driver is of the
  `VIRTUAL` type: the device exists when `FP_DUO2_FPC` names the TA's directory and `/dev/fpc1020`
  exists. `libfprint-2-2` ships fprintd.service's drop-in
  `/usr/lib/systemd/system/fprintd.service.d/50-duo2-fpc.conf` (`fingerprint/libfprint/fprintd-duo2.conf`):
  that variable, `DeviceAllow=/dev/fpc1020` and `char-tee` (fprintd's unit allows only USB, SPI,
  hidraw devices) and `StateDirectory=duo2-fingerprint` (0700: `ProtectSystem=strict` keeps the
  rest of `/var` read-only). fprintd must run on a kernel booted with `efi=qcom_release_listeners`
  for gatekeeper (above).
- **fprintd's own steps:** `EnrollStart` first runs an identify against the user's prints (its
  duplicate check: one touch, `enroll-stage-passed`, counted in `num-enroll-stages`), then the
  driver's enrolment (gatekeeper's token, then the touches). `VerifyStart("any")` is an identify
  over the user's prints. `ListEnrolledFingers` reads fprintd's own storage (no sensor).
- **polkit** (`fingerprint/50-duo2-fprintd.rules`, `@USER@` = the GUI user at install): fprintd's
  `net.reactivated.fprint.device.verify` (active sessions only) is allowed to the phone's GUI user,
  who has no logind session in duo-wc (as ModemManager's rule): listing the prints and "Touch to
  test". `.enroll` (adding, removing) is NOT: a fingerprint needs the PIN, and only root checks it
  (`duo-lock-helper fingerprint-enrol` / `fingerprint-delete`, below), so no app of the user's can
  add a finger the lock screen would accept. The rule answers `.enroll` and `.setusername`
  (another user's prints) with a hard no for the GUI user, so that a logind session (a VT login,
  a later duo-wc) cannot turn them into the account password's question; root is not asked.
- **No PAM module:** sudo, login and ssh stay PIN or password only. The fingerprint package
  conflicts with `libpam-fprintd` (fprintd has no Recommends; Debian's pam-auth-update profile
  would be `Default: no` anyway). The lock screen asks fprintd itself (below).

## Settings > Fingerprint

`shell/duo-settings/duosettings/fingerprintpage.py` (the page) and `fingerprint.py` (what each
result says, the finger slots, the progress: pure, `tests/test_fingerprint.py`); it lists the
prints and tests them through fprintd as the user, and adds and removes them through root:
`sudo duo-lock-helper fingerprint-enrol FINGER` / `fingerprint-delete FINGER`, the PIN on stdin
(checked with the lock screen's back-off; refused without a PIN), fprintd's enrolment signals
coming back as lines (`stages N`, `finger`, `status RESULT done|more`, `error NAME`; `cancel`
on stdin stops it). The page keeps the PIN entered on the visit in memory only, and asks again
when root refuses it. The page shows the reader, the enrolled fingerprints
("Fingerprint 1", ...: like Android the user does not pick a finger; the first free of
right-thumb, left-index-finger, ... is used; at most five), **Add a fingerprint**, **Touch to
test** and **Remove** (asked first). Adding: root's `Claim`, `EnrollStart`, a dialog with a drawn
fingerprint inside a ring that fills per touch taken, and the percentage ("45%": of
`num-enroll-stages`, the most the TA takes, 24, + fprintd's duplicate check; a refused touch does
not count; never back, below 100 % until stored; the TA usually ends sooner, and the dialog then
says "Fingerprint added"), the instruction for every
`EnrollStatus` (the table's Android texts; after a taken touch "Keep touching the sensor. Move
your finger a little each time.": the TA ends when the touches cover enough of the finger;
fprintd's one `enroll-retry-scan` stands for "couldn't read / dirty / try again": "Couldn't read
it. Clean the sensor or move your finger slightly, and try again."), and where the sensor is ("the
power button on the right edge. Touch it without pressing."); root's `EnrollStop` + `Release`
after the end, on Cancel, and after 60 s without a status ("No finger detected. Timed out.", Try again). A
failure of the reader or the TA (fprintd's `disconnected` / `unknown-error`, also a refused token
or a store that failed) says "Something went wrong. Try again." with Try again ("Fingerprint not
added"), never "hardware unavailable". The test: `VerifyStart("any")`, "Recognized" / "Not
recognized", or "Couldn't check" with the same text. `tests/gtk_fingerprint_page.py` drives the
page under GTK with stand-ins for fprintd and the root helper.

## Unlocking the lock screen (2026-12-17)

With a PIN and an enrolled fingerprint, the PIN lock screen (shell/duo-shell, `duo-lock`) also
unlocks with a touch of the power button. A fingerprint needs a PIN, as on Android: Settings >
Fingerprint offers "Set a PIN" without one, asks for the PIN when the page opens and before adding
a fingerprint, and removing the PIN removes every fingerprint (`duo-lock-helper clear`): the GUI
user's and anyone else's, through fprintd when the reader works, else by root itself (fprintd
stopped, its per-user directories removed from `/var/lib/duo2-fingerprint` and `/var/lib/fprint`);
then the TA's database files go too (`templates.db`, `.prev`, `.refused`: an empty database is
made at the next use; gatekeeper's two files and the TA's `ta-files/` stay). Whatever fprintd
leaves (a print it does not list: in Debian's `/var/lib/fprint`, a temporary file of a write cut
short, one it cannot load) goes by hand too. So a missing reader or a TA that does not load cannot
keep the PIN, and no template stays on disk, not even one fprintd never recorded; the PIN stays
only when even that fails. Setting the first PIN removes the same way whatever prints exist
without one (an older version's `clear`, a rollback), so none unlocks with a later PIN. Snapshots
and backups never hold this state (docs/UPDATES.md), so a restore cannot bring a print back.

- **Who asks fprintd:** `duo-lock-helper fingerprint` (root, through the lock's sudoers rule):
  `fingerunlock.py` claims the GUI user's device (the TA loaded, the database pushed once) and
  keeps it while the lock screen is up, runs `VerifyStart("any")` again after each result, and
  answers `duo-lock` line by line (`ready`, `finger`, `match`, `no-match`, `retry KIND`,
  `lockout S`, `need-pin WHY`, `unavailable WHY`). `duo-lock` pauses it while the screen is off
  (duo-wc's state: the sensor is not armed, nothing is read; the device stays claimed) and ends it
  at the unlock (`VerifyStop`, `Release`: the TA unloaded). Without the reader (no
  `/dev/fpc1020` or no TA) it answers `unavailable no-reader` and fprintd is not started for it;
  when fprintd ends or restarts while the lock is up, it answers `unavailable error` (tried
  again at the next screen-on; the PIN works meanwhile). Without duo-wc's screen state (its event
  stream cannot be reached, or closes while the lock is up) there is no fingerprint unlock: the
  helper is not started, or ended and a held match dropped, so a touch in a pocket cannot unlock
  a phone whose screen is off; the PIN still unlocks.
- **Android's rules** (root's state in `/run/duo2-lock/fingerprint`, CLOCK_BOOTTIME, so a restart
  forgets it): the first unlock after a restart wants the PIN ("PIN required after restart");
  so does the first after 72 hours without the PIN ("PIN required for additional security"); five
  misses in a row lock the reader for 30 s ("Too many attempts. Try again in N s"), and the
  twentieth miss in a row (the fourth lockout) wants the PIN ("Too many attempts. Enter your
  PIN"). The PIN works at any time and resets all of it.
- **What it says:** "Touch the power button to unlock" under the keypad, "Reading fingerprint…"
  the moment the finger lands (`finger-present`), "Not recognized", Android's retry texts ("Couldn't
  read it. Try again", "Hold your finger on it a moment longer", "Partial fingerprint. Try again",
  "Lift your finger, then touch again").
- **The power button is the sensor:** the press that wakes the phone leaves the finger on it, so
  the reader is armed at once and reads that finger (no lift first: "The capture" above); a match
  within 0.6 s of the reader's arming unlocks at once. A later match waits 0.35 s, so that the
  power key's own press (the screen going off) wins over a touch that only wanted to switch it off.
- **Power:** the sensor waits for its interrupt (no polling); with the screen off the reader is
  paused (not armed, the device still claimed: the TA stays loaded) and has no wakeup source. The
  screen-off current, locked with the reader claimed against unlocked and released, differed by
  about 6-8 mA with the phone kept awake (below, "Finger-less checks"); with autosleep not
  measured yet.

## Latency (2026-12-17)

The owner's Touch to test of 2026-12-16 (`+duo2.2`, from the engine's log): the TA's load and open
~0.8 s, the database pushed in 82 chunks (1.15 s), a wait for a lifted finger (0.6-1.5 s), then from
the touch: the interrupt, the capture (118 ms) and the sensor's sleep (28 ms), identify 11/4 (20 ms),
the template update 11/5 (12 ms) and the database's store (1.12 s) before the result: **about 1.3 s
from the touch to "Recognized"**, plus the open and the lift-first wait before it. Now (`+duo2.3`):
the database moves in one transfer (54 ms in, 70 ms out) and stays in the TA while the device is
claimed, no lifted finger is waited for, and the match is reported before the store: **from the
touch about 0.2 s** (the interrupt, 118 + 28 + 20 ms) to the result, and "Reading…" at the
interrupt. The lock screen claims the device when it starts (ready 1.1 s after its start, the TA
loaded and the database in), so a touch is read at once; Settings' Touch to test adds the open and
the 54 ms push before its first touch.

## Packages and updates (2026-12-17)

| Package | What | Where from |
|---|---|---|
| `openduo-fingerprint-surface-duo2` | `duo2-fingerprintd` (the CLI, diagnostics) and the polkit rule; depends on `fprintd`, `libfprint-2-2 (>= 1:1.94.9-1+duo2.7)` and `libfprint-2-2-fpc-duo2 (>= 7)` (only OpenDuo's libfprint provides it); conflicts with `libpam-fprintd`; its copyright carries libqcomtee's notice | this directory (`install-files.sh`) |
| `libfprint-2-2`, `gir1.2-fprint-2.0` 1:1.94.9-1+duo2.7 | the driver, fprintd's drop-in | OpenDuo's archive, pinned (o=OpenDuo, 990) over Debian's |
| `fprintd` 1.94.5 | the daemon | Debian |
| `openduo-stock-surface-duo2` | the TA, imported from the ACTIVE slot's modem partition (the first-boot import; on every upgrade `duo2-stock-import --fingerprint --if-changed`: again when the active slot or its modem changed, `stock/README.md`) | the phone |
| `openduo-duo-shell`, `openduo-duo-settings` | the lock screen and `duo-lock-helper` (adding / removing a fingerprint after the PIN), Settings > Fingerprint | shell/ |
| `openduo-kernel-surface-duo2-<release>` | patches `0150`-`0164` (without the fault injection of 2026-12-16), and `efi=qcom_release_listeners` | kernel/ |

**The boot option** `efi=qcom_release_listeners` (gatekeeper, needed to enrol) is in a new ESP's
`duo2.conf` and in the kernel package's defaults; the package's `boot.env` also names it as
`REQUIRED_OPTIONS`, which duo2-boot (openduo-maint of the same build, a versioned dependency of
the kernel package) adds to the new kernel's entry whatever the options came from: an existing
phone's `duo2.conf` or `/etc/duo2/boot.conf` keeps its own options and gets this one too (into its
`efi=` word, if it has one). The EFI stub and the kernel ignore an `efi=` flag they do not know, so
an older kernel boots with it unchanged. **Without the TA** (an import that found none) the driver
finds no device: fprintd lists none, Settings has no Fingerprint page and the lock screen no
fingerprint line.

**Dual boot with Android:** gatekeeper keeps OpenDuo's record in RPMB under its own uid
(`0x4f440001`); Android's records (uid 0 and up) are never touched, and the TA is the phone's own,
read from its modem partition, never shipped.

## Finger-less checks of the packages (2026-12-17)

First, the packages of the branch (`0.1.0~dev+20261216230642.g7b39d3b`, the kernel
`7.3.4+20261216225434.g7a5418847`, libfprint `+duo2.3`) from a local signed repository, installed
on the owner's phone the OTA's way (`duo2-update run`, on the known-good kernel; the kernel through
its package and duo2-boot, tried, then blessed by the health check), without a finger:

- the kernel's new entry got `efi=qcom_release_listeners` added to `duo2.conf`'s older options; the
  try boot passed the health check and was blessed (the EFI variables: 51 on the counted boot,
  `LoaderBootCountPath`; 50 after); IMS registered; the bring-up's apt pin was removed by the
  package; `libpam-fprintd` removed (it was the test install's): no `fprint` in any PAM file, and the
  GUI user's sudo still asks for a password;
- `duo-lock-helper fingerprint`: without a PIN `unavailable no-pin`; with one, after a restart
  `need-pin restart` (in 0.12 s); after the PIN `ready` in 1.1 s (the TA loaded, the database in),
  `pause` / `resume` answered at once; its end releases the device (`/dev/fpc1020` closed);
- the lock screen (locked by the shell at screen off, with `lock_on_blank` on for the test): "Touch
  the power button to unlock" under "Enter PIN"; the device claimed while locked; the PIN unlocks
  (taps) and releases the device; the PIN resets the rules' state;
- power, the screen off, the phone kept awake (autosleep held), USB input current: locked with the
  reader claimed and paused 114 / 122 / 122 mA (30, 30, 60 s), unlocked and released 107 / 116 mA:
  within about 6-8 mA, near this measurement's noise; no wakeup source of the sensor;
- Settings: the page is listed (the reader and the TA there), a PIN is set, a wrong PIN is refused
  and the right one accepted by the page's check (`duo-lock-helper verify`);
- fprintd: `fprintd-verify` interrupted after 4 s releases the device, the next claim works;
- `duo2-stock-import --fingerprint --root <scratch>` read the active slot's (b) modem partition and
  installed the same nine files as the phone has;
- the owner's database, gatekeeper's files and fprintd's record untouched.

### After the first review (2026-12-17)

The packages `0.1.0~dev+20261217002652.g03b5c75`, the kernel `7.3.4+20261217000246.g6e3ea18d6`,
libfprint `+duo2.4`, the same way (a local signed repository, `duo2-update run`, the kernel tried
and blessed by the health check; the repository's source removed afterwards), without a finger:

- the kernel: `efi=qcom_release_listeners` kept in the new entry; the CLI's `authorize` with and
  without `--fs` (fprintd stopped): the auth-token key to the TA, gatekeeper's verify of uid
  `0x4f440001` and the enrolment token accepted (3/3); the driver's counters: RPMB refused 0, failed
  0; boot warnings the known five (the DSI PLL's four, spi-hid's `__setup_irq`); IMS registered;
  the EFI variables 50 after the blessed boot;
- the stock import's postinst (`--fingerprint --if-changed`): no record yet, so the active slot's
  (b) TA was read once and the record written (slot, the modem partition's and the nine files'
  SHA-256); run again it reads nothing;
- polkit: as the GUI user `Claim` and `ListEnrolledFingers` work, `EnrollStart` and
  `DeleteEnrolledFinger` (a finger not enrolled) answer `PermissionDenied`; `fprintd-enroll` fails
  the same way;
- `duo-lock-helper fingerprint-enrol` / `fingerprint-delete` as the GUI user: a wrong PIN exits 1,
  a name that is not a finger 2; the right PIN starts an enrolment (`stages 25`), `cancel` before
  any touch ends it (exit 0) and the device is free for the next claim;
- descriptors and threads over open / close: the CLI's `reopen ... 6` holds 4 descriptors and 1
  other thread after every cycle (6 and 1 with `--fs`); fprintd over 6 `Claim` / `Release` cycles
  in one connection: 18 descriptors claimed, 14 released, one `/dev/tee0`, 8 threads, the same
  after every cycle;
- the PIN's removal path, run on the phone over scratch copies of both stores with the reader
  taken as missing: the GUI user's and the caller's prints and every user's record removed by
  hand, the TA's database files removed, gatekeeper's kept, fprintd stopped first (the real PIN
  was not removed);
- the lock screen with the PIN (`session_lock` and `lock_on_blank` on for the test, then back
  off): the fingerprint helper runs and the device is claimed while locked, the PIN unlocks and
  releases it; `systemctl restart fprintd` while locked ends the helper ("fprintd went away") and
  the PIN still unlocks; after a reboot `duo-lock-helper fingerprint` answers `need-pin restart`;
- no `fprint` in any PAM file, `libpam-fprintd` not installed (apt would remove the fingerprint
  package to install it), the GUI user's sudo asks for a password;
- the owner's database and gatekeeper's handle unchanged (SHA-256 before and after);
- `packaging/tests/container-test.sh` (the install and the upgrade in a trixie arm64 root): 303
  checks, 0 failures, OpenDuo's libfprint pinned over Debian's among them.

### After the second review (2026-12-17)

The packages `0.1.0~dev+20261217024104.gdf7a644`, libfprint `+duo2.6`, the kernel unchanged
(`7.3.4+20261217000246.g6e3ea18d6`), the same way (a local signed repository, `duo2-update run`;
its source removed afterwards), without a finger:

- the first update of a phone of the public release: the TA's files and the import's record set
  aside first (none anywhere, no record). With the TA in the firmware tree (the review's finding)
  the postinst's import made the update end `BAD ESP, firmware, modules: CHANGED` (the nine
  files), exit 1; with its own directory: `ok ESP, firmware, modules: unchanged`, exit 0, the
  restart asked for (`/run/reboot-required`), `duo2-boot obsolete` naming the kernel Settings'
  install would purge next. The TA in `/opt/duo2-fingerprint-ta` (0755, nine files) byte for byte
  the modem's, as before; nothing of it in the firmware tree; the record written;
- an Android update of the modem, simulated (the record names another modem): the postinst's own
  `--fingerprint --if-changed` read `modem_b` again and put the same nine files in place; the
  firmware tree's SHA-256 unchanged by it;
- after the restart: fprintd runs with `FP_DUO2_FPC=/opt/duo2-fingerprint-ta` and finds the
  device; `duo-lock-helper fingerprint` answers `need-pin restart`, after the PIN `ready`;
  `fingerprint-enrol` with a wrong PIN exits 1; as the GUI user `Claim` and `ListEnrolledFingers`
  work, `EnrollStart` and `DeleteEnrolledFinger` answer `PermissionDenied` (polkit's hard no); the
  GUI user's sudo asks for a password, no `fprint` in any PAM file; IMS registered, the EFI
  variables 50; the owner's database, gatekeeper's two files and fprintd's record unchanged
  (SHA-256 before and after);
- `packaging/tests/container-test.sh`: 303 checks, 0 failures.

## History: the test install of 2026-12-16 (by hand, before the packages)

Replaced on 2026-12-17 by the packages (above): the update removed the apt pin, `libpam-fprintd`
was removed by hand, the `/run` pieces went with the reboot. The table is kept as the record.

The owner's first enrolment is from Settings > Fingerprint, on a kernel booted with
`efi=qcom_release_listeners` (`scripts/duo2-try --append efi=qcom_release_listeners`), since the
evening of 2026-12-16 the try kernel 7.3.4-duo2-g82b9c7ffe (`0150`-`0160`; a try boots once: after
the next reboot the known-good kernel runs, without gatekeeper). Each piece and its undo:

| Piece | Undo |
|---|---|
| `libfprint-2-2` 1:1.94.9-1+duo2.2 (`out/libfprint-debs/`, `dpkg -i`; `+duo2.1` at first), Debian's `fprintd` + `libpam-fprintd` 1.94.5-2 (+ `libgusb2`) | first Remove the fingerprints in Settings (fprintd's `/var/lib/fprint` and the TA's database in `/var/lib/duo2-fingerprint`; gatekeeper's two files there stay), then `apt-get purge fprintd libpam-fprintd libfprint-2-2 libgusb2` |
| `/etc/apt/preferences.d/duo2-fingerprint-test` (keeps OpenDuo's libfprint over Debian's) | remove the file |
| `/usr/lib/firmware/qcom/sm8350/microsoft/fpcrel.{mdt,b00-b07}` (read-only from `modem_b`, the slot the stock import used; the slots' TAs differ) | remove those nine files: nothing reads them since 2026-12-17 (the TA is in `/opt/duo2-fingerprint-ta/`); not removed by an update, whose check would take that as a fault |
| `/etc/polkit-1/rules.d/50-duo2-fprintd.rules` (`@USER@` = the GUI user) | remove the file |
| `/usr/local/lib/duo-settings/duosettings/{fingerprint,fingerprintpage}.py` + `pages.py` (the old one in `/var/backups/duo2-fp/`) | remove the two, put `pages.py` back |
| the CLI in `/run/duo2-fp-probe/`, the TA's pieces copied to `/run/duo2-fp/` (for `list` / `delete`) | gone at reboot |
| `/run/systemd/system/fprintd.service.d/90-duo2-fp-debug.conf` (`G_MESSAGES_DEBUG=libfprint-fpc_duo2`: the engine's command log in fprintd's journal; no fingerprint data) | gone at reboot |
| `qcom_scm.qseecom_trace` and `fpc1020_tee.rpmb_trace` set to 1 (every QSEECOM call and RPMB request's shape in the kernel log, no secret) | gone at reboot |

pam_fprintd is in no PAM stack (`grep -r fprint /etc/pam.d` finds nothing). The finger-less checks
of that day: fprintd lists the device ("Surface Duo 2 fingerprint reader (FPC1020, match in
TrustZone)", press, 13 stages = 12 + fprintd's duplicate check), `ListEnrolledFingers` says
`NoEnrolledPrints`, Settings > Fingerprint shows the reader on the phone, `Claim` loads the TA (0.7
s), `EnrollStart` arms the sensor (fprintd's duplicate check: finger-up, then finger-down armed),
`EnrollStop` cancels it at once (`enroll-failed`, -ECANCELED in the log), `Release` unloads the TA;
nothing enrolled, gatekeeper's files untouched. With no finger, the finger-up check before a
touch takes ~145 ms (its interrupt is up at once), so the 300 ms "lift your finger" bound never
fires falsely.

After the store fix (late evening, the same try boot, `+duo2.2`), finger-less: `db-check` with no
database stored the empty one (`templates.db`, 89 bytes, 0600) and pushed it back (0 fingers),
twice; `delete` of an id the database does not hold: 11/9 FPC -1, "nothing to delete", exit 0;
fprintd: `num-enroll-stages` 25 before and after `Claim`, `ListEnrolledFingers` `NoEnrolledPrints`,
`Claim` (0.8 s: the 89-byte database pushed in, 11/19 and 11/10 status 0), `EnrollStart` (the
duplicate check armed), `EnrollStop` (`enroll-failed`), `Release`; the Settings unit tests on the
phone's installed page (11, OK).

## Rules this component keeps

- The TA, the HAL and every other vendor file stay off git and off the image: they are read from
  the phone's own partitions at run time, read-only. No vendor bytes or disassembly in git.
- keymaster64 gets `KEYMASTER_GET_AUTH_TOKEN_KEY` for the fingerprint TA and, since the owner's
  decision of 2026-12-16, gatekeeper's enroll / verify / delete_user for the one uid `0x4f440001`
  only. Never delete-all-users, never uid 0, no other keymaster command.
- The RPMB listener (in the kernel, during every keymaster64 request: the auth-token key and
  gatekeeper; none is sent without it) passes TrustZone's own frames
  only (no key programming, no write-protect configuration). No secure-file-system path is served. The file service, the template database
  and gatekeeper's secret and handle live only inside the root-only state directory.
- Fingerprint data (images, templates) never leaves the phone and is never logged: only yes/no, a
  host-side finger id and sizes. `/var/lib/duo2-fingerprint` (the template database, fprintd's
  records, gatekeeper's secret and handle) is left out of `duo2-backup` and of every snapshot, and
  a snapshot restore never writes it (`maint/duo2maint/snapshot.py` `NOT_SAVED`).

## Files

- `scripts/qtee-probe/` (`fpprobe`): `info`, `lookup`, `buildinfo`, `authkey` (as root).
- `fpc_tee.{c,h}` (the reusable engine), `gatekeeper.{c,h}`, `duo2-fingerprintd.c` (the CLI),
  built by `build.sh`.
- `libfprint/`: `fpc_duo2.c` (the driver), `meson.diff`, `fprintd-duo2.conf` (fprintd's drop-in),
  `build-debs.sh` + `Dockerfile` (OpenDuo's libfprint packages).
- `50-duo2-fprintd.rules`: the polkit rule (above).
- `install-files.sh`: the package's installer (`openduo-fingerprint-surface-duo2`: the CLI, the
  rule; it removes the bring-up's apt pin).
