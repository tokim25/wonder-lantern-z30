# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Early loading of the photo LUT table (docs/lut-early-load.md): the real photo hook, loader, tick, task
and pool gates, each on an emulated CPU of its own over one memory, run in turns of random length.

The card, the stock pool manager and the task calls are models that fail the test on misuse. A plane is
not expanded but stamped with its LUT and number, so a table is known to be whole and of the right LUT;
tests/test_photo_lut_dlt8.py checks the real expansion."""
import ctypes
import random
import struct
import unittest
from pathlib import Path
from unittest import mock

from z30_extensions.assembly import assemble, constant as c, invoke as n
from z30_extensions.features.photo import parallel, photo_lut as pl, photo_lut_preload as early, photo_lut_ui as ui

from tests import test_photo_lut_dlt8 as dlt8

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, UC_PROT_ALL
    from unicorn import arm_const as a
except ImportError:  # pragma: no cover
    Uc = None

SOURCE = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'
FW, FW_BYTES = 0x10000000, 0x400000                 # stock functions: 'bx lr', the effect in a hook
CODE, DLT8, GET, PAR_FOR, GATES = 0x30000000, 0x30008000, 0x30009000, 0x30009100, 0x3000A000
DATA, STACKS, DONE = 0x31000000, 0x32000000, 0x30009800
STATE, MIPU, BLOCK, WRAPPER, NOTICE = DATA, DATA + 0x4000, DATA + 0x5000, DATA + 0x5800, DATA + 0x5900
ARGS, DESC, CTX, INFO = DATA + 0x6000, DATA + 0x6100, DATA + 0x7000, DATA + 0x8000
POOL, POOL_IDX, OTHER_POOL = pl.POOL_DRAM_LO, 0, 0x10
LOCK, UNLOCK, CHECK = 0x100CC890, 0x100CC878, 0x100CC6B6
PAGES = (0xC181F000, 0xC1829000, 0xC18EB000, 0xC2016000, 0xC237F000)
PREVIEWS = (pl.SITE_PREV_C, pl.SITE_PREV_B, pl.SITE_PREV_A)
BATCH = 512                                         # bytes of a batch in the fake file
FULL, FULL2, FAST, BAD, MISSING = 1, 2, 7, 3, 4     # what the slots of the card hold


def _program():
    stubs = (
        f'plut_open_slot:mov r1,r0;{c("r0", FW + 0x100)}orr r0,r0,#1;bx r0;'
        f'plut_draw_popup:{c("r1", FW + 0x110)}orr r1,r1,#1;bx r1;'
        'plut_check_pages:movs r0,#2;bx lr;plut_cache_range:bx lr;'
        # The pixel pass takes a while; the table is looked at before and after every step (r8 = LUT).
        f'plut_split:push {{r4,lr}};movs r4,#6;ps_lp:{n(FW + 0x120)}movs r0,#1;{n(pl.RTOS_SLEEP)}subs r4,#1;bne ps_lp;'
        'movs r0,#0;pop {r4,pc};')
    core = ('b.w photo_lut_hook;b.w plut_pl_tick;b.w plut_pl_gate;b.w plut_release_pool;b.w plut_pl_pending;'
            + pl._hook_asm(GET, 0, MIPU, track_failure=True, notice=NOTICE, preload=BLOCK)
            + pl._pool_and_load_asm(MIPU, PAR_FOR, DLT8, BLOCK) + early.core_asm(BLOCK, GET, 0, MIPU, pl) + stubs)
    loader = pl._dlt8_asm().split('plut_dltc_plane:')[0] + f'plut_dltc_plane:{c("r12", FW + 0x130)}orr r12,r12,#1;bx r12;'
    return {
        CODE: assemble(core, CODE, 0x8000), DLT8: assemble(loader, DLT8, 0x1000),
        GET: assemble(f'{c("r0", STATE)}bx lr;', GET, 64),
        # Without a worker par_for runs the whole range on the caller.
        PAR_FOR: assemble(f'push {{r4,lr}};mov r4,r0;mov r0,r1;movs r1,#0;movs r2,#2;movs r3,#0;{n(FW + 0x140)}blx r4;movs r0,#0;pop {{r4,pc}};',
                          PAR_FOR, 64),
        GATES: assemble(pl._is_empty_gate_asm(GET, 0, CODE + 12, CODE + 8), GATES, 256),
        GATES + 0x200: assemble(pl._teardown_gate_asm(GET, 0, CODE + 12, CODE + 8), GATES + 0x200, 256),
        GATES + 0x400: assemble(pl._pool_listener_asm(GET, 0, CODE + 12, CODE + 8), GATES + 0x400, 256),
    }


class Task:
    """One CPU over the shared memory. Runs from START to END; a sleep ends its turn."""
    def __init__(self, cam, name, k):
        self.cam, self.name, self.stack, self.running, self.wake = cam, name, STACKS + 0x8000 * (k + 1), False, 0
        self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base, buf in cam.mem:
            self.u.mem_map_ptr(base, ctypes.sizeof(buf), UC_PROT_ALL, ctypes.addressof(buf))
        self.u.hook_add(UC_HOOK_CODE, self._stock, begin=FW, end=FW + FW_BYTES - 1)

    def r(self, k):
        return self.u.reg_read((a.UC_ARM_REG_R0, a.UC_ARM_REG_R1, a.UC_ARM_REG_R2, a.UC_ARM_REG_R3)[k])

    def _stock(self, u, address, *_):
        if address == self.end:
            return
        try:
            result = self.cam.stock[address](self)
        except Exception as error:
            self.cam.error = self.cam.error or error
            result = 0
            u.emu_stop()
        if result is not None:
            u.reg_write(a.UC_ARM_REG_R0, result & 0xFFFFFFFF)
        if self.wake or self.cam.error:
            u.reg_write(a.UC_ARM_REG_PC, u.reg_read(a.UC_ARM_REG_LR) & ~1)
            u.emu_stop()

    def start(self, pc, *args, end=DONE, r5=0xDEAD0005):
        assert not self.running, self.name
        for reg, value in zip((a.UC_ARM_REG_R0, a.UC_ARM_REG_R1, a.UC_ARM_REG_R2), args):
            self.u.reg_write(reg, value)
        self.u.reg_write(a.UC_ARM_REG_R5, r5)
        self.u.reg_write(a.UC_ARM_REG_SP, self.stack)
        self.u.reg_write(a.UC_ARM_REG_LR, DONE | 1)
        self.pc, self.end, self.running, self.wake = pc | 1, end, True, 0

    def turn(self, count):
        self.wake = 0
        self.u.emu_start(self.pc, self.end, count=count)
        if self.cam.error:
            raise self.cam.error
        pc = self.u.reg_read(a.UC_ARM_REG_PC)
        self.pc, self.running = pc | 1, pc != self.end
        if not self.running and self.end == pl.POOL_TEARDOWN_RESUME:
            assert self.cam.locked is self          # the stock code goes on with the lock it expects
            self.cam.locked = None
            self.cam.closed = self.cam.lease is None


class Camera:
    program = None

    def __init__(self, seed=0):
        Camera.program = Camera.program or _program()
        self.rng, self.error, self.now = random.Random(seed), None, 0
        sizes = [(FW, FW_BYTES), (CODE, 0x10000), (DATA, 0x10000), (STACKS, 0x30000), (POOL, (pl.D2_POOL_BYTES + 0xFFFF) & ~0xFFFF)]
        self.mem = [(base, (ctypes.c_ubyte * size)()) for base, size in sizes + [(p, 0x1000) for p in PAGES]]
        ctypes.memmove(self.mem[0][1], bytes.fromhex('7047') * (FW_BYTES // 2), FW_BYTES)
        for at, code in self.program.items():
            self.write(at, code)
        self.pools, self.lease, self.locked, self.files, self.fail_alloc = {POOL_IDX, OTHER_POOL}, None, None, {}, False
        self.dialogs, self.loads, self.passes, self.frees, self.opened, self.reads, self.par = [], [], [], 0, 0, 0, 0
        self.slow_read = 0
        ok = lambda t: 0
        self.stock = {
            FW + 0x100: self._open, FW + 0x110: self._dialog, FW + 0x120: self._pixels, FW + 0x130: self._plane,
            FW + 0x140: self._par_for, pl.RTOS_SLEEP & ~1: self._sleep,
            pl.FS_SEEK & ~1: self._seek, pl.FS_READ & ~1: self._read, pl.FS_CLOSE & ~1: self._close,
            pl.CACHE_CLEAN_INVALIDATE & ~1: ok, pl.POOL_INACTIVE & ~1: lambda t: int(t.r(0) not in self.pools),
            pl.POOL_AVAIL & ~1: lambda t: int(self.lease is None and t.r(0) == POOL_IDX), pl.POOL_ALLOC & ~1: self._alloc,
            pl.POOL_FREE & ~1: self._free, LOCK: self._lock, UNLOCK: self._unlock,
            CHECK & ~1: lambda t: int(self.lease != t.r(0)),
            parallel.ZERO_FILL: lambda t: self.write(t.r(0), bytes(t.r(1))),
            parallel.EVENT_CREATE: lambda t: self.put(t.r(0), 1), parallel.TASK_BUILD: self._build,
            parallel.TASK_START: ok, parallel.EVENT_POST: self._post,
        }
        self.photo, self.task, self.imu, self.ui = (Task(self, name, k) for k, name in enumerate(('photo', 'early', 'imu', 'ui')))
        self.tasks = (self.photo, self.task, self.imu, self.ui)
        self.posted = self.built = 0
        self.put(ARGS, DESC)
        self.write(DESC, struct.pack('<BxHH4xHH6xII', 1, 640, 640, 640, 424, 0x30000000, 0x32000000))
        self.put(CTX + pl.INFO_FIELD, INFO)
        self.write(INFO + pl.KIND_OFFSET, bytes([pl.KIND_JPEG]))
        self.write(pl.VG_UI_PHASE, b'\1')
        self.put(pl.MS_CLOCK, 1000)
        self.select(FULL)

    # -- memory
    def write(self, address, data):
        for base, buf in self.mem:
            if base <= address < base + ctypes.sizeof(buf):
                ctypes.memmove(ctypes.addressof(buf) + address - base, bytes(data), len(data))
                return
        raise AssertionError(hex(address))

    def word(self, address):
        for base, buf in self.mem:
            if base <= address < base + ctypes.sizeof(buf):
                return ctypes.c_uint32.from_buffer(buf, address - base).value
        raise AssertionError(hex(address))

    def put(self, address, value):
        self.write(address, struct.pack('<I', value & 0xFFFFFFFF))

    st = property(lambda self: lambda offset: self.word(STATE + offset))
    bl = property(lambda self: lambda offset: self.word(BLOCK + offset))

    def select(self, slot):
        """The user picks a LUT (0 = OFF): the slot, and the live view parameters of its file."""
        self.put(MIPU, pl.MIPU_MAGIC if slot else 0)
        self.put(MIPU + 4, pl.MIPU_FLAG_DIRECT_ISP if slot == FAST else 0)
        self.put(STATE + pl.ST_SLOT, slot)

    def movie(self, on):
        self.write(early.SHOOTING_MODE, bytes([on]))

    # -- stock functions
    def _sleep(self, t):
        t.wake = 1
        self.put(pl.MS_CLOCK, self.word(pl.MS_CLOCK) + (self.rng.random() < 0.5))

    def _open(self, t):
        self.opened += 1
        if t.r(1) == MISSING:
            return -1
        fd = self.opened
        self.files[fd] = [t.r(1), 0]
        return fd

    def _seek(self, t):
        slot, _ = self.files[t.r(0)]
        size = pl.DLTP_RGB65_FILE_BYTES if slot != FAST else 1024
        self.files[t.r(0)][1] = pos = size if t.r(2) == 2 else t.r(1)
        self.put(t.r(3), pos)
        return 0

    def _read(self, t):
        slot, pos = f = self.files[t.r(0)]
        size, self.reads = t.r(2), self.reads + 1
        assert self.lease == POOL_IDX and POOL <= t.r(1) and t.r(1) + size <= POOL + pl.D2_POOL_BYTES
        data = bytearray(size)
        if pos == 0:
            struct.pack_into('<4I', data, 0, pl.YF4_MAGIC, pl.DLTP_VERSION if slot != BAD else 1, 1024, 0)
        elif pos == 1024:
            struct.pack_into('<64I', data, 2048, *[BATCH] * pl.DLT8_BATCHES)
        elif pos > 1024:
            data[:] = struct.pack('<I', slot) * (size // 4)
        self.write(t.r(1), data)
        self.put(t.r(3), size)
        f[1] += size
        t.wake = 1
        self.put(pl.MS_CLOCK, self.word(pl.MS_CLOCK) + 3 + self.slow_read)
        return 0

    def _close(self, t):
        del self.files[t.r(0)]
        return 0

    def _plane(self, t):
        slot, plane = self.word(t.r(0)), (t.r(1) - POOL) // pl.D2_PLANE_STRIDE ^ 128
        assert self.lease == POOL_IDX
        self.put(t.r(1), slot << 16 | plane)
        t.u.reg_write(a.UC_ARM_REG_R1, t.r(0) + BATCH // 4)
        if plane == 255:
            self.loads.append((t.name, slot))
        return 0

    def table_of(self):
        """The LUT whose whole table is in memory, or None."""
        words = {self.word(POOL + (p ^ 128) * pl.D2_PLANE_STRIDE) ^ p for p in range(256)}
        return words.pop() >> 16 if len(words) == 1 and self.lease == POOL_IDX else None

    def _pixels(self, t):
        slot = t.u.reg_read(a.UC_ARM_REG_R8)
        assert self.table_of() == slot, f'photo with LUT {slot}, table {self.table_of()}'
        if t.u.reg_read(a.UC_ARM_REG_R4) == 1:
            self.passes.append(slot)

    def _dialog(self, t):
        assert t is self.photo, f'dialog from {t.name}'
        self.dialogs.append(t.r(0))

    def _par_for(self, t):
        assert t is self.photo, f'par_for from {t.name}'
        self.par += 1
        return t.r(0)

    def _alloc(self, t):
        if self.fail_alloc or self.lease is not None or t.r(1) not in self.pools:
            return 0
        self.lease = t.r(1)
        self.leased_at = self.now
        self.write(WRAPPER, struct.pack('<4I', 0, WRAPPER + 8, POOL, t.r(2)))
        return WRAPPER

    def _free(self, t):
        assert (t.r(0), t.r(1)) == (WRAPPER, self.lease), 'freed twice or in the wrong pool'
        assert self.locked is not t, 'the stock free takes the pool lock itself'
        self.lease = None
        self.frees += 1
        self.write(POOL, bytes(4))                  # whoever gets the memory next writes over it
        return 0

    def _lock(self, t):
        assert self.locked is None
        self.locked = t

    def _unlock(self, t):
        assert self.locked is t
        self.locked = None
        return t.r(0)

    def _build(self, t):
        assert t is self.imu and not self.built
        core, priority, stack = (self.word(t.r(2) + k) for k in (0, 4, 8))
        assert (core, priority, stack) == (early.TASK_CORE, early.TASK_PRIORITY, early.TASK_STACK)
        self.built = 1
        self.callback = self.word(t.r(0) + 44)
        self.put(t.r(0), 77)
        return 0

    def _post(self, t):
        assert t is self.imu and t.r(0) == BLOCK + early.TASK and self.built
        self.posted = 1

    # -- running
    def turn(self):
        """One task runs for a while: mostly short turns, to meet the races between the tasks."""
        if self.posted and not self.task.running:
            self.posted = 0
            self.task.start(self.callback)
        ready = [t for t in self.tasks if t.running]
        if ready:
            self.now += 1
            self.rng.choice(ready).turn(self.rng.choice((1, 2, 5, 20, 100, 1000)))
        return bool(ready)

    def finish(self, *tasks, limit=200_000):
        while (any(t.running for t in tasks or self.tasks) or (not tasks and self.posted)):
            limit -= 1
            assert limit, 'hung: ' + ', '.join(t.name for t in self.tasks if t.running)
            self.turn()

    def tick(self):
        self.imu.start(CODE + 4)
        self.finish(self.imu)

    def idle(self, ms, finish=True):
        for _ in range(ms // 50):
            self.put(pl.MS_CLOCK, self.word(pl.MS_CLOCK) + 50)
            self.tick()
            if finish:
                self.finish()

    def shoot(self, *sites):
        for site in sites or (pl.SITE_MAIN,):
            self.photo.start(CODE, ARGS, CTX, site)
            self.finish(self.photo)

    def check(self, kind, pool=POOL_IDX):
        """A stock pool check begins: 'empty' found something in the pool, 'teardown' wants to close it."""
        if kind == 'empty':
            assert self.locked is None                  # the stock check looked with the lock held
            self.locked = self.ui
            self.ui.start(GATES, 0, end=pl.POOL_IS_EMPTY_RESUME, r5=pool)
        elif kind == 'teardown':
            self.ui.start(GATES + 0x200, pool, end=pl.POOL_TEARDOWN_RESUME)
        else:
            self.ui.start(GATES + 0x400, pool)

    def settled(self):
        """Nothing is left behind once every task is done."""
        assert not any(t.running for t in self.tasks)
        assert (self.st(pl.ST_BUSY), self.bl(early.POSTED), self.bl(early.PENDING)) == (0, 0, 0)
        assert not self.files, 'a file was left open'
        assert (self.lease is None) == (self.st(pl.ST_WRAPPER) == 0) == (self.st(pl.ST_TABLE) == 0)
        if self.st(pl.ST_LOADED_SLOT):
            assert self.table_of() == self.st(pl.ST_LOADED_SLOT)

    def begin(self, slot=FULL):
        """An early load under way, some batches in."""
        self.select(slot)
        for _ in range(200):
            if self.task.running and self.reads > 10:
                return self
            self.idle(50, finish=False)
            for _ in range(60):
                if self.reads <= 10:
                    self.turn()
        raise AssertionError('no early load')


@unittest.skipUnless(Uc, 'needs unicorn')
class EarlyLoadTest(unittest.TestCase):
    def test_first_photo_finds_the_table(self):
        cam = Camera()
        cam.idle(early.AFTER_MS - 1000)                      # still starting up
        self.assertEqual((cam.loads, cam.lease, cam.built), ([], None, 0))
        cam.idle(early.SETTLE_MS + 200)
        self.assertEqual((cam.loads, cam.st(pl.ST_LOADED_SLOT), cam.par, cam.dialogs), ([('early', FULL)], FULL, 0, []))
        cam.idle(5000)
        reads = cam.reads
        for _ in range(3):
            cam.shoot(pl.SITE_MAIN, *PREVIEWS)
        cam.idle(5000)
        self.assertEqual((cam.passes, cam.reads, cam.opened, cam.frees), ([FULL] * 12, reads, 1, 0))
        self.assertEqual([cam.bl(o) for o in (early.READY, early.BEGUN, early.DONE, early.LAST)], [1, 1, 1, 1])
        cam.settled()

    def test_another_lut(self):
        cam = Camera()
        cam.idle(4000)
        cam.select(FULL2)
        cam.idle(early.SETTLE_MS + 200)
        self.assertEqual(cam.loads, [('early', FULL), ('early', FULL2)])
        self.assertEqual((cam.opened, cam.frees), (2, 0))    # in the same memory
        cam.shoot()
        self.assertEqual((cam.passes, len(cam.loads)), ([FULL2], 2))
        for slot in (0, FAST):                               # nothing to load
            cam.select(slot)
            cam.idle(3000)
            self.assertEqual(cam.opened, 2)
        cam.settled()

    def test_only_from_an_idle_photo_live_view(self):
        half_press = (pl.AF_WORKING, 1), (pl.AF_WORKING, 0)
        places = dict(menu=((pl.VG_VIEW_KIND, 3), (pl.VG_VIEW_KIND, 0)), standby=((pl.VG_UI_PHASE, 0), (pl.VG_UI_PHASE, 2)),
                      page=((pl.VG_BUSY0, 1), (pl.VG_BUSY0, 0)), page1=((pl.VG_BUSY1, 5), (pl.VG_BUSY1, 0)), half_press=half_press,
                      movie=((early.SHOOTING_MODE, 1), (early.SHOOTING_MODE, 0)), lock=((STATE + pl.ST_BUSY, 1), (STATE + pl.ST_BUSY, 0)))
        for name, (away, back) in places.items():
            with self.subTest(name):
                cam = Camera()
                cam.put(*away)
                cam.idle(6000)
                self.assertEqual((cam.opened, cam.built), (0, 0))
                cam.put(*back)
                cam.idle(early.SETTLE_MS - 50)               # idle for long enough first
                self.assertEqual(cam.opened, 0)
                cam.idle(200)
                self.assertEqual(cam.loads, [('early', FULL)])

    def test_photo_during_the_load(self):
        for seed in range(12):
            cam = Camera(seed).begin()
            cam.shoot(pl.SITE_MAIN, *PREVIEWS)
            cam.finish()
            self.assertEqual(cam.passes, [FULL] * 4)         # every image has the LUT
            self.assertEqual(cam.loads[-1:], [('photo', FULL)])
            self.assertLessEqual(len(cam.loads), 2)
            self.assertEqual((cam.st(pl.ST_CODE), cam.word(NOTICE + pl.P_NOTICE), cam.frees), (pl.R_OK, 0, 0))
            cam.idle(3000)
            self.assertEqual(cam.table_of(), FULL)
            cam.settled()

    def test_photo_waits_for_one_batch_at_most(self):
        cam = Camera(5).begin()
        before = cam.reads
        cam.photo.start(CODE, ARGS, CTX, pl.SITE_MAIN)
        while cam.st(pl.ST_BUSY) != 1:
            cam.turn()
        self.assertLessEqual(cam.reads - before, 2)
        cam.finish()
        self.assertEqual(cam.passes, [FULL])

    def test_load_that_does_not_stop(self):
        """A card that hangs: the photo goes without its LUT after PHOTO_WAIT_MS, as when the table is taken."""
        cam = Camera(2).begin()
        cam.task.running = False                             # it never comes back
        cam.photo.start(CODE, ARGS, CTX, pl.SITE_MAIN)
        for _ in range(400_000):
            if not cam.photo.running:
                break
            cam.photo.turn(5000)
        self.assertFalse(cam.photo.running)
        self.assertEqual((cam.passes, cam.word(NOTICE + pl.P_NOTICE)), ([], 1))
        for kind in ('teardown', 'empty'):
            cam.check(kind)
            for _ in range(2000):
                if cam.ui.running:
                    cam.ui.turn(5000)
            self.assertFalse(cam.ui.running)                 # and a mode change goes on
            self.assertEqual(cam.bl(early.PENDING), POOL_IDX + 1)
        cam.task.running = True                              # it does come back: the memory is given back
        cam.finish()
        self.assertIsNone(cam.lease)
        cam.settled()

    def test_leaving_photo_mode_during_the_load(self):
        for kind in ('teardown', 'empty', 'listener'):
            for seed in range(8):
                with self.subTest(kind, seed=seed):
                    cam = Camera(seed).begin()
                    cam.check(kind)
                    cam.finish(cam.ui)
                    self.assertIsNone(cam.lease)             # the stock check finds the pool empty
                    self.assertEqual(cam.st(pl.ST_WRAPPER), 0)
                    cam.movie(True)
                    cam.finish()
                    cam.idle(3000)
                    self.assertIsNone(cam.lease)
                    cam.movie(False)
                    cam.idle(2000)
                    self.assertEqual(cam.loads[-1], ('early', FULL))
                    cam.settled()

    def test_leaving_photo_mode_with_a_loaded_table(self):
        for kind in ('teardown', 'empty', 'listener'):
            cam = Camera()
            cam.idle(4000)
            cam.check(kind, OTHER_POOL)                      # not where the table is
            cam.finish()
            self.assertEqual((cam.lease, cam.frees), (POOL_IDX, 0))
            cam.check(kind)
            cam.finish()
            self.assertEqual((cam.lease, cam.frees), (None, 1))
            cam.idle(early.SETTLE_MS - 100)                  # not while the mode is changing
            self.assertEqual(cam.opened, 1)
            cam.settled()

    def test_leaving_photo_mode_during_a_photo(self):
        """The photo keeps its table to the end and then gives the memory back, once."""
        for kind in ('teardown', 'empty', 'listener'):
            for seed in range(8):
                with self.subTest(kind, seed=seed):
                    cam = Camera(seed)
                    cam.photo.start(CODE, ARGS, CTX, pl.SITE_MAIN)
                    while cam.st(pl.ST_TABLE) == 0 or cam.reads < cam.rng.randrange(70):
                        cam.turn()
                    cam.check(kind)
                    cam.finish(cam.ui)
                    cam.finish()
                    self.assertEqual((cam.passes, cam.lease, cam.frees), ([FULL], None, 1))
                    cam.shoot()                              # nothing left over for the next photo
                    self.assertEqual((cam.passes, cam.lease, cam.frees), ([FULL] * 2, POOL_IDX, 1))
                    cam.settled()

    def test_pool_check_between_the_request_and_the_task(self):
        """The tick has asked for a load and the task has not run yet: it then does not begin."""
        for kind in ('teardown', 'empty', 'listener'):
            cam = Camera()
            while not cam.posted:
                cam.idle(50, finish=False)
            cam.posted = 0
            cam.check(kind)
            cam.finish(cam.ui)
            cam.posted = 1
            cam.finish()
            self.assertEqual((cam.opened, cam.lease, cam.bl(early.BEGUN)), (0, None, 0))
            cam.settled()
            cam.idle(early.SETTLE_MS + 200)
            self.assertEqual(cam.table_of(), FULL)

    def test_photo_ends_at_any_moment_of_a_pool_check(self):
        """The one gives the memory back or the other does, whichever instruction the check has reached."""
        for kind in ('teardown', 'empty', 'listener'):
            steps = 0
            while True:
                cam = Camera()
                cam.idle(early.AFTER_MS - 1000 + early.SETTLE_MS + 100)
                self.assertEqual(cam.table_of(), FULL)
                cam.put(STATE + pl.ST_BUSY, 1)               # a photo
                cam.check(kind)
                for _ in range(steps):
                    if cam.ui.running:
                        cam.ui.turn(1)
                during = cam.ui.running
                cam.put(STATE + pl.ST_BUSY, 0)               # rb_unlock
                cam.photo.start(CODE + 16, STATE)
                cam.finish(cam.photo)
                cam.finish()
                self.assertEqual((cam.lease, cam.frees), (None, 1), f'{kind} after {steps} instructions')
                cam.settled()
                if not during:
                    break
                steps += 1
            self.assertGreater(steps, 20)

    def test_lut_changed_during_the_load(self):
        for new in (0, FAST, FULL2):
            for seed in range(6):
                with self.subTest(new=new, seed=seed):
                    cam = Camera(seed).begin()
                    cam.select(new)
                    cam.finish()
                    self.assertIsNone(cam.lease)
                    self.assertEqual((cam.loads, cam.bl(early.FAILED)), ([], 0))
                    cam.idle(3000)
                    self.assertEqual(cam.table_of(), FULL2 if new == FULL2 else None)
                    cam.settled()

    def test_other_ways_out_of_the_live_view_stop_it(self):
        for address, value, back in ((pl.VG_UI_PHASE, 0, 1), (early.SHOOTING_MODE, 1, 0)):
            cam = Camera(3).begin()
            cam.put(address, value)
            cam.finish()
            self.assertEqual((cam.lease, cam.loads, cam.bl(early.FAILED)), (None, [], 0))
            cam.put(address, back)
            cam.idle(2000)
            self.assertEqual(cam.table_of(), FULL)

    def test_a_lut_that_does_not_load_is_tried_once(self):
        for slot, code in ((BAD, pl.R_FS_SIZE), (MISSING, pl.R_FS_OPEN)):
            cam = Camera()
            cam.select(slot)
            cam.idle(10_000)
            self.assertEqual((cam.opened, cam.lease, cam.bl(early.LAST), cam.bl(early.FAILED)), (1, None, code, slot))
            self.assertEqual(cam.st(ui.FAILED_SLOT), 0)      # the photo reports it, as before
            cam.shoot()
            self.assertEqual((cam.passes, cam.st(ui.FAILED_SLOT)), ([], slot))
            cam.select(FULL)
            cam.idle(2000)
            self.assertEqual(cam.table_of(), FULL)
            cam.settled()

    def test_no_room(self):
        cam = Camera()
        cam.fail_alloc = True
        cam.idle(10_000)
        self.assertEqual((cam.opened, cam.lease, cam.bl(early.LAST)), (1, None, pl.R_POOL_ALLOC_NULL))
        cam.fail_alloc = False
        cam.check('teardown')                                # another mode may have room
        cam.finish()
        cam.idle(2000)
        self.assertEqual(cam.table_of(), FULL)
        cam.settled()

    def test_a_task_that_cannot_be_made(self):
        cam = Camera()
        cam.stock[parallel.TASK_START] = lambda t: -5
        cam.idle(10_000)
        self.assertEqual((cam.opened, cam.bl(early.READY), cam.bl(early.RC)), (0, 2, 0xFFFFFFFB))
        cam.shoot()                                          # as without early loading
        self.assertEqual((cam.passes, cam.loads), ([FULL], [('photo', FULL)]))
        cam.settled()

    def test_images_of_an_earlier_photo_come_first(self):
        """The next LUT is not loaded over a table that a photo still being saved uses."""
        cam = Camera()
        cam.idle(4000)
        cam.shoot(pl.SITE_MAIN)
        cam.select(FULL2)
        for site in PREVIEWS:
            cam.idle(early.SETTLE_MS - 200)
            cam.shoot(site)
        self.assertEqual((cam.passes, cam.opened), ([FULL] * 4, 1))
        cam.idle(early.SETTLE_MS + 200)
        self.assertEqual(cam.table_of(), FULL2)
        cam.settled()

    def test_any_order(self):
        """Photos, LUT changes, mode changes and pool checks at random moments of an early load."""
        for seed in range(160):
            with self.subTest(seed=seed):
                cam = Camera(1000 + seed)
                rng = random.Random(seed)
                cam.idle(early.AFTER_MS - 1000 + early.SETTLE_MS - 100)
                shots = checks = 0
                for _ in range(4):
                    cam.idle(50 * rng.randrange(1, 5), finish=False)
                    for _ in range(rng.choice((0, 3, 30, 200, 600))):
                        cam.turn()
                    what = rng.randrange(5)
                    if what == 0 and not cam.photo.running:
                        if cam.st(pl.ST_SLOT) in (FULL, FULL2):
                            shots += 1
                        cam.photo.start(CODE, ARGS, CTX, pl.SITE_MAIN)
                    elif what == 1:
                        cam.select(rng.choice((FULL, FULL2, FAST, 0)))
                    elif what == 2 and not cam.ui.running:
                        cam.check(rng.choice(('teardown', 'empty', 'listener')))
                        checked, checks = cam.now, checks + 1
                    elif what == 3:
                        cam.movie(rng.random() < 0.5)
                    if cam.photo.running and rng.random() < 0.7:
                        cam.finish(cam.photo)
                cam.finish()
                cam.settled()
                self.assertGreaterEqual(len(cam.passes) + (cam.st(pl.ST_SLOT) in (0, FAST)) + 1, shots)
                if checks and cam.lease is not None:         # taken after the last check, or it was given back
                    self.assertGreater(cam.leased_at, checked)
                cam.movie(False)
                cam.select(FULL2)
                cam.idle(3000)
                self.assertEqual(cam.table_of(), FULL2)
                cam.settled()


@unittest.skipUnless(Uc and dlt8.np is not None, 'needs unicorn and numpy')
class RealTableTest(dlt8.DltpLoaderTest):
    """The whole loader test again with early loading built in, and real tables expanded by an early load."""
    BLOCK = dlt8.DATA + 0x8000

    @classmethod
    def setUpClass(cls):
        real = dlt8._image

        def image():
            core = ('b.w plut_ensure_loaded;' + pl._pool_and_load_asm(dlt8.MIPU, dlt8.PAR_FOR, dlt8.DLT8, cls.BLOCK)
                    + early.core_asm(cls.BLOCK, FW, 0, dlt8.MIPU, pl)
                    + 'plut_open_slot:movs r0,#3;bx lr;plut_draw_popup:bx lr;plut_check_pages:movs r0,#2;bx lr;')
            return (assemble(core, dlt8.CODE, 0x4000), *real()[1:])
        with mock.patch.object(dlt8, '_image', image):
            super().setUpClass()

    def setUp(self):
        super().setUp()
        self.pages = [(page, (ctypes.c_ubyte * 0x1000)()) for page in (0xC181F000, 0xC2016000)]
        for cpu in (self.cpu, self.worker):
            for page, buf in self.pages:
                cpu.u.mem_map_ptr(page, 0x1000, UC_PROT_ALL, ctypes.addressof(buf))
        self.u.mem_write(pl.VG_UI_PHASE, b'\1')
        self.stop_after = None

    def _read(self, cpu):
        if len(self.reads) == self.stop_after:
            self.u.mem_write(self.BLOCK + early.STOP, struct.pack('<I', early.STOP_PHOTO))
        return super()._read(cpu)

    def early(self, which, stop_after=None):
        self.stop_after = stop_after
        self.u.mem_write(self.BLOCK, bytes(early.BLOCK_BYTES))
        for at, value in ((self.BLOCK + early.SLOT, dlt8.SLOT), (dlt8.STATE + pl.ST_SLOT, dlt8.SLOT),
                          (dlt8.STATE + pl.ST_BUSY, early.BUSY_EARLY)):
            self.u.mem_write(at, struct.pack('<I', value))
        self.pending = None
        code = self.load(self.file_(which), 'no worker')
        self.assertIsNone(self.pending, 'par_for was called')
        self.stop_after = None
        self.u.mem_write(dlt8.STATE + pl.ST_BUSY, struct.pack('<I', 1))
        return code

    def test_early_load_expands_the_whole_table(self):
        for which, table in (('copies', self.copies), ('literal', self.table)):
            with self.subTest(which):
                self.setUp()
                self.assertEqual(self.early(which), pl.R_OK)
                self.assertEqual(self.readers, ['caller'] * (3 + pl.DLT8_BATCHES))
                self.assertGreaterEqual(self.caller_sleeps, pl.DLT8_BATCHES)     # leaves time after every batch
                self.assert_table(table)
                self.assertEqual(self.load(self.file_(which)), pl.R_OK)          # the photo: nothing to read
                self.assertEqual(self.reads, [])

    def test_photo_after_a_stopped_early_load(self):
        for stop in (3, 4, 35, 66):
            with self.subTest(stop=stop):
                self.setUp()
                self.assertEqual(self.early('literal', stop), pl.R_FS_READ)
                self.assertLessEqual(len(self.reads), stop + 2)
                self.assertEqual((self.word(pl.ST_LOADED_SLOT), self.word(pl.ST_LD_DEC)), (0, 0x80000000 | early.STOPPED))
                self.alloc_bytes = None
                self.assertEqual(self.load(self.file_('copies')), pl.R_OK)
                self.assertIsNone(self.alloc_bytes)                              # in the memory it already had
                self.assert_table(self.copies)


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn, keystone and Z_30_0120.bin')
class BuildTest(unittest.TestCase):
    def test_where_it_can_be_built(self):
        from z30_extensions.build import FULL_FEATURES, build
        self.assertNotIn('lut-early-load', FULL_FEATURES)
        for features, options in ((['full', 'lut-early-load'], {}), (['photo-lut', 'lut-early-load'], dict(card=True, menu_tab=True)),
                                  (['gyro-evr', 'lut-early-load'], dict(card=True, menu_tab=True))):
            with self.assertRaisesRegex(ValueError, 'lut-early-load'):
                build(b'', features, **options)


if __name__ == '__main__':
    unittest.main()
