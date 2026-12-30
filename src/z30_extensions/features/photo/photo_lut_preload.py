# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Early loading of the photo LUT table (lut-early-load, card files only; docs/lut-early-load.md).

Without it the 64 MiB table of a full LUT is read from the card by the first photo after power-on or
after a LUT change. With it a task of its own reads the table as soon as the photo live view has been
idle for SETTLE_MS, so that photo finds it in memory.

Three parts, assembled into the photo LUT core (photo_lut.build_core with preload = the block below):
  * plut_pl_tick, every IMU tick (about 50 ms): decides when to load, creates the task on first use,
    posts its event. It never waits and never reads the card.
  * plut_pl_cb, the task: takes ST_BUSY with BUSY_EARLY, runs the ordinary plut_ensure_loaded alone on
    its core (no par_for: its job block serves one caller at a time; no dialog), and looks after every
    batch (plut_pl_keep, about 10 ms) whether it has to stop.
  * plut_pl_gate, for the stock pool checks: a pool that has to be empty gets the table's memory back
    at once. An early load in progress is stopped first; memory in use by a photo is given back by the
    photo when it is done (PENDING), which the gates without early loading leave undone.

A photo that comes during an early load stops it and loads the table itself on both cores, as without
early loading: at worst it waits for one batch more.

The block (plan.alloc, 64-byte aligned): card patches run from RAM, so it is writable.
"""
from ...assembly import constant as c, invoke as n
from .parallel import DISPATCH, EVENT_CREATE, EVENT_POST, TASK_BUILD, TASK_START, ZERO_FILL

# +0 task (0 none, 1 ready, 2 failed), +4 stop request, +8 pool index + 1 to give back when ST_BUSY is
# let go, +12 slot that failed to load, +16 ms since when everything has been idle (0 = not), +20 the
# task has been asked and is not done, +24 the failing step's result, +28 slot being loaded, +32 slot at
# the last tick, +36 ST_CALLS at the last tick, +40 loads begun, +44 finished, +48 last result.
READY, STOP, PENDING, FAILED, SINCE, POSTED, RC, SLOT, SEEN, CALLS, BEGUN, DONE, LAST = range(0, 52, 4)
TASK, CONFIG = 64, 192               # as parallel.py: event at task + 32, callback + 44, mask + 48
BLOCK_BYTES = 256
STOP_PHOTO, STOP_POOL = 1, 2         # a waiting photo keeps the memory; a pool check wants it back

BUSY_EARLY = 2                       # ST_BUSY: 0 free, 1 a photo or a release, 2 an early load
STOPPED = 0x4000                     # J_ERR of a load that was told to stop

AFTER_MS = 2500                      # uptime: after the boot preview nudge (photo_lut.BOOT_NUDGE_AFTER_MS)
SETTLE_MS = 600                      # everything idle for this long
PHOTO_WAIT_MS = 3000                 # a photo waits for the early load to stop (a batch, or a slow card)
GATE_WAIT_MS = 500                   # a stock pool check does
SHOOTING_MODE = 0xC2016A68 + 0x44    # u8: 0 photo, 1 movie (tracking3d/tracking.py)

# The parallel.par_for worker's core and priority, whose behaviour next to the live view and the
# card tasks is known; plut_pl_keep sleeps after every batch for the tasks below it.
TASK_CORE, TASK_PRIORITY, TASK_STACK = 2, 29, 16384
TASK_NAME = b'WL-LUTP\0'

ENTRIES = ('plut_pl_tick', 'plut_pl_gate')


def hook_wait(block, sleep):
    """photo_lut_hook: ST_BUSY is held (r1 = by what, r7 = state). [sp,#68] counts the waits."""
    return (
        f'site_busy:clrex;cmp r1,#{BUSY_EARLY};bne busy_held;'
        f'ldr r0,[sp,#68];adds r0,#1;str r0,[sp,#68];movw r1,#{PHOTO_WAIT_MS};cmp r0,r1;bhs busy_held;'
        f'{c("r1", block)}movs r0,#{STOP_PHOTO};str r0,[r1,#{STOP}];dmb sy;'
        f'movs r0,#1;{n(sleep)}b site_ok;')


def core_asm(block, get, state_offset, mipu_buf, k):
    """The core's early loading code. k = photo_lut (its offsets and addresses)."""
    held = f'ldr r0,[r4,#{k.ST_WRAPPER}];cmp r0,#0;beq {{0}};ldr r0,[r4,#{k.ST_POOL_IDX}];cmp r0,r5;bne {{0}};'
    zero = lambda address, load='ldr': f'{c("r0", address)}{load} r0,[r0];cmp r0,#0;bne elt_reset;'
    return (
        # plut_pl_ok(r4 = state) -> r0 = 1 while the load should go on (r0-r2 used).
        f'plut_pl_ok:{c("r1", block)}ldr r0,[r1,#{STOP}];cbnz r0,elo_no;ldr r0,[r1,#{SLOT}];ldr r2,[r4,#{k.ST_SLOT}];cmp r0,r2;bne elo_no;'
        # plut_pl_view() -> r0 = 1 with the photo live view up.
        f'plut_pl_view:{c("r0", k.VG_UI_PHASE)}ldrb r0,[r0];subs r0,#1;cmp r0,#1;bhi elo_no;'
        f'{c("r0", SHOOTING_MODE)}ldrb r0,[r0];cbnz r0,elo_no;movs r0,#1;bx lr;elo_no:movs r0,#0;bx lr;'

        # The loader's dialog calls (r4 = state): none during an early load. plut_ld_keep runs after
        # every batch (r11 = job); there an early load checks whether it has to stop, and sleeps.
        f'plut_ld_popup:ldr r1,[r4,#{k.ST_BUSY}];cmp r1,#{BUSY_EARLY};it eq;bxeq lr;b.w plut_draw_popup;'
        f'plut_ld_keep:ldr r1,[r4,#{k.ST_BUSY}];cmp r1,#{BUSY_EARLY};beq plut_pl_keep;movs r0,#{k.POP_KEEP};b.w plut_draw_popup;'
        f'plut_pl_keep:push {{r4,lr}};bl plut_pl_ok;cbnz r0,elk_go;ldr r0,[r11,#{k.J_ERR}];cbnz r0,elk_out;'
        f'movw r0,#{STOPPED};str r0,[r11,#{k.J_ERR}];elk_out:pop {{r4,pc}};'
        f'elk_go:movs r0,#1;{n(k.RTOS_SLEEP)}pop {{r4,pc}};'

        # plut_pl_pending(r0 = state): after ST_BUSY was let go. Gives the memory back when a pool
        # check asked for it meanwhile. Whoever holds ST_BUSY by now comes here after it.
        f'plut_pl_pending:push {{r4-r6,lr}};mov r4,r0;{c("r5", block)}add r6,r4,#{k.ST_BUSY};'
        f'elp_lp:dmb sy;ldr r0,[r5,#{PENDING}];cbz r0,elp_out;ldrex r0,[r6];cbnz r0,elp_clr;'
        'movs r1,#1;strex r2,r1,[r6];cmp r2,#0;bne elp_lp;dmb sy;'
        f'mov r0,r4;bl plut_release_pool;movs r0,#0;str r0,[r5,#{PENDING}];dmb sy;str r0,[r6];b elp_out;'
        'elp_clr:clrex;elp_out:pop {r4-r6,pc};'

        # plut_pl_gate(r0 = state, r1 = pool index): a stock check wants this pool empty -> r0 = 1 when
        # the table's memory was given back here. Called without the stock pool lock.
        f'plut_pl_gate:push {{r4-r8,lr}};mov r4,r0;mov r5,r1;{c("r7", block)}add r6,r4,#{k.ST_BUSY};movs r8,#0;'
        # Another pool's business only while the memory comes from this one or is not taken yet.
        f'ldr r0,[r4,#{k.ST_WRAPPER}];cbz r0,elg_note;ldr r0,[r4,#{k.ST_POOL_IDX}];cmp r0,r5;bne elg_none;'
        # The mode is changing: be idle for SETTLE_MS again, and a slot that did not load may try again.
        f'elg_note:movs r0,#0;str r0,[r7,#{FAILED}];{c("r0", k.MS_CLOCK)}ldr r0,[r0];orr r0,r0,#1;str r0,[r7,#{SINCE}];'
        f'elg_lp:dmb sy;ldrex r0,[r6];cmp r0,#0;beq elg_free;clrex;cmp r0,#{BUSY_EARLY};bne elg_held;'
        f'movw r0,#{GATE_WAIT_MS};cmp r8,r0;bhs elg_held;add r8,r8,#1;'
        f'movs r0,#{STOP_POOL};str r0,[r7,#{STOP}];dmb sy;movs r0,#1;{n(k.RTOS_SLEEP)}b elg_lp;'
        # In use: the holder gives it back (unless it let go since).
        f'elg_held:{held.format("elg_none")}adds r0,r5,#1;str r0,[r7,#{PENDING}];dmb sy;'
        'ldr r0,[r6];cmp r0,#0;bne elg_none;mov r0,r4;bl plut_pl_pending;movs r0,#1;pop {r4-r8,pc};'
        f'elg_free:{held.format("elg_clr")}movs r1,#1;strex r2,r1,[r6];cmp r2,#0;bne elg_lp;dmb sy;'
        'mov r0,r4;bl plut_release_pool;dmb sy;movs r0,#0;str r0,[r6];movs r0,#1;pop {r4-r8,pc};'
        'elg_clr:clrex;elg_none:movs r0,#0;pop {r4-r8,pc};'

        # plut_pl_tick(): IMU task.
        f'plut_pl_tick:push {{r4-r7,lr}};sub sp,#4;{n(get)}cmp r0,#0;beq.w elt_out;'
        f'{c("r1", state_offset)}add r4,r0,r1;{c("r5", block)}'
        f'ldr r0,[r5,#{POSTED}];cmp r0,#0;bne.w elt_out;'
        f'{c("r0", k.MS_CLOCK)}ldr r6,[r0];movw r0,#{AFTER_MS};cmp r6,r0;blo.w elt_out;orr r6,r6,#1;'
        # Another LUT, or an image encoded since the last tick (it may need the table it has).
        f'ldr r7,[r4,#{k.ST_SLOT}];ldr r0,[r5,#{SEEN}];cmp r0,r7;beq elt_same;'
        f'str r7,[r5,#{SEEN}];movs r0,#0;str r0,[r5,#{FAILED}];b elt_reset;'
        f'elt_same:ldr r0,[r4,#{k.ST_CALLS}];ldr r1,[r5,#{CALLS}];cmp r0,r1;beq elt_quiet;str r0,[r5,#{CALLS}];b elt_reset;'
        # A full LUT that is not loaded and has not failed.
        f'elt_quiet:subs r0,r7,#1;cmp r0,#{k.LUT_SLOTS - 1};bhi elt_reset;ldr r0,[r5,#{FAILED}];cmp r0,r7;beq elt_reset;'
        f'ldr r0,[r4,#{k.ST_TABLE}];cbz r0,elt_need;ldr r0,[r4,#{k.ST_LOADED_SLOT}];cmp r0,r7;beq elt_reset;'
        f'elt_need:ldr r0,[r4,#{k.ST_BUSY}];cmp r0,#0;bne elt_reset;'
        f'{c("r1", mipu_buf)}ldr r0,[r1];{c("r2", k.MIPU_MAGIC)}cmp r0,r2;bne elt_reset;'
        f'ldr r0,[r1,#4];tst r0,#{k.MIPU_FLAG_DIRECT_ISP};bne elt_reset;'
        # The photo live view with nothing over it and no half-press.
        'bl plut_pl_view;cmp r0,#0;beq elt_reset;'
        + zero(k.VG_VIEW_KIND, 'ldrb') + zero(k.VG_BUSY0) + zero(k.VG_BUSY1) + zero(k.AF_WORKING) +
        f'ldr r0,[r5,#{SINCE}];cbnz r0,elt_since;str r6,[r5,#{SINCE}];b elt_out;'
        f'elt_since:mov r7,r0;subs r0,r6,r0;movw r1,#{SETTLE_MS};cmp r0,r1;blt elt_out;'
        f'bl plut_pl_init;ldr r0,[r5,#{READY}];cmp r0,#1;bne elt_reset;'
        # SINCE = 0, unless a pool check has set it meanwhile. From here on its value makes the task not begin.
        f'add r3,r5,#{SINCE};ldrex r0,[r3];cmp r0,r7;bne elt_clr;movs r0,#0;strex r1,r0,[r3];cmp r1,#0;bne elt_out;'
        f'movs r0,#1;str r0,[r5,#{POSTED}];dmb sy;add r0,r5,#{TASK};movs r1,#1;{n(EVENT_POST)}b elt_out;'
        'elt_clr:clrex;b elt_out;'
        f'elt_reset:movs r0,#0;str r0,[r5,#{SINCE}];'
        'elt_out:add sp,#4;pop {r4-r7,pc};'

        # The task: the dispatcher calls plut_pl_cb once per event.
        f'plut_pl_cb:push {{r4-r8,lr}};{c("r5", block)}{n(get)}cmp r0,#0;beq elc_out;'
        f'{c("r1", state_offset)}add r4,r0,r1;add r6,r4,#{k.ST_BUSY};'
        # STOP is cleared before ST_BUSY is taken: whoever sees BUSY_EARLY and sets it is heard.
        f'movs r0,#0;str r0,[r5,#{STOP}];ldr r7,[r4,#{k.ST_SLOT}];subs r0,r7,#1;cmp r0,#{k.LUT_SLOTS - 1};bhi elc_out;'
        f'str r7,[r5,#{SLOT}];dmb sy;'
        f'elc_lock:ldrex r0,[r6];cmp r0,#0;bne elc_clr;movs r1,#{BUSY_EARLY};strex r2,r1,[r6];cmp r2,#0;bne elc_lock;dmb sy;'
        f'ldr r0,[r5,#{SINCE}];cmp r0,#0;bne elc_unlock;bl plut_pl_ok;cmp r0,#0;beq elc_unlock;'
        f'ldr r0,[r5,#{BEGUN}];adds r0,#1;str r0,[r5,#{BEGUN}];'
        f'mov r0,r4;mov r1,r7;bl plut_ensure_loaded;str r0,[r5,#{LAST}];cmp r0,#{k.R_OK};beq elc_good;'
        # Failed by itself: not again until another LUT is chosen or the mode changes.
        f'bl plut_pl_ok;cbz r0,elc_stopped;str r7,[r5,#{FAILED}];'
        # Keep the memory only for a photo that is about to load the table itself.
        f'elc_stopped:ldr r0,[r5,#{STOP}];cmp r0,#{STOP_PHOTO};beq elc_unlock;mov r0,r4;bl plut_release_pool;b elc_unlock;'
        f'elc_good:ldr r0,[r5,#{DONE}];adds r0,#1;str r0,[r5,#{DONE}];'
        'elc_unlock:dmb sy;movs r0,#0;str r0,[r6];mov r0,r4;bl plut_pl_pending;b elc_out;'
        f'elc_clr:clrex;elc_out:dmb sy;movs r0,#0;str r0,[r5,#{POSTED}];pop {{r4-r8,pc}};'
        f'plut_pl_entry:{c("r0", block + TASK)}{n(DISPATCH)}pe_hold:b pe_hold;'

        # plut_pl_init(r5 = block): once, the event flag and the task (as parallel.par_init).
        f'plut_pl_init:push {{r4-r6,lr}};ldr r0,[r5,#{READY}];cmp r0,#0;bne eli_out;movs r0,#2;str r0,[r5,#{READY}];'
        f'add r6,r5,#{TASK};add r4,r5,#{CONFIG};mov r0,r6;movs r1,#{BLOCK_BYTES - TASK};{n(ZERO_FILL)}'
        f'movs r0,#{TASK_CORE};str r0,[r4];movs r0,#{TASK_PRIORITY};str r0,[r4,#4];movw r0,#{TASK_STACK};str r0,[r4,#8];'
        f'{c("r0", int.from_bytes(TASK_NAME[:4], "little"))}str r0,[r4,#16];'
        f'{c("r0", int.from_bytes(TASK_NAME[4:], "little"))}str r0,[r4,#20];'
        f'add r0,r6,#32;add r1,r4,#16;{n(EVENT_CREATE)}ldr r0,[r6,#32];cmp r0,#0;ble eli_fail;'
        'adr.w r0,plut_pl_cb;adds r0,#1;str r0,[r6,#44];movs r0,#1;str r0,[r6,#48];'
        f'mov r0,r6;adr.w r1,plut_pl_entry;adds r1,#1;mov r2,r4;{n(TASK_BUILD)}cmp r0,#0;bne eli_fail;'
        'ldr r0,[r6];cmp r0,#0;ble eli_fail;'
        f'mov r0,r6;{n(TASK_START)}cmp r0,#0;bne eli_fail;dmb sy;movs r0,#1;str r0,[r5,#{READY}];'
        f'eli_out:pop {{r4-r6,pc}};eli_fail:str r0,[r5,#{RC}];pop {{r4-r6,pc}};'
    )
