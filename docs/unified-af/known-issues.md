# Known issues and release blockers

## Blockers

0. **DO NOT INSTALL `62967c1f…` (v0.7.0 `full auto-arm`, flashed 2026-12-05).** It left the camera black at power-on, with or without a card. Holding MENU at power-on shows an hourglass, then the camera restarts. Neither an exFAT nor a FAT32 card with stock `Z_30_0120.bin` recovered it. Cause, per maintainer LZQS1 on issue #62 (2026-12-07): the v0.7.0 photo LUT writes buffers into the EG tail, which is read-only on the camera, so flashed builds hang about 3 s after boot and on MENU, and the watchdog reboots them. Plain v0.7.0 `full` flashed (`d841cb7a`) has the same bug: do not install it either. Fixed upstream from merge `2e57ee0`; rebase onto it and run `tools/check_rom_writes.py` before any flashed build. Incident record: `output/incident-2026-12-06/`.

1. One camera check so far (2026-12-07, card build `9b1c130d…`): the row saves and the box works. Long sessions, movie mode and menus over an armed reticle are untested. The first card build froze on OK because its page 981 clashed with Level type; the framework now refuses a page declared twice.
2. Firmware update from an auto-arm build is untested, in QEMU and on a camera.
3. PR #50 merged upstream on 2026-12-05 and shipped in v0.7.0; its camera behaviour still rests on its author's checks.
4. Settled 2026-12-23: the photo/movie byte `0xC237CBB1` is 0 in photo and non-zero in movie, as auto-arm reads it.
   - Stock code: a non-zero byte picks AF setting `0xC3C` (`0x1039CC18`). That group (`0xC2B`, `0xC3C`, `0xC3D`) is the one `0x1042C086` picks when the shooting mode byte `0xC2016AAC` is 1, next to the movie ISO key `0xC08`. Photo uses `0x56D`, `0x58B`, `0x58C` and `0x509`.
   - Camera: the reticle came up in photo on 2026-12-07 with code that needs the byte to be 0.
   - Upstream 3D tracking revisions 8 and 9 (`774da33`) read it the other way, so their start box would come up in movie and never in photo. Fixed on this branch: `tracking3d/tracking.py` reads the shooting mode byte. Upstream's note says the box was seen on a camera in photo; that does not fit the code, and it is not explained. Not reported upstream.
   - `gyro/frames.py` still reads it the other way, so its frame correction for stabilised video never runs. Not changed here.
5. `0x1045A1AE` posts to another task and waits on event flag `0x40` with a 30 s timeout (firmware review, disassembly). From the IMU task, a lost reply would pause gyro and level sampling for up to 30 s. #37 made this call from the same task on camera without hangs, which is evidence, not proof.

## Open behaviour questions (AF review)

- Stale reticle: if the reticle is up and you then switch Enhanced AF-C ON, the reticle stays until you cancel it or leave live view, and Enhanced AF-C stays idle. Not fixed: dismissing it means calling exit-tracking from the tick.
- 3D tracking ON (since upstream `774da33`): in AF-C it brings up its own box, so auto-arm stands back there and only acts in AF-S.
- Mid-press loss: if a reticle track is lost during a half-press while Enhanced AF-C is ON, Enhanced AF-C might start its own track. With the menu exclusion, this needs a manual OK press. Camera log needed.

## Limits

- Photo, Auto-area AF-S and AF-C only. AF-A, other areas and movie stay stock. In AF-S the half-press focuses where the reticle is, not where the camera would pick (your choice, 2026-12-04).
- The Enhanced AF-C exclusion applies in AF-C only. Switching from AF-S to AF-C with the reticle up and Enhanced AF-C ON is another way into the stale-reticle case above.
- Cancel the reticle and it returns after about 0.3 s while the row is ON.
- In plain Auto-area, a face crossing the reticle does not take over.
- Text slots: since upstream `f60297d` the row has two slots of its own, 202 and 203, and the page uses the ring all settings pages share.
- Recovery if it misbehaves: change AF mode through the i menu (auto-arm pauses while it is open), or boot with a card holding no `Z30/WL.CFG` (the row reads OFF), then update via Setup, Firmware version. Movie mode is not a safe escape until blocker 4 is settled.
- Built and tested as a card file. Do not flash a direct EG with it.
