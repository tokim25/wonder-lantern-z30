# Phase 0 audit (2026-12-04)

## Local state [V]

- `local-only/wonder-lantern-z30-private` (symlinked from `GitHub/`): `main` at `264d6b0`, behind upstream, push disabled. Uncommitted `ael_tracking` work left untouched.
- `local-only/wonder-lantern-z30-v0.4.0-private`: detached worktree, untouched.
- `local-only/wonder-lantern-z30-unified-af`: new worktree for this work.
- Fork `tokim25/wonder-lantern-z30`: `auto-tracking-box` is PR #37 head `0a6d306`.

## PRs [V]

| PR | State |
|:-|:-|
| #37 (yours) | Open, conflicting. 5 commits on `8715c25`, 66 behind `main`; old flat `features/` layout, so it needs a port |
| #50 Enhanced AF-C | Open, changes requested 12-01, author pushed fixes 12-04. Uses the stock tracker |
| #51 Gyroflow IMU | Merged 12-03 |

## Maintainer asks on #37

1. Drop the DETECT_KEYS swap `198f99a`: not carried here; still an open question.
2. QEMU firmware-update check plus one real update from the build: **not done, blocker**.
3. Default Disable: done (OFF).
4. Compiler-dependent hash: gone, the port has no compiled C.
5. Rebase: replaced by the port.

## Earlier assumptions, rechecked

- "Two trackers to arbitrate": partly wrong. #50 now drives Nikon's own tracker (`TOUCH_TRACK 0x10466587`); #37 also used it (`0x1045A1AE`). One tracking mode, two ways in.
- "Needs a new IMU arbitration layer": no. `plan.imu_extras` already runs in every IMU stub, including #51's.
- "Auto-arm excludes gyro e-VR": true only for #37's design; the port builds with both.
- "Enhanced AF-C could end your track": only a track it requested (`G.stk`). A mid-press loss is the open edge case.
