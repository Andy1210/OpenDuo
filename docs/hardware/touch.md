# Touch and pen

## Hardware and kernel side

One digitizer (Microsoft G6) serves both panels: HID over SPI (SE4, GPI DMA,
32 MHz), IRQ GPIO 84 (falling edge), reset GPIO 8, supply L3C. The driver is
Microsoft's 5.4 `spi-hid` (from linux-surface/spi-hid), carried as a
BRING-UP patch until the upstream spi-hid handles it. The device reports
HID `045E:0C1D` with a 1651-byte report descriptor.

Without heat-map mode the digitizer sends only report 0x40: one contact for
both panels in the same 0..32767 space with no panel ID, which is unusable
for two screens. Multi-finger, per-panel touch comes from the heat maps
(left collection 0x0A, right 0x3C, 30x21 per panel) processed by Microsoft's
`libsurfacetouch` library.

## `duo2-touchd`

`touch/duo2-touchd.cpp` (Apache-2.0) runs Microsoft's library on Android's
bionic linker (`scripts/build-touch-runtime.sh` assembles the runtime from
the phone's own images; it is not distributable and never committed). It
creates two uinput touchscreens, "Surface Duo 2 Touchscreen Left/Right"
(udev: `WL_OUTPUT` DSI-1/DSI-2), range 0..17455 x 0..12019, 10 fingers and a
pen. Panel alignment comes from the phone's own `sfpd` partition
(`PixelAlignmentData.bin`).

- It needs `CONFIG_INPUT_UINPUT=m`.
- **Restarts.** The digitizer is powered off when the daemon closes it and on
  again when the next instance opens it. Back on within ~160 ms (a plain
  restart) it comes up half reset (no heat frames, only the single-point
  fallback report) until a reboot, so it must stay off at least a second
  (`ExecStartPre=/bin/sleep 1` in the service, `kMinOffMs` in
  `touch/digitizer_power.h`).
- **Sleep.** The daemon powers the digitizer off across a system suspend only
  (the system-sleep hook `rootfs/overlay/usr/lib/systemd/system-sleep/duo2-touchd`
  tells it with `SIGURG` before the suspend and after the resume): powered
  while the system slept, it drew ~95 mA of the ~150 mA sleep floor and reset
  itself, so every wake ended in a daemon restart.
- Two modes: stitched (the stock service's own sequence: stitching on from the
  start, the library told which panels are lit, the hinge angle, orientation
  and handedness from `duo-posed`; with both panels lit and the hinge under
  235 degrees the library stitches them into one surface) and split (the
  bring-up sequence, stitching off). `/etc/duo2/touch-mode` selects it.
- The stock service makes the same calls in the same order, except that it
  switches stitching mode on at start and feeds the hinge angle, orientation
  and handedness; the stock HAL closes hidraw when the display goes off and
  reopens it when it comes on.
- **The edge near the hinge:** the library's output is stretched ~4.5 % along
  x, so the two panels overlap in the shared space at the hinge. The panel
  is decided from the contact's own region byte (1 = the right panel) and a
  per-panel correction (`/etc/duo2/touch-calibration`) runs inside the
  daemon before clipping. When the region byte and x far from the hinge
  disagree, x wins and the log says so.
- **The outer edge:** the heat-map processing saturates in the outermost
  ~6 mm; a linear correction cannot recover it.

## The pen (Surface Slim Pen 2)

- Pen position and pressure arrive through the digitizer. `duo2-pend`
  (`rootfs/overlay/usr/local/sbin/duo2-pend`) is the Bluetooth side: it works
  around BlueZ 5.82 not setting the kernel's address-resolution flag for a
  device bonded under its static identity address with an IRK (without it the
  pen pairs, works, drops the idle link after a minute and never reconnects;
  fixed upstream in BlueZ, 2025-10), keeps the AutoBond host state for the
  digitizer (`/run/duo2-pen/autobond`, which `duo2-touchd` turns into the
  digitizer's reports), pairs the pen through AutoBond and drives the pen's
  haptics.
- **AutoBond** (2026-12-21; touch/README.md "AutoBond pairing"): the stock
  way of pairing the top button with no user action. When the pen comes into
  range of the lit, unlocked screen, the digitizer reports its id (0x6e);
  the pen's static address is a keyed SHA-1 of the id (the stock HAL's key,
  imported from the phone's own vendor image by `duo2-stock-import
  --pen-key`), its address for this host that XOR the host address given in
  0x56 (the top bits 11), and it is paired with LE legacy pairing and a
  random Temporary Key that goes to the kernel (mgmt Add Remote OOB Data,
  kernel patch `0184`) and through the digitizer to the pen (0x6f, the TK
  in SMP's byte order: the HAL reverses it twice). Tested on the phone:
  pairing in 0.9-1.0 s on the first approach, an authenticated legacy key,
  the old manual bond removed, one pen in Settings, the button works (duo-wc
  takes it by the HID id: BlueZ names the devices of that first connection
  "bluez-hog-device"). Solved 2026-12-22: paired
  without our identity key the pen does not come back after its idle drop;
  paired with LE privacy on, from the private address the digitizer was
  given, it takes the key (initiator key distribution IdKey) and reconnects
  when picked up, from its own private address (touch/README.md).
  With LE privacy on and our public address in 0x56 it never connected: the
  pen directs its pairing advertisement at the 0x56 address. A Just Works
  attempt (the diagnosis switch, bluetoothd stopped) did not get through:
  the pen answers with its OOB flag set (NoInputNoOutput, legacy, no MITM,
  responder keys EncKey + IdKey, no initiator keys), and our side's
  confirmation was refused before the pen answered.
- **Charging.** Microsoft says the Slim Pen 2 charges on the Duo 2 only with
  the "Surface Duo 2 Pen Cover" from the phone's battery. In the stock
  kernel this is one sysfs switch (`ms_pen_charger`): GPIO 39 as an output,
  **low = on**; the transmitter chip itself is invisible to software (no
  I2C/SPI device or regulator for it in the stock device tree). The stock
  `batteryd` keeps it on while the "accessory charging" property is set and
  the battery is at least 20 % or USB is online; there is no cover, heat, time
  or foreign-object detection in software. On the stock phone nothing drives
  the GPIO by default (it stays at the bootloader's level); on this system
  mainline does not touch it either (reads `out high` = off).
  Kernel patch 0165 now gives GPIO 39 to userspace (`/sys/devices/platform/pen-charger/state`);
  proven 2026-12-17 on the phone: `enabled` lights the docked pen's LED, `disabled` does not, and
  without the Pen Cover nothing charges; no consistent battery-draw difference with no pen docked.
  `power/duo2-pen-charger` drives it by the stock rule (off below 20 % battery unless the phone
  is charging); it is ON by default (no `/etc/duo2/pen-charger`), also in sleep (a suspend does not
  touch the GPIO), until the owner switches it off in Duo Settings > Pen (the file says `off`).
- **Haptics.** The digitizer's descriptor has no haptic usage page; the
  stock Android never drove the pen's motor. The pen itself exposes a
  standard Simple Haptic Controller over Bluetooth (report 0x41: auto trigger
  on tip switch, manual trigger, a waveform list), so haptics are driven
  from user space (`duo2-pend`, hidraw) and configured in Duo Settings > Pen.
- **What the pen's discrete waveforms can do (measured 2026-11-17).** One
  short, fixed tick per output report. With the pen held in the air, 20 cm from the screen,
  almost no difference could be felt between the waveform cutoffs (20, 50,
  200 ms), RepeatCount + RetriggerPeriod (5 clicks 40 ms apart, 10 hovers
  25 ms apart), intensity 60 against 200, or HOVER, CLICK and PRESS. With
  the tip on the glass, writing, the waveform and the spacing are a little
  noticeable: perception with the tip down differs from the pen in the air,
  so a haptic test is done writing. Intensity, cutoff and repeats were not
  tried again on the glass. The
  link limits the rest: a 45 ms connection interval (about 20 reports a
  second, 45-90 ms from the write to the tick), and the pen drops the link
  each time it comes near the screen (~140 ms gap, ~1 s until reports go out
  again).
- **The writing feel: the pen's own inking waveforms (works, 2026-12-29).**
  The Slim Pen 2 plays INK, PENCIL, MARKER, CHISEL and BRUSH by itself while
  it writes, as on a Surface Pro, also at a lower intensity. The owner wrote
  with each of them in a test build. It takes two things:
  - **The digitizer has to tell the pen that it is inking** (`duo2-touchd`,
    `touch/inkfeel.h`). The heat library sends the digitizer a pen feedback
    (feature report 0x09, header 8e a5), and the firmware relays two of its
    fields to the pen, each in its own uplink window of the 15 ms pen cycle:
    the ink indication (bit 1 of the attributes) and the zero-force
    indication (1 = inking; both only with bit 0x100 of the validity
    bitmap). It clears both after every window. The Duo 2's configuration in
    the library sends one feedback a cycle (window mask 0x40) and never says
    "inking"; the Surface Pro 8's sends two (0x500). So `duo2-touchd` puts
    the Pro 8's mask in place and sets the three fields while the tip is
    down, around the library call that sends the message. With the stock mask
    nothing was felt. That is why the attempts of 2026-11-17, with one
    feedback a cycle, all failed.
  - **The waveform has to be armed over Bluetooth** (`duo2-pend`), as Windows
    does it: a Manual Trigger, output report `41 00 <intensity> <ordinal> 00
    00 00`, sent while the pen hovers. Once per approach is enough, 150 ms
    after the pen came into range, for every stroke of that approach.

  `duo2-pend` arms it again after a new link while the pen is near, after a
  change of the setting, and 250 ms after a click or an app's pulse (they
  take its place in the pen), and sends a STOP when the feel is switched off.
  Both daemons follow `writing_feel` in `/etc/duo2/pen.conf`; off (the
  default) puts the library's own mask back and reads no tablet device.
  The offsets in the library are checked against its instructions at every
  start; another build of it turns the feel off with one log line, touch is
  not affected (`test_inkfeel <library>` runs the same checks on the host).
  If the library sends no feedback for ~2 s of writing, `duo2-touchd` puts
  the stock mask back until the setting is switched off and on.
  Not tested yet: the test build also had the library's own zero-force
  inking switched on (ink can start before the tip presses). The product
  leaves that off, so that ink starts as before; that the feel also works
  without it has to be confirmed on the phone. The digitizer's and the pen's
  firmware are not changed.
- **Pen firmware.** The phone's vendor image carries the pen's firmware
  (CFU offers and payloads). `touch/tools/pen-fw.py` reads and checks them
  against the rules for a safe update; vendor reports (0x2a-0x2f, 0x30,
  0x32-0x34) must never be written. The update was not run on a pen.
