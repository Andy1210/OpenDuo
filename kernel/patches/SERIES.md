# The kernel patch series

**License:** everything under `kernel/` (these patches, `kernel/config/`,
`kernel/drafts/`) is GPL-2.0, like the Linux kernel it changes
([kernel/LICENSE](../LICENSE)); where a patched file carries another
kernel-compatible SPDX identifier, that one applies. Patches by other
authors (class 3 below) keep their authors' terms.

OpenDuo's kernel is Linux **v7.3.4** (stable) plus the 277 patches in this
directory, in order. They are exported from the `duo2` branch of the kernel
tree:

```sh
git -C src/linux format-patch -q --no-signature v7.3.4..duo2 -o kernel/patches
git -C <linux v7.3.4 checkout> am kernel/patches/*.patch      # to apply them
```

`duo2` is `duo2-clean` plus the SM8350 Inline Crypto Engine (`0135`, `0136`,
2026-11-16, promoted as `7.3.4-duo2-g9787c2186`), one vendor-driver fix
(`0137`), and two sets of fixes tried on the phone on 2026-11-17: the video
decoder's error handling (`0138`-`0140`: a crashed video firmware is restarted
instead of leaving the decoder stuck until the next boot) and USB device mode
across unplug and replug (`0141`-`0147`: the controller follows the USB role
that UCSI reports and starts afresh on every attach). `0137`-`0147` are first
built together in `7.3.4-duo2-g332f1f219`. `0148`-`0149` (2026-11-19) are the
WLAN fixes: the WCN6855's PCIe link held at Gen2 as the stock kernel does (at
Gen3 it reported completion timeouts and receiver errors, and the firmware
crashed or stopped answering), and ath11k's crash recovery started also when
the firmware stops answering WMI commands without crashing. `duo2-clean` is the
bring-up series of the kernel promoted on 2026-11-15 (`7.3.4-duo2-g3ba7db140`)
with the same code: its commit messages rewritten in upstream style and
checkpatch's style findings fixed (whitespace, alignment, comments; the vendor
HID-over-SPI driver formatted with the kernel's `.clang-format`).
`git diff 3ba7db140 duo2-clean` holds only those changes; the third-party
patches (class 3) are byte for byte as taken (`0138` is a cherry-pick from
linux-next). `0135` and `0136` still carry
`Co-Authored-By:` (the others: `Assisted-by: Claude:claude-opus-5-5`): to be
changed before they are sent, not in the tree (the release string names the
commit). `0150`-`0152` (2026-12-16, branch `duo2-fp`, not promoted) are the
fingerprint reader's host side: the `fpc1020_tee` bring-up driver (power,
reset and interrupt of the sensor, whose SPI bus is TrustZone's, and the
auth-token key from keymaster64 through qcom_scm's legacy QSEECOM calls) and
its DT node (fingerprint/README.md). `0153`-`0156` (2026-12-16, same branch,
tried as `7.3.4-duo2-gbc194a099`, not promoted) take gatekeeper's enrolment
token: the EFI stub has the WOA UEFI release its TrustZone listeners
(`efi=qcom_release_listeners`), qcom_scm serves QSEECOM listener requests,
ufs-rpmb's region devices register again, and `fpc1020_tee` passes gatekeeper
commands for one uid to keymaster64 while it serves TrustZone's RPMB listener
(with `CONFIG_RPMB=y`). `0157`-`0160` (2026-12-16, same branch, tried as
`7.3.4-duo2-g82b9c7ffe`, not promoted) fix the failed enrolment of that day:
the first RPMB command of every boot met the UFS device's power-on unit
attention and failed, which keymaster64 does not survive on its first read of
gatekeeper's records (ufs-rpmb now sends the command again, `fpc1020_tee` sends
a failed read transfer again), and add the logging that showed it. The fault
injection tried with them (`inject_rpmb_failures`, `inject_rpmb_abort`) is not
in the series: it stays on the branch `duo2-fp-inject-backup` (`82b9c7ffe`), and
`0159`-`0160` (`7.3.4-duo2-g7a5418847`, the release kernel's fingerprint
patches) carry only the logging and the read retry. `0161`-`0164`
(2026-12-17, same branch, not promoted) are the first review's: gatekeeper
maps are read as canonical CBOR with each command's keys only, nothing is
sent to keymaster64 while TrustZone's RPMB listener cannot be registered (the
auth-token key call included), a listener TrustZone keeps is kept apart from
an unbound device, and an RPMB read with no reliable write count is refused.
The NFC branch also
numbers patches from `0150`: the two series are renumbered when they are
merged.

`0165` (2026-12-17, branch `duo2-pen-fp` from `duo2-fp`) is the pen
charger: TLMM GPIO 39 as a regulator the user space switches
(power/duo2-pen-charger, on by default by the stock rule).

`0166`-`0168` (2026-12-18, branch `duo2-wifi-stab` from `duo2-fp`) are the
WLAN stability fixes after a reset on 2026-12-18: the WCN6855's firmware
crashed again while ath11k was restarting it, the restart failed, and its
error path freed the mac80211 hw that was still registered
(`ieee80211_free_hw()`), so mac80211's restart work oopsed on the freed
station table (`sta_info_hash_lookup`) holding the RTNL and the wiphy lock,
and the hung task detector reset the phone. `0166` keeps the registered hw,
`0167` keeps the SRNG memory the next recovery reuses and stops sending to
the firmware until it is back, `0168` keeps ASPM L0s off as the vendor DT
does (the correctable replay timer timeouts about twice an hour, and bursts
of them right before firmware crashes; with `0168` an 8.7 h run with WiFi
traffic had none and no firmware crash). Two more recovery fixes written
with them are not proven and wait in kernel/drafts/wifi-recovery/ (they
were `0169` and `0170` until 2026-12-19).

`0169`-`0172` (2026-12-19) are diagnostics for the resets that leave no
trace (docs/TODO.md "Stability"): `0169` and `0170` (branch
`duo2-reset-diag`) print the PMK8350's power-on and reset history (its PBS
log in SDAM 5) once at every boot, so the journal of the next boot says what
reset the last one (PS_HOLD, the power key, the PMIC watchdog, UVLO,
overtemperature; warm or hard); `0171` lets the hung task detector wait
(`hung_task.panic_delay=`, 40 s in the kernel package's options) between
its report and the panic, so the report reaches the disk before the cold
reset loses it; `0172` puts ramoops in the stock kernel's region, so a warm
reset by the secure side can leave the kernel's last lines and a user space
heartbeat (power/duo2-crashguard) in pstore.

`0173`, `0174` (2026-12-20) give the WLAN link a T_POWER_ON: both ends
advertise 0 us, so ASPM programmed 0 into both (the stock kernel leaves the
register at its reset value, 10 us), and the link logged bursts of receiver
errors and bad TLPs, and completion timeouts, before WLAN firmware crashes.
Mainline reads a Root Port's `t-power-on-us` only with the per-port binding;
`0173` reads it with the legacy one (SM8350) as well, `0174` sets 40 us.

`0175` (2026-12-20) logs the PCIe controller's AUX_CLK_FREQ and
AMBA_ERROR_RESPONSE_DEFAULT when the host is initialized (reads only; a
debug message since the review): the L1 substate timers already count in
the vendor's 20 MHz.

`0176`, `0177` (2026-12-20) let the PCIe host bridges vote their
interconnect paths. Mainline SM8350 names none, so nothing votes the path an
endpoint's DMA takes to DDR (BCMs SN5 / SN14 at zero in every RPMh set, the
sleep set included); the vendor kernel votes it whenever the controller is
on. `0177` names "pcie-mem" and "cpu-pcie" as SM8450 does; `0176` adds the
gem_noc to config_noc PCIe link the SM8350 interconnect driver lacks: without
it the "cpu-pcie" path is never found and pcie0 defers its probe for good (no
WiFi device: `7.3.4-duo2-gae718ef52`, `0177` alone, 2026-12-20, marked bad).

`0178`, `0179` (2026-12-21) come from the stability candidate's first
review: `0178` skips ath11k's system suspend while the firmware is down
(after a failed recovery the next suspend reaped rings the recovery had
freed and hung the phone, user space frozen); `0179` refuses `0172`'s
region on a boot that could not reserve it (with KASLR the EFI stub may put
the kernel image there: ramoops would then write over the kernel). The
same review gave `0166` the matching error path of
ath11k_core_pdev_create(), `0167` its flag where the start fails, `0171` an
upper bound (120 s), and `0175` a debug message.

`0165`-`0179` are the stability candidate, kernel branch `duo2-stab-cand`
(`duo2-fp` + the three branches above + `0172`-`0179`), not promoted;
built as `7.3.4-duo2-g017eb5e40` (before the review: `7.3.4-duo2-g687c1e3a6`,
its branch kept as `duo2-stab-cand-r0`).

`0180`, `0181` (2026-12-21) are an outside contribution (Bryson Faggart, pull
request #10) to Microsoft's HID-over-SPI driver: `0180` drops `IRQF_ONESHOT`
from its interrupt, whose handler has no thread (the flag only tripped a
warning in `__setup_irq()` at every boot), and `0181` drops the all-zero
input header read once after every resume (the interrupt latched in
suspend fires), at debug level instead of as two errors and a bus error.

`0182` (2026-12-21, Bryson Faggart, pull request #11) registers each SDAM's
nvmem device up to the end of its memory: its offsets are the peripheral's
(the memory starts at 0x40), so the device file could not reach the upper
64 bytes of a 128-byte SDAM. The offsets do not change: `0169` reads, and
the reboot-mode cell writes, the same bytes as before.

`0183` (2026-12-21, Bryson Faggart, pull request #12) keeps the clock core
from disabling a parent it could not enable for a `CLK_OPS_PARENT_ENABLE`
parent switch: at every boot the DSI PHYs' PLLs, which cannot lock before
their PHY is set up, logged "already disabled / unprepared" warnings and
tainted the kernel.

`0180`-`0183` are kernel branch `duo2-contrib` (`duo2-stab-cand` + these
four), built as `7.3.4-duo2-g79c0ab88a`.

`0184` (2026-12-21) lets SMP pair with LE legacy pairing and a Temporary Key
given out of band, the way the Surface Slim Pen 2 pairs with the Surface Duo
2 ("AutoBond", touch/README.md): user space gives the TK as the P-192
randomizer of Add Remote OOB Data (extended form) with a zero P-192 hash for
an LE address; SMP then leaves Secure Connections out, sets its OOB flag,
and when the peer's flag is set too uses the TK, MITM protected, without
asking user space. The TK is used for one pairing. Not in Secure
Connections Only mode (no legacy pairing there); removed OOB entries are
freed with `kfree_sensitive()`. Branch `duo2-pen-oob` (`duo2-contrib` + it),
built as `7.3.4-duo2-g256d4385f` (review round 1: the SC Only refusal and
`kfree_sensitive()`; the first version, `7.3.4-duo2-g49a48d4a2`, is
`duo2-pen-oob-r0`; the new one booted on the phone on 2026-12-21 with the
health check passed, IMS and WiFi up and the pen's AutoBond bond kept, no
pairing made with it yet). Tried on the phone with the first version: the pen
paired in about a second (an authenticated legacy key) every time; before
it, with the TK in the wrong byte order, the pen answered "Confirm Value
Failed", so both sides really used the out-of-band key.

## Classes

| Class | Meaning | Patches |
| --- | --- | --- |
| 1 | Upstreamable driver, binding or DT change (as it is, or after the work in the notes) | 104 |
| 2 | `BRING-UP:` device-local workaround, diagnostic or vendor code; not for upstream as it is (every such subject starts with `BRING-UP:`) | 58 |
| 3 | Backport or cherry-pick of someone else's posted or out-of-tree work | 22 |

The **Upstream** column says what to do with it:

- **first**: self-contained, against upstream code; send on its own (most are
  bug fixes, measured on the Surface Duo 2).
- **series**: upstreamable, but goes with the patches it depends on (a new
  driver and its follow-ups are folded together before sending).
- **rework**: needs real changes first (a binding, a different design).
- **track**: someone else's; follow its upstream fate, drop it when merged.
- **no**: bring-up only.

## Send first

The smallest, clearest fixes to upstream code, each standing alone:

1. `0114` rtc: interface: Release the wakeup source when reading the time fails
2. `0126` scsi: ufs: qcom: Don't enable the clocks again while they are enabled
3. `0009` iommu/arm-smmu-qcom: Add SM8350 MDSS compatible to the identity-domain list
4. `0036` arm64: dts: qcom: sm8350: Fix the IPA interrupt
5. `0130`, `0007` the upstream Surface Duo 2 DT: L5B's name, S11B's maximum
6. `0021` clk: qcom: gcc-sm8350: Use retention for the PCIe power domains
7. `0119` power: supply: qcom_battmgr: Return the firmware's answer from the charge thresholds
8. `0035` net: qrtr: ns: Retry the announcement to a node that cannot receive it yet
9. `0124`, `0125` drm/msm/dpu: the command-mode CTL fixes
10. `0085` ASoC: qcom: qdsp6: q6asm-dai: Offer 24-bit PCM as S32_LE, not S24_LE
11. `0031`, `0032`, `0107` q6afe and wsa883x fixes
12. `0131`, `0132` wifi: ath11k regulatory fixes
13. `0134` leds: flash: leds-qcom-flash torch resolution
14. `0127` drm/msm/dsi/phy: Unprepare the interface clock across system sleep
15. `0139`, `0140` media: iris: the HFI Gen1 error-state fixes
16. `0141`, `0144` usb: dwc3: the qcom glue fixes (reset after remove, the VBUS override)
17. `0155`, `0157` scsi: ufs: core: the ufs-rpmb fixes (the bus nobody registers, the unit attention)

Then the RFCs that change behaviour for other boards too: `0020` and `0117`
(PCI: qcom), `0112` (drm/msm command-mode enable), the qrtr wakeup set
(`0115`, `0123`, `0128`), `0142` (the flattened SM8350 USB nodes, which the
HDK, MTP and Xperia boards share) and `0147` (dwc3-qcom powers a controller
behind a role switch down while nothing is attached). The GPU recovery fixes `0039`-`0041` follow
`0038` (Nico Angelo Dela Cruz's posted fix they build on).

## Where the backports come from

| # | Source |
| --- | --- |
| 0012 | The OnePlus 9 Pro port (author bluelightsaber; no Signed-off-by), after Dmitry Baryshkov's "wifi: ath11k: enable support for WCN6851" (lkml, June 2026): replace it with that series once merged |
| 0038 | Nico Angelo Dela Cruz, freedreno, 2026-11-02, 1/4 of "drm/msm: fix GPU recovery deadlocks, add a8xx crash dumps" (https://lore.kernel.org/all/20261101175553.53746-2-nicoangelodelacruz@gmail.com/), backported to v7.3 |
| 0045 | Fenglin Wu, linux-input, "input: misc: Add Qualcomm SPMI PMIC haptics driver" RESEND v7 2/2 (https://patchwork.kernel.org/project/linux-input/patch/20261103-qcom-spmi-haptics-v7-2-418de67ef84a@oss.qualcomm.com/), as posted |
| 0138 | Hungyu Lin, "media: iris: cancel sys error work on driver removal", in linux-next as 4524809316482b64ff092afb7e7b0525ce137c75 (Bryan O'Donoghue's tree), cherry-picked as it is |
| 0086-0103 | The out-of-tree q6voice series as collected in sc7280-mainline/linux PR #35 (postmarketOS): Stephan Gerhold's msm8916-mainline commits (`0086`-`0093`, cherry-pick ids in the messages), Otto Pflüger's VoiceMMode1 (`0094`, msm8953-mainline), Richard Acayan's CVD 2.3 and API updates (`0095`-`0101`), Bhushan Shah's (`0102`) and Val Packett's (`0103`) |
| 0252 | David Collin, "usb: dwc3: host: fix dangling xhci pointer on init failure", upstream a3fee4e3cebe7094864b0c9d0a6176fc7941ff45, cherry-picked as it is |
| 0273 | Xilin Wu, "drm/msm/dp: Initialize the debugfs connector pointer", upstream c2f772ec52898a3f6967d17035da7b739465f81c, cherry-picked as it is |
| 0274 | Joonhoe Kim, "power: supply: qcom_battmgr: Allow setting the USB input current limit", upstream be5e7367bcebc6f51c5ab809e1898eb716ff4409, backported to v7.3.4 (same code, other context) |

Unapplied work in progress lives in `kernel/drafts/` (GPU, video codec, pen
charger). The video drafts `0006` and `0009` are applied now, as `0138` and
`0139`.

## Before sending anything

- **Signed-off-by (DCO).** None of the author's own patches carries one: only
  the human author can certify the Developer Certificate of Origin
  (Documentation/process/submitting-patches.rst, coding-assistants.rst). The
  author adds it himself, for example on a copy of the branch:
  `git rebase v7.3.4 --exec 'git commit --amend --no-edit -s'`.
- **Assisted-by.** The patches written with an AI assistant carry
  `Assisted-by: Claude:claude-opus-5-5`, the tag the kernel asks for
  (Documentation/process/coding-assistants.rst).
- **Fixes: tags** for `0007`, `0036` and `0130` (and wherever a fix names a
  regression): this tree's history starts at v7.3, so the original commits
  have to be looked up in mainline. `0166`, `0167` and `0176` carry theirs.
- **Bindings** missing for compatibles the series uses:
  `microsoft,elgin-panel`, `sony,imx481`, `sony,imx563`,
  `qcom,smp2p-sleepstate`, `qcom,sm8350-camss`, `qcom,sm8350-camcc`,
  `qcom,sm8350-cci`, `qcom,sm8350-sndcard`, `qcom,sm8350-lpass-wsa-macro`,
  `qcom,sm8350-lpass-va-macro`, `qcom,sm8350-lpassaudiocc`,
  `qcom,pm8350b-haptics` (on top of the haptics series), the q6voice ones
  (`qcom,q6mvm`, `qcom,q6cvs`, `qcom,q6cvp`, `qcom,q6voice-dais`), the
  vendor `hid-over-spi`, `fpc,fpc1020` (and the `fpc` vendor prefix) and
  `qcom,pmic-pon-log`. Binding changes made inside DT patches (`0060`,
  `0062`, `0068`, ...) go into patches of their own.
- **MAINTAINERS** entries for the new drivers (elgin panel, imx48x,
  camcc-sm8350, smp2p-sleepstate).

## checkpatch

`scripts/checkpatch.pl --strict` over the whole series (run in the kernel
tree at the series' head):

| | errors | warnings | checks |
| --- | ---: | ---: | ---: |
| `duo2` (before) | 263 | 364 | 146 |
| `duo2-clean` | 120 | 97 | 56 |

CI runs it on the patches a change adds or edits (`scripts/check-patches
--base REF`) and fails on a new finding. Run on a patch inside this repository,
`checkpatch.pl` takes the tracked file for source code and reports only false
trailing whitespace; the script checks copies outside it.

What is left, and why:

- 114 errors are the missing Signed-off-by lines (above), on purpose.
- The third-party patches (class 3) are kept as taken: their findings
  (`MODULE_LICENSE("GPL v2")`, missing commit descriptions, long lines) are
  their authors'.
- Missing bindings and MAINTAINERS entries (above); "DT binding docs ...
  should be a separate patch" where a DT patch extends a binding.
- False positives: the list-building macros of q6voice-dai (`0104`, `0106`:
  "Macros with complex values"), constant macro arguments (`0037`), the
  spi-hid trace header's `TRACE_EVENT` layout, an upstream commit id quoted
  from a stable tree (`0031`), a firmware log line quoted with its own
  spelling (`0036`).
- Kept to match the files around them: the long `/bits/ 8` port lines of
  the SoundWire node (`0029`) and the `qcom,protection-domain` lines (`0108`),
  which sm8250.dtsi / sm8450.dtsi and sm8350.dtsi write the same way;
  upstream's own double assignment in leds-qcom-flash (`0134`).
- Not style, so left for a later change: `kzalloc` to `kzalloc_obj` in
  q6voice (`0105`), the vendor driver's CamelCase descriptor fields (the HID
  over SPI specification's names), its lock comments and its ftrace-like
  `dev_info`.

## The patches

| # | Class | Subsystem | Purpose | Upstream | Notes |
| --- | --- | --- | --- | --- | --- |
| 0001 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add the charger, USB-C, WiFi, BT and keys | series | board DT: fold 0006 in; split per function for review |
| 0002 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Put the USB controller in peripheral mode | no | bring-up DTB variant / USB console workaround |
| 0003 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add variants without the USB-C graph, with MDSS held | no | bring-up DTB variant / USB console workaround |
| 0004 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add a variant without dispcc | no | bring-up DTB variant / USB console workaround |
| 0005 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add variant H without PCIe | no | bring-up DTB variant / USB console workaround |
| 0006 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Keep S2E at the bootloader's 1.012 V | series | fold into 0001 (S2E is added there) |
| 0007 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Raise the S11B maximum to the stock 1.012 V | first | fixes the upstream board DT; needs a Fixes: tag |
| 0008 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Run variant H at USB 2.0 only | no | bring-up DTB variant / USB console workaround |
| 0009 | 1 | iommu/arm-smmu-qcom | Add SM8350 MDSS compatible to the identity-domain list | first |  |
| 0010 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Disable usb_2 in variant H | no | bring-up DTB variant / USB console workaround |
| 0011 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add bring-up variant I | no | bring-up DTB variant / USB console workaround |
| 0012 | 3 | wifi: ath11k | add WCN6855 hw1.1 (WCN6851 / QCA6490 v1) support (bluelightsaber) | track | from the OnePlus 9 Pro port (no Signed-off-by); replace with Dmitry Baryshkov's WCN6851 series once merged |
| 0013 | 1 | drm/panel | Add driver for the Microsoft Surface Duo 2 panels | series | needs a DT binding (microsoft,elgin-panel); fold 0037, 0044, 0054, 0111 in |
| 0014 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Enable the displays | series | board DT series (with the driver it needs) |
| 0015 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add bring-up variant J with dispcc | no | bring-up DTB variant / USB console workaround |
| 0016 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Enable the GPU | series | board DT series (with the driver it needs) |
| 0017 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Enable the PMIC RTC | series | board DT series (with the driver it needs) |
| 0018 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Leave the gauge buses to the ADSP | series | board DT series (with the driver it needs) |
| 0019 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Load the IPA firmware | series | board DT series (with the driver it needs) |
| 0020 | 1 | PCI: qcom | Do not advertise native hot-plug on the Root Ports | first | affects every qcom PCIe host: RFC to linux-pci |
| 0021 | 1 | clk: qcom: gcc-sm8350 | Use retention for the PCIe power domains | first |  |
| 0022 | 2 | HID: spi-hid | Add Microsoft's HID over SPI driver of the Surface Duo 2 | no | Microsoft's vendor HID-over-SPI driver; to be replaced by the upstream spi-hid transport |
| 0023 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add the touch digitizer | no | vendor binding (hid-over-spi) for the BRING-UP driver |
| 0024 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Clock the high-speed-only USB PIPE from UTMI | no | bring-up DTB variant / USB console workaround |
| 0025 | 2 | soc: qcom: smp2p-sleepstate | Tell remote processors whether the APSS is awake | rework | needs a binding and a home (soc/qcom); the downstream concept, rewritten |
| 0026 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add the SLPI sleepstate SMP2P entries | rework | needs a binding and a home (soc/qcom); the downstream concept, rewritten |
| 0027 | 2 | ASoC: dt-bindings: qcom | Add the SM8350 LPASS WSA/VA macros and sound card | rework | audio: fallback compatibles and LPASS layout need the bindings discussed first |
| 0028 | 2 | ASoC: qcom: sm8250 | Add the SM8350 sound card | rework | audio: fallback compatibles and LPASS layout need the bindings discussed first |
| 0029 | 2 | arm64: dts: qcom: sm8350 | Add the LPASS WSA and VA macros and the WSA SoundWire | rework | audio: fallback compatibles and LPASS layout need the bindings discussed first |
| 0030 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add the speakers and microphones | rework | audio: fallback compatibles and LPASS layout need the bindings discussed first |
| 0031 | 1 | ASoC: qcom: q6afe | Order the LPASS core vote handle, accept the devote | first | follow-up to upstream f3c7bee984aa |
| 0032 | 1 | ASoC: codecs: wsa883x | Initialise an amplifier that attaches while suspended | first |  |
| 0033 | 2 | dt-bindings: clock: qcom,sc8280xp-lpasscc | Add the SM8350 LPASS audio CSR | rework | audio: fallback compatibles and LPASS layout need the bindings discussed first |
| 0034 | 2 | arm64: dts: qcom: sm8350 | Reset the WSA SoundWire clock gate | rework | audio: fallback compatibles and LPASS layout need the bindings discussed first |
| 0035 | 1 | net: qrtr: ns | Retry the announcement to a node that cannot receive it yet | first |  |
| 0036 | 1 | arm64: dts: qcom: sm8350 | Fix the IPA interrupt | first | fixes upstream sm8350.dtsi; needs a Fixes: tag |
| 0037 | 1 | drm/panel: microsoft-elgin | Add the 90 Hz mode | series | fold into 0013 (driver not upstream yet) |
| 0038 | 3 | drm/msm | don't wait for a fault devcoredump during GPU recovery (Nico Angelo Dela Cruz) | track | posted to freedreno (1/4 of "drm/msm: fix GPU recovery deadlocks"); drop once merged |
| 0039 | 1 | drm/msm/a6xx | Bound the GMU waits on a pending fault devcoredump | first | send after (or with) 0038, which they build on |
| 0040 | 1 | drm/msm | Don't start the CP when hw_init failed | first | send after (or with) 0038, which they build on |
| 0041 | 1 | drm/msm/a6xx | Force the GMU off after a GPU_SET OOB timeout | first | send after (or with) 0038, which they build on |
| 0042 | 2 | drm/msm/a6xx | Log the OOB latency, add a timeout knob and a GMU dump | no | diagnostics only |
| 0043 | 2 | HID: spi-hid | Keep the digitizer off long enough, quieten per-report logging | no | Microsoft's vendor HID-over-SPI driver; to be replaced by the upstream spi-hid transport |
| 0044 | 1 | drm/panel: microsoft-elgin | Leave the reset line alone until the first prepare | series | fold into 0013 (driver not upstream yet) |
| 0045 | 3 | input: misc | Add Qualcomm SPMI PMIC haptics driver (Fenglin Wu) | track | posted to linux-input (RESEND v7 2/2); drop once merged |
| 0046 | 1 | Input: qcom-spmi-haptics | Advertise the FF_SINE waveform | series | on top of 0045: send as replies to that series once it is merged |
| 0047 | 1 | dt-bindings: input: qcom,spmi-haptics | Add the PM8350B haptics | series | on top of 0045: send as replies to that series once it is merged |
| 0048 | 1 | Input: qcom-spmi-haptics | Add the PM8350B (HAP520) haptics | series | on top of 0045: send as replies to that series once it is merged |
| 0049 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Enable the haptics | series | board DT series (with the driver it needs) |
| 0050 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Enable the video codec | series | board DT series (with the driver it needs) |
| 0051 | 1 | dt-bindings: media: qcom,sm8250-venus | Allow dma-coherent | first |  |
| 0052 | 1 | arm64: dts: qcom: sm8350 | Mark the video codec dma-coherent | first |  |
| 0053 | 1 | arm64: dts: qcom: sm8350 | Add the CPU capacities and dynamic power coefficients | first |  |
| 0054 | 1 | drm/panel: microsoft-elgin | Keep a brightness set while the panel is off | series | fold into 0013 (driver not upstream yet) |
| 0055 | 1 | mfd: qcom-pm8008 | Make the interrupt optional | series | with the camera series (PM8008 without interrupt) |
| 0056 | 1 | arm64: dts: qcom: sm8350 | Add the QUP SE18 I2C controller | series | with the camera series |
| 0057 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add the camera PMICs | series | board DT series (with the driver it needs) |
| 0058 | 1 | media: qcom: camss | Add SM8350 support | series | SM8350 camera series: fold 0066/0067 into 0059, 0073/0078 into 0058, 0074 into 0068; split bindings out of the DT patches |
| 0059 | 1 | clk: qcom | Add the SM8350 camera clock controller | series | SM8350 camera series: fold 0066/0067 into 0059, 0073/0078 into 0058, 0074 into 0068; split bindings out of the DT patches |
| 0060 | 1 | arm64: dts: qcom: sm8350 | Add the camera clock controller and the CCIs | series | SM8350 camera series: fold 0066/0067 into 0059, 0073/0078 into 0058, 0074 into 0068; split bindings out of the DT patches |
| 0061 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Enable the CCIs and the camera EEPROMs | series | board DT series (with the driver it needs) |
| 0062 | 1 | arm64: dts: qcom: sm8350 | Add the camera subsystem | series | SM8350 camera series: fold 0066/0067 into 0059, 0073/0078 into 0058, 0074 into 0068; split bindings out of the DT patches |
| 0063 | 1 | arm64: defconfig | Enable the SM8350 camera clock controller | series | SM8350 camera series: fold 0066/0067 into 0059, 0073/0078 into 0058, 0074 into 0068; split bindings out of the DT patches |
| 0064 | 2 | media: i2c | Add a power and identification driver for the IMX481 / IMX563 | rework | imx48x base (power + identification); the driver loads the module maker's register tables as firmware |
| 0065 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add the camera sensors and enable CAMSS | rework | board camera DT for the out-of-tree imx48x driver |
| 0066 | 1 | clk: qcom: camcc-sm8350 | Use the shared RCG ops and the MX power domain | series | SM8350 camera series: fold 0066/0067 into 0059, 0073/0078 into 0058, 0074 into 0068; split bindings out of the DT patches |
| 0067 | 1 | clk: qcom: camcc-sm8350 | Give the PLLs their configurations | series | SM8350 camera series: fold 0066/0067 into 0059, 0073/0078 into 0058, 0074 into 0068; split bindings out of the DT patches |
| 0068 | 1 | media: qcom: camss | Add the TPG 1.0.2 of SM8350 | series | SM8350 camera series: fold 0066/0067 into 0059, 0073/0078 into 0058, 0074 into 0068; split bindings out of the DT patches |
| 0069 | 1 | arm64: dts: qcom: sm8350 | Add the camera test pattern generators | series | SM8350 camera series: fold 0066/0067 into 0059, 0073/0078 into 0058, 0074 into 0068; split bindings out of the DT patches |
| 0070 | 2 | media: qcom: camss | Add receiver and PHY diagnostics | no | diagnostics only |
| 0071 | 1 | media: i2c: imx48x | Stream with the camera module's register tables | rework | imx48x: needs a binding and in-driver register lists before upstream |
| 0072 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add the ultrawide camera's endpoint | rework | board camera DT for the out-of-tree imx48x driver |
| 0073 | 1 | media: qcom: camss | Set the SM8350 camera NoC clock rates | series | SM8350 camera series: fold 0066/0067 into 0059, 0073/0078 into 0058, 0074 into 0068; split bindings out of the DT patches |
| 0074 | 1 | media: qcom: camss | Support a TPG on C-PHY trios, use three on SM8350 | series | SM8350 camera series: fold 0066/0067 into 0059, 0073/0078 into 0058, 0074 into 0068; split bindings out of the DT patches |
| 0075 | 1 | arm64: dts: qcom: sm8350 | Set the camera slow AHB clock rate | series | SM8350 camera series: fold 0066/0067 into 0059, 0073/0078 into 0058, 0074 into 0068; split bindings out of the DT patches |
| 0076 | 1 | media: i2c: imx48x | Per-mode colour order, solid colour, model name, IMX563 timing | rework | imx48x: needs a binding and in-driver register lists before upstream |
| 0077 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add all four cameras' endpoints | rework | board camera DT for the out-of-tree imx48x driver |
| 0078 | 1 | media: qcom: camss | Keep the SM8350 PHY timer at 300 MHz up to 2.5 Gb/s | series | SM8350 camera series: fold 0066/0067 into 0059, 0073/0078 into 0058, 0074 into 0068; split bindings out of the DT patches |
| 0079 | 2 | media: i2c: imx48x | Add debugfs register access | no | diagnostics only |
| 0080 | 1 | media: i2c: imx48x | Show the IMX563 test pattern over the whole frame | rework | imx48x: needs a binding and in-driver register lists before upstream |
| 0081 | 2 | media: qcom: camss | Mask the unmapped VC/DT interrupt in the diagnostics | no | diagnostics only |
| 0082 | 1 | media: i2c: imx48x | Retry the identification, defer on a busy CCI | rework | imx48x: needs a binding and in-driver register lists before upstream |
| 0083 | 1 | media: i2c: imx48x | Fix the per-mode colour order and crop, limit the IMX563's gain | rework | imx48x: needs a binding and in-driver register lists before upstream |
| 0084 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Set the camera rotation | rework | board camera DT for the out-of-tree imx48x driver |
| 0085 | 1 | ASoC: qcom: qdsp6: q6asm-dai | Offer 24-bit PCM as S32_LE, not S24_LE | first |  |
| 0086 | 3 | ASoC: qdsp6 | Add shared session management for q6voice services (Stephan Gerhold) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0087 | 3 | ASoC: qdsp6 | Add driver for Q6 Multimode Voice Manager (q6mvm) (Stephan Gerhold) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0088 | 3 | ASoC: qdsp6 | Add driver for Q6 Core Voice Processor (q6cvp) (Stephan Gerhold) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0089 | 3 | ASoC: qdsp6 | Add driver for Q6 Core Voice Stream (q6cvs) (Stephan Gerhold) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0090 | 3 | ASoC: qdsp6 | Add voice call functionality in Q6 Voice driver (Stephan Gerhold) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0091 | 3 | ASoC: qdsp6 | Add Q6 Voice DAI driver (v2.1) (Stephan Gerhold) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0092 | 3 | ASoC: qdsp6: q6voice | Add getter/setter for rx and tx ports (Vincent Knecht) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0093 | 3 | ASoC: qdsp6: q6voice-dai | Add controls for voice rx and tx ports (Vincent Knecht) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0094 | 3 | ASoC: qdsp6: q6voice-dai | Add VoiceMMode1 DAI (Otto Pflüger) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0095 | 3 | ASoC: qdsp6: q6cvp | add commands in cvd 2.3 (Richard Acayan) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0096 | 3 | ASoC: qdsp6: q6voice | add cvd 2.3 initialization sequence (Richard Acayan) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0097 | 3 | ASoC: qdsp6: q6cvp | add topology ID parameters to session functions (Richard Acayan) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0098 | 3 | ASoC: qdsp6: q6voice | pass new topology property to q6cvp (Richard Acayan) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0099 | 3 | ASoC: qdsp6: q6voice-dai | add ALSA controls for the topology ID (Richard Acayan) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0100 | 3 | ASoC: qdsp6: q6voice | Constify APR callback response data (Richard Acayan) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0101 | 3 | ASoC: qdsp6: q6voice | rename snd_soc_dapm_kcontrol_dapm() to snd_soc_kcontrol_to_dapm() (Richard Acayan) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0102 | 3 | ASoC: qdsp6: q6voice-dai | add routes for TX_CODEC_DMA_TX to VOICEMMODE1 (Bhushan Shah) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0103 | 3 | ASoC: qdsp6: q6voice | default to NONE topology for TX (Val Packett) | track | q6voice series (Stephan Gerhold, msm8916-mainline; sc7280-mainline PR #35), out of tree |
| 0104 | 1 | ASoC: qdsp6: q6voice-dai | Add VoiceMMode2 and the LPASS codec DMA ports | series | on top of the q6voice series: send to its maintainers |
| 0105 | 1 | ASoC: qdsp6: q6voice | Set up CVD 2.3 vocprocs from the back ends | series | on top of the q6voice series: send to its maintainers |
| 0106 | 1 | ASoC: qdsp6: q6voice | Add uplink and downlink mute switches | series | on top of the q6voice series: send to its maintainers |
| 0107 | 1 | ASoC: codecs: wsa883x | Keep the PA off without a DAC port | first |  |
| 0108 | 1 | arm64: dts: qcom: sm8350 | Add the Q6 voice services | series | needs the q6voice bindings first |
| 0109 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Enable voice calls and the earpiece | no | board voice routing; earpiece sharing SpkrLeft's ports |
| 0110 | 2 | ASoC: qdsp6: q6voice | Trace the voice services' messages | no | diagnostics only |
| 0111 | 1 | drm/panel: microsoft-elgin | Turn the display on only in enable | series | fold into 0013 (driver not upstream yet) |
| 0112 | 1 | drm/msm | Enable a command-mode panel only after its first frame | first | drm/msm: RFC (changes when command-mode bridges are enabled) |
| 0113 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Hold the panels in reset from boot | series | board DT series (with the driver it needs) |
| 0114 | 1 | rtc: interface | Release the wakeup source when reading the time fails | first |  |
| 0115 | 1 | dt-bindings: remoteproc: qcom,glink-edge | Add wakeup-source | series | qrtr wakeup series (binding + qrtr + SMD transport): RFC |
| 0116 | 1 | power: supply: qcom_battmgr | Wake the system when a charger comes or goes | first |  |
| 0117 | 1 | PCI: qcom | Keep the link in system suspend while an endpoint may wake it | first | RFC to linux-pci |
| 0118 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Wake on the modem and sensor DSP | series | board DT series (with the driver it needs) |
| 0119 | 1 | power: supply: qcom_battmgr | Return the firmware's answer from the charge thresholds | first |  |
| 0120 | 1 | power: supply: qcom_battmgr | Support Microsoft's charge hold on the Surface Duo 2 | series | device-specific firmware property: RFC |
| 0121 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add the board thermistors | series | board DT series (with the driver it needs) |
| 0122 | 2 | HID: spi-hid | Keep the interrupt off in system suspend | no | Microsoft's vendor HID-over-SPI driver; to be replaced by the upstream spi-hid transport |
| 0123 | 1 | net: qrtr | Wake the system on selected messages of a wakeup-source remote | series | qrtr wakeup series (binding + qrtr + SMD transport): RFC |
| 0124 | 1 | drm/msm/dpu | Clear a CTL's interface paths before a display sets it up | first |  |
| 0125 | 1 | drm/msm/dpu | Keep the command-mode ctl start count in step | first |  |
| 0126 | 1 | scsi: ufs: qcom | Don't enable the clocks again while they are enabled | first |  |
| 0127 | 1 | drm/msm/dsi/phy | Unprepare the interface clock across system sleep | first |  |
| 0128 | 1 | net: qrtr | Report request and indication wakeups as wakeup sources of their own | series | qrtr wakeup series (binding + qrtr + SMD transport): RFC |
| 0129 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Drop the always-on display rails from variant J | no | bring-up DTB variant / USB console workaround |
| 0130 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Name L5B after itself | first | fixes the upstream board DT; needs a Fixes: tag |
| 0131 | 1 | wifi: ath11k | Don't intersect a country with a world roaming default | first |  |
| 0132 | 1 | wifi: ath11k | Keep a user's country that 11d had already set | first |  |
| 0133 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Enable the camera flash LED | series | board DT series (with the driver it needs) |
| 0134 | 1 | leds: flash: leds-qcom-flash | Use the 12.5 mA resolution for torch on 4ch rev 0.1 | first |  |
| 0135 | 1 | dt-bindings: crypto: ice | Document the SM8350 Inline Crypto Engine | series | with 0136 |
| 0136 | 1 | arm64: dts: qcom: sm8350 | Add the UFS Inline Crypto Engine | series | with 0135; on the Surface Duo 2: ICE v3.2.0, raw keys (the HWKM is not usable), AES-256-XTS for fscrypt with -o inlinecrypt; what it writes reads back through blk-crypto-fallback (standard XTS) |
| 0137 | 2 | HID: spi-hid | Do not return from perf_mode_store with the lock held | no | Microsoft's vendor HID-over-SPI driver (fixes 0022's sysfs store: a non-number left input_lock held with IRQs off) |
| 0138 | 3 | media: iris | cancel sys error work on driver removal (Hungyu Lin) | track | in linux-next (4524809316482b64ff092afb7e7b0525ce137c75); drop once it reaches the stable tree the series is based on |
| 0139 | 1 | media: iris | Give buffers back as QUEUED when start_streaming() fails in the error state | first | the vb2 done-list warning after an undecodable stream (10-bit, interlaced) on the Gen1 decoder |
| 0140 | 1 | media: iris | Treat a watchdog interrupt on HFI Gen1 as a system error | first | a crashed firmware is rebooted as on Gen2; before, the decoder stayed dead and runtime PM failed every autosuspend until the next boot |
| 0141 | 1 | usb: dwc3: qcom-legacy | Don't leave the controller in reset after remove | first | an unbind left the GDSC unable to power on again |
| 0142 | 1 | arm64: dts: qcom: sm8350 | Flatten the USB controller nodes | series | touches the HDK, MTP and Xperia boards too (test on one of them); with 0145 |
| 0143 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Follow the flattened USB node | no | bring-up DTB variant / USB console workaround |
| 0144 | 1 | usb: dwc3: qcom | Keep the VBUS override clear unless the role is device | first |  |
| 0145 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Take the USB role from UCSI | series | board DT series; needs 0142 (and 0144, 0147 for replugs to work) |
| 0146 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Let variant J take the USB role from UCSI | no | bring-up DTB variant / USB console workaround |
| 0147 | 1 | usb: dwc3: qcom | Power the controller down while the role switch reports no partner | first | after 0144; RFC to linux-usb (changes runtime PM for every dwc3-qcom behind a role switch) |
| 0148 | 1 | wifi: ath11k | recover when the firmware stops answering WMI commands | first | three WMI timeouts in a row queue the reset work a crash does; seen once after ~19 h up (frames -ENOMEM, WMI credits never back, no RDDM) |
| 0149 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Limit the WLAN link to Gen2 | series | board DT series; cnss2 keeps this link at Gen2; at Gen3: CmpltTO / RxErr, then firmware crashes, once a failed recovery and a wedged system |
| 0150 | 2 | misc | Add a driver for TEE-driven FPC1020 fingerprint sensors (`fpc1020_tee`, /dev/fpc1020) | no | the fingerprint reader's host side: supply, reset (FPC's timing), interrupt count by read/poll, a wake source while open; the user interface and the binding would need agreeing first |
| 0151 | 2 | misc: fpc1020_tee | Hand out the auth-token key from keymaster64 | no | the one request the stock HAL sends keymaster64 (KEYMASTER_GET_AUTH_TOKEN_KEY, fingerprint) over qcom_scm's exported QSEECOM calls, without the qcom_qseecom device (uefisecapp stays unbound) |
| 0152 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add the fingerprint sensor | no | reset gpio9, IRQ gpio27, S10B, as the stock DT; `fpc,fpc1020` has no binding |
| 0153 | 2 | efi/libstub | Let Qualcomm firmware release its TrustZone listeners (`efi=qcom_release_listeners`) | rework | signals the event group c1e2200d-ef9d-448b-b646-cd6e5d2783e9 before the final memory map: Qualcomm's DXE core signals it in ExitBootServices, the WOA UEFI's Project Mu core never does, so the UFS driver's RPMB (0x2000) and GPT (0x2001) listeners stayed registered on freed boot services memory. Upstream would want it as a firmware quirk (DMI / a config table), not an option |
| 0154 | 2 | firmware: qcom: scm | Serve QSEECOM listener requests | rework | register / unregister a kernel listener (SMC 0x32000206 / 0x32000202) and serve INCOMPLETE answers in qcom_scm_qseecom_call() (response 0x32000203), as the UEFI's ScmDxe does; blocked calls still only warned about. Upstream: an API review with the qseecom maintainers |
| 0155 | 1 | scsi: ufs: core | Don't put the RPMB devices on a bus nobody registers | first | with CONFIG_RPMB=y, 7.3.4's ufs-rpmb fails "cannot add device 'ufs_rpmb0' to unregistered bus 'ufs_rpmb'" and no region reaches the RPMB subsystem |
| 0156 | 2 | misc: fpc1020_tee | Pass gatekeeper commands for one user to keymaster64 | no | FPC1020_IOC_GATEKEEPER: enroll / verify / delete_user for uid 0x4f440001 only, the RPMB listener (0x2000) registered for the call and served through the RPMB subsystem's UFS region 0 (counter reads, authenticated reads and writes only) |
| 0157 | 1 | scsi: ufs: core: rpmb | Send a command again after a unit attention | first | the first SECURITY PROTOCOL command after a reset or power cycle met CHECK CONDITION, UNIT ATTENTION (asc 0x29, ascq 0x01: power on) and failed, every boot; sent again up to three times as Android's librpmb does, other sense data logged |
| 0158 | 2 | firmware: qcom: scm | Say why a QSEECOM call failed | no | after 0154: the secure world's own error code of a failed QSEECOM call (lost in the errno), the failed listener request and the refused response logged; `qcom_scm.qseecom_trace` (root, off) logs every call and its answer |
| 0159 | 2 | misc: fpc1020_tee | Say which RPMB request failed | no | after 0156: every failed RPMB read or write logged by its shape (never a frame), counted in the gatekeeper summary; `rpmb_trace` (root, off) logs every request |
| 0160 | 2 | misc: fpc1020_tee | Send a failed RPMB read transfer again | no | after 0159: up to three tries per read transfer, as librpmb; writes are retried by TrustZone itself (it reads the counter again) |
| 0161 | 2 | misc: fpc1020_tee | Read gatekeeper maps as canonical CBOR only | no | after 0156: shortest-form heads, keys ascending and below 24, only the command's own keys with their types, nothing after the map, a uid within 32 bits, the reserved field 0; anything else -EINVAL before TrustZone sees it |
| 0162 | 2 | misc: fpc1020_tee | Keep a stuck RPMB listener apart from the device | no | after 0156: the listener (and its buffer) is allocated on its own; if TrustZone refuses to unregister it, it and the module stay, and its handler fails once the device is gone instead of using freed memory |
| 0163 | 2 | misc: fpc1020_tee | Send keymaster64 nothing while the RPMB listener is taken | no | after 0162: one send path for the auth-token key and gatekeeper that registers the RPMB listener (0x2000) first and sends nothing when it is taken (a boot without `efi=qcom_release_listeners`) or stuck |
| 0164 | 2 | misc: fpc1020_tee | Refuse RPMB reads without a reliable write count | no | after 0159: a region that reports no reliable write count (0) refuses the read instead of dividing by it |
| 0165 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add the pen charger | no | TLMM GPIO 39 (active low) as a regulator-fixed, a regulator-output consumer at /sys/devices/platform/pen-charger/state; off at boot (power/duo2-pen-charger switches it, on by default); CONFIG_REGULATOR_USERSPACE_CONSUMER; proven: the docked pen's LED lights |
| 0166 | 1 | wifi: ath11k | keep the registered hw when the core fails to start in a recovery | first | the error paths of ath11k_core_start() / ath11k_core_qmi_firmware_ready() freed the hw mac80211 still had registered; mac80211's restart work then oopsed on it (2026-12-18 reset); ath11k_core_pdev_create()'s error path no longer unregisters a hw the recovery kept registered (a double unregister on removal, reachable where spectral / CFR init can fail). Fixes: 0366f42640a4. Tried: a failed restart (injected) leaves WARNs and the interfaces down, no oops |
| 0167 | 1 | wifi: ath11k | keep the SRNG memory when a crash recovery fails | first | the reconfigure error path freed the ring configuration and pointer memory that the next recovery reuses (ath11k_hal_srng_clear()); also sets ATH11K_FLAG_CRASH_FLUSH again, where the start fails (before the error path stops the copy engines), so WMI and frames fail at once. Fixes: 32be3ca4cf78. Tried with 0166: the phone stayed up with WiFi down until the try watchdog rebooted it |
| 0168 | 1 | arm64: dts: qcom: sm8350 | Keep ASPM L0s off on the PCIe root ports | series | `aspm-no-l0s` on both root ports, as the vendor DT's qcom,no-l0s-supported; L1 and L1.1 / L1.2 stay. Tried: the link at 5 GT/s with ASPM L1 only, WiFi 54 MB/s; the error rate over hours not measured yet |
| 0169 | 2 | soc: qcom | Add a PMIC power-on and reset history logger | no | `qcom-pmic-pon-log`: reads the PBS log FIFO of a gen3 PON PMIC through its SDAM nvmem (read only) and prints it at probe, oldest first; event codes from the vendor kernel's pmic-pon-log. Needs a binding before upstream. Tried (with 0170, 2026-12-19): the 29 entries at boot, matching `scripts/duo2-pon-log` |
| 0170 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Log the PMIC PON history | no | after 0169: `pmic-pon-log` on `pmk8350_sdam_5` (0x7400), as the vendor DT |
| 0171 | 2 | hung_task | Optionally wait before the panic a report calls for | no | `hung_task.panic_delay=<s>` (default 0; the kernel package's options set 40): khungtaskd sleeps between the report and the panic (at most 120 s), so the journal writes the report out before the cold reset. Diagnostic only. Tried: the parameter is set from the command line; the delayed panic itself not exercised |
| 0172 | 2 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Add a ramoops region | no | the stock kernel's 2 MiB at 0xa9000000 (conventional memory in the WOA UEFI's map), no-map: 1 MiB pmsg, 256 KiB console, three 256 KiB dump records, ECC. Linux's own reboots and panics are cold resets and lose it (the ECC check failed after one, 2026-12-18); for the secure side's warm resets: two of them kept it, ECC clean (2026-12-20, docs/TODO.md "Stability"). 0179 refuses it on a boot that could not reserve it |
| 0173 | 1 | PCI: qcom | Read the Root Port's T_POWER_ON with the legacy binding too | first | qcom_pcie_parse_legacy_binding() ignored `t-power-on-us`, so a legacy-binding Host Bridge (SM8350 and older) kept advertising its hardware's 0 us; read it from the first Root Port child node |
| 0174 | 1 | arm64: dts: qcom: sm8350-microsoft-surface-duo2 | Give the WLAN link a T_POWER_ON | series | after 0173: `t-power-on-us = <40>` on the Root Port; with 0 us (both ends' advertised value) the link logged receiver errors, bad TLPs and completion timeouts before firmware crashes |
| 0175 | 2 | PCI: qcom | Log the L1 substate timing base the vendor driver sets | no | diagnostic, reads only, a debug message (a resume may initialize the host again): AUX_CLK_FREQ (DBI 0xb40) read 0x14 = 20 MHz, as the vendor writes it, with the aux clock at 19.2 MHz; AMBA_ERROR_RESPONSE_DEFAULT (0x8d0) 0x9c00 |
| 0176 | 1 | interconnect: qcom: sm8350 | Link the gem_noc PCIe port to config_noc | first | qns_pcie (SLAVE_MEM_NOC_PCIE_SNOC) had no link to qnm_gemnoc_pcie, so no path reached xs_pcie_0 / xs_pcie_1: a host bridge naming its "cpu-pcie" path deferred its probe for good (of_icc_get: -EPROBE_DEFER). As SM8450. Fixes: d26a56674497 |
| 0177 | 1 | arm64: dts: qcom: sm8350 | Add the PCIe interconnect paths | series | after 0176: "pcie-mem" (MASTER_PCIE_n to EBI1) and "cpu-pcie" on both host bridges, as SM8450; pcie-qcom then votes the link's bandwidth (500 MB/s peak at Gen2 x1) in every RPMh set. Tried: probe, WiFi, the votes in interconnect_summary |
| 0178 | 1 | wifi: ath11k | don't suspend a device whose firmware is down | series | after 0166, 0167: a failed recovery keeps pdev->ar and leaves the radio OFF, so the next system suspend ran ath11k_core_suspend() and reaped the monitor status rings the recovery had freed (a NULL hal_srng in a PCI async suspend worker, user space frozen: a hang until the power key; found in review, not seen). Tried (2026-12-21, `7.3.4-duo2-g017eb5e40` with a test-only ath11k that fails the recovery's core start): "firmware is down, not suspending the device", the s2idle suspend and resume went through (qrtr-mhi's resume_early returned -5, nothing else), no oops. Skipped while ATH11K_FLAG_CRASH_FLUSH is set, and so are suspend_late / resume_early / resume for that suspend (ATH11K_FLAG_SUSPEND_SKIPPED); CRASH_FLUSH alone could not gate the resume side: a normal suspend's power-down sets it (the QMI server exit) |
| 0179 | 2 | pstore/ram | Refuse a no-map region the boot did not reserve | no | for 0172: a no-map node whose range is still System RAM (its reservation failed: with KASLR the EFI stub may place the kernel image there, about 0.7 % of boots) fails the probe, so ramoops never writes over the kernel; that boot runs without pstore. Tried: the region reserved and used as before on two boots; the refusal itself not exercised (it needs the image on the region). Upstream would rather have the reserved-memory core not create the device |
| 0180 | 2 | HID: spi-hid | Drop IRQF_ONESHOT from the hard-irq-only request | no | Microsoft's vendor HID-over-SPI driver: spi_hid_dev_irq() has no thread_fn, so the flag only tripped __setup_irq()'s WARN_ON_ONCE at every boot. Contributed (pull request #10) |
| 0181 | 2 | HID: spi-hid | Drop an all-zero input header quietly | no | Microsoft's vendor HID-over-SPI driver: after every resume the interrupt latched in suspend read an all-zero header, logged as two errors and a bus error; now a debug line. A valid header is never all zero (its sync byte is 0x5a). Contributed (pull request #10) |
| 0182 | 1 | nvmem: qcom-spmi-sdam | Make the whole memory reachable | first | the device took offsets within the peripheral (memory from 0x40) but was registered with the memory size only, so 0x80-0xbf of a 128-byte SDAM could not be read or written through the device file; the offsets stay the same, and in-kernel users (0169's nvmem_device_read(), the reboot-mode cell), which the size never limited, use the same bytes. Contributed (pull request #11) |
| 0183 | 1 | clk | Do not disable a parent that could not be enabled for a parent switch | first | CLK_OPS_PARENT_ENABLE: a failed enable of the old or new parent was ignored and the parent disabled afterwards; at every boot "dsi0_phy_pll_out_dsiclk already disabled / unprepared" (twice per DSI PHY) and a tainted kernel. A failed clk_core_prepare_enable() holds nothing, so skipping its disable keeps the counts balanced. Contributed (pull request #12) |
| 0184 | 1 | Bluetooth: SMP | Support LE legacy pairing with an out-of-band TK | first | Add Remote OOB Data takes a TK for an LE address (the P-192 randomizer, the P-192 hash zero); build_pairing_cmd() sets the OOB flag and leaves SC out for it, tk_request() uses it when both flags are set (MITM, no user confirmation), the TK is consumed by one pairing; a P-256 entry is used for SC only; never in SC Only mode; removed entries freed with kfree_sensitive(). Tried: AutoBond pairing of the Slim Pen 2, authenticated legacy LTK. Upstream: with a BlueZ mgmt-api.txt note |
| 0185 | 1 | media: iris | gen1: do not send stack contents in the frame commands | first | the empty-buffer packets were built on the stack with extradata address and size left unset: zeroed |
| 0186 | 1 | media: iris | gen1: print the firmware's last messages on a watchdog | first | on a firmware watchdog the firmware's debug queue is read before the core goes into the error state; printed with dev_dbg(), so nothing shows in this kernel (no DYNAMIC_DEBUG) without 0201. Contributed (0185-0197: pull request #17) |
| 0187 | 1 | media: iris | gen1: refuse a decoder capture start before the first sequence event | first | a capture STREAMON before the firmware's first sequence-changed event is refused instead of starting with unknown buffer requirements. A client that stops both queues and starts OUTPUT, then CAPTURE without waiting for the source change event (the documentation allows it; Chromium's V4L2VideoDecoder does so on a reset) gets -EBUSY; before, that order crashed the firmware. Not supported on purpose: the output set-up would have to move into the event handler. GStreamer starts CAPTURE first, and Chromium's V4L2StatefulVideoDecoder, which it uses for stateful decoders like this one, opens the device anew on every seek (both read in their sources, not tried) |
| 0188 | 1 | media: iris | fix a deadlock between core deinit and the interrupt thread | first | iris_core_deinit() held core->lock across disable_irq() while the IRQ thread waited for that lock: rmmod qcom_iris never returned on SM8350. 0202 does it without dropping the lock |
| 0189 | 1 | media: iris | gen1: keep frames that are not shown from user space | first | hidden VP9 frames (alt-ref) used a capture buffer and came out as extra broken pictures: the buffer goes back to the firmware |
| 0190 | 1 | media: iris | gen1: release the internal buffers when a decoder stops | first | the bin and scratch buffers were never released at a stop; the second set at the next start crashed the firmware on a seek |
| 0191 | 1 | media: iris | gen1: drop an unread source change when the session is unloaded | first | an unread source change of the old position was taken for the new stream's; dropped when the session is unloaded, kept over a mere flush |
| 0192 | 1 | media: iris | gen1: keep the internal buffers over a stop of the bitstream queue | first | a stop of only the bitstream queue leaves the session loaded: no second set of internal buffers at the start |
| 0193 | 1 | media: iris | give the reference buffers back to the firmware after a flush | first | reference buffers returned by a flush were not queued again, so no picture ever came after a seek |
| 0194 | 1 | media: iris | gen1: flush both sides when the capture queue stops | first | an output flush alone in the middle of decoding crashed the firmware: both sides are flushed unless a format change or drain is pending |
| 0195 | 1 | media: iris | no last buffer mark while the capture queue is being started | first | a buffer queued before the capture STREAMON was returned as the last one: the client got EPIPE for good |
| 0196 | 1 | media: iris | do not read past the end of the timestamp table | first | metadata_idx could be one past the table when a flushed buffer was looked up: random flags, sometimes the last buffer's |
| 0197 | 1 | media: iris | ask for a peak bandwidth, too | first | only an average was voted; with busy CPUs 4K VP9 was starved and the session lost: peak of twice the average. For every iris chip and the encoder too; no extra battery draw measured at 1080p30 |
| 0198 | 1 | media: iris | gen1: take back the format of a dropped source change | series | after 0191: the event was dropped, its format stayed, so the client's old capture buffers could be too small for a change it never saw (GStreamer queues them again right after a seek). The old format comes back with the drop. Also for a client that has read the event but still has its old buffers |
| 0199 | 1 | media: iris | gen1: forget the sub-states of an unloaded session | series | after 0191: a seek during a size change left DRC set, the next source change was ignored, and with 0187 every capture start was refused until the session was closed; started the other way round, a second set of internal buffers went to the firmware |
| 0200 | 1 | media: iris | gen1: end a drain when the bitstream queue stops | first | DRAIN stayed set after a seek of only the bitstream queue, and the next V4L2_DEC_CMD_STOP was refused. Kept once the firmware has reported the end: V4L2_DEC_CMD_START needs it |
| 0201 | 1 | media: iris | gen1: really print the last messages of a crashed firmware | series | after 0186: first the reason the firmware writes down itself (SFR: source file and line, at most 512 characters); then the messages as errors, on a watchdog and on a system error; at most 32 messages of 200 characters, never more than the packet holds, unprintable bytes escaped, no endless loop on a corrupt packet size |
| 0202 | 1 | media: iris | keep core->lock over the whole core deinit | series | replaces 0188's gap in the lock, in which an open() met a core without firmware that still counted as running: disable_irq() before the lock, enable_irq() after it |
| 0203 | 1 | media: iris | do not wait for the interrupt thread under core->lock | first | 0188's deadlock in the other callers of the power off: runtime and system suspend, a failed resume, a failed core init. A runtime suspend that finds the thread at work returns -EBUSY. Found by review, not seen to happen |
| 0204 | 1 | media: iris | gen1: start an unloaded decoder session afresh | first | H.264 and HEVC: after both queues stopped, a client that starts OUTPUT first and waits for the source change event waited for ever (the firmware reports only a format that differs), and 0187 refuses CAPTURE without the event. The firmware session is closed and opened again in that order. Started the other way round, CAPTURE could then not be restarted alone: a decoded picture now counts as the format being known |
| 0205 | 1 | media: iris | gen1: do not flush twice at a source change or a drain's end | series | after 0194, 0200: the firmware crashed on a second flush once the driver had flushed the output itself (a pending change of size, the end of a drain), and on an output flush alone in an unfinished drain. The session is unloaded (after the answer to the driver's own flush), or both sides are flushed |
| 0206 | 1 | media: iris | gen1: accept a picture without a buffer during a flush | first | with all capture buffers at the client, a flush made the firmware report its waiting picture in a buffer it does not own: "error in ftb done", the session lost. It ended nearly every run of 40 VP9 seeks in GStreamer; also with `0185`-`0197` alone |
| 0207 | 1 | media: iris | gen1: open a new session after a source change was dropped | first | a session unloaded with a source change still open was used again: VP9 then crashed the firmware now and then at the next flush (vpx_decoder.c:5655), H.264 and HEVC waited for ever at a change of size when CAPTURE was started first. Older than `0198`: also with `0185`-`0197` + 0206 |
| 0208 | 1 | dt-bindings: media | qcom,sm8250-venus: Add the non-pixel stream of SM8350 | first | a child node `non-pixel` for the codec's secure non-pixel stream (0x2104): a context bank and an owner of its own, so not one more entry of `iommus` |
| 0209 | 1 | iommu/arm-smmu-qcom | Support the non-pixel context of the SM8350 codec | first | that context's page tables are shared with CP_NON_PIXEL, read only; and a stream entry whose valid bit the firmware dropped at the first write is offered again once its S2CR names a context bank. The second part runs for every stream of the Qualcomm SMMUs other than the GPU's |
| 0210 | 1 | media: iris | Put the encoder's ARP buffer in the non-pixel context | first | the encoder's reset: the hardware accesses this buffer as CP_NON_PIXEL. Pages are lent to it until the firmware has confirmed the end of the session; if it has crashed, or its answer to SESSION_END is an error or missing, until the core is taken down (the recovery from a crash, or the driver's removal; a runtime suspend does not count: 200 KB per such session until then). Without 0211 the encoder refuses to start. The driver can no longer be unbound through sysfs |
| 0211 | 1 | arm64: dts: qcom | sm8350: Add the codec's non-pixel stream | first | the node of 0208 |
| 0212 | 1 | media: iris | do not call a crashed core uninitialised | first | an `open()` in the 10 ms between a firmware crash and its recovery set the state to DEINIT with the core powered: the recovery then started it on top of the old one (queues, power and interrupt taken twice), and since 0210 the encoder's pages could go back while the hardware still wrote to them. Older than this series. A firmware that does not start is taken down at once; one answer of the firmware wakes every waiter. For the decoder too |
| 0213 | 1 | media: iris | gen1: give the encoder the selected picture size | first | a 1920x1080 stream said 1920x1088, with GStreamer too: the selected crop goes to the firmware, as venus sends it, for input and output or for neither (the input alone is an upscale and crashes the firmware). A client that selects none (FFmpeg) still gets 1088 lines |
| 0214 | 1 | media: iris | gen1: let the firmware report its errors | first | the firmware refused good VP9 frames at random ("unsupported stream"), in plain playback and most of all in seeks: it polls too briefly for the hardware's header parser. With its error messages on, as venus always has them, it goes on and the pictures are right |
| 0215 | 1 | media: iris | take the core lock to look for an instance | first | a REQBUFS walked the list of open instances without the lock: a kernel oops (and a restart) while another client opened and closed the decoder in a loop. Older than this series |
| 0216 | 1 | media: iris | keep an instance until its last message is handled | first | close() freed the m2m context and then ended the session, and the interrupt thread could still hold an instance being freed: a use after free, for the decoder too |
| 0217 | 1 | media: v4l2-mem2mem | wait for the job work before freeing the device | first | v4l2_m2m_release() with the job work still queued or running: a use after free at close(), most likely after a crash of the firmware. In the core, for every m2m driver |
| 0218 | 1 | media: iris | open the session for VIDIOC_CREATE_BUFS, too | first | with CREATE_BUFS alone nothing checked the picture size and no session was opened, and yet the queues started; each such client left 200 KB lent to the non-pixel VM |
| 0219 | 1 | media: iris | give every session an id of its own | first | the id was a hash of the instance's address, which the next instance often gets again: a late answer went to the wrong session |
| 0220 | 1 | media: iris | decoder: keep the size of capture buffers up to date | first | S_FMT of OUTPUT changed the capture format's width and height, not its buffer size and stride |
| 0221 | 1 | media: iris | decoder: open a new session for another codec or size | first | after 0204, 0207. Another codec on an open device works with free buffers in every order; -EBUSY only while the session is loaded (OUTPUT alone stopped) and with gen2. The internal buffers could be sized for another codec than the firmware's |
| 0222 | 1 | media: iris | decoder: check that the capture buffers are large enough | first | when they go to the firmware, not only at QBUF: at STREAMON (-EINVAL), at a QBUF during a change of size (kept back), at V4L2_DEC_CMD_START after the stream has grown (-EBUSY, the internal buffers count too) |
| 0223 | 1 | media: iris | do not put a runtime PM reference twice | first | after a failed resume |
| 0224 | 1 | media: iris | gen1: ignore the events of closed sessions | first | an error of a session just closed restarted the core for everybody |
| 0225 | 1 | media: iris | gen1: limit the debug messages read at once | first | after 0214; a message shorter than a word is an error |
| 0226 | 1 | media: iris | give the buffers of a queue that did not start back as queued | first | a kernel warning when the capture queue cannot be started, after a crash for example; seen on the PC |
| 0227 | 1 | media: iris | send nothing to the sessions of a firmware that is gone | first | after a crash the new firmware got the commands to stop and end the old sessions, and close() waited seconds for answers; seen on the PC |
| 0228 | 1 | media: iris | decoder: limit the size that a client sets | first | S_FMT with 0 or 0xffffffff came to the firmware as a size of 0: an assertion (video_decoder.c:3375), and a kernel warning in vb2 at REQBUFS |
| 0229 | 1 | media: iris | gen1: hold the bitstream while the firmware has no output | first | CAPTURE stopped in the middle of a stream (or a drain under way) while bitstream still went to the firmware: it parsed it without capture buffers, and the hardware then wrote to an address that nobody had given it (context faults on stream 0x2500), or the firmware stopped. The bitstream waits in the driver now until CAPTURE runs again |
| 0230 | 1 | media: iris | gen1: keep the capture buffers until the session is loaded | first | CAPTURE started before OUTPUT, then QBUF: error 0x1006, "error in ftb done", the session lost |
| 0231 | 1 | media: iris | gen1: open a new session after a stream that made no sense | first | bitstream in which the firmware found no stream, then a new start: an assertion (video_decoder_utils.c:3056). Not seen since, the cause is likely, not proved |
| 0232 | 1 | media: iris | tell the clients of a lost session | first | after a crash of the firmware QBUF went on without an error, and a client could loop for ever: poll() and DQBUF report it now, for the encoder too |
| 0233 | 1 | media: iris | gen1: restart a firmware that does not answer | first | the firmware can hang without its watchdog: every later session waited in vain, until the module was loaded again. When a command gets no answer, and no other message came either, the driver restarts the core. Messages that wait for the interrupt thread mean that the firmware lives (review, fix 0003: a client that held its instance for a second made the driver restart the firmware for everybody) |
| 0234 | 1 | media: iris | gen1: no START command after a change of the format | first | changes 0222: V4L2_DEC_CMD_START after a source change is always -EBUSY. The firmware hears of the new format only when CAPTURE is started: error 0x1009, the session lost |
| 0235 | 1 | media: iris | gen1: skip pictures without a reference | first | a client that goes on after a drain in the middle of a VP9 stream: a division by zero in the firmware; H.264 pictures after a restart of CAPTURE and a drain at once: a write to an address the firmware made up. These pictures are given back without being decoded, up to the next key frame. A buffer with parameter sets alone is passed on, and does not count as a picture (review, fix 0004, changed). H.264 without IDR pictures: see "Known" below |
| 0236 | 1 | media: iris | gen1: keep capture buffers back while they are flushed | first | a QBUF of a large enough buffer between a source change and STREAMOFF, or a start of OUTPUT alone there (review, fix 0001): error 0x1009, the session lost. A QBUF at the end of a drain, or a START in that moment, which waits for the flush now (review, fix 0005, changed): in rare cases the firmware hung, in ordinary use of VP9 |
| 0237 | 1 | media: iris | gen1: open a new session for each start of a VP9 stream | first | after 0207, which missed a change of size that the firmware met while it was stopped: vpx_decoder.c:5655 at a later flush, in 21 of 38 rounds of the same calls; 0 of 20 with it |
| 0238 | 1 | media: iris | gen1: forget a drain that ends in a flush or a stop | first | the end of a drain that came during the flush of a stopped CAPTURE counted for the next drain, too: an output flush alone, and the firmware stopped (video_decoder.c:1577), in 9 of 9 rounds of the same calls; 0 of 10 with it. And the end of a drain, or a new format, that comes with the stop of the session is not answered with a flush, which cost the client its session |
| 0239 | 1 | media: iris | go on after a drain and a change of the format at once | first | OUTPUT alone started again after the end of a drain, as the V4L2 text has it for a seek, then another size, or any VP9 stream since 0237: the client waited for ever (review, fix 0002). Older than this series, but 0237 made it more common; gen2 has the same code and was not tried |
| 0240 | 1 | media: iris | take a buffer that was not sent off the queue | first | a QBUF just after a crash of the firmware: the buffer was completed twice, a kernel warning (review, fix 0006). Older than this series |
| 0241 | 1 | media: iris | gen1: queue the DPB buffers again after a drain | first | V4L2_DEC_CMD_START after the end of a drain sent the capture buffers only, not the internal ones that the flush had given back: no picture came any more. Older than this series, found by the new test that counts the pictures; how the real firmware behaves there is not known yet |
| 0242 | 1 | media: iris | decoder: mark the last buffer of every drain | first | after V4L2_DEC_CMD_START the next drain had no last buffer, and the client waited for ever; the encoder clears that note already. Older than this series, for gen2 too; found by the same test |
| 0243 | 1 | media: iris | gen1: send nothing to a session after its end | first | when the answer to SESSION_END was late, more commands went to the session that was gone, each waited for a second, and 0233 then took the firmware for hung and restarted it for everybody |
| 0244 | 1 | media: iris | gen1: a key frame that was flushed is still needed | first | 0235 took a key frame for decoded as soon as it was sent. If CAPTURE stopped before that, the next pictures reached the firmware without their references (second review of 2026-12-27; proved on the model by the case "key picture flushed", not seen on a phone) |
| 0245 | 1 | media: iris | wait for the end of a session, not for any answer | first | after 0243: a late answer to the command before it ended the wait at the close, and buffers were freed before the firmware had ended the session. Found by reading, not seen |
| 0246 | 1 | media: iris | gen1: tell the DPB buffers of two formats apart | first | a VP9 stream that changes its size without a key frame, in plain playback: a context fault or an assertion in the firmware at the second or third size, on the released kernel too. The firmware keeps old reference buffers over the change; the driver matched a returned buffer by its index alone, took a new one for an old one and freed memory still in use. Proved on a phone |
| 0247 | 1 | media: iris | gen1: flush both sides after a drain without a picture | first | CAPTURE (or both queues) stopped and started, a drain without a new picture, then the next H.264 picture, a key frame too: a write to nowhere. `0235` had taken it for a picture without its references. Proved on a phone |
| 0248 | 1 | media: iris | gen1: go on at a key frame after every drain and flush | first | corrects `0235`, `0241`, `0244`: the firmware forgets its references with the end marker of a drain in H.264 and HEVC, too, and when CAPTURE alone is stopped in the middle; the pictures up to the next key frame came out wrong. They are given back without being decoded. H.264 recovery points and HEVC CRA pictures are a start, without the leading pictures behind them; so is a VP9 intra-only frame that replaces all references, which `0235` skipped (the stream then never got a format, and STREAMON was -EBUSY). Proved on a phone |
| 0249 | 1 | media: iris | gen1: leave the buffers with the firmware after a drain | first | the driver answered the end of a drain with a flush and sent the same buffers again at START: with a slow client VP9 then stood still, and in rare cases the flush itself was not answered (3 times in some 140,000 drains). No flush there any more, but for an H.264 drain without a picture, which needs it (`0247`); a millisecond before one that follows the end of a drain at once. Proved on a phone for the standstill at START, likely for the flush without an answer |
| 0250 | 1 | media: iris | gen1: do not wait for a key frame for ever | first | corrects `0248`: H.264 and HEVC without a place to start (intra refresh, intra pictures without a recovery point message) stayed without a picture after a drain or a restart of CAPTURE. The driver goes on after 300 pictures |
| 0251 | 1 | media: iris | decoder: look into the bitstream for gen1 only | first | `0247` and `0248` had gen2 map and parse a picture for nothing. Found by reading, not tested on gen2 |
| 0252 | 3 | usb: dwc3: host | Fix dangling xhci pointer on init failure (David Collin) | track | upstream (a3fee4e3cebe7094864b0c9d0a6176fc7941ff45); drop once the series is based on a kernel that has it. The next patch uses the pointer at every system suspend |
| 0253 | 1 | usb: dwc3: host | Tell xHCI when the core was switched off for suspend | first | without a wakeup source dwc3 resets its core for a system suspend, and xHCI then asked the reset controller to restore its state: SMMU fault, Host System Error, the hub behind USB-C lost until a replug |
| 0254 | 1 | media: iris | refresh the encoder's capture size with every raw format | first | OUTPUT set again at 320x240: -EINVAL at QBUF of CAPTURE |
| 0255 | 1 | media: iris | check the sizes that an encoder client asks for | first | the stream's size was not checked at all (overflow, an upscale, which crashes the firmware), and could change under queued buffers |
| 0256 | 1 | media: iris | keep the codec of an open encoder session | first | after 0221. S_FMT to another codec after the first REQBUFS is -EBUSY for an encoder |
| 0257 | 1 | media: iris | check the encoder's buffers before the firmware gets them | first | like 0222, both queues. The rate control switched off doubles the stream's buffers above 720p: the format follows, or the control is refused |
| 0258 | 1 | media: iris | refuse an offset in the encoder's raw buffers | first | the hardware read past the end of the buffer: a page fault, or another client's picture |
| 0259 | 1 | media: iris | gen1: release the encoder's internal buffers at a stop | first | each STREAMOFF and STREAMON added a set, without a limit |
| 0260 | 1 | media: iris | gen1: load the encoder session again after a stop of one queue | first | the V4L2 API's encoder reset (STREAMOFF and STREAMON of CAPTURE alone) works; before it, pictures went to a session without resources |
| 0261 | 1 | media: iris | gen1: pass the size of the profile and entropy properties | first | four bytes written past an allocation, inside what the allocator had rounded up |
| 0262 | 1 | media: iris | give the ARP buffers of lost sessions back | first | after 0210, needs 0243 and 0245. A late answer to SESSION_END gives the buffer back; the rest goes back with a restart of the core when nobody has it open. At most 32 are kept |
| 0263 | 1 | media: iris | gen1: make the encoder's buffers large enough for layers | first | the internal buffers did not count H.264 layers: the hardware wrote behind their end. At most 3 enhancement layers |
| 0264 | 1 | media: iris | gen1: do not offer B frames | first | with V4L2_CID_MPEG_VIDEO_B_FRAMES the hardware read from addresses that nobody had given it and the firmware stopped, at the second picture. The driver never announces B frames as venus does (HFI_PROPERTY_PARAM_VENC_MAX_NUM_B_FRAMES), probably the cause; that was not tried |
| 0265 | 1 | media: iris | gen1: no pictures for the encoder before both queues run | first | OUTPUT started and filled before CAPTURE: the first picture reached the firmware before the frame rate, a division by zero |
| 0266 | 1 | media: iris | gen1: do not flush the encoder at the end of a drain | first | the encoder's half of 0249: the driver flushed the output while the firmware was still busy with the end of the drain, and waited for nothing. New capture buffers, V4L2_ENC_CMD_START and STREAMOFF ran into it. venus sends no flush there. Found by reading; for the real firmware it is a new sequence, **not run on a phone** |
| 0267 | 1 | media: iris | serialize the encoder's controls with its session | first | VIDIOC_S_CTRL took no lock, VIDIOC_ENCODER_CMD could come in while a stop waited: a second thread of an app could send a property or an end marker to a session that was being loaded or stopped, or change the size of the internal buffers in the middle of a start. Found by reading |
| 0268 | 1 | media: iris | gen1: do not offer long term references | first | a client could ask for a reference that was never marked; what the hardware reads then is not known. V4L2_CID_MPEG_VIDEO_LTR_COUNT, _USE_LTR_FRAMES and _FRAME_LTR_INDEX are gone for gen1 |
| 0269 | 1 | media: iris | gen1: no empty QP range or intra refresh for the encoder | first | the lowest QP above the highest, or a refresh of zero blocks, went to the firmware as they were. Not seen to do harm |
| 0270 | 1 | media: iris | gen1: take the encoder's bit rate from the frame rate | first | the firmware takes the time between two pictures from their timestamps, in microseconds; it got nanoseconds from the driver, and picture numbers from GStreamer. Noisy 720p asked for 8 Mbit/s came as 129, a recording of the camera as 31. Now 10 (VBR) and 7.6 (CBR), whichever queue starts first. Found by the recording test on the phone; gen1 of mainline has it too |
| 0271 | 1 | media: iris | encoder: the raw frame interval sets the coded one | first | as dev-encoder.rst says for VIDIOC_S_PARM on OUTPUT; the firmware only got the interval of CAPTURE |
| 0272 | 1 | media: iris | refuse an empty buffer when it is queued | first | a DMABUF with neither length nor bytes used, then VIDIOC_STREAMON: vb2 warned (videobuf2-core.c, "done list"), from any client. Found by the harmful calls of duo2-encoder-stress on the phone |
| 0273 | 3 | drm/msm/dp | Initialize the debugfs connector pointer (Xilin Wu) | track | upstream (c2f772ec52898a3f6967d17035da7b739465f81c); drop once the series is based on a kernel that has it. Reading `dp_test_type`, `dp_test_data` or `dp_test_active` was a NULL pointer dereference |
| 0274 | 3 | power: supply: qcom_battmgr | Allow setting the USB input current limit (Joonhoe Kim) | track | upstream (be5e7367bcebc6f51c5ab809e1898eb716ff4409); drop once the series is based on a kernel that has it. The charger keeps a data port at its unconfigured limit until the host asks |
| 0275 | 1 | NFC: nxp-nci | Do not hold info_lock while unregistering | first | unloading the driver with the controller up hung for good: nxp_nci_close() takes the same lock. By Bryson Faggart; the driver is not in our configuration yet |
| 0276 | 1 | ASoC: codecs: lpass-macro | link WSA, RX and TX macros to the fsgen provider | first | the WSA macro's runtime resume holds the clock prepare lock and waits for the VA macro, whose runtime suspend waits for that lock: every user of a clock then hangs. Only with `fw_devlink=permissive`, `on` or `off`. Seen at a start with the WSA macro; RX and TX take the same clock |
| 0277 | 1 | soundwire: qcom | link the controller to the provider of its clock | first | the same one step further up: preparing the controller's clock resumes the WSA macro, and with `0276` the VA macro, with the lock held. Found by reading; needed with `0276` |

`0216`-`0251` are for the **decoder**, which every app can open: what an audit of the
driver (2026-12-25), two reviews, random calls on a phone and a last review
(2026-12-26 and 27) found there. They need nothing after them.
`0252` and `0253` belong to USB.

`0254`-`0272` are for the **encoder** (the check in `0272` is in code that the decoder shares), on top of them; its node
stays closed to apps.
`0254`-`0265` were written on top of `0238`, as `0239`-`0250` there, and apply here unchanged but for `0262`:
`0243` and `0245` have taken over the part that sends the end of a session once and waits for it.
`0266`-`0269` come from a review of the encoder on the decoder's last state (2026-12-27), `0270`-`0272` from the first runs on a phone (2026-12-28). See "State of `0254`-`0272`" below.

The last review's six fixes, each judged again: `0001` and `0005` are folded into `0236`,
`0003` into `0233`, `0004` into `0235`, since they correct those patches; `0002` and `0006`
cure older faults and are `0239` and `0240`. Two are not as the review had them. `0004`: a buffer
with parameter sets alone also counted as the picture after which nothing is missing any more, so an
empty drain and a P picture after it would have reached the firmware as before `0235`.
`0005`: START gives the instance's lock back while it waits, so it looks at the state
again afterwards; and all who wait for a flush are woken, as a STREAMOFF can wait beside it.

`0241`-`0243` are not from the review. The new tests of 2026-12-26, which count and compare the pictures,
found the first two on the PC: a client that went on with V4L2_DEC_CMD_START after a drain got no
picture any more, and no end of the next drain. `0243` came up when a lock was held for a second and a half at random.

`0246`-`0248` and the first version of `0249` are what the first run on a phone (2026-12-27, `7.3.4-duo2-g3f3458e6e`) found within
minutes. Pictures came after V4L2_DEC_CMD_START, but 22 of 120 H.264 pictures were wrong; an IDR picture after
a drain of nothing made the hardware write to nowhere; a VP9 stream with an intra-only start never got a
format. Tried there with switches in the module: leaving out the flush at the end of a drain does
not keep the references (`0248`), and flushing both sides after a drain without a picture ends the crash
(`0247`). The model knows these now.

**State of `0216`-`0251` (`7.3.4-duo2-g96c0daeb0`), 2026-12-27: the whole run passed on a phone, with one known limit.**
In one run on that kernel: the streams with a drain; every step of `scripts/duo2-decoder-test` (seeks in GStreamer and mpv,
changes of size, cases, cuts, valid use, 2160p, several players, opens, suspend) and the encoder's short list;
`scripts/duo2-decoder-stress run decoder` with seeds 1 and 2; all the streams: 95 right, 23 notes, none failed. The
released kernel (`7.3.4-duo2-gaefa481a3`), in the 46 of them that it is known to live through: 36 right, 6 notes, 4 failed.
No reset, no crash of the firmware. An earlier run on the same kernel stopped at the limit below, which the test let count as a
failure then.

- **Known limit: a single VP9 picture can stay with the firmware.** After a drain that the client answers with a restart
  of CAPTURE (not with START), one picture and the next end marker go in; the firmware takes both, gives
  nothing back, and the client waits for good. The picture comes out with the next flush; closing the file works. Seen
  with a 720x1280 stream and a client that writes a log to the disk before each call. In
  `240 drains with CAPTURE again at once` 9 of 14 runs had it, and 1 of the 2 of the whole run (1 stream of 4 there).
  It is older than these patches: the driver of `aefa481a3` as a module on the test kernel has it, too (1 of 1 run with that
  stream alone). On the released kernel itself 4 runs did not show it, only one of their streams being of that size.
  No help: a flush of both sides, 100 ms before the flush, the end marker 10 ms later, the flush at the end of the
  drain as before `0249`. The cause is not known. `decoder-stress` reports exactly this ("known: ...") and does not fail
  for it; every other failure in that case counts.
- `0249`: `1200 drains with START at once` stood still in 4 of 4 runs with a flush at the end of the drain, of
  the output or of both sides. Without it: none in 3 runs with a switch in the module, none in 10 of the final
  driver as a module (4 of them with the 720x1280 stream alone), none in the whole run. The released kernel fails there at the second
  drain, 3 of 3 seeds, but probably for what `0241` cures. The flush that is never answered: 3 hangs in some 117 runs
  before, none in 190 with a pause before the flush; likely, not proved.

`kernel/tests/iris/run` has the driver's own code in an x86_64 kernel with KASAN and lockdep against a model of the Gen1
firmware. This driver passed every part with seeds 1 to 3, without a complaint. The complaints about the first `0249` (a flush
within 0.9 ms of the end of a drain) were the check's fault: a trace has the flush 2.4 ms after the message, but the model
took the time after it had sent the message, and its thread had lost the CPU in between. It takes it before now. The model
also gives the capture buffers back at SESSION_STOP now, as the phone does in a trace. It answers as the driver and these patches
describe the firmware, so it cannot show that the real one takes the new sequences: it does not know the limit above.

**State of `0276` and `0277`:** compiled here (`W=1`, no warning from them), not started on this
series. On a phone with the same code in another 7.3.4 series: see the pull request.

**State of `0273`-`0275`, 2026-12-29** (`7.3.4-duo2-gd69a343c0`, one start on a phone: no taint,
no failed unit, modem, WiFi, panels, cameras fine). `0273` could not be exercised: the
DisplayPort controller is off in our device tree, so the files do not exist. `0274`: the limit
can be written by root only, a negative value is refused; on a USB PD charger the firmware
kept its own limit (2550 mA) whatever was written, and a computer's port was not tried here (in
pull request 30, with nearly the same code and the panels off: the battery lost 0.4 A before and
gained 0.6 to 0.8 A at 900 mA). `0275` is compiled only, with
the driver switched on for that build.

**State of `0254`-`0272`, 2026-12-28: passed on a phone.**

- With all of them (`7.3.4-duo2-g5c46101a4`): every step of `duo2-record-test` (for `screen` a script chose the panel, not a
  tap), `duo2-encoder-stress` `layers` and `careless` with seeds 1 and 2.
- With all of them (`7.3.4-duo2-g503f87624`; `7.3.4-duo2-g5c46101a4` is the same code): `duo2-encoder-stress` `nasty` and `harmless`
  with seeds 1 and 2, nine steps of `duo2-encoder-test`, `duo2-decoder-test` (decoder, gstseek, resize, cases, players),
  `duo2-decoder-stress` (streams, decoder). No reset, no crash of the firmware, no error of the kernel.
- With `0254`-`0271` (`7.3.4-duo2-g02fd72fda`), all 20 steps of `duo2-encoder-test`; eleven of them were not repeated with `0272`. `nasty` stopped there at the warning that `0272` cures.
- With `0254`-`0269` (`7.3.4-duo2-g53cafe0a0`): the encoder's steps passed, and the first recording of the camera was
  154 MB instead of 40 MB. `0270` is the answer. No test had looked at the bit rate before; the step `rate` does now.
- Random noise in HEVC at 720p30, 640x368 and 8 to 160 Mbit/s: every picture came back empty, without an error. From
  a lowest QP of 20, at 35 frames/s and more, or in 1080p it is coded. The pictures that do come have up to 0.68 MB, in a
  buffer of 0.71 MB. Left as it is.

**Before that, on a PC (`0254`-`0269`, 2026-12-27):**


- On the PC: the full kernel is built; the iris driver compiles after each of the 16 patches with W=1 without a warning; `kernel/tests/iris/run` has
  the encoder in every part now, and passed all of them with seeds 1 to 3, without a complaint. The
  driver without `0266`-`0269` gets complaints there: flushes at the end of a drain, properties and pictures for a stopped session.
  The model knows what the decoder's rounds on the phone showed, where the encoder can meet it: no flush within 0.9 ms of the end
  of a drain, capture buffers given back at SESSION_STOP, nothing for a session that is stopped. That the real
  encoder firmware wants or does the same is an assumption.
- What ran on a phone (2026-12-26, `7.3.4-duo2-gd966c841c`, an earlier decoder part, with a flush at the end of
  a drain and with long-term references): `duo2-encoder-stress` `harmless` 519 rounds, `layers` 247, `careless` 101, `nasty` 104,
  no reset, no crash. `V4L2_ENC_CMD_START` after a drain, controls from a second thread, and noise as a compressed raw picture
  (QC08C) were in none of these: they are in the tests now.
- Before the node is opened: docs/hardware/video.md, "The encoder for apps".

Calls of an encoder client that stopped the firmware, for all apps, and what became of them:

| Call | Now |
|---|---|
| a stream larger than the picture (`venus_venc_hal.c:9326`) | refused (`0255`) |
| B frames | not offered (`0264`) |
| pictures before CAPTURE is started | kept until then (`0265`) |
| layers, with buffers too small for them | larger buffers, 3 layers at most (`0263`) |
| long-term references that do not exist | never seen to; not offered (`0268`) |
| a property, a picture or an end marker for a session in the middle of a stop | never seen to; held back (`0267`) |

Not closed: what the hardware makes of a compressed raw picture (QC08C) whose content makes no sense. The driver cannot check
it. And what random calls have not found.

**Earlier versions on a Surface Duo 2** (2026-12-26, all with the encoder's patches on
top, booted for the tests, not promoted). What random calls found there, each with the calls that
show it in `scripts/lib/decoder-stress.c`:

| Patch | What stopped the firmware or the driver | How sure |
|---|---|---|
| `0228` | a size of 0 in S_FMT: the WARNING in `vb2_core_reqbufs()`, `video_decoder.c:3375` | proved |
| `0229` | CAPTURE stopped while bitstream is parsed: a write to an address that the firmware made up. No buffer of the driver was too small | proved |
| `0230` | capture buffers for a session without resources: error 0x1006 | proved |
| `0231` | `video_decoder_utils.c:3056`: a stream that made no sense, then a new one | likely, not seen since |
| `0234`, `0236` | START, or capture buffers, during a change of the format: error 0x1009 | proved |
| `0235` | pictures without their references: in VP9 a division by zero, in H.264 another write to nowhere | proved |
| `0236` | a firmware that hangs at the end of a VP9 drain, in ordinary use: 2 of 8 minutes, 1 of some 700 drains. The driver restarted it, the clients lost their sessions | likely |
| `0237` | `vpx_decoder.c:5655`, VP9 started again in the same session: 21 of 38 rounds, 0 of 20 with it | proved |
| `0238` | `video_decoder.c:1577`: 9 of 9 rounds, 0 of 10 with it | proved |

`0232` and `0233` are for a firmware that crashed or hangs; both were seen at work. The last of
those versions, `7.3.4-duo2-gefea55872`, has `0216`-`0238` without the review's fixes. It passed
the decoder's steps of that day's `scripts/duo2-decoder-test`, then valid use (72 rounds), the
cases of `decoder-stress` and `careless` (111 rounds) with seed 1, and `valid` 8 more times, 60 s
each, without a reset or a crash of the firmware.

Two failures on the way there were not the driver's, and are the same on
`7.3.4-duo2-gaefa481a3` (without these patches): `decoder-stress`'s 50 seeks ended with -EBUSY (the
program started CAPTURE again at the last buffer of a change whose event it had dropped; it stops
both queues then now), and FFmpeg, and mpv with it, hang for good where a stream changes its size
(docs/hardware/video.md, "Streams that change their size").

Known:

- **A single VP9 picture can stay with the firmware** when it is all that comes between a drain that the client
  answers with a restart of CAPTURE and the next drain: see above. On the released kernel's driver, too.
- H.264 with an intra refresh and no intra pictures (the same for open groups whose intra pictures have no
  recovery point message) has no picture at which the decoder could start again after a drain that
  the client answers with V4L2_DEC_CMD_START, or after CAPTURE alone was restarted in the middle: 300 pictures come
  back undecoded, then it goes on (`0250`), at first with wrong pictures. A seek (OUTPUT stopped and started) helps at once.
- H.264 whose pictures behind a recovery point are all B pictures: they are skipped up to the next other picture,
  after a drain or a restart of CAPTURE only.
- After a seek the pictures come out as the firmware decodes them, as before: at an H.264 recovery point the
  B pictures in front of it, and in a stream with intra refresh the first two rounds (some 58 pictures of 30 a
  round), are not those of a software decoder. The released kernel gives the same ones.
- OUTPUT alone stopped at a change of the size drops the event, but not the last buffer that came with it:
  the client has to stop and start CAPTURE then (older).
- A client that stops a session whose drain ended without an answer to it gets -EBUSY for a second STOP
  (older).
- The check of `0235` looks at a picture when it goes to the firmware. A client that writes to a buffer
  that it has queued can change it after that, and stop the firmware as with any other nonsense
  in a stream.
- A firmware that hangs may still use buffers that are unmapped after a STOP or END without an answer.

The first version of `0208`-`0211`, without `0212` and `0213`, on a Surface
Duo 2 (2026-12-25, `7.3.4-duo2-g9f25e1342`, booted
once, not promoted; `scripts/duo2-encoder-test`): 300 frames each of H.264 at
320x240, 720p, 1080p (three times) and 2160p, and of HEVC at 720p, 1080p and
2160p, every stream decoded in software and its frames counted; 60 pictures of
1080p in each codec decoded, 6 of them compared with the source (luma
samples); GStreamer's `v4l2h264enc` and
`v4l2h265enc`; two encoders at once; encoder and decoder at once; five clients
killed while encoding; the driver unloaded and loaded three times; three
suspends, one during an encode; 9,000 frames of 1080p30 in five minutes (32 to
35 C); then the decoder check. No reset and no kernel message. Without them the
first frame reset the phone (2 of 2 runs).

Random seeks of the decoder straight on the driver (VP9, H.264, HEVC, every
picture compared) on that kernel: 10 runs passed. 6 of 6 runs with
`duo2-video-test`'s own clips failed: a jump showed a picture from another time.
The kernel before `0208` fails the same way with those clips (3 of 3 runs, the
first failure the same for the same seed), so these patches did not cause it;
why was not looked into.

With `0212`, the changed `0209`-`0211` and a first `0213` (2026-12-25,
`7.3.4-duo2-g4fa8622e8`, booted twice, not promoted) the encoder's first frame at
320x240 crashed the firmware (Err_Fatal in `venus_venc_hal.c`); the phone was not
reset. The driver told it to scale 320x240 up to 384x256: that `0213` sent the
selected size as the input also where the output stays aligned. On one boot, with
only the module changed: without `0213` the case works; with the first `0213`
it crashed in all 4 tries, and worked with the size selected (320x240 on both
sides); with the `0213` here, which sends the selected size on both sides or on
neither, it works.

Those 4 crashes happened in an encode, three of them with a loop of `open()` on the
decoder beside it, 400 of which failed between a crash and its recovery. Each
time the core came back by itself; after the last one decoding was equal to
software, encoding worked, and at rest all clocks and power domains were off. No reset, nothing
leaked, no kernel warning.

The module with the `0213` here, on that kernel, passed `duo2-encoder-test`'s
`small h1080 hevc uhd crop gst two kill midsleep reload opens decoder`: streams of
320x240, 720p and 1080p (H.264, HEVC) and GStreamer's say the selected size, 3 of
30 pictures of each compared with the source.

The final kernel, `7.3.4-duo2-g659843c8d`, passed the whole short list
(`duo2-encoder-test short`: `small h1080 hevc uhd crop gst two kill midsleep
reload vp9seek opens decoder`) on one phone (2026-12-25, booted once, not
promoted): all 13 steps, no reset, no oops and no kernel warning. The kernel
logged one "error in ftb done", and `vp9seek` passes as a step also when seeks
fail: 1 of its 3 runs ended without a player error.

The state logic of `0212` also ran on a PC: the driver's own `iris_core.c` against
a model of power, queues, interrupt and firmware (without runtime PM), with
crashes and `open()`s at random times: none of the old errors in 3,600 crashes.

VP9 frames refused as an "unsupported stream" (`0214`), 2026-12-25, one phone, only
the module changed on `7.3.4-duo2-g659843c8d`. Decoding a 1080p clip from start to
end, without any seek, failed too: 13 of 125 plays. The firmware's own message
gives the reason: `VenusParseVP9FrmHdr(2322): HW polling reached max iterations`.
With the error messages on 0 of 250 plays failed, in turns with the 125. The
message still came in 24 of 200 plays: each had all 300 frames, and the last
picture before each keyframe and the end was the same as in software. That writing
the message gives the hardware the time it needs is the likely reason, not proved.
Clock, bandwidth, cache cleaning, more or larger buffers, a single stage and a
single pipe did not help.

GStreamer, runs of 40 exact VP9 seeks in a paused 1080p clip, same seeds, in turns:

| | Released module | With `0214` |
|---|---|---|
| idle, on the charger | 18 of 40 failed | 0 of 40 |
| idle, on battery | 3 of 20 | 0 of 20 |
| three busy loops, on the charger | 2 of 20 | 0 of 10 (stopped early: the phone got hot) |

With `0214` and `0215`: `duo2-encoder-test run small h1080 suspend decoder opens`
passed; so did 40 seeks each in H.264, HEVC and 2160p VP9 (GStreamer, 3 seeds),
jumps at changes of size (all three codecs) and 3 reloads of the driver. The first
`opens`, with `0214` alone, hit the oops that `0215` cures and the phone restarted;
afterwards it passed twice, and was stopped twice by its own heat limit.
Seed 3 of the mixed jumps at changes of size crashed the firmware in H.264 and HEVC
(`video_decoder_utils.c:3056`); the released module does the same with that seed:
most likely the known crash below, when OUTPUT alone is stopped.

A kernel built with `0208`-`0215` (`7.3.4-duo2-gaefa481a3`, 2026-12-26):
`duo2-encoder-test short` passed all 13 steps, no reset; 3 of 3 runs of 40 VP9
seeks ended without an error.

Not tried: other SoCs.

Not tried: a firmware crash that hits in the middle of a long encode (the 4 came at
the first frame) or during a system suspend, a camera as the source, long runs with
the final version (the five minute run was made with the first version only), other
SoCs (0209's second part runs on them too), and a hibernation, a crash dump or a kexec while pages are lent: Linux
cannot read those pages.

Known: when OUTPUT is set again after a selection (320x240, 1366x768), the driver
refuses the CAPTURE buffers with -EINVAL: it changes the format there without its
buffer size. The same without `0213`.

`0198`-`0207` on a Surface Duo 2 (2026-12-25, program and clips not in the
repository): random jumps straight on the driver, every picture and its time
compared with a software decoder, in H.264, HEVC and VP9: only OUTPUT stopped,
only CAPTURE stopped, or both and either started first; jumps during and after
a drain; jumps right at a change of size with both queues stopped (720p, 1080p,
2160p, all three codecs). Then GStreamer (all three codecs) and mpv (H.264,
HEVC), ten suspends during a playback, loading and unloading the driver. The
encoder still reset the phone then (`0208`-`0211` cure that), so what
`0195`-`0197`, `0202` and `0203` change for it was not tested there.

The firmware crash at a VP9 seek (GStreamer, 1080p, runs of 40 seeks):

| Driver | Runs | With a crash |
|---|---|---|
| none of these (the kernel before them) | 8 | 5; the other 3 ended with an error |
| `0185`-`0197` + 0206 | 4 | 2 |
| `0185`-`0206` | 88 | 28 |
| `0185`-`0207` | 68 | 0; 2 ended with an error (most likely `0214`'s) |

Its reason, printed since 0201, was the same each time: an assertion in the
firmware's `vpx_decoder.c:5655`. Waiting for the picture in work before the
flush, decoding in a single stage and cleaning the CPU caches did not help;
a new session after a dropped source change (0207) did.

Known and left alone:

- **GStreamer at a change of size (VP9)**: a seek right there
  fails in every run. In one log GStreamer sized its buffers by the format from
  before the seek, and the report of the new size came before it queued them, so
  the driver refused them as too small. In other runs it shows a wrong picture;
  why was not found. The same jumps straight on the driver, waiting for the
  report, give the right pictures.
- **OUTPUT alone stopped while a change of size is pending**: 6 of 12 runs
  failed (a last picture of the dropped change still reaches the client). No
  player tried does it.
- With busy CPUs a 2160p VP9 seek in GStreamer could end with an error,
  without one in the kernel's log. Not tried again with `0214`, which may cure it.
- 0207 does not renew a session that was unloaded with its *first* report still
  open. It matters only to a client that starts OUTPUT first at one seek and
  CAPTURE first at the next. Found by review, not tried.
- H.264, HEVC: OUTPUT alone stopped before the first picture after both queues
  were restarted crashes the firmware.
- After a drain has ended, OUTPUT alone off and on is not enough to go on: the
  client has to send V4L2_DEC_CMD_START, as the API says.
- After a seek onto an open GOP in HEVC (a CRA with leading pictures) GStreamer
  shows the right pictures with the time of the one before; the driver's times
  are right.
- A firmware crash in the few milliseconds before a system suspend: the recovery
  may run while the driver is suspended and then leaves the power on although it
  calls the core uninitialised (the encoder's pages go back then too). Found by
  reading, not seen.
