# Changelog

All notable changes to OpenDuo are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/) (0.x until 1.0). The version lives in
the `VERSION` file at the repository root; a build is identified by its UTC date
and git short hash, for example `20261116.71fc19a`.

## [Unreleased]

Development state: `0.1.0-dev`. The first public release will be 0.1.0.

### Added
- Settings > Battery: "Limit charging to 90 %" (the firmware's charge hold) and
  "Charge the connected device" (USB-C reverse charging, shown while a USB PD
  partner is connected; it ends when the cable is pulled).

- The Surface pen reconnects by itself when it is picked up, as on Android.
  After using it in Android, hold it to OpenDuo's unlocked screen once.
  For that the phone uses Bluetooth LE privacy once a pen has been near its
  screen (`Privacy = off` in `/etc/bluetooth/main.conf` keeps it off).
  **Other Bluetooth LE devices paired before that (keyboards, mice) stop
  connecting: forget them in Settings > Bluetooth and pair them once more.**
  Classic Bluetooth (headphones) is not affected.
- The pen's writing feel (Settings > Pen > Feel, Ink by default) is now the
  Surface Slim Pen 2's own: it vibrates while it writes, as on a Surface Pro,
  as ink, pencil, marker, chisel marker or brush. It needs a Slim Pen 2 that was
  paired by holding it to the unlocked screen.
- The USB input current limit can be set from Linux (`input_current_limit` of the
  USB supply, root only). On a computer's USB port the charger otherwise stays at
  its lowest limit and a phone in use drains; nothing sets it by itself yet.
- The pen's top button wakes a dark screen while the phone itself is awake (once
  the phone has gone to sleep, Bluetooth is off for the pen and a press does
  nothing). It opens nothing while locked, and does nothing on a closed phone
  or while the phone cannot tell whether it is closed.

- Settings > External display: the size, the resolution, a free edge for a TV that cuts off the edges,
  and where the display stands. Text on a TV is larger by itself. A desktop without a mouse gets the
  phone as its keyboard and touchpad. Not tested with a display yet.
- Laptop mode: a window dragged to a side edge takes half the display, to the top all of it, with the
  place shown first; three fingers on the touchpad open the overview (up) or change windows (sideways);
  whole arrow keys, PgUp and PgDn, a wider touchpad; turning it on and off is one movement.
- Settings > Appearance: **Text size** (normal, large, larger; the shell, Settings, GNOME and Android
  apps) and **Less motion** (nothing slides or flies, windows are in their place at once).
- The gestures are shown once, at the first start, on a card with a small picture each; doing one goes
  on to the next. Again any time: Settings > Appearance > Show the gestures.
- App pairs: hold an app, "Pair with another app", pick the second one: one icon on the home screen
  (or in the dock) that opens both, one on each display.
- Undo: a closed notification (or all of them) and an icon taken off the home screen or the dock
  come back with the Undo button that shows for five seconds.
- Screenshots and screen recordings from the quick menu (behind "More"); a screenshot also by
  pressing the power key and volume down together. A window that lies over both displays is
  pictured whole. A recording (H.264 by the video core, with the phone's own sound) asks which
  display; its length stands in the status bar, and a tap there ends it, as does the screen
  going off. Files: Pictures/Screenshots and Videos/Screen recordings.
- Media controls: what plays (any player that speaks MPRIS, the browsers included) has a card
  in the quick menu with its cover, title and buttons, and one on the lock screen.
- Settings > Appearance: five palettes (green, blue, amber, burgundy, grey), the shape of
  the app icons (circle, square, squircle, rounded square, none) and the dock's mode (the
  same on both displays, separate, one long dock over both, or on the left or right one only). They apply at once.
- The home screen's second card shows the next event of the calendars (the battery while
  there is none). Plain black is a wallpaper of its own.
- Light, dark or automatic (Settings > Appearance > Style) now holds for the whole surface: the bars,
  the home screen, the dock, the menus, the app grid, the lock screen, the overview and laptop
  mode's keys, in every palette. Only the closed phone's clock stays black.
- An app tapped in the dock opens on the display that was tapped, also when it is already open on
  the other one. With one long dock it takes the free display, or the one it was on last.
  Settings > Appearance > Dock > Apps open on changes it.
- The quick menu has a volume slider and a Lock button.
- Settings > Appearance has the top bar: one long bar over both displays (the clock and the
  notifications on the left, the status icons on the right), everything on both, or a bar on one
  display only. A display used alone always shows everything. One long bar is the default.
- A new overview: on each display the app in use stands large, the others small below it, with
  their names and buttons above the pictures and "Close all" under them. An app across both displays
  or a split is one card. Everything moves with springs, and a card can be caught on its way.
- "Full screen" in the menu of a held app, for any app: its display without the bar. A swipe down from
  the top or the same menu leaves it.
- Any app can be a small window over the others ("Open as a small window" when holding its icon, or
  carried up to the field at the top of the display):
  moved by its bar, also across the hinge, resized by its corner, tucked away at a side edge, back to
  the whole display by its button or a double tap. The overview's cards have a button for it too. Apps that need more width are shown scaled down.
- The on-screen keyboard no longer flashes and goes when a text field is tapped again, and it comes
  up over the dock instead of pushing it.
- A sign goes with a swipe up: an arrow, and once the finger stops the overview's. Letting go there
  opens it, also when every app is a small window.
- A finger that slides over the hinge is followed on the other display: a window, a small window or an
  overview card goes along with it without lifting the finger.
- A swipe up from the bottom, slow or quick, brings the dock first and leaves the app where it is; only
  further up does the app come along. Letting go before that keeps the dock out, a longer swipe is home.
- Only one quick menu is open at a time: pulling it down on one display closes the other's.
- The home screen's clock and cards are on the left display only: the right one has room for 20
  icons on its first page.
- The top bar has no Apps button over the app grid itself, and no Windows button (a swipe up
  held still opens the overview) unless the edge swipes are off.
- Holding an app opens its menu, the same in the dock, on the home screen, in the app grid
  and on a desk's taskbar: its open windows with a close button each, New window, Open on the
  other display or across both, the app's own actions, Pin or Unpin, Close all. It comes up
  while the finger is still down.

- Carrying a window: a short, light vibration when it reaches a place where it can be put
  down (not with the vibration switched off).
- A slim bar at the bottom of each panel shows where to swipe up. Swiped along,
  it goes to the app used before or after; tapped twice, it puts the app on both
  panels or back on one. `gesture_handle = off` in `duo-wc.conf` hides it.
- A swipe up can send the app to the other panel: flick it sideways or let go at
  the hinge. An app there changes places with it.

### Changed
- The quick menu closes by a swipe up anywhere on it, not only on its handle: it follows
  the finger, keeps its speed and can be caught on its way. A list that can still scroll
  scrolls first. The app grid closes the same way downwards from the top of its list.
- A finger that goes up or down over the brightness or volume slider no longer changes it.
- The app grid is drawn once ahead, unseen, so that its first opening has less left to do;
  a sheet that opens shows itself one frame earlier (not measured on the phone yet).
- The swipe up from the bottom edge that opens the app grid also closes it (so does a
  short one, without showing the dock); a desk's app menu closes the same way.
- Holding an app in the dock no longer pins or unpins it at once: that is in its menu.
  Holding an icon on the home screen opens the menu too; moving on carries the icon.
- Settings has the new look too: the palette's colours, the pages in groups with a line on
  what each holds, and a search. The Battery page opens before its list of apps is filled.
- The lock screen, the SIM PIN dialog and laptop mode's key labels follow the palette; the
  lock screen's text has a dark outline, for light wallpapers.
- The shell has a new look: one palette everywhere, a large clock, app icons on plates, a
  wide dock, a quick menu with four wide tiles, the seldom used ones behind "More" and the
  notifications right below. The menu follows the finger that pulls the status bar down.
  The home layout, the dock's apps and the wallpaper stay as they were.
- The quick menu and the app grid open and close as one moving sheet: nothing is built,
  read or restyled in the call that opens or closes them.
- Settings > Wi-Fi and Bluetooth keep their lists still while a search runs: a row is made
  again only when what it shows changed (they were all rebuilt up to four times a second).
- The shell draws a surface only when what it shows changed, asks WiFi's state without
  waiting for the answer, and builds the quick menu and the app grid before their first
  opening. Opening the quick menu no longer builds the whole notification list again.
- Settings > Sound, Display and Date & time no longer hold the window while the sound
  server, the brightness or the clock service answers (the volume slider stuttered).
- Settings, the shell and the lock screen start sooner: their Python modules are
  installed compiled instead of being compiled at every start.
- Settings opens sooner: it builds a page when it is opened, not all of them at the start.
- An app that is carried has rounded corners and a soft shadow, and where it
  would go is a quieter field. An app already there moves aside while you hold
  the other one over it.
- What the compositor draws (that field, the back arrow, the overview's frame,
  laptop mode's layout key) has the colour of the palette in Settings >
  Appearance and follows it at once.
- The app now follows the finger on a swipe up from the bottom edge, until it is
  let go: home, the overview, the dock or back into its place. A short but fast
  swipe goes home too.
- Services updated by Settings > Updates now restart right away, as on any
  Debian system. Phones installed from an image kept a file of the Docker base
  image (`/usr/sbin/policy-rc.d`) that forbade every start and restart until a
  reboot. The update replaces that exact file with OpenDuo's own (your own
  `policy-rc.d` is left alone), which still holds back what would interrupt you:
  the display's seat service, D-Bus, the modem's services, WiFi, Bluetooth, the
  sensors, `nftables.service` and Android apps. Those take the new version at the next restart, and
  Updates asks for it. A service that a new package brings now starts at once.
- Settings > Pen says how the pen really pairs and connects; pairing by hand
  is offered only where the pen cannot pair by itself.
- A release image is refused when it holds any phone's Bluetooth pairings or
  identity key.

### Fixed
- A text size or switched-off animations set with another tool (GNOME Tweaks, gsettings) stay
  as they are until Settings > Appearance changes them.
- A picture an app names for its notification or its cover can no longer hold up the shell's
  icons or fill the memory: only real picture files of a sane size are drawn.
- A notification that pops up is as high as what it says: its buttons were cut off after a
  shorter one, and a long line ran off the display instead of wrapping.
- The home screen's page has one height at every width: names of two lines in a narrow cell
  and one in a wide one made GTK warn at every layout ("Trying to measure ... for height").
- Home screen: a finger that goes across the page no longer starts the app it
  began on.
- An app carried to a panel with the app grid open is no longer hidden behind
  the grid, neither while it is carried nor after it is let go. Not tested on a
  phone yet.
- The phone no longer hangs now and then while it starts: two sound drivers could
  wait for each other for ever, until the kernel restarted the phone.
- Sound from apps that ask for a short latency (512 samples or fewer) plays now: the
  speaker stood still, and a screen recorder that records the sound froze at Stop.
  Restart the phone after this update.
- Recordings of the screen no longer stand still at the first picture (about every
  third one did, in any app that records with GStreamer), and a recorder slower
  than the screen no longer keeps the portal busy and the log full.
- Cameras: the ultrawide camera offers its full size, not only 2320x1304, and
  controls set from GStreamer while the picture runs are no longer lost.
- Reading the DisplayPort test files in debugfs (`dp_test_*`) no longer crashes
  the kernel.
- A monitor's USB hub behind the USB-C port is no longer lost after a sleep.
  It had to be replugged before.
- Settings > Bluetooth and Settings > Pen say in plain words why a pairing or a
  connection failed and what to do (the device is not in pairing mode, not
  reachable, its pairing is lost...) instead of BlueZ's error text, and say
  nothing when you refused the pairing yourself.
- `duo2-update rollback` says to restart the phone afterwards.
- Settings > Pen says "pick the pen up and it connects by itself" only for a pen
  that does, also when several pens are paired.
- Bluetooth LE privacy is not turned on for the pen when the phone cannot learn
  its own private address (no HCI monitor): no pen could be paired then.
- After duo-posed was reloaded and found its sensors gone, the pen's button
  still trusted the last posture.
- The sensors (rotation, brightness, posture) are there about 6 seconds after
  a start instead of almost a minute: what the sensor DSP saves at every
  start is now accepted instead of refused. It is kept in memory only
  (`/run/hexagonrpcd-rw`), so every start begins with the phone's factory
  calibration.
- hexagonrpcd: a use after free, a read out of bounds and a wrong `fflush` that
  the sensor DSP could reach.
- The pointer of an X11 program (Xwayland) changes its shape again: it kept the
  first one, an arrow where a text or resize pointer belonged.
- The notifications of an available or finished update, and "Pen paired",
  never appeared: `busctl` took their timeout of -1 for an option.
- A newly paired Surface pen that BlueZ shows late is still marked trusted.
- An answered call has sound at once. `duo2-callaudio` could miss the answer
  and open the voice path only when the call ended.
- Seeking in hardware decoded video (VP9, H.264, HEVC, up to 4K) no longer hangs
  or crashes the video firmware in our tests with GStreamer and mpv.
- VP9 video no longer stops with an error now and then, most often after seeking:
  the video firmware refused good frames. In our stress test (runs of 40 seeks)
  0 of 40 runs ended in an error, before 18 of 40.
  A seek right to where a video changes its size still fails in GStreamer.
- Programs that open and close the video device all the time could crash the
  kernel while another one started to use it.
- The video decoder's driver can be unloaded and loaded again (it hung for good
  before), refuses a start it cannot serve yet, and sends the video firmware no
  leftover memory contents.
- Hardware video decoding: a seek after the end of a video no longer crashes the
  video firmware; when it does crash, its own reason is in the kernel log; and a
  possible deadlock is gone when the video core goes to
  sleep just as its firmware sends a message.
- The hardware video encoder no longer resets the phone at its first frame. The
  final kernel passed the whole short test list on one phone (H.264 and HEVC up
  to 4K). Not tested: a firmware crash in mid-stream or during system suspend,
  a camera as the source, long runs with the final version, other SoCs. Its
  device node stays root-only and nothing uses it yet. This changes the
  kernel's SMMU driver and adds a DMA device for the video core.
- Opening a video device right after a crash of the video firmware no longer
  starts the video core twice.
- Packages and images take a built part (duo-wc, duo2-touchd,
  duo2-fingerprintd, Nibfair, the sensor stack, lpac, 81voltd) only when it
  was built from the sources of the commit they are built from; a release
  build also needs the kernel build of its tree's commit. Files kept out of
  the public source (experiments, research tools) are kept out of the
  packages and images too.
- `duo2-charge-hold` read the kernel's `Long_Life` charge type as unsupported;
  status, on, off and the boot-time apply work again.
- The fingerprint identify path reports a hardware error when a stale session
  cannot be closed; Settings' PIN change takes an older, longer current PIN
  and the pad takes the focus back on a tap (hardware keyboard).
- duo-wc frees the textures of closed buffers also while every display is
  dark: a full-screen X11 program behind dark screens filled the memory.

### Hardware
- Mainline Linux 7.3 on the Surface Duo 2 (SM8350) with Debian 13 (trixie).
- Both panels at 90 Hz, GPU acceleration (Mesa freedreno/turnip), touch on both
  panels including stitched mode across the hinge.
- WiFi, Bluetooth, modem calls (VoLTE, or 2G fallback where the network has no
  VoLTE), SMS, mobile data, eSIM, GNSS location, speakers, microphones,
  haptics, cameras, hardware video decoding. Wake-on-WLAN is built but off by
  default and not tested yet.
- VoLTE: calls and SMS over LTE from every start. `81voltd`, the IMS data
  service the modem's IMS client asks for its connections, is enabled; it
  never refuses the emergency connection, so the modem chooses between an
  emergency call over LTE and 2G, as on Android (LTE where the network has no
  2G). Tested with one operator, also with 2G and 3G switched off; another
  operator's VoLTE depends on the modem's own carrier configuration.
- Mobile data and VoLTE also work on a phone whose stock Android left the
  modem's data on its other SIM slot: OpenDuo now ships its own build of
  ModemManager, which binds the data connections to the SIM in use. A phone
  already on OpenDuo gets both from Settings > Updates, which then asks for
  one restart.
- Sensors: accelerometers, hinge angle and posture, ambient light with automatic
  brightness, proximity, magnetometers (the screen off at the ear during calls
  is built, not yet tried in a real call).
- Deep sleep with timed autosleep, wake sources, battery health figures and
  temperature handling; Microsoft's "Long Life" charge hold exposed (where it
  stops charging is not measured yet).
- Boot splash on both panels, shown from the initramfs; a rescue boot entry.
- Fingerprint reader (fingerprint/README.md): the sensor in the power button
  works through the phone's own trusted application in TrustZone, which the
  stock import copies from the active slot's modem partition (never shipped;
  a phone imported earlier gets it with the update, and again after an
  Android update changes it). Settings > Fingerprint adds (a progress ring
  and Android's instructions), tests ("Reading..." the moment the finger
  lands, the result in about 0.2 s) and removes fingerprints; adding or
  removing one needs the PIN, checked by the system itself, not only by the
  page (no app can add a fingerprint). The PIN
  lock screen unlocks with a touch of the power button ("Touch the power
  button to unlock"); the PIN works at any time and is required after a
  restart, after 72 hours without it, and after 20 misses in a row (every 5
  misses lock the reader for 30 s; with the screen state unknown the lock
  screen offers no fingerprint). Removing the PIN removes every
  fingerprint, also when the reader does not work; fingerprints are never in
  backups or snapshots, so a restore cannot bring one back. sudo and login stay PIN
  or password only (`libpam-fprintd` cannot be installed beside it). New
  packages: `openduo-fingerprint-surface-duo2`, OpenDuo's `libfprint-2-2`
  (pinned; only OpenDuo's satisfies the dependency) with Debian's
  `fprintd`; the kernel brings the sensor's driver and boots with
  `efi=qcom_release_listeners` (added to an existing phone's boot entry by
  the kernel update). Dual boot: OpenDuo's gatekeeper record lives in RPMB
  under its own user id; Android's records are not touched.

### Compositor
- Own dual-screen Wayland compositor (Smithay): windows span or snap across the
  panels, laptop and desktop layouts, rotation, screen casting, idle inhibit,
  XWayland.

### Shell & Settings
- Touch-first home screen, app drawer, on-screen keyboard with word completion
  and Hungarian accents, lock screen with PIN.
- Settings: network, display, appearance (light/dark), battery, sound, mobile
  and eSIM, hotspot, Android apps, pen, security, developer options, and an
  About page with the OpenDuo version, build id and kernel.
- System updates and backups with snapshots; Settings > Updates checks daily,
  shows what's new, installs with a snapshot first (on the charger or at 50 %
  battery), can install at night (off by default), and offers a testing channel
  in developer mode.
- Settings > eSIM reads the operator's activation code from its QR code: with
  the camera (the ultra-wide first, a live view) or from a picture such as a
  screenshot; typing it stays as the third way. Factory test profiles are
  marked as such, a download shows its progress, and a finished download
  offers to switch to the new profile.
- Settings > SIM card chooses the SIM in use: the SIM card in the tray or the
  eSIM. The modem takes calls, messages and data only on its first logical
  slot, so the chosen SIM is moved there (`duo2-sim use`); switching on an
  eSIM profile while the tray's SIM is in use offers the switch.

### Pen
- Surface Slim Pen 2 (the pen tested): pressure, tilt, eraser, the Bluetooth top
  button, scrolling, haptic feedback for apps, pen firmware update.
- Charging in the Pen Cover: on by default, the pen charges from the phone's
  battery from boot, also while the phone sleeps; the stock rule (paused below
  20 % battery unless the phone is charging) is applied while the phone is
  awake; Duo Settings > Pen switches it off. Arrives with the next kernel (its pen-charger output).
- The pen's top button pairs by itself (AutoBond, as on Android): bring the
  pen near the unlocked screen and it is paired in about a second, no
  Settings visit; the key it needs comes from the phone's own stock image
  at the next update. Needs the new kernel (LE legacy pairing with an
  out-of-band key). Known limit: after the pen has slept, bring it near the
  screen once before pressing the button (it is paired anew then); this also
  brings it back after Android used it. The top button now also works when
  Bluetooth has not read the pen's name yet. A pen paired this way for the
  first time (or again after it was removed in Settings) shows a "Pen paired"
  notification; nothing is paired, re-paired or dropped while the screen is
  dark or locked or Bluetooth is off.

### Apps
- Android apps through Waydroid, with clipboard, notifications and names.
- Video playback in the browser with hardware decoding.
- Pen-aware games and tools, for example Nibfair.

### Install
- A release image (root and ESP, built from OpenDuo's own packages, so updates
  work from the first start) and one script on a Linux computer,
  `scripts/install-openduo.sh`: it backs up every partition of the phone
  (checked), partitions, writes the images and the WOA UEFI (pinned downloads,
  checked), and never touches the modem's partitions or another phone.
- No vendor file in any image: `duo2-stock-import` reads the firmware, the touch
  runtime, the sensor calibration, the camera tables and the power profile from
  the phone's own stock partitions at the first start, then restarts once.
- Tried end to end on a phone put back to stock Android: the installer (about
  4 minutes from a computer), the first start with the firmware import, and
  the way back to Android ([docs/RESTORE.md](docs/RESTORE.md)).
- The installer numbers its steps, says how long each one usually takes and
  took, shows the progress of the big copies (percent, speed, time left), and
  explains "no permissions" from adb or fastboot on Linux; `udev-rules.sh`
  (next to it in the release) sets up the USB access once.
- WiFi works from the first start: the image enables `wpa_supplicant@wlan0`
  with an empty configuration that Settings > WiFi saves networks into.
- The first start's clock begins at the image's build date instead of a date
  months earlier, until the network sets it.
- Dual boot with Android: `install-openduo.sh --dual-boot` keeps a
  `userdata` for Android at the end (32 GiB by default, `--android-size`) and
  writes into `boot_a` / `boot_b` Android's own boot image with the WOA UEFI
  and a boot menu added. After the bootloader's warning the menu offers
  OpenDuo, Android and Android recovery; Volume Up / Down choose, Power
  starts, OpenDuo after a 3 s countdown (`--menu-default`, `--menu-timeout`).
  `--reinstall --dual-boot` converts a phone with OpenDuo alone (erasing
  OpenDuo); on a phone with both it is meant to write OpenDuo again and keep
  Android (not tested). `--update-boot` writes only a new dual-boot image
  into `boot_a` / `boot_b` (about 60 MB) and refuses to undo an Android
  system update (`--android-boot`). The backup's partition tables stay the
  phone's before OpenDuo; each run saves today's beside them. Tested on a
  Surface Duo 2: a phone with OpenDuo alone converted with `--reinstall
  --dual-boot`, the menu from RAM and written with `--update-boot`, every
  entry, the countdown, Power at once, the 60 s wait, restarts from both
  systems, a forced power-off, Android's factory reset and first start (the
  IMEI, an eSIM profile), the bootloader's own keys at the Microsoft logo.
  Not tested: the install from stock Android, `--reinstall --dual-boot` on a
  phone that already has both, `--menu-default android`, other
  `--menu-timeout` values, `--android-size`, `--android-boot`, Android
  system updates, charging while off, the ways back
  ([docs/RESTORE.md](docs/RESTORE.md)); details in
  [docs/hardware/dual-boot.md](docs/hardware/dual-boot.md).

### Security
- The video decoder's driver checks what an app asks of it: sizes, buffers that
  became too small, another codec on an open device, a file closed while the
  firmware still answers, a queue stopped in the middle of a stream (kernel patches
  `0216`-`0251`). Unusual calls could crash the video firmware for all apps and make
  the hardware access memory outside the buffers. A firmware that hangs is restarted.
  Not released yet: all tests passed on a phone (`7.3.4-duo2-g96c0daeb0`), with one known
  limit in VP9 that the driver had before (docs/hardware/video.md).
- The same for the video encoder's driver (kernel patches `0254`-`0272`): sizes, offsets and
  buffers are checked, controls that crashed the firmware (B frames) or could (long-term
  references) are gone. It keeps the bit rate it is asked for: a recording of the camera was
  nearly four times too large. Apps can use the hardware encoder now
  (docs/hardware/video.md).
- A VP9 video that changes its size without a key frame no longer crashes the video
  firmware (`0246`).
- Firewall closed by default; SSH only in developer mode, key login only.
- Optional encryption of user data tied to the PIN (fscrypt, direct boot,
  recovery key).
- Bug reports with personal identifiers masked.

### Fixed
- Every boot printed clock warnings for both panels' display PLLs and marked
  the kernel as tainted; the clock core no longer switches off a clock it
  could not switch on. The panels worked before and work the same.
- The PMIC's small battery-backed memories (SDAM) can now be read and written
  in full through their device files; the upper half was refused before.
- Two touch-driver messages that looked like faults are gone: a kernel
  warning at every boot (an interrupt flag the touch driver does not need)
  and two errors after every wake from sleep (an empty first read, which is
  not a fault and is now ignored). Touch worked before and works the same.
- The phone no longer stays up without WiFi, or wedged, after a WLAN failure
  (duo2-crashguard, power/): after a kernel oops it restarts once the oops is
  in the journal; after a failed WLAN firmware restart it restarts two
  minutes later, when the panels are dark or after 15 minutes, never during
  a call or while an update installs (for at most 3 hours); at most three
  times in six hours and four in a day. The oops restart waits for a call to
  end for at most an hour. While the kernel is tainted by an oops, only the
  oops restart (SysRq) acts, and during a shutdown an oops resets the phone
  (panic_on_oops) instead of leaving the shutdown waiting.
  Optional (`wifi_loss` in /etc/duo2/crashguard.conf, at least 300 s): a
  restart after that long without working WiFi.
- WLAN firmware crashes no longer free memory mac80211 still uses (kernel
  patches 0166, 0167: a failed restart left oopses and a wedged phone), the
  next suspend after a failed restart no longer hangs the phone (0178), and
  the WLAN link runs without ASPM L0s, as on stock (0168), with a T_POWER_ON
  of 40 us instead of 0 (0173, 0174).
- The WLAN link's path to memory now holds a bandwidth vote, as on stock
  (kernel patches 0176, 0177): without one the WiFi chip's DMA stalled while
  the processors slept, its firmware crashed, and under WLAN load the secure
  side reset the phone every one to two hours. 16 h under that load without
  a link error, a firmware crash or a reset.
- A kernel update that loses the WiFi device fails its boot check (when a
  WiFi network is saved): the previous kernel boots again. A registered
  modem had let such a kernel pass. So does a kernel that oopses while it is
  being tried.
- Resets by the secure side (TrustZone) leave a trace: the kernel logs the
  PMIC's power-on and reset history at every boot (0169, 0170), a ramoops
  region survives such a warm reset (0172; not used on a boot whose kernel
  image landed on it, 0179), and duo2-crashguard keeps a heartbeat in it, so
  /var/lib/systemd/pstore/ shows the last seconds before the reset.
- Security: the session now starts at the lock screen when a PIN is set (it came
  up unlocked after a restart of the phone). The shell locks before the home
  screen shows, whatever lock_on_blank / lock_on_close are, and retries until
  duo-wc is locked; an encrypted home asks its PIN once per boot.
- A phone that froze right after an update could come back with OpenDuo's
  own scripts and services empty (no mobile network, no automatic sleep): the
  packages' installers wrote them without syncing. Every package and the
  updater now sync before the update counts as done. Settings > Updates also
  says plainly that it does not install while a test kernel runs.
- WiFi could stop working (connected, nothing getting through) or crash, and
  once a failed recovery wedged the whole phone: the link to the WiFi chip ran
  at PCIe Gen3, where it reported errors; it is held at Gen2 now, as the stock
  kernel does. A WiFi firmware that stops answering without crashing is now
  restarted by the driver (a few seconds without WiFi instead of hours).
- On a fresh install the sensors only logged what they would do: rotation,
  the poses, the peek screen, the hinge text and blanking a closed phone did
  nothing until Settings > Rotation & poses > "Use the sensors" was switched
  on. They are on from the start now; an update switches them on where the
  configuration was never changed.
- A closed phone goes dark also with "Automatic poses" off (it lights again
  when opened, in the pose it had), and also when it was already closed as
  the sensors started (the hinge angle decides while the posture sensor has
  said nothing yet: one night the panels of a closed phone stayed lit).
- Automatic sleep was held on every fresh install (a bring-up default), so
  the phone never slept, closed or not. It is on from the start; an update
  removes the hold the installer made and keeps one switched off by the user.
- The first start's firmware import refused a phone whose copy of the sensor
  configuration beside its registry was older than the registry itself (the
  sensors step failed, so no touch, WiFi or sensors). It now checks what the
  sensor DSP reads: the registry's version against the vendor configuration's
  (issue #1).
- An eSIM download that failed said only lpac's internal step name (for
  example `es9p_initiate_authentication`); it now says what went wrong (no
  internet, what the operator's server answered, a confirmation code missing)
  with the step under it, logs the steps (`journalctl -t duo2-esim`, no
  identifiers), and a download counts as done only when the chip lists the
  new profile.
- The eSIM page started two lpac processes at once, and one of them could
  crash; lpac now runs one at a time.
- `duo2-sim primary 2` could never make the eSIM the SIM in use: the modem
  opens the primary subscription only on its first logical slot, and the
  request on the second one was refused. It now moves the slot there.
- A network saved in Settings > WiFi no longer leaves wpa_supplicant's
  configuration, with the network's key, readable by every user.
- The image no longer carries the D-Bus machine id made during its build
  (the same on every phone): D-Bus reads the phone's own, made at its first
  start.
- The lock screen's keypad digits sit in the middle of their circles.
- A new kernel's health check read the compositor and touch as failed while
  they ran, so every packaged kernel went back to the previous one.
- An update no longer stops Android apps from starting on a phone whose
  Waydroid was patched by an earlier version of OpenDuo's patch.
- An Android app on one panel is fitted into its window again after the phone
  is turned and after it leaves a span or full screen; it used to come up cut
  off (not tested on the phone yet).
- Starting an Android app while Android is not running shows "Starting
  Android apps..." on that panel, and its window opens there even when it
  takes Android ~20 s to start (not tested on the phone yet).
- USB data to a computer works again (networking, the serial console), also
  after the cable is unplugged and plugged in again: the USB controller follows
  the role the USB-C port reports and starts afresh on every attach. USB
  tethering is not tested yet.
- The video decoder no longer stays stuck until the next restart after its
  firmware crashes: the kernel restarts the firmware. A video the decoder
  cannot play no longer leaves a kernel warning behind.

### Tooling
- Image build from the repository (`scripts/build-images.sh`), kernel and
  initrd try-boot with automatic fallback, install scripts for a running phone.
- Test suites for the shell, settings, maintenance and devmode components.
- One version source (`VERSION`) stamped into `/etc/os-release`, Settings >
  About, bug reports and the packages' versions.
- `scripts/duo2-dualboot-image` makes a dual-boot image from a boot image
  and the pinned WOA UEFI FD (the WOA Project's kernel patcher ported to
  Python, MIT; `--select hinge` rebuilds the WOA Project's own image byte for
  byte, a check of the port), reads the active slot from a GPT, describes
  a boot image and says what a boot slot's start holds (`--kind`, for the
  installer). Its boot menu (`scripts/dualboot-menu/`) is freestanding C
  built with clang 18 into position-independent bytes kept in the tool,
  drawn into the bootloader's splash memory from pictures made at build time
  (`make-art.py`: OpenDuo's splash drawing and Cantarell text), and reads
  the keys through the SPMI PMIC arbiter; every failure starts the default.
  The bytes and the pictures are rebuilt and compared in CI, and the menu
  runs in an emulator (unicorn) against a model of the arbiter, a timer and
  a device tree, every frame checked pixel for pixel.
- Over-the-air updates without reflashing: a Debian package for every OpenDuo
  component, built reproducibly in containers; a signed apt repository with
  stable and testing suites, published by a release workflow; packaged kernels
  with their own boot entries, boot counting, health checks (compositor, touch,
  network) and automatic fallback to the previous kernel ([docs/UPDATES.md](docs/UPDATES.md)).
