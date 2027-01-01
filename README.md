# OpenDuo

OpenDuo is a Linux system for the **Microsoft Surface Duo 2** (Snapdragon 888,
SM8350, codename `zeta`): Debian 13 "trixie" (arm64) on a **mainline Linux
kernel** (7.3.4 plus the patches in [`kernel/patches`](kernel/patches/SERIES.md)),
with its own dual-screen Wayland compositor, a touch-first shell and a
Settings app made for the two panels and the hinge.

It replaces Android on the phone: Android's user data partition becomes
OpenDuo's root, and the stock system partitions stay, so Android can be put
back ([docs/RESTORE.md](docs/RESTORE.md)). Or it goes beside Android, and a
boot menu at every start chooses (partly tested on a Surface Duo 2:
[docs/INSTALL.md](docs/INSTALL.md), "Dual boot with Android"). It boots
through the [WOA Project](https://github.com/WOA-Project)'s UEFI for the
Surface Duo 2 and systemd-boot. There is no Android kernel and no Android
underneath.

> **Status: development preview (0.1.0-dev).** A release image and one script
> on a Linux computer install it ([docs/INSTALL.md](docs/INSTALL.md));
> the image carries no vendor file, the phone's own firmware is read from its
> stock partitions at the first start. Installing wipes the phone. Everything
> in the table below was tested on one phone, the maintainer's.

OpenDuo is not affiliated with, endorsed by or sponsored by Microsoft.
"Surface" and "Surface Duo" are trademarks of the Microsoft group of
companies; they are used here only to say which device OpenDuo runs on.

## Screenshots

Both panels side by side, the dark strip between them is the hinge; in laptop
mode the phone is turned, with the desk panel above the keyboard.

| | |
|---|---|
| ![Home screen on both panels](docs/images/01-home-both-panels.png) | ![The quick menu next to the home screen](docs/images/02-quick-menu.png) |
| Home screen on both panels | The quick menu (right) |
| ![The overview: the app in use large, the others small below it](docs/images/03-overview.png) | ![Small windows over other apps](docs/images/04-small-windows.png) |
| The overview: the app in use large, the others below it | Small windows over other apps, on both panels |
| ![The menu of a held app](docs/images/05-app-menu.png) | ![A map spanned over both panels](docs/images/06-app-spanned.png) |
| Holding an app opens its menu | One window over both panels (Chromium); map © OpenStreetMap contributors |
| ![The light style](docs/images/07-light.png) | ![Laptop mode: the desk above, the keyboard and touchpad below](docs/images/11-laptop-mode.png) |
| The light style; five colour palettes | Laptop mode: the upper panel a desk, the lower one a keyboard and touchpad |

## What it is made of

- **Kernel:** Linux 7.3.4 (stable) and 184 patches: the board's device tree,
  a driver for the two panels, WiFi, audio, voice calls, cameras, haptics,
  power management and sleep, the inline crypto engine. 104 of them are
  written to go upstream; the others are marked `BRING-UP:` or are other
  people's posted work ([kernel/patches/SERIES.md](kernel/patches/SERIES.md)).
- **Compositor:** [duo-wc](compositor/duo-wc/README.md), written for this
  phone in Rust on [Smithay](https://github.com/Smithay/smithay): one canvas
  over two panels, windows that snap to a panel or span the hinge, postures,
  rotation, laptop and desktop layouts, screen capture, XWayland.
- **Shell and Settings:** [duo-shell](shell/duo-shell/README.md) and
  [Duo Settings](shell/duo-settings/README.md) (Python, GTK 4, gtk4-layer-shell).
- **System services** for the hardware: touch and pen ([touch/](touch/README.md)),
  sensors and postures ([sensors/](sensors/)), sleep and charging
  ([power/](power/)), modem, calls and SMS ([telephony/](telephony/README.md)),
  hotspot ([hotspot/](hotspot/README.md)), firewall ([firewall/](firewall/README.md)),
  updates and snapshots ([maint/](maint/)), optional encryption
  ([homecrypt/](homecrypt/README.md)), developer mode ([devmode/](devmode/README.md)).
- **Android apps** through [Waydroid](https://waydro.id) ([android/](android/)).
- **Firmware comes from your own phone**, never from this repository or an
  image: the DSP, modem, WiFi, Bluetooth, GPU and video firmware, and
  Microsoft's touch heat-map library (closed source, not redistributable),
  which the touch daemon (adapted from [luma-duo2](https://github.com/none24smu/luma-duo2))
  loads. [`duo2-stock-import`](stock/README.md) reads them from the phone's
  own stock partitions at its first start; the host-side scripts in
  [`scripts/`](scripts/) do the same from Microsoft's recovery image.

## Hardware status

As of 2026-11-17 (dual boot: 2026-12-11), on the maintainer's phone.
**Works**: tested on the phone. **Partial**: some of it is tested, the notes
say what is not. **In progress**: being worked on, not usable yet. **Not
tested**: the code exists but has not been tried with real hardware. **No**:
not available.

| Part | Status | Notes |
|---|---|---|
| Both displays | Works | 1344x1892 AMOLED each, 90 Hz (60 Hz selectable), brightness, each panel on and off on its own; own panel driver |
| Touch | Works | Multi-touch on both panels, one surface across the hinge; uses Microsoft's heat-map library from your phone's image. The digitizer is powered off in sleep and is back about 0.5 s after a wake |
| Pen | Partial | Tested with a Surface Slim Pen 2: pressure, tilt, eraser, palm rejection, the top button over Bluetooth (it pairs by itself when the pen comes near the unlocked screen, AutoBond, as on Android, reconnects when picked up, and wakes a dark screen while the phone is awake), pen firmware update from Settings, the pen's own writing feel (vibration while writing). The pen charges in the Pen Cover, on by default (paused below 20 % battery unless the phone is charging; Settings > Pen switches it off). Open: the pen's Bluetooth link can drop when the pen comes near the screen, and hover has gaps |
| Hinge and postures | Works | Hinge angle and posture from the sensor DSP (book, tent, folded back, closed); opening the phone wakes it |
| Rotation | Works | Per panel, automatic from the accelerometers |
| Other sensors | Works | Accelerometers, gyroscopes, magnetometers, ambient light (automatic brightness) and proximity (the screen goes off at the ear during a call) |
| GPU | Works | Adreno 660 with Mesa freedreno (OpenGL 4.6, OpenGL ES 3.2) and turnip (Vulkan) |
| Hardware video decoding | Partial | H.264 and HEVC in mpv, GStreamer and Pipeline (YouTube). VP9 in hardware in GStreamer players, where a seek can end with an error (in a stress test of 40 seeks a run, 5 of 12 runs did); mpv decodes it in software; the chip has no AV1; browsers decode in software |
| WiFi | Works | 2.4 and 5 GHz, Wi-Fi 6, the factory MAC address, the regulatory country from the mobile network. 16 hours under steady load without a firmware crash or a reset (2026-12-21); should a firmware restart fail, the phone restarts itself to bring WiFi back. Off while asleep; wake-on-WLAN is built but off and not tested |
| Bluetooth | Works | The controller works with its factory address; the pen, keyboards and mice pair and work; headphones play music (A2DP), the output can be chosen in Settings, and the sound moves to them when they connect and back to the speakers when they go. Calls through a Bluetooth headset are not tested yet |
| Mobile data | Works | LTE and 5G (NSA); 5G only while a screen is on and WiFi is not connected, to save power |
| Calls | Works | Incoming and outgoing over VoLTE, or over 2G fallback (CSFB) where the network has no VoLTE; earpiece, speakerphone, mute, DTMF, ringtones, do not disturb; a call wakes the phone |
| VoLTE | Works | IMS registers over LTE at every start: calls with sound both ways and SMS both ways, also with 2G and 3G switched off. Emergency calls are left to the modem, as on Android (over LTE where the network has no 2G; not dialled in a test). Tested with one operator; another operator's VoLTE depends on the modem's own carrier configuration |
| SMS | Works | Send and receive (over IMS while VoLTE is registered); an SMS wakes the phone. MMS is not set up |
| eSIM | Works | Profile manager in Settings: download an operator profile (its QR code from the camera or a picture, or the code typed), switch profiles on and off, rename and delete them; Settings > SIM card chooses the eSIM or the SIM in the tray (one at a time). Tested with one operator's profile, in daily use since for calls, SMS, mobile data and VoLTE |
| GNSS (GPS) | Partial | The modem's GNSS starts on demand and streams positions; cell and IP location work; a first outdoor fix has not been timed |
| Speakers | Works | Stereo; no speaker protection yet, so the volume is capped |
| Earpiece and microphones | Works | In calls and for recording |
| Cameras | Partial | All four sensors stream (libcamera, software ISP) and photos work; no autofocus or image stabilisation, basic image tuning |
| Flashlight | Works | The rear LED, from the quick menu |
| Vibration | Works | Keys, notifications, calls |
| Charging and battery | Works | USB-C charging, battery level and health, a clean shutdown at 3 % |
| Charge limit | Works | Microsoft's "Long Life" charge hold: the firmware stops charging at 90 % and holds the battery there (measured overnight on a charger). The switch is in Settings > Battery ("Limit charging to 90 %") |
| Sleep | Works | Sleeps by itself when both panels are dark; wakes on the power key, opening the phone, a call, an SMS, an alarm or the charger. Measured standby on battery with LTE: about 2.3 % per hour |
| USB | Works | Charging, and device mode to a computer: networking, USB tethering and the serial console, also after the cable is unplugged and plugged in again. Host mode (OTG): a USB stick is seen and opens in Files. Another phone on a USB-C cable can be charged from the Duo (a USB Power Delivery role swap; the switch "Charge the connected device" in Settings > Battery shows while a partner is connected and resets when the cable is pulled). No USB 3 |
| External display | No | The compositor side (a desktop mode or mirroring, chosen on connect) is built; DisplayPort over USB-C is not enabled in the kernel yet |
| Hotspot | Works | The WiFi hotspot works next to the phone's own WiFi connection (a phone connected and browsed); Settings lists the connected devices. USB tethering works too |
| Fingerprint | Works | The power button's sensor, driven through the phone's own trusted application in TrustZone, imported from its modem partition (fingerprint/README.md): enrol and test in Settings > Fingerprint (a PIN is required), unlock the lock screen with Android's rules (the PIN after a restart, after 72 h, and after repeated misses). sudo and login stay PIN or password only |
| NFC | No | Not started |
| Dual boot with Android | Partial | `install-openduo.sh --dual-boot`: a boot menu after the bootloader's warning (OpenDuo, Android, Android recovery; the volume keys choose, Power starts, OpenDuo after 3 s). Works on the phone: converting a phone with OpenDuo alone (`--reinstall --dual-boot`), `--update-boot`, every entry, restarts, a forced power-off, Android's factory reset and first start (the IMEI, an eSIM profile). Not tested: the install from stock Android, `--reinstall --dual-boot` on a phone that already has both, `--menu-default android`, other `--menu-timeout` values, `--android-size`, `--android-boot`, Android system updates, charging while off, the ways back ([docs/hardware/dual-boot.md](docs/hardware/dual-boot.md)) |

## What the software does

- **One canvas over two panels.** A window sits on one panel, on half a
  panel, or spans both: drag it by its title bar, or double-tap the title bar
  to span it. The hinge gap can be compensated (lines stay straight across
  it) or switched off.
- **Phone gestures:** the app follows your finger. A swipe up from the bottom
  brings the dock, further up the home screen; stop on the way for the
  overview, or throw the app to the other panel. Along the bar at the bottom
  to the app used before, down from the top for the quick menu, in from the
  side for back. A short tour shows them at the first start.
- **Overview:** live cards of the windows, the app in use large, the others
  below it; carry a card to the other panel, throw it up to close the app.
- **Small windows:** any app can float over the others, moved across the hinge
  in one drag, resized, or tucked away at the edge.
- **App menu and app pairs:** hold an app for its windows, its own actions,
  the other panel, both panels or full screen; two apps can be paired into
  one icon that opens one on each panel.
- **Screenshots and screen recordings** from the quick menu (a screenshot also
  with power and volume down), recorded with the phone's own sound.
- **Postures:** a closed phone shows small glance strips (time,
  notifications, who is calling); tent mode uses the panel you look at;
  folded back uses one panel. The on-screen keyboard opens on the panel you
  type on.
- **Laptop mode** without an external display: one panel becomes a desk
  with a taskbar, the other a keyboard (drawn from your keyboard layout) and
  a touchpad. Windows snap to the edges, three fingers on the touchpad open
  the overview or change windows.
- **Look:** dark, light or automatic, five colour palettes, the shape of the
  app icons, where the dock and the top bar go, the text size, less motion.
- **Shell:** status bars, home screen with widgets, app grid with search,
  quick menu, notifications with undo, media controls (also on the lock
  screen), lock screen with PIN, fingerprint unlock and emergency calls,
  incoming-call screen, SIM PIN dialog.
- **Duo Settings:** WiFi, Bluetooth, SIM and voicemail, eSIM, hotspot,
  display, appearance, battery usage, sound and ringtones, rotation and
  postures, lock screen, fingerprint and encryption (every PIN on a
  full-screen number pad), pen, Android apps, language and
  region, developer options, and an About page with the OpenDuo version.
- **Apps in the image:** GNOME Calls, Chatty (SMS), Contacts, Clocks,
  Weather, Calendar, Files, Text Editor, Firefox ESR, Chromium, Angelfish,
  Celluloid, X11 apps through XWayland, Android apps through Waydroid (every
  app in its own window), and Flatpak with Flathub (tested there: Pipeline
  for YouTube with hardware decoding, and Snapshot for the cameras).
  [Nibfair](apps/nibfair/README.md), a set of pen games, is installed
  separately for now.
- **Security:** a firewall closed by default; SSH only in developer mode,
  with keys only; optional encryption of your home folder tied to the lock
  screen PIN ([homecrypt/](homecrypt/README.md), switched on for the first
  time on the maintainer's phone on 2026-11-16); bug reports with personal
  identifiers masked.
- **Updates:** Settings > Updates installs Debian's updates and OpenDuo's
  own packages from a signed repository (the public one goes live with the
  first release), with a snapshot and a way back before each update; a new
  kernel boots as a trial and the phone falls back to the previous one by
  itself if it does not come up.

Known limits: apps that need Google's Play Integrity (banking and the like)
do not run in Waydroid, and there is no hardware video decoding inside
Android.

## Documentation

- [docs/INSTALL.md](docs/INSTALL.md): the first install, from stock Android.
- [docs/RESTORE.md](docs/RESTORE.md): back to stock Android.
- [docs/hardware/](docs/hardware/README.md): notes on the subsystems, dual
  boot with Android included ([dual-boot.md](docs/hardware/dual-boot.md)).
- [CONTRIBUTING.md](CONTRIBUTING.md): building, testing, code standards, pull requests.
- [AGENTS.md](AGENTS.md): the rules for AI coding agents working in this repository.
- [docs/DEVICES.md](docs/DEVICES.md): a proposal for keeping the
  device-specific parts apart, so another device (the original Surface Duo)
  can be added.
- [docs/TODO.md](docs/TODO.md): planned software work.
- [CHANGELOG.md](CHANGELOG.md) and [VERSION](VERSION).
- [kernel/patches/SERIES.md](kernel/patches/SERIES.md): the kernel patch series, patch by patch.
- [docs/SCREENCAST.md](docs/SCREENCAST.md): screen sharing, recording and screenshots.
- [docs/STOCK-KERNEL-GAPS.md](docs/STOCK-KERNEL-GAPS.md): what Microsoft's own
  kernel for the phone has that ours does not yet.
- Every component has its own README (linked above).

## Reporting bugs

Settings > Developer > **Collect a bug report** writes a report with
identifiers masked into Downloads; attach it to the issue
([devmode/README.md](devmode/README.md)). Look through it before you post
it: the masking finds the usual identifiers, not everything a log line may
contain.

## Licenses

- OpenDuo's own code and documentation: **GNU General Public License v3.0 or
  later** (GPL-3.0-or-later, [LICENSE](LICENSE)), unless a file or a directory
  says otherwise.
- [compositor/duo-wc](compositor/duo-wc/): **MIT** ([its LICENSE](compositor/duo-wc/LICENSE)).
- [apps/nibfair](apps/nibfair/): **MIT** ([its LICENSE](apps/nibfair/LICENSE)).
- [touch/](touch/) and `rootfs/overlay/usr/local/sbin/duo2-pend`:
  **Apache-2.0** ([touch/LICENSE](touch/LICENSE)); the touch daemon comes from
  luma-duo2 (none24smu, Apache-2.0).
- [scripts/duo2-dualboot-image](scripts/duo2-dualboot-image): its kernel patch
  (appending the UEFI, the hinge test) is ported from the WOA Project's
  [SurfaceDuoDualBootKernelImagePatcher](https://github.com/WOA-Project/SurfaceDuoDualBootKernelImagePatcher)
  (**MIT**, Copyright (c) 2021-2023 The DuoWoA authors; the notice is in the
  file); the rest of the file, the boot menu
  ([scripts/dualboot-menu/](scripts/dualboot-menu/)) included, is
  GPL-3.0-or-later. The menu's text is rendered from Cantarell (SIL Open Font
  License 1.1,
  [scripts/dualboot-menu/OFL-Cantarell.txt](scripts/dualboot-menu/OFL-Cantarell.txt)),
  its picture is OpenDuo's boot splash drawing
  ([rootfs/plymouth/make-theme.py](rootfs/plymouth/make-theme.py)).
- A file with its own `SPDX-License-Identifier` line is under that license.
- [kernel/](kernel/): **GPL-2.0**, like the Linux kernel the patches change
  ([kernel/LICENSE](kernel/LICENSE)); patches by other authors keep their
  authors' terms (named in each patch and in SERIES.md).
- Patches to other projects (libcamera, PipeWire, hexagonrpc, libssc,
  diag-router, 81voltd, ModemManager) and the Waydroid test fixture are under the license
  of the project they come from.
- No firmware, vendor library or other Microsoft or Qualcomm file is in this
  repository; the scripts extract them from your own phone's images, for
  your own use.

## Thanks

The [WOA Project](https://github.com/WOA-Project) (the UEFI that makes all of
this bootable), [luma-duo2](https://github.com/none24smu/luma-duo2) (the touch
daemon and boot findings), the [sm8350-mainline](https://gitlab.com/sm8350-mainline/linux)
and postmarketOS people, Microsoft for publishing the Surface Duo 2 kernel
sources and device trees, and everyone upstream whose drivers this builds on.
