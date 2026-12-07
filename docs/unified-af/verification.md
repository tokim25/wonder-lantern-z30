# Verification log (2026-12-04)

Nothing was flashed or run on a camera. Emulator and unit-test passes are not camera validation.

## Environment

Python 3.12 venv, `keystone-engine 0.9.2`, `unicorn 2.1.4`, `numpy`. `arm-none-eabi-gcc` 15.3.1 (the maintainer uses 13.2.1; the auto-arm port compiles no C). Stock `Z_30_0120.bin` matches `container.CONTAINER_SHA256`.

## Test suites

| Tree | Result |
|:-|:-|
| Upstream `main` `0155632` | 391/392, 4 skipped; the error was `numpy` missing |
| PR #50 `5e11017` | 522/523, 4 skipped; same `numpy` error |
| This branch | 537/539, 4 skipped; the 2 failures pin the preset list and were updated for `auto-arm` afterwards |
| `tests/test_auto_arm.py` | 14/14: Unicorn tick tests plus build rules |

`full` built from this branch is byte-identical to PR #50 (`3e5cb9b3e1e8`).

## Independent reviews

| Role | Key findings | Action |
|:-|:-|:-|
| Autofocus | Auto-arm armed in AF-S too; stale reticle when Enhanced AF-C turns ON | Gated to AF-C; stale case documented |
| Embedded | Saved ON did nothing after reboot until the menu state existed | Fixed: one restore 3 s after boot, tested |
| Firmware RE | Addresses confirmed; `0x1045A1AE` can block the IMU task up to 30 s; photo/movie byte contradiction | Documented as blockers |
| QA | No overlay check under setting pages; QEMU unavailable; WL.CFG has room (about 16 of 32 records) | Overlay check added and tested |

QEMU tools: not run. They need a built z30-qemu checkout, the decoded EG and a Linux host; none are on this Mac. `verify_extended_features` passed on `full` and `full auto-arm`.
