# ath11k recovery drafts (2026-12-18): NOT PROVEN, NOT IN THE SERIES

Two more fixes for a WLAN firmware restart that fails, written with
`0166` / `0167` (kernel branch `duo2-wifi-stab`, on top of `0168`). They were
`0169` and `0170` of the series until 2026-12-19; the stability candidate
(`duo2-stab-cand`) left them out, so the series' numbers moved up.

- `0001-wifi-ath11k-don-t-disable-the-CE-and-DP-interrupts-t.patch`:
  `disable_irq_nosync()` nests: a failed restart (HIF stopped) and the next
  reset disabled the CE interrupts twice, one enable left them off, and the
  reset's HTT connect timed out.
- `0002-wifi-ath11k-reset-the-chip-again-when-a-crash-recove.patch`: a failed
  restart or MHI power up resets the chip again (up to
  `ATH11K_RESET_MAX_FAIL_COUNT_FIRST` in a row) and ends a reset with no radio
  up.

Tried with an injected restart failure (`duo2-wifi-stab-inject`, a TEST ONLY
patch): without `0001` the retries failed at HTT connect and gave up cleanly;
with `0001` the phone was lost after the injected failure (cause unknown; a
reset by the secure side while the chip did not answer is one explanation,
docs/TODO.md "Stability"). Do not apply them without a new try.

They apply on top of the series up to `0168`.
