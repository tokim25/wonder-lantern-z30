# Camera test protocol

You run this, on a camera you can recover. Keep stock `Z_30_0120.bin` and a known-good EG on the card. Note the build's EG SHA-256 first. Mark each step pass, fail or not run.

## A. Install and recovery (stop at the first failure)

1. Flash `full auto-arm` via Setup, Firmware version. Live view comes up; version shows C 1.20.
2. Focus & display shows Enhanced AF-C (ON); Photo shows Tracking box (OFF).
3. Update from this build: reflash it, then a known-good EG. Both succeed.

## B. Standard (both OFF)

4. Auto-area AF-C behaves as stock. OK still brings the reticle up.

## C. Reticle (Enhanced AF-C OFF, Tracking box ON)

5. Photo, Auto-area AF-C, then AF-S: reticle within about 0.5 s of live view, after menus, playback and the i menu.
6. Half-press tracks the subject. Release: reticle returns.
7. 3D tracking ON, Auto-area people: a face takes over.
8. **Movie, Auto-area AF-F: no reticle.**
9. AF-A, single point, wide-area L: no reticle.
10. Menus, playback, Firmware version, touch-opened ISO page (5 s each): reachable, no reticle underneath, no freeze.
11. Row OFF: reticle stops within 1 s. Setting survives a power cycle.

## D. Auto (Enhanced AF-C ON)

12. Tracking box also ON: in AF-C no reticle, half-press acts as Enhanced AF-C; in AF-S the reticle comes up. Switch AF-S to AF-C with the reticle up and note what happens.
13. Raise the reticle with OK, lose the subject mid-press: note what happens.

## E. Coexistence

14. Movie with gyro e-VR: stabilised, no reticle.
15. 30 minutes mixed use with power cycles: no freeze.

Any freeze or failed update: stop and reflash stock C 1.20.
