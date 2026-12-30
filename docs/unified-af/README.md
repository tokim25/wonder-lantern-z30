# Unified autofocus (experimental)

Status 2026-12-07: local branch `experimental/unified-af-main-2026-12-07`, built on upstream `main` `d693655` (includes the 2e57ee0 LUT fix). Ships as a card file (`Z30/WL.PATCH`) with upstream's unchanged loader EG. One camera check on a Z30 C 1.20 (2026-12-07): the row saves and the reticle comes up and tracks. Not for upstream `main` as is.

## Three modes

| Mode | Settings | What you see |
|:-|:-|:-|
| Standard | Enhanced AF-C OFF, Tracking box OFF | Stock Nikon AF |
| Auto tracking | Enhanced AF-C ON | Half-press in Auto-area AF-C: once something is in focus for about 0.2 s, the camera's own tracker starts there (PR #50) |
| Reticle tracking | Enhanced AF-C OFF, Tracking box ON | Photo, Auto-area AF-S or AF-C: the tracking reticle is already up when the screen is idle. Aim, half-press, no OK press |

Both ON: in AF-C, Enhanced AF-C wins and the reticle stays down. In AF-S, where Enhanced AF-C does nothing, the reticle comes up.

Tracking box lives in Extension menu, Photo (Focus & display already has the 8 rows one screen fits). Default OFF. It exists only in builds made with the `auto-arm` preset (for example `full auto-arm`). Card builds need af-tracker or gyro-evr, whose IMU stub calls the tick. Its menu page is 986 (981 is Level type on `main`).

## Files

- [audit.md](audit.md): Phase 0 repository and PR audit
- [architecture.md](architecture.md): design and hook conflicts
- [compatibility.md](compatibility.md): build and feature matrix
- [verification.md](verification.md): what was run, results, reviews
- [known-issues.md](known-issues.md): blockers and limits
- [roadmap.md](roadmap.md): next phases
- [camera-test-protocol.md](camera-test-protocol.md): your checklist for the camera

Evidence labels: **[V]** verified here, **[C]** camera result reported elsewhere, **[H]** hypothesis, **[?]** unknown.
