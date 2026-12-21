# TODO

Software work that is planned but not started. Hardware support is tracked in
the README's hardware status table instead.

## First start

- **A setup wizard on the first start**: language and keyboard, time zone,
  WiFi, a lock screen PIN (and with it the offer to encrypt the home folder),
  and whether to turn on developer mode. Today the phone starts straight on
  the home screen as the user `duo`, and all of this is in Settings.

## Translations

OpenDuo's own programs are English only today. Everything below should be
translatable through gettext and follow the language chosen in Settings >
Region (the system locale). The Debian and GNOME apps in the image already
come with their own translations.

- **The shell (`shell/duo-shell`):** the top bar, quick menu, notification
  centre, lock screen and PIN entry, SIM PIN prompt and app grid. The `duo-shell`
  gettext domain and `po/duo-shell.pot` exist; no language has a `.po` file
  yet.
- **Settings (`shell/duo-settings`):** its strings are marked with `_()`
  (`gettext.gettext`), but it has no gettext domain, catalog template or
  translations yet. Bind a `duo-settings` domain the way the shell does
  (`shell/duo-shell/duoshell/i18n.py`), add a `po/` template and its update
  script, and install the compiled catalogs.
- **Screen sharing (`shell/duo-screencast`):** the screen chooser and the
  "Your screen is shared" notification.
- **Notifications from system services:** the update checks
  (`maint/duo2maint/notify.py`) and the power notifications
  (`power/duo2-autosleep`). They run as system services, so they need the
  user's session locale, not their own.
- **Nibfair (`apps/nibfair`):** its string table has English and Hungarian;
  more languages, ideally through the same catalogs as the rest.
- **Desktop entries** (`Name`, `Comment`, `Keywords` of the apps OpenDuo
  ships: Settings, Voicemail, Nibfair, the YouTube launcher, Android
  location): only English and Hungarian today.
- Language names in the pickers already show each language in its own name.

## Android apps

- **Choose the Android image in Settings, not in a terminal.** On the first
  start of Android apps, Settings asks which image to set up: without Google
  (LineageOS only; offered first) or with Google Play. The choice runs
  `waydroid init -s VANILLA` or `-s GAPPS`, which downloads the image from the
  Waydroid project's own servers. OpenDuo itself never ships or hosts Google's
  apps: their license does not allow redistribution, and keeping them out of
  the image also keeps them optional for anyone who wants an Android without
  Google. With Google Play, Settings then explains Google's device
  registration (an uncertified device until it is registered).

## WiFi

- **The WiFi chip's PCIe link (held at Gen2 since 2026-11-19).** At Gen3 the
  link reported receiver errors and completion timeouts; three times in a day
  the WLAN firmware then stopped answering (connected, nothing got through for
  hours) or crashed, and once ath11k's recovery failed with the link still bad
  and a mac80211 oops wedged the phone (RCU stall). The stock kernel keeps this
  link at Gen2 (`max-link-speed = <2>`), and so does OpenDuo now; ath11k also
  starts its crash recovery when WMI commands time out three times in a row.
- **The WLAN firmware still crashes every few hours at Gen2, and a failed
  restart reset the phone (2026-12-18).** On `7.3.4-duo2-g6e3ea18d6` the
  firmware crashed (MHI RDDM) four times in about 30 hours of uptime, mostly
  on a charger with the panels dark, twice in the same second as a burst of
  correctable AER errors on the link (replay timer timeouts, a receiver
  error); the link logs such a correctable error about twice an hour.
  ath11k restarted the firmware in about 3 s each time. At 06:26 it crashed again during the restart, the
  restart failed (no WMI ready event), and ath11k's error path freed the
  mac80211 device that was still registered: mac80211's restart work then
  oopsed on it holding the RTNL and the wiphy lock, and the hung task
  detector reset the phone two minutes later. The fixes (kernel patches
  `0166`-`0168` and two drafts, branch `duo2-wifi-stab`, not promoted):
  - `0166`, `0167` keep the device and its ring memory through a failed
    restart. Tried with a restart failure injected on purpose: WARNs and
    the interface down, no oops, the phone kept running.
  - `0168` keeps ASPM L0s off on the link, as the stock device tree does
    (mainline enabled it: the correctable replay timer timeouts are the
    usual L0s symptom). Tried: the link at 5 GT/s with L1 and L1.1 / L1.2
    only, WiFi at 54 MB/s. Not measured yet: the error and crash rate over
    hours against the old kernel.
  - kernel/drafts/wifi-recovery/ (`0169`, `0170` until 2026-12-19) reset
    the chip again after a failed restart. Not proven: without the first
    one the retries failed (the CE interrupts stayed disabled)
    and gave up cleanly; with it, the phone was lost after the injected
    failure and did not come back by itself (2026-12-18 09:31; read
    `journalctl -b -1` of that boot before trying them again).
  - After a failed restart mac80211 brings the interface down, and nothing
    brings `wlan0` up again: WiFi stays off until a reboot (the try's
    netwatch rebooted it). If the re-reset draft is kept, something must bring the link
    up again (networkd `ActivationPolicy=always-up`, checked against WiFi
    off by rfkill).
  Left to watch: the `msdu_done bit in attention is not set` warnings come
  more often with the panels dark. Whether a recovery from a firmware that
  hung without crashing works (the firmware ignores the WMI hang
  simulations) is not tested.

- **Cause found: nothing voted the link's path to memory (2026-12-20,
  `0176`, `0177`, candidate `7.3.4-duo2-g687c1e3a6`).** Mainline SM8350's PCIe
  nodes name no interconnects, so pcie-qcom voted nothing: the PCIe master
  port and the PCIe to memory NoC link (BCMs SN5, SN14) sat at zero in every
  RPMh set, the sleep set included, while the application processors entered
  their cluster sleep about 1.6 million times in eight hours. The vendor kernel
  votes this path whenever the controller is on (500 / 800 kBps, and cnss2
  up to 1.8 GB/s DDR peak). The WCN6855's own DMA reads then got their
  completions late (Unexpected Completion, then Completion Timeout, both
  reported by the chip), and the firmware crashed. `0177` names the
  "pcie-mem" and "cpu-pcie" paths as SM8450 does (500 MB/s peak at Gen2 x1,
  in every set); `0176` adds the gem_noc to config_noc PCIe link that the
  SM8350 interconnect driver lacks (without it pcie0 deferred its probe for
  good: no WiFi device). Under the load that brought a link error or a
  firmware crash every 25-100 minutes before (pings every 100 ms plus 50 MB
  every 10 minutes): 16 h with no PCIe error, no firmware crash and no reset
  (2026-12-20 15:08 to 12-21 07:09, 97 downloads, the cluster sleep entered
  millions of times).
  Left: the field run after a release.

- **With L0s off the link still failed now and then (2026-12-19/20, the
  stability candidate `0165`-`0174`, before `0176` / `0177`).** In 5.2 h of endurance (50 MB every
  10 minutes) one burst of correctable receiver errors and bad TLPs came
  first, the firmware crashed (RDDM), and during its restart the WCN6855
  reported completion timeouts, the firmware crashed again, and the restart
  failed (`failed to power up mhi: -110`). `0166` / `0167` held: WARNs, no
  oops, the kernel healthy; but mac80211 took wlan0 down and WiFi was gone
  for 3.5 h until a restart from the menu. With pings every 100 ms such
  events come within the hour: on `g9d9b861d4`, four PCIe error events and
  a firmware crash in 35 minutes.
  - Both ends advertise a T_POWER_ON of 0 us, so ASPM programmed 0
    (`L1SubCtl2: T_PwrOn=0us`); the stock kernel does not write the
    register (10 us after reset). `0173` / `0174` program 40 us. Fewer
    events, not none: under the same load a burst and a failed restart
    still came within 5 minutes once, and with L1.1 / L1.2 switched off too
    (`/sys/bus/pci/devices/0000:01:00.0/link/l1_*_aspm`) a burst and a
    (recovered) firmware crash after 24 minutes.
  - The controller's AUX_CLK_FREQ (DBI 0xb40, what the L1 substate timers
    count in) is already the vendor's 20 MHz (aux clock 19.2 MHz);
    AMBA_ERROR_RESPONSE_DEFAULT reads 0x9c00.
  - duo2-crashguard restarts the phone two minutes after a failed restart
    (once the panels are dark, or after 15 minutes: duo-wc's idle_timeout
    may be 0; never during a call, while WiFi is switched off, or while an
    update installs packages), and, with `wifi_loss = 600` in
    /etc/duo2/crashguard.conf (off by default: leaving the WiFi's range
    looks the same), after ten minutes of awake time without a working WiFi.
  - After a failed restart the next system suspend reaped monitor rings the
    failed restart had freed (a NULL ring pointer in a PCI async suspend
    worker, user space frozen: a hang until the power key; found in review,
    not seen on the phone). `0178` skips the device's suspend while its
    firmware is down. Tried 2026-12-21 on `7.3.4-duo2-g017eb5e40` with a
    test-only ath11k that fails the recovery's core start: the suspend
    skipped the device, the phone slept and woke (RTC alarm), no oops;
    qrtr-mhi's resume_early returned -5 (the MHI channel of a chip that
    was not suspended), nothing else. duo2-crashguard then waited for the
    lit panels (15 minutes) and restarted the phone with `systemctl
    reboot`; it came back with WiFi and IMS.

## Stability

- **Resets that leave no trace: TrustZone resets the SoC (2026-12-19).**
  The phone restarted by itself while nobody used it (2026-11-18; 2026-12-17
  19:37; 2026-12-18 06:28 and 19:35; 2026-12-19 05:13, the last two on the
  `0168` try and on the release kernel): the journal goes quiet in the
  middle of ordinary activity, no oops, no panic, no shutdown.
  - **What reset it.** The PMK8350 keeps its own power-on and reset log
    (the PBS FIFO in SDAM 5, about the last 29 events, read only with
    `scripts/duo2-pon-log`, or at every boot by kernel patch `0169`).
    The 19:35 and 05:13 resets were both `reset trigger: PS_HOLD`,
    `reset type: WARM_RESET`, with no fault reason (no UVLO,
    overtemperature, OCP or BCL) and no power key. A reboot from Linux
    (`systemctl reboot`, and a panic with `panic=30`: EFI ResetSystem,
    cold) is logged as `PS_HOLD` + `HARD_RESET`; the owner's long press
    as `KPDPWR_N_S2`. So these resets do not come from the kernel: the
    secure side (TrustZone or the hypervisor) pulled PS_HOLD for a warm
    reset, which is what it does on a watchdog bite or a fatal bus error.
  - **Reproduced by accident:** a read-only `/dev/mem` read of the TZ
    diagnostic area in the shared IMEM (0x14696000, the address the stock
    DT's `qcom,tz-log` names) reset the phone at once, with the same PMIC
    record (`PS_HOLD`, `WARM_RESET`) and the same journal that just ends.
    Never read it again. An access the secure side treats as fatal (an
    XPU or NoC violation, or a bus that does not answer) ends in exactly
    this kind of reset.
  - **Suspect:** an MMIO access to the WLAN chip or its PCIe controller
    while the link or the controller is in a bad state (a NoC error or a
    stalled bus). For it: the 2026-12-18 06:28 reset came a minute after
    `failed to power up mhi: -110` (the chip did not come back after a
    failed restart), the 19:35 one at the start of an endurance download,
    and the 12-17 19:37 one after correctable AER on that link. Against
    it: the 05:13 reset came with the phone idle, the last WLAN or AER line
    an hour before. Not proven.
  - **The hung task detector does not fire after an oops:** once the kernel
    is tainted `D` (an oops), `check_hung_uninterruptible_tasks()` returns
    at once. So the 2026-12-18 06:28 reset was not the hung task panic
    after the mac80211 oops (06:26:42); and on 2026-12-19 06:50 (release
    kernel, the same failed WLAN restart, two oopses, an RCU stall) the
    phone stayed up without WiFi for five hours until the owner held the
    power key. **duo2-crashguard** (power/) now restarts the phone once the
    taint has the `D` bit and the oops is in the journal (SysRq s, u, b:
    an orderly reboot would wait on the lock the oops left taken); tried
    with a test module's oops on 2026-12-19: back on the same kernel 20 s
    later. It also restarts after a failed WLAN firmware restart (see
    "WiFi"), at most three times in six hours.
  - **Caught (2026-12-20, kernel patch `0172` + `duo2-crashguard`).** The
    ramoops region survives these warm resets (Linux's own resets are cold
    and wipe it): systemd-pstore archives the previous boot's
    `pmsg-ramoops-0` and `console-ramoops-0` to `/var/lib/systemd/pstore/`,
    ECC clean. The heartbeat that duo2-crashguard writes to `/dev/pmsg0`
    every 2 s (wall time, uptime, taint, the hottest thermal zone, wlan0's
    state, the last WLAN / PCIe kernel line, and every kernel line) dates a
    reset to within 2 s; the journal on disk ends 17-55 s earlier. Two
    such resets so far, 01:09:06 (32 min after the boot) and 10:30:02 (36
    min after it, 12 min after a recovered WLAN firmware crash), each with
    the kernel silent for minutes before, WiFi up, 31-33 C.
  - **More frequent under WLAN load** (pings every 100 ms from the LAN plus
    50 MB every 10 minutes): two in about two hours of it, against about
    one in 10 hours with the phone mostly idle. So
    the WLAN / PCIe path drives these resets too, also when nothing about
    it is logged right before. A/B under that load (see "WiFi" for the
    link errors): ASPM L0s off (`0168`), T_POWER_ON 40 us (`0174`) and
    L1.1 / L1.2 off did not stop them.
  - **Gone with the PCIe interconnect votes (2026-12-20, `0176`, `0177`):**
    16 h under the same load with no warm reset (before: after 32, 36 and
    121 minutes), and no WLAN link error or firmware crash either (see
    "WiFi"): the PCIe master's path to DDR had no vote in any RPMh set, the
    WCN6855's DMA reads stalled, and the secure side reset the SoC. The
    rarer resets with the phone idle (about one in 10 h) have the same
    suspect (the pings of an idle network keep the chip's DMA going); a
    longer field run will tell.
  - Ruled out on the way: a DMA the SMMU did not allow (the WLAN chip is
    in a translated DMA domain, no context fault in 22 boots of journal);
    T_POWER_ON, the PHY init, the aux clock (see "WiFi"). Seen, not the
    cause: the stock DT's cdsp_secure_heap (0x80c00000, 70 MiB) fails to
    reserve (the UEFI's ACPI tables lie in it), so 0x80c00000-0x8247ffff is
    System RAM; Windows on the same UEFI uses it as RAM, and Linux had not
    touched a page of it (the low zone stays free).
  - efi_pstore cannot write (variables written at run time are lost), and
    a panic's own reset is cold: `0171` (`hung_task.panic_delay=`, 40 s in
    the kernel package's options) keeps the report of a hung task panic
    long enough for the journal.

## Pen

- **AutoBond the Android way: the pen back on pick-up** (next session,
  2026-12-21's findings; touch/README.md "AutoBond pairing"). Today
  duo2-pend pairs the Slim Pen 2 through AutoBond (LE legacy, the TK out of
  band through the digitizer, kernel patch `0184`) and it works, but after
  its idle drop (90-150 s) the pen never advertises to us again: not for its
  button, not when it comes into range (two raw scans, every address of its
  own checked). On Android the same pen reconnects as soon as it is picked
  up. The fallback (`AB_REPAIR`) pairs it anew at every approach with its
  link down; a press away from the screen after it slept does nothing.
  - What is known: the pen directs its pairing advertisement at exactly the
    address in feature 0x56 (with LE privacy on and 0x56 = our public
    address it never connected); it takes no initiator keys from us (its
    Pairing Response: initiator key distribution none, when we offered
    EncKey + Sign without IdKey); its identity in the bond is its AutoBond
    address, with an IRK. Android gives 0x56 its current resolvable
    private address, type random, and sends it again at every rotation
    (`ACTION_BLE_RANDOM_PRIVACY_ADDRESS_CHANGED`, a Microsoft addition), so
    the AutoBond address is static XOR that RPA.
  - Plan: pair with LE privacy on. duo2-pend learns the controller's
    current RPA (the HCI monitor channel's LE Set Random Address /
    LE Set Advertising Set Random Address, or LE Read Local Resolvable
    Address once the peer is in the resolving list), gives it to the
    digitizer as 0x56 type random (again at every rotation, as Android),
    derives the AutoBond address from it, and makes sure the controller
    initiates the pairing from that RPA. Then: does the pen take our IRK
    (IdKey in its initiator key distribution) when we offer it, and does it
    reconnect on pick-up?
  - Capture on Android first (owner: Wireless debugging on): Developer
    options > "Enable Bluetooth HCI snoop log" (full), then `adb bugreport`
    or the btsnoop file; a fresh AutoBond pairing (Settings > Bluetooth:
    forget the pen, then approach the screen), an idle drop, a pick-up
    reconnect, a press. Read from it: Android's own address type and value
    in the pairing connection (InitA) versus what went into 0x56 (logcat
    `SurfacePenService` "setHostBluetoothAddress", `adb logcat -s
    SurfacePenService SurfacePenBleService`), the SMP Pairing Request and
    Response (key distribution both ways: does the pen take Android's IdKey),
    the Identity Address Information the pen sends, and how the pen comes
    back: ADV_DIRECT_IND or ADV_IND, from which address, to which target.
    Never share the capture (it holds keys); only the roles.
  - Open: whether the pen keeps one record per host identity (after
    Android re-paired it, it still told OpenDuo "paired with this host":
    the record is Android's); whether it reconnects to two hosts at all.

## Updates

- Build the image from the OpenDuo packages instead of installing the
  components directly (`docs/UPDATES.md`).
- Package the root overlay (fstab, USB gadget, udev rules, UCM).
- Move the packaged files from `/usr/local` to `/usr`, and remove a component's
  files when its package is removed.

## Security

- Fingerprint unlock (the sensor sits behind TrustZone).
