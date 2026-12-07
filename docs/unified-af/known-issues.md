# Known issues and release blockers

## Blockers

0. **DO NOT INSTALL `62967c1f…` (v0.7.0 `full auto-arm`, flashed 2026-12-05).** It left the camera black at power-on, with or without a card. Holding MENU at power-on shows an hourglass, then the camera restarts. Neither an exFAT nor a FAT32 card with stock `Z_30_0120.bin` recovered it. Cause, per maintainer LZQS1 on issue #62 (2026-12-07): the v0.7.0 photo LUT writes buffers into the EG tail, which is read-only on the camera, so flashed builds hang about 3 s after boot and on MENU, and the watchdog reboots them. Plain v0.7.0 `full` flashed (`d841cb7a`) has the same bug: do not install it either. Fixed upstream from merge `2e57ee0`; rebase onto it and run `tools/check_rom_writes.py` before any flashed build. Incident record: `output/incident-2026-12-06/`.

1. One camera check so far (2026-12-07, card build `9b1c130d…`): the row saves and the box works. Long sessions, movie mode and menus over an armed reticle are untested. The first card build froze on OK because its page 981 clashed with Level type; the framework now refuses a page declared twice.
2. Firmware update from an auto-arm build is untested, in QEMU and on a camera.
3. PR #50 merged upstream on 2026-12-05 and shipped in v0.7.0; its camera behaviour still rests on its author's checks.
4. The photo/movie byte `0xC237CBB1` disagrees across the branch. Auto-arm treats 0 as photo (one #37 diagnostic log). Upstream `tracking3d.py` and `gyro/frames.py` (stock `0x1039CC14`) treat non-zero as photo. One side is wrong. If the log is wrong, auto-arm never runs in photo. Camera test steps 5 and 8 settle it.
5. `0x1045A1AE` posts to another task and waits on event flag `0x40` with a 30 s timeout (firmware review, disassembly). From the IMU task, a lost reply would pause gyro and level sampling for up to 30 s. #37 made this call from the same task on camera without hangs, which is evidence, not proof.

## Open behaviour questions (AF review)

- Stale reticle: if the reticle is up and you then switch Enhanced AF-C ON, the reticle stays until you cancel it or leave live view, and Enhanced AF-C stays idle. Not fixed: dismissing it means calling exit-tracking from the tick.
- Mid-press loss: if a reticle track is lost during a half-press while Enhanced AF-C is ON, Enhanced AF-C might start its own track. With the menu exclusion, this needs a manual OK press. Camera log needed.

## Limits

- Photo, Auto-area AF-S and AF-C only. AF-A, other areas and movie stay stock. In AF-S the half-press focuses where the reticle is, not where the camera would pick (your choice, 2026-12-04).
- The Enhanced AF-C exclusion applies in AF-C only. Switching from AF-S to AF-C with the reticle up and Enhanced AF-C ON is another way into the stale-reticle case above.
- Cancel the reticle and it returns after about 0.3 s while the row is ON.
- In plain Auto-area, a face crossing the reticle does not take over.
- Text slots on the v0.7.0 base: no free run was left, so the page uses the last six single free slots (71, 78, 83, 99, 116, 189), title and root sharing one. They are outside every stock and owned slot list, but no QEMU session has checked them. Camera step 2 shows whether the page draws correctly.
- Recovery if it misbehaves: change AF mode through the i menu (auto-arm pauses while it is open), or boot with a card holding no `Z30/WL.CFG` (the row reads OFF), then update via Setup, Firmware version. Movie mode is not a safe escape until blocker 4 is settled.
- Built and tested as a card file. Do not flash a direct EG with it.
