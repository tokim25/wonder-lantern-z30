# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Auto-arm: the tracking box (the reticle OK brings up) is up by default in photo
Auto-area AF, so a half-press starts the stock tracker without pressing OK.

Experimental, integration branch only (docs/unified-af.md). A port of PR 37's auto_arm
module (modules/auto_arm, camera-tested on Z30 C 1.20 2026-11-17) to an IMU-task
every-tick call (plan.imu_extras, as net-priority), so it:
  * needs no built-in module cell and builds together with gyro-evr, imu-embedding and
    af-tracker (PR 37 had to drop gyro-evr);
  * is plain assembly, no compiled C, so the EG hash does not depend on the compiler
    (PR 37 review item 4);
  * defaults to OFF (PR 37 review item 3; auto_arm_ui.py).

On every IMU tick (about 50 ms in photo live view) it does nothing unless the menu row is
ON and, in AF-C, the two features that start the same stock tracker themselves are OFF:
  * Enhanced AF-C (af-tracker): with the box already up it never starts, so with both ON the
    box would quietly replace it;
  * 3D tracking (revision 8, tracking3d/tracking.py): it brings the box up itself, from another
    task, and takes back only a box of its own.
Neither brings up a box in AF-S, so there this one comes up whatever their menus say.
It then calls the stock enter-tracking-mode function once when, for IDLE_MS, all of the
PR 37 idle checks held:
  UI phase 0xC181F6FC is 1 or 2, UI state 0xC18292AC is 0, photo backend 0xC181B278 is 1,
  no setting page over the live view (0xC2016904 and 0xC20168F8 both 0),
  AF display byte 0xC237CBB1 is 0 (photo, not movie), 0xC237C7F8 is 0x0106 or 0x0206
  (Auto-area, AF-S or AF-C), and 0xC237F680 (AF busy / half-press), 0xC237F684 (box shown),
  0xC237F688 (tracking) are all 0.
A call that brought no box is repeated at most every RETRY_MS. It never leaves tracking,
so it cannot end a tracking that someone else started. Flashed EG only: the IMU hook is
not available in card builds.
"""
from ...assembly import assemble, constant as c, invoke as n
from . import auto_arm_ui as ui

MS_CLOCK = 0xC18EB098        # ms uptime (net_priority.py)
UI_PHASE = 0xC181F6FC        # u8: 1 or 2 on the shooting screen
UI_STATE = 0xC18292AC        # u8: 0 with nothing over it (3: i menu)
PHOTO_BACKEND = 0xC181B278   # u32: 1 in photo (also 1 in movie, hence PHOTO_SEL)
PHOTO_SEL = 0xC237CBB1       # u8: AF display block +0x3FD, 0 photo / 1 movie (PR 37 DIAG log)
OVERLAY_BUSY = (0xC2016904, 0xC20168F8)   # u32 each: both 0 unless a setting page is over the live
                                          # view (portrait/layout.py, ready_banner.py; QA review)
AF_AREA = 0xC237C7F8         # u16: area | AF mode << 8 (features/modules/imu_hook.py AFC_AREA_MODE)
AUTO_AREA = 6
AF_MODE = AF_AREA + 1        # u8: 1 AF-S, 2 AF-C, 3 AF-A, 4 AF-F (docs/af-tracking-research.md camera log)
AF_S, AF_C = 1, 2            # armed in AF-S and AF-C (the user, 2026-12-04: the box in AF-S is fine);
                             # not AF-A, not AF-F (movie)
AUTO_AREA_AFC = AUTO_AREA | AF_C << 8   # tests: the default idle state
AF_BUSY = 0xC237F680
BOX_SHOWN = 0xC237F684
TRACKING = 0xC237F688
ENTER_TRACKING = 0x1045A1AE  # the live-view OK handler's enter-tracking call, arg &byte 0
IDLE_MS = 300                # PR 37 ENTRY_SETTLE (6 ticks at 50 ms)
RETRY_MS = 1500              # PR 37 WAIT (30 ticks at 50 ms)
RESTORE_AFTER_MS = 3000      # no menu state yet: restore it once from here after boot (focus_lock.LOAD_AFTER_MS)


TICK_BYTES = 352


def tick_source(choice, get, afc_choices=()):
    """The IMU-task tick. State words in the menu page state (auto_arm_ui IDLE_SINCE / LAST_CALL).
    AFC_CHOICES: the menu rows (0 OFF, 1 ON) of the features that hold it back in AF-C.

    Until something has created the menu state, nothing runs; from RESTORE_AFTER_MS of uptime the
    tick asks the choice itself, which runs the framework's ensure once (the saved settings are
    restored from the card, as gyro_choice / aftrk_choice already do from the IMU task) and leaves the
    state in place, so a saved ON works after a reboot without opening the menu (embedded review)."""
    # They start the tracker only in AF-C, so they hold the box back only there (the user, 2026-12-04):
    # in AF-S the box comes up whatever their menus say. r0 = AF mode - AF_S here.
    held = ''.join(f'{n(other)} cmp r0, #0; bne off;' for other in afc_choices)
    exclusive = f'cmp r0, #{AF_C - AF_S}; bne shared; {held} shared:' if held else ''
    return f'''
        push {{r4, r5, r6, lr}};
        {n(get)} cmp r0, #0; bne have;
        {c('r0', MS_CLOCK)} ldr r0, [r0]; {c('r1', RESTORE_AFTER_MS)} cmp r0, r1; blo done;
        {n(choice)} b done;
        have: mov r5, r0;
        {n(choice)} cmp r0, #{ui.ON}; bne off;
        {c('r0', MS_CLOCK)} ldr r6, [r0]; orr r6, r6, #1;
        {c('r0', UI_PHASE)} ldrb r0, [r0]; subs r0, #1; cmp r0, #1; bhi off;
        {c('r0', UI_STATE)} ldrb r0, [r0]; cmp r0, #0; bne off;
        {c('r0', PHOTO_BACKEND)} ldr r0, [r0]; cmp r0, #1; bne off;
        {c('r0', OVERLAY_BUSY[0])} ldr r0, [r0]; cmp r0, #0; bne off;
        {c('r0', OVERLAY_BUSY[1])} ldr r0, [r0]; cmp r0, #0; bne off;
        {c('r0', PHOTO_SEL)} ldrb r0, [r0]; cmp r0, #0; bne off;
        {c('r1', AF_AREA)} ldrb r0, [r1]; cmp r0, #{AUTO_AREA}; bne off;
        ldrb r0, [r1, #1]; subs r0, #{AF_S}; cmp r0, #{AF_C - AF_S}; bhi off;
        {exclusive}
        {c('r4', AF_BUSY)} ldr r0, [r4]; cmp r0, #0; bne off;
        ldr r0, [r4, #{BOX_SHOWN - AF_BUSY}]; cmp r0, #0; bne off;
        ldr r0, [r4, #{TRACKING - AF_BUSY}]; cmp r0, #0; bne off;
        ldr r0, [r5, #{ui.IDLE_SINCE}]; cmp r0, #0; bne idle;
        str r6, [r5, #{ui.IDLE_SINCE}]; b done;
        idle: subs r0, r6, r0; cmp r0, #{IDLE_MS}; blo done;
        ldr r0, [r5, #{ui.LAST_CALL}]; cmp r0, #0; beq call;
        subs r0, r6, r0; {c('r1', RETRY_MS)} cmp r0, r1; blo done;
        call: str r6, [r5, #{ui.LAST_CALL}];
        sub sp, #8; movs r0, #0; str r0, [sp]; mov r0, sp;
        {n(ENTER_TRACKING)}
        add sp, #8; b done;
        off: movs r0, #0; str r0, [r5, #{ui.IDLE_SINCE}];
        done: pop {{r4, r5, r6, pc}};
    '''


def add(plan):
    choice, get = getattr(plan, 'aarm_choice', None), getattr(plan, 'aarm_get', None)
    if not choice or not get:
        raise ValueError('auto-arm needs its menu page (the menu framework)')
    others = {name: getattr(plan, attribute, None) for name, attribute in (
        ('Enhanced AF-C', 'aftrk_choice'), ('3D tracking', 'trk3d_choice'))}
    others = {name: other for name, other in others.items() if other}
    tick = plan.alloc(bytes(TICK_BYTES))
    plan.put(tick, assemble(tick_source(choice, get, tuple(others.values())), tick, TICK_BYTES))
    # every IMU-task stub built after this (gyro-evr, af-tracker, imu-embedding, or the plain
    # one build.py adds at the end) calls it
    plan.imu_extras = list(getattr(plan, 'imu_extras', ())) + [tick]
    plan.features['auto_arm'] = dict(
        tick=hex(tick), enter_tracking=hex(ENTER_TRACKING), idle_ms=IDLE_MS, retry_ms=RETRY_MS,
        exclusive_with=list(others), exclusive_in='AF-C (the other one wins there when ON; AF-S unaffected)' if others else None,
        apply='IMU task: photo shooting screen, no overlay, Auto-area AF-S or AF-C, idle; never leaves tracking',
        source='port of PR 37 modules/auto_arm (direct enter-tracking call) to an every-tick call',
        camera_verified=False)
    return tick
