# Architecture and hook conflicts

## Decision

PR #37's behaviour becomes one IMU-task every-tick call (`features/photo/auto_arm.py`, about 60 Thumb instructions) plus one menu row (`auto_arm_ui.py`, patterned on `af_tracker_ui.py`). No new hook site, cell or compiled module. Other features' code is unchanged.

Rejected: #37's built-in module (collides with gyro e-VR); a third value in the Enhanced AF-C row (edits #50 mid-review); a simulated OK press (about 1 in 10 on camera).

## Shared resources

| Resource | Enhanced AF-C | Auto-arm | Conflict |
|:-|:-|:-|:-|
| IMU hook `0x1021C360` | Owns or chained | `plan.imu_extras` | None [V] |
| Page-0 cells | Tracker, trkui | None | None |
| Stock tracker | Starts, exits own | Enters only | Menu exclusion [V] |
| IMU period | Changes it | Uses ms clock | None |
| Text slots | 256-262 | 287-293 | None [V], now full |
| Menu page | 978 | 986 | None |
| Settings | `WAT1` | `AAR1` | Capacity [?] |
| Card builds | Allowed | Refused | By design |

## The tick

Acts only when: row ON; Enhanced AF-C OFF if the AF mode is AF-C; UI phase 1 or 2; UI state 0; photo backend 1; AF display `+0x3FD` = 0; `0xC237C7F8` = 6 (Auto-area) with AF mode `0xC237C7F9` 1 or 2 (AF-S or AF-C); `0xC237F680/684/688` all 0. After 300 ms idle it calls `0x1045A1AE(&0)`, at most every 1.5 s. Addresses come from #37 [C]. The AF-C gate reads the same halfword as #50's IMU stub.
