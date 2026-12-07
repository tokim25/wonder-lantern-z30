# Compatibility matrix

| Build or situation | Builds | Emulator / tests | Camera |
|:-|:-|:-|:-|
| `full` | Same bytes as #50 (`3e5cb9b3e1e8`) [V] | #50 suite | Partial, #50 author [C] |
| `full auto-arm` | [V] | `tests/test_auto_arm.py` [V] | [?] |
| `full auto-arm imu-embedding` (Gyroflow) | [V] | Build only | [?] |
| `full auto-arm net-priority` | [V] | Build only | [?] |
| `auto-arm`, `3d-tracking auto-arm` | [V] | Build only | [?] |
| `auto-arm` in an SD card loader build | Refused [V] | [V] | n/a |
| Auto-area AF-S | Auto-arm active | [V] tests | [?] |
| Auto-area AF-A, other areas, movie | Auto-arm stays off | [V] tests | [?] |
| Face / animal handover with the reticle | Builds | None | Worked on #37 with 3D tracking ON, people/animal sub-mode [C] |
| Gyro e-VR in movie, auto-arm built | Builds | None | [?] |
| Firmware update from an auto-arm build | n/a | Not run | Not done: blocker |
| WL.CFG settings store | Setting is WL.CFG tag `AAR1` | Pending QA review | [?] |
