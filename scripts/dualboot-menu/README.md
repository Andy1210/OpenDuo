# The dual-boot menu

The boot menu that `scripts/duo2-dualboot-image` appends to Android's
kernel ([docs/hardware/dual-boot.md](../../docs/hardware/dual-boot.md)).

| File | What |
|---|---|
| `menu.c`, `common.h` | the menu: freestanding C, no libc, run with the MMU and the caches off |
| `art.h` | its pictures, run-length coded: written by `make-art.py`, do not edit |
| `make-art.py` | draws `art.h` (Pillow, Cantarell, OpenDuo's splash drawing from `rootfs/plymouth/make-theme.py`); also the tests' model of the drawing |
| `build-menu` | compiles `menu.c` and writes its bytes into `duo2-dualboot-image` (the block at its end) |
| `OFL-Cantarell.txt` | the font's licence (SIL OFL 1.1) |

`build-menu [--check]` and `make-art.py [--fonts DIR] [--check]` write their
output, or with `--check` compare a fresh build with the committed one.
They need what the outputs record: clang 18 (Ubuntu 24.04's `clang-18`,
18.1.3), and Pillow 10.2.0 with FreeType 2.13.2 and raqm 0.10.1 and
Cantarell 0.303.1 (Ubuntu 24.04's `python3-pil` and `fonts-cantarell`).
Another version may round differently; the tests then skip the comparison.
The emulator tests (`scripts/tests/test_dualboot_menu.py`,
`test_dualboot_hinge.py`) need unicorn 2.1.4 (`pip install unicorn==2.1.4`).

`art.h` and the menu's bytes in `duo2-dualboot-image` are generated but
committed: the release ships `duo2-dualboot-image` alone, which must work
without a compiler or fonts, and the pinned outputs make every image
reproducible. CI rebuilds both and fails when they differ.
