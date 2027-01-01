# duo2-touchd

The Surface Duo 2's touch daemon: Microsoft's heat processor
(`libsurfacetouch_c1.so`, from the phone's own stock vendor image) turns the
digitizer's heat frames into contacts, and `duo2-touchd` feeds them to two
uinput touchscreens, one per panel. From luma-duo2 (none24smu, Apache-2.0),
modified for duo2-os; how it works and the history: docs/hardware/touch.md.

- `duo2-touchd.cpp`, `digitizer_power.h`, `pen_rules.h`, `inkfeel.h`, `liblog-stderr.c`: built with the
  Android NDK by `scripts/build-touch-runtime.sh`, installed by
  `scripts/install-touch-runtime.sh` (the stock runtime they run with is
  assembled from the phone's own images and never committed;
  `--daemon out/duo2-touchd` puts only a new daemon into the phone's).
- Two modes (`--mode`, else `/etc/duo2/touch-mode`, else split):
  `stitched` drives the library exactly as the stock
  `vendor.surface.touchpen@1.3-service` does (stitching on at start, every
  library message to the firmware as a SET_FEATURE, the lit panels / hinge
  angle / orientation / handedness from duo-posed's `/run/duo-posed/touch`);
  `split` is the bring-up sequence and the last-resort fallback: a stitched
  daemon that gets the digitizer's single-point report (0x40, not in heat
  mode) exits and is restarted stitched (a re-initialisation, logged in
  `/run/duo2-touchd.reinit`); only after 3 of those within 10 minutes does it
  write `/run/duo2-touchd.fallback`, and restarted it runs split. (Heuristics
  on heat frames without contacts were dropped on 2026-11-07: a hand near the
  glass tripped them half an hour into a working stitched run.)
  A finger that slides over the hinge stays one contact of the library's; the
  daemon moves it to the other touchscreen once it is 1 mm onto its glass
  (`pen::crosses`): a new touch there, then the lift on the one it left.
- The pen (`pen_rules.h`, host-tested): the library's pen reports
  (`SendPenReports`, the stock service's `InputEvdev::PenReports` layout)
  become one tablet device per panel, "Surface Duo 2 Pen Left/Right"
  (pressure, tilt, the eraser end, the barrel button, hover), mapped and
  calibrated as the panel's contacts. The library makes the pen out of the
  heat collections' own reports (no enable call; the stock HAL sends the
  firmware nothing pen-specific but the Bluetooth pairing of the top button,
  "AutoBond"), so the tip, the eraser and the barrel need no pairing (the top
  button does: duo2-pend pairs it through AutoBond, below; by hand, Duo
  Settings > Pen, only where that cannot work; duo-wc's `penbutton.rs`). libinput
  takes a pen's contact from the pressure (by default above 5 % of the range):
  the tip goes out as at least `pen::kTipPressureMin` (3), a hover as 0, and
  the quirk `rootfs/overlay/usr/share/libinput/90-duo2-pen.quirks`
  (`AttrPressureRange=2:1`, `AttrTabletSmoothing=0`) makes libinput's tip the
  library's tip bit. libinput also takes a pen out of proximity after 50 ms
  without a frame (until it has once seen the pen really leave; no quirk turns
  that off), and a hovering pen is often that quiet: the library repeats its
  last report when it has no new position, and the kernel drops a frame with
  no changed value. So every frame ends with `MSC_TIMESTAMP` (libinput ignores
  it, but a repeated report is still a frame), and a pen in range whose device
  got nothing for `pen::kKeepAliveMs` (30) gets a timestamp-only frame; no
  position is repeated or made up. The pen leaves when the library says so, or
  after 300 ms without a report. Every 30 s, while the pen is in range, the
  journal has the library's output per mode (hover / tip): reports, repeats,
  heat frames, the gaps between new positions, the keep-alive frames.
  Palm rejection: while the pen is in range (and 300 ms
  after) new contacts are held back, and contacts already down become palms
  (MT_TOOL_PALM, which libinput cancels), on both panels, only on the pen's,
  or off: `palm_rejection = both|panel|off` in `/etc/duo2/pen.conf` (Duo
  Settings > Pen; read again when it changes), `palm both|panel|off` on the
  FIFO, `--no-palm-rejection`. The journal says the first pen report of a run,
  the first time the pen comes into range, and the first few of the reports
  only a pen makes that the library is not given (the firmware's own pen
  report 0x01, the pen id 0x22, the pen tail 0x58, AutoBond's "pen in range"
  0x6e, without its id and address).
- The writing feel (`inkfeel.h`, host-tested): while `writing_feel` in
  `/etc/duo2/pen.conf` is not off, the pen feedback the library sends to the
  digitizer goes out twice a pen cycle (the Surface Pro 8's window mask 0x500
  in place of 0x40) and says "inking" while the tip is down; the pen then
  plays the waveform duo2-pend armed in it (docs/hardware/touch.md). Stitched
  mode only. The library's offsets are checked against its instructions at
  the start: another build logs one line and leaves the feel off. `status` on
  the FIFO says whether it is on, and every 30 s of writing the journal how
  many feedbacks said "inking". To check a library file on the host:
  `g++ -std=gnu++17 -o /tmp/test_inkfeel touch/tests/test_inkfeel.cpp &&
  /tmp/test_inkfeel <libsurfacetouch_c1.so>`.
- AutoBond's host state (`autobond.h`, host-tested): as the stock touch-pen
  HAL, the digitizer is told feature 0x70 = 01 (AutoBond on), feature 0x56 =
  the host's LE address (LSB first) and type, output 0x38 = bit 0 the pen's
  Bluetooth link, bit 1 Bluetooth on; from duo2-pend's
  `/run/duo2-pen/autobond` (rootfs/overlay/usr/local/sbin/duo2-pend: the
  pen's Bluetooth side), again after every power-on or reset of the
  digitizer and whenever the file changes (stitched mode; the split mode
  keeps its own 0x38). Nothing is sent without a host line. While the screen
  is dark or locked duo2-pend's host is all ones, AutoBond off (stock's
  SCREEN_OFF), which goes out as 0x56 alone; the next unlock sends 0x70 and
  the address again.
- AutoBond pairing (`penlink.h`, host-tested; duo2-pend's "AutoBond
  pairing"): the pen's top button pairs with no user action, as on stock
  Android. Each "pen in range" report (0x6e: the pen's id, the info bits)
  that comes while the digitizer has AutoBond on with a host (not in the
  second after an unlock before duo2-touchd has read the new host: the
  firmware's "not paired" then is about the all-ones host) goes to
  duo2-pend over its root-only SOCK_SEQPACKET socket
  (`/run/duo2-pen/touchd`, 0600, connected again every 2 s), which pairs the
  pen when the stock rules say so. Its one request back is output report
  0x6f (the pen's id and address, the pairing's Temporary Key), which
  duo2-touchd writes as it is, only while the digitizer is on in the
  stitched mode with AutoBond on and a host, answers with 0 or an errno, and
  wipes; no other report reaches the digitizer this way, and the key is
  never logged. duo2-pend derives the pen's static address from its id with
  the stock HAL's keyed SHA-1 (the key comes from the phone's own vendor
  image: `duo2-stock-import --pen-key`, `/var/lib/duo2-pen/autobond.key`,
  root's, 0600), its per-host address (static XOR the host address, the top
  bits 11), and pairs it with LE legacy pairing and a random out-of-band TK
  (mgmt Add Remote OOB Data + Pair Device; it needs kernel patch 0184,
  probed at the start: without it, or without the key, nothing is paired).
  The rules (the stock TouchPenService's): one that says it is not paired
  lost the bond: ours is dropped and the next approach pairs; an unknown pen
  is paired (10 s, then cancelled; a failure waits 30 s); a pen paired here
  is left alone while its link is up.
  **The pen comes back by itself** (LE privacy, 2026-12-22, as Android does
  it): the pen reconnects when it is picked up, from a private address of its
  own to one it makes from the host's identity key (IRK), so it needs that
  key, and the kernel offers it at a pairing only with LE privacy on.
  `duo2-bt-conf` (bluetooth.service's drop-in `20-duo2-privacy.conf`) gives
  bluetoothd a copy of `/etc/bluetooth/main.conf` with `Privacy = device`
  once duo2-pend has seen a pen (`/var/lib/duo2-pen/le-privacy`); a `Privacy`
  line of the user's own wins. It looks at each start whether the installed
  duo2-pend knows LE privacy (that path is in it): after a package rollback
  the older one would tell the pen the public address, so privacy is off then. bluetoothd keeps the phone's IRK in its
  storage (`identity`); it cannot make one on this kernel (no AF_ALG), so
  duo2-bt-conf does, once. Privacy can only change while the adapter is off, so at the first
  pen duo2-pend starts bluetoothd again, and only while no other Bluetooth
  device is connected (until then the pen is paired the old way) and when
  bluetoothd was not started with a `Privacy` setting already
  (`/run/duo2-bt/main.conf`): so once, not at every boot with `Privacy = off`.
  An LE device paired before that knows only the phone's public address and
  does not answer its private one (a mouse, 2026-12-22: every connection
  ended 0x3e): it has to be forgotten and paired once more.
  With privacy on the host in 0x56 is the controller's current private
  address, type random, and the pen's AutoBond address comes from it.
  duo2-pend reads it from the HCI monitor channel, with a socket filter that
  lets only LE Set Random Address and Reset through (no traffic, no keys),
  so its unit starts before bluetoothd (`Type=notify`); when the monitor cannot
  be opened, privacy is not turned on and no address is asked for. The kernel replaces
  an address older than 15 min only when a scan starts, which a pairing's own
  scan would do after the pen was told the old one: so a pairing first makes
  the kernel replace an expired one (a made-up device on its list for a
  moment), waits until the digitizer has been told, and never starts in an
  address's last 12 s. The pen goes into the controller's resolving list with
  both keys, in device privacy mode.
  A pen with our key (`irk` in autobond.json) that comes into range with its
  link down gets 4 s to connect. It is paired anew (`AB_REPAIR`: the bond
  removed through bluetoothd, paired while the pen is near) only when it says
  it is not paired with this host (Android paired it after a dual boot) or
  did not connect at two approaches in a row (one during a scan does not
  count). The bond is removed only when a pairing can follow at once (the
  host's private address known and lasting). A bond made without our key is
  made anew once, silently, at the next approach.
  A link of a pen paired here that fails its authentication also
  drops our bond (at most every 5 minutes, and only while the screen is lit
  and unlocked: any device that connects from the pen's address and refuses
  the key can do that, and the next unlocked approach pairs the pen again).
  Nothing at all happens (no pairing, no re-pairing, no bond dropped) unless
  the screen is lit and unlocked (duo-wc's state events), Bluetooth on, not
  discovering, the kernel takes the TK, and the pen says it can AutoBond
  (info bit 2; the Slim Pen 2 reports 0x07). A bond being removed holds back
  any new pairing of the same pen until bluetoothd has it gone. Only the
  pen's key counts (New Long Term Key for its AutoBond address), and only an
  authenticated one: a device at that address that pairs without the TK
  (Just Works) fails the attempt and is removed. At its start duo2-pend asks
  the kernel which links are up (mgmt Get Connections), so a restart (an
  upgrade) does not take a connected pen for a lost one. The adapter is
  bondable only during the attempt (a switch someone else made meanwhile is
  kept); after a success the pen is trusted and an older manual bond of it
  removed, and a pen paired here for the first time (since duo2-pend
  started, or since it was removed in Settings) gets a "Pen paired"
  notification (its re-pairings are silent; duo2-pend's sandbox hides
  /home and /root, `ProtectHome=tmpfs`, and binds /run/user back read-only
  for the session bus).
  Tested on the phone (2026-12-22): paired in 1.0 s, the pen takes our key;
  back on pick-up after 4 s and after ~4 min of sleep across a reboot, with
  the screen dark, and off the Pen Cover; after a round in Android (paired
  and used there) it had to be held to the unlocked screen once, and
  connected 0.1 s later on the old bond, not paired anew. A mouse
  paired with privacy on came back by itself after two reboots.
  **Waking with the button needs a known posture.** The posture sensor reports
  on change; every logged start of duo-posed on an open phone (39) got its
  posture at once. Should it ever stay silent there, the button does not wake
  the screen until the phone is folded or opened once (the power key does):
  duo-posed does not take "open" from the hinge angle, as it is not measured
  that a closed phone's never says so at a start.
  The TK is wiped where duo2-pend holds it in a mutable buffer, as soon as
  the attempt ends; the copies Python makes on the way to the kernel and
  duo2-touchd are not (a best effort). When the mgmt socket fails while an
  attempt ends, the rest of its cleanup (the TK out of the kernel's list,
  bondable off again) is done on the next socket. The pens paired so: `/var/lib/duo2-pen/autobond.json` (0600; an
  entry that is not as duo2-pend writes it is ignored);
  removing the pen in Settings forgets it there too (the next approach pairs
  it again). `/run/duo2-pen/autobond-justworks` (root's) makes the next
  attempt a Just Works pairing without the TK, for diagnosis only (with
  bluetoothd stopped: it would refuse the kernel's confirmation).
- System sleep (`digitizer_power.h`): powered while the system slept, the
  digitizer drew ~95 mA of the ~150 mA sleep floor and reset itself (a restart
  of the daemon after every wake). The system-sleep hook
  (`rootfs/overlay/usr/lib/systemd/system-sleep/duo2-touchd`) sends SIGURG
  before a suspend and waits (at most 3 s) until `/run/duo2-touchd.digitizer`
  says `off`: the contacts lifted, hidraw closed, the digitizer powered down by
  spi-hid. After the resume it sends SIGWINCH: hidraw is opened again (after
  at least 1 s off), and at `ready` the library gets OnDeviceReset (the split
  mode sets the heat mode by hand too), as the stock HAL does at screen-on;
  the touch devices, the library and the pose stay. Anything unexpected on
  the way back (no `ready` in 3 s, another device, no message from
  OnDeviceReset in the stitched mode, the single-point report before the
  first heat frame) is the clean restart (exit 75), not counted as a stitched
  failure. While the system is awake the digitizer stays on, dark panels too
  (a touch wakes them). Host tests: `touch/tests/run.sh` (the power state
  machine, the pen rules, the sleep hook).
- The contact log (`log on`, `--log-contacts`: every touch's position in the
  journal, for calibration) works only in Developer mode with its own switch
  on, Settings > Developer > **Log touch positions** (`devgate.h`,
  host-tested): the positions of the lock screen's keys would give the PIN
  away. The switch is `/run/duo-devmode/touch-log` (root's, made by
  `sudo duo-devmode touchlog on`, which asks the user first; gone after a
  reboot). The daemon checks Developer mode and the switch when the log is
  asked for and every 2 s while it logs, and stops as soon as either is off.
- Control FIFO `/run/duo2-touchd.ctl`: `log on|off`, `status`, `tap l|r FX FY`,
  `lift`, `pen l|r FX FY [PRESSURE [FLAGS]]`, `pen out`, `penstroke l|r` (a
  scripted pen stroke: hover, tip, barrel, eraser), `palm both|panel|off`, `suspend` /
  `resume` (what the sleep hook's signals do, without a suspend; `suspend`
  alone comes back by itself after 20 s awake), and in the stitched mode
  `display both|left|right`, `hinge DEG`, `rotation DEG`, `hand left|right`,
  `fallback`.
- `tools/pen-test.py` (Duo Settings > Pen > Pen test): a GTK 4 canvas that
  draws with the pen and shows live what an app gets (tool, hover or touch,
  a pressure bar, the tilt in degrees while the tip touches: GTK gives it
  as -1..1 of -90..90 degrees, and the library reports none while hovering;
  the side button, the pen device), and counts the
  fingers that reach it while the pen is near (the palm check); every event
  is printed on stdout too.
- `tools/pen-fw.py`: the Slim Pen 2's firmware over Bluetooth (Microsoft's
  CFU on the pen's own BLE HID): `find`, `version` (read-only, compared with
  a firmware folder), `update` (a dry run; `--go` updates, only with the
  owner's GO, after its checks: charger, pen battery, no other Bluetooth
  device, a known Microsoft file set), `inspect` and `verify-cat` (a Windows
  driver catalog's signature and members, on the host). Why and how: docs/hardware/touch.md.
- `tools/touch-edge-targets.py`, `tools/touch-edge-fit.py`: edge and corner
  targets and the fit for `/etc/duo2/touch-calibration` (per geometry:
  `left/right` split, `stitched-left/right`, `single-left/right`).
