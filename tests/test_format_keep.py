# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: format protection (docs/format-keep.md).

The camera's own format, mount and file code (0x1058C38C, 0x102C8974, the dispatcher 0x102C84E2) works
on a card kept in memory, sector by sector. Only the SD driver, the clock, the semaphores and the memory
pool are replaced, so FAT32 and exFAT behave as they do in the camera; card timing does not.
"""
import re
import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4,
                                   UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R8, UC_ARM_REG_SP, UC_ARM_REG_LR,
                                   UC_ARM_REG_PC, UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC)
except ImportError:                                   # pragma: no cover
    Uc = None

from z30_extensions.assembly import assemble
from z30_extensions.features.card import format_keep as hook, format_keep_ui as ui

EG, TAIL, RET, STACK = 0x10020000, 0x20000000, 0x2800F000, 0x280F0000
STUBS, DRIVER, TEXT, BUFFER, STATE = 0x28001000, 0x28003000, 0x28002000, 0x28040000, 0x28005000
HEAP, HEAP_BYTES, MESSAGE, SUCCESS = 0x40000000, 0x1400000, 0xC1D64808, 0x04370080
FAT32, EXFAT = 62333952, 124735488                    # sectors of a 32 GB and a 64 GB card
IDLE, READY = 0, 2
STILL_BUSY, TOO_LARGE, NO_MEMORY, READ_FAILED = 1, 2, 3, 4
WORDS = ('mode', 'fd', 'unused', 'phase', 'block', 'files', 'bytes', 'reason', 'restored', 'failed', 'ms', 'formats')
PROMISED = 0x5A5A5A5A


class Camera:
    def __init__(self, image, tail, plan, sectors, on=True):
        self.sectors, self.disk, self.start, self.broken = sectors, {}, 0, lambda *_: False
        self.pool, self.next, self.room, self.lowest, self.requests = {}, HEAP, HEAP_BYTES, STACK, 0
        self.answer = SUCCESS
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.reg_write(UC_ARM_REG_C1_C0_2, u.reg_read(UC_ARM_REG_C1_C0_2) | (0xF << 20))
        u.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        u.mem_map(0x10000000, (len(image) + 0x11FFFF) & ~0xFFFFF)
        u.mem_write(EG, image)
        u.mem_map(0xC1800000, 0x6800000)
        u.mem_write(0xC1800000, image[0x11F81C94 - EG:0x11F81C94 - EG + 0xF8258])
        u.mem_map(0x28000000, 0x100000)
        u.mem_map(HEAP, HEAP_BYTES)
        u.mem_map(TAIL, (len(tail) + 0xFFFF) & ~0xFFFF)
        u.mem_write(TAIL, tail)
        for at in (0x1028D5AC, 0x1028D5BA, 0x1028D5C6, 0x1028D5D2, 0x10199E04, 0x10204B0C, 0x10204B7C):
            self.replace(at, lambda *_: 0)            # semaphores, the task signal, cache upkeep
        self.replace(0x10211F4C, self.alloc)
        self.replace(0x10211F5E, self.free)
        # The SD driver: the formatter's pair (whole card), the volume's three (from its partition).
        self.replace(0x102A0E18, lambda lba, n, to, _: self.read(lba, n, to))
        self.replace(0x102A0EBE, lambda lba, n, at, _: self.write(lba, n, at))
        self.replace(0x102A0AE8, lambda slot, out, *_: self.w(out, '<6I', sectors, 63, 255, 0, 0, 512))
        self.replace(0x102A0FAE, lambda *_: TEXT)
        self.replace(0x102A0FCE, lambda *_: 0)
        self.replace(0x102A0F34, lambda *_: 2)        # above 2 GB
        self.replace(DRIVER, self.volume)
        self.replace(DRIVER + 0x10, lambda _, lba, n, to: self.read(lba + self.start, n, to))
        self.replace(DRIVER + 0x20, lambda _, lba, n, at: self.write(lba + self.start, n, at))
        self.replace(DRIVER + 0x30, lambda *_: 0)     # letter to slot; media errors
        self.replace(DRIVER + 0x40, lambda out, *_: self.w(out, '<H6B', 2026, 12, 23, 10, 0, 0, 0))
        self.w(0xC1808624, '<2I', *[(DRIVER + 0x30) | 1] * 2)
        self.w(0xC1808660, '<I', (DRIVER + 0x40) | 1)
        self.w(0xC18086E0, '<I', 512)
        u.mem_write(TEXT, b'A:\0')
        # 0x102C88D0 hands a message to the file task and waits. With one thread the same message goes
        # straight through the task's dispatcher.
        code = assemble(f'''push {{r4,lr}}; mov r1,r0; ldr r0,=0x{MESSAGE:x}; movs r2,#0xa8; ldr r3,=0x10199bdc; blx r3;
            movs r0,#1; ldr r3,=0x102c84e3; blx r3; ldr r0,=0x{MESSAGE + 0xA0:x}; ldr r0,[r0]; pop {{r4,pc}}''', STUBS, 96)
        u.mem_write(STUBS, code)
        u.mem_write(0x102C88D0, bytes.fromhex('dff800f0') + struct.pack('<I', STUBS | 1))
        u.hook_add(UC_HOOK_CODE, self.depth, begin=STUBS, end=STUBS)
        # The menu page, and stock's own part of a format request.
        self.w(STATE, f'<{len(WORDS)}I', int(on), *[0] * (len(WORDS) - 1))
        self.replace(plan.keep_choice, lambda *_: self.r(STATE))
        self.replace(plan.keep_get, lambda *_: STATE)
        self.replace(hook.REQUEST + len(hook.REQUEST_STOCK), None)
        assert self.call(0x102C8938) == 0             # the file library
        self.erase()

    # --- plumbing -----------------------------------------------------------------------------------
    def replace(self, at, answer):
        """Python instead of the routine at AT. None: the rest of the stock request, after its moved start."""
        def run(u, *_):
            if answer is None:
                self.requests += 1
                sp = u.reg_read(UC_ARM_REG_SP) + 0x1C
                *saved, back = struct.unpack('<5I', u.mem_read(sp, 20))
                for i, value in enumerate(saved):
                    u.reg_write(UC_ARM_REG_R4 + i, value)
                u.reg_write(UC_ARM_REG_SP, sp + 20)
                u.reg_write(UC_ARM_REG_R0, self.answer)
                u.reg_write(UC_ARM_REG_PC, back)
                return
            value = answer(*(u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)))
            u.reg_write(UC_ARM_REG_R0, (value or 0) & 0xFFFFFFFF)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        self.u.hook_add(UC_HOOK_CODE, run, begin=at & ~1, end=at & ~1)

    def r(self, at, form='<I'):
        value = struct.unpack(form, self.u.mem_read(at, struct.calcsize(form)))
        return value[0] if len(value) == 1 else value

    def w(self, at, form, *values):
        self.u.mem_write(at, struct.pack(form, *values))

    def depth(self, u, *_):
        self.lowest = min(self.lowest, u.reg_read(UC_ARM_REG_SP))

    def call(self, at, *args, until=RET, **registers):
        u = self.u
        for r, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args):
            u.reg_write(r, value & 0xFFFFFFFF)
        for name, value in registers.items():
            u.reg_write(dict(r4=UC_ARM_REG_R4, r5=UC_ARM_REG_R5, r6=UC_ARM_REG_R6, r8=UC_ARM_REG_R8)[name], value)
        u.reg_write(UC_ARM_REG_SP, STACK)
        u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(at | 1, until)
        assert u.reg_read(UC_ARM_REG_PC) == until and u.reg_read(UC_ARM_REG_SP) == STACK
        return u.reg_read(UC_ARM_REG_R0)

    def alloc(self, n, pool, *_):
        if pool or n > self.room:
            return 0
        at, self.next = self.next + 32, self.next + (n + 0x13F & ~0xFF)       # not on a cache line
        self.u.mem_write(at, b'\xA5' * n)
        self.u.mem_write(at + n, struct.pack('<I', PROMISED))
        self.pool[at] = n
        return at

    def free(self, at, *_):
        assert self.r(at + self.pool.pop(at)) == PROMISED, 'wrote past its block'
        self.next = HEAP

    # --- the card -----------------------------------------------------------------------------------
    def read(self, lba, n, to):
        if self.broken('read', lba, n):
            return -0x333
        self.u.mem_write(to, b''.join(self.disk.get(lba + i, bytes(512)) for i in range(n)))

    def write(self, lba, n, at):
        if self.broken('write', lba, n):
            return -0x333
        data = bytes(self.u.mem_read(at, n * 512))
        for i in range(n):
            self.disk[lba + i] = data[i * 512:i * 512 + 512]

    def volume(self, _, kind, size, *__):
        self.u.mem_write(kind, self.disk[0][0x1C2:0x1C3])
        self.w(size, '<I', 512)

    def erase(self):
        """Stock's format, then its mount."""
        assert self.call(0x1058C38C, 0) == 0
        self.mount()

    def mount(self):
        self.start, = struct.unpack_from('<I', self.disk[0], 0x1C6)
        self.w(TEXT + 0x100, '<3I', *((DRIVER + 0x10 * i) | 1 for i in range(3)))
        self.w(TEXT + 0x200, '<8I', *[0] * 8)
        assert self.call(0x102C8974, TEXT, TEXT + 0x200, TEXT + 0x100) == 0

    def open(self, name, flags=0):
        self.u.mem_write(TEXT + 0x400, b'A:\\' + name.encode() + b'\0')
        return struct.unpack('<i', struct.pack('<I', self.call(0x102C89C4, TEXT + 0x400, flags, 0x20)))[0]

    def put(self, name, data):
        for i in (i for i, c in enumerate(name) if c == '\\'):
            self.u.mem_write(TEXT + 0x400, b'A:\\' + name[:i].encode() + b'\0')
            self.call(0x102C8C26, TEXT + 0x400, 0)
        fd = self.open(name, 0x301)
        assert fd >= 0, name
        for i in range(0, len(data), 0x8000):
            part = data[i:i + 0x8000]
            self.u.mem_write(BUFFER, part)
            assert self.call(0x102C8A6A, fd, BUFFER, len(part), TEXT + 0x300) == 0
        assert self.call(0x102C89EE, fd) == 0

    def get(self, name):
        fd, out = self.open(name), b''
        if fd < 0:
            return None
        while True:
            self.w(TEXT + 0x300, '<I', 0)
            failed = self.call(0x102C8A3A, fd, BUFFER, 0x8000, TEXT + 0x300) >> 31
            done = self.r(TEXT + 0x300)
            if failed or not done:
                break
            out += bytes(self.u.mem_read(BUFFER, done))
        self.call(0x102C89EE, fd)
        return out

    # --- the feature --------------------------------------------------------------------------------
    @property
    def state(self):
        return dict(zip(WORDS, self.r(STATE, f'<{len(WORDS)}I')))

    def request(self, slot=0, callback=1):
        return self.call(hook.REQUEST, slot, 0, callback)

    def mounted(self, formatted=SUCCESS, mounted=SUCCESS, slot=0):
        self.call(hook.MOUNTED, until=hook.COMBINED, r4=formatted, r5=SUCCESS, r6=slot, r8=mounted)
        return self.u.reg_read(UC_ARM_REG_R4)


def content(seed, n):
    return bytes((i * 7 + seed * 31 + (i >> 8)) & 0xFF for i in range(n))


# About what a card in use holds: a patch of 1.1 MB, the loader's facts, six LUTs, settings.
FILES = {'Z30\\WL.PATCH': content(1, 1163396), 'Z30\\WL-LOADER.JSON': content(2, 611), 'Z30\\WL.CFG': content(3, 4096),
         **{f'Z30\\LUT\\LUT{i:02d}.YF4': content(i, 1024) for i in range(7, 13)}, 'WL-GLOG.ON': b'',
         'SHUTTER.WAV': content(4, 70001), 'SHUTTER\\1.WAV': content(5, 65536)}
SHORT = {name.replace('WL.PATCH', 'WL.PAT'): data for name, data in FILES.items() if 'JSON' not in name}


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs Unicorn and the stock firmware')
class FormatKeepTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.plan, cls.report = build(extract_eg(SOURCE.read_bytes()), ['shutter-sound', 'format-keep'], card=True, menu_tab=True,
                                     tail_base=TAIL, resident=dict(cjk_font_table=0x10001000))
        image = bytearray(cls.plan.image.data)
        for e in cls.plan.edits:
            image[e.offset:e.offset + len(e.replacement)] = e.replacement
        cls.image = bytes(image)

    def camera(self, sectors=EXFAT, files=None, **kw):
        camera = Camera(self.image, bytes(self.plan.tail), self.plan, sectors, **kw)
        for name, data in (files or {}).items():
            camera.put(name, data)
        return camera

    def check(self, camera, files):
        for name, data in files.items():
            self.assertEqual(camera.get(name), data, name)

    def test_files_survive_a_format(self):
        for sectors, files, back in ((EXFAT, FILES, FILES), (FAT32, SHORT, SHORT)):
            with self.subTest(sectors=sectors):
                camera = self.camera(sectors, {**files, 'DCIM\\100NIKON\\DSC_0001.JPG': b'photo' * 999})
                self.check(camera, files)
                for formats in (1, 2):                # and again, from what the first one wrote
                    self.assertEqual(camera.request(), SUCCESS)
                    self.assertEqual((camera.state['phase'], camera.state['files']), (READY, len(files)))
                    camera.erase()
                    self.assertIsNone(camera.get('Z30\\WL.CFG'))
                    self.assertEqual(camera.mounted(), SUCCESS)
                    self.check(camera, back)
                    state = camera.state
                    self.assertEqual((state['phase'], state['restored'], state['failed'], state['formats']),
                                     (IDLE, len(files), 0, formats))
                self.assertIsNone(camera.get('DCIM\\100NIKON\\DSC_0001.JPG'))
                self.assertEqual(camera.pool, {})
                self.assertRegex(camera.get('Z30\\WL-KEEP.LOG').decode(),
                                 rf'^kept {len(files)}\r\nrestored {len(files)}\r\nfailed 0\r\nms \d+\r\n$')

    def test_a_patch_a_computer_wrote_on_fat32(self):
        # The camera sees WL.PATCH as WL~1.PAT, and the card tool keeps the same file as WL.PAT.
        for names in (('Z30\\WL~1.PAT', 'Z30\\WL.PAT'), ('Z30\\WL~1.PAT',)):
            camera = self.camera(FAT32, dict.fromkeys(names, content(9, 5000)))
            self.assertEqual(camera.request(), SUCCESS)
            self.assertEqual(camera.state['files'], 1)
            camera.erase()
            camera.mounted()
            self.assertEqual(camera.get('Z30\\WL.PAT'), content(9, 5000))
            self.assertIsNone(camera.get('Z30\\WL~1.PAT'))       # it would win over a newer WL.PATCH

    def test_a_card_that_turns_from_exfat_to_fat32(self):
        camera = self.camera(EXFAT, FILES)
        camera.request()
        camera.sectors = FAT32
        camera.replace(0x102A0AE8, lambda slot, out, *_: camera.w(out, '<6I', FAT32, 63, 255, 0, 0, 512))
        camera.disk.clear()
        camera.erase()
        camera.mounted()
        self.check(camera, SHORT)
        self.assertEqual(camera.state['failed'], 1)               # WL-LOADER.JSON: no such name on FAT32
        self.assertIn('FAILED Z30\\WL-LOADER.JSON', camera.get('Z30\\WL-KEEP.LOG').decode())

    def test_off_is_stock(self):
        camera = self.camera(files={'Z30\\WL.CFG': b'x'}, on=False)
        self.assertEqual((camera.request(), camera.requests), (SUCCESS, 1))
        self.assertEqual((camera.pool, camera.state['phase']), ({}, IDLE))
        camera.erase()
        for formatted, mounted, result in ((SUCCESS, SUCCESS, SUCCESS), (5, SUCCESS, 5), (SUCCESS, 7, 7), (5, 7, 5)):
            self.assertEqual(camera.mounted(formatted, mounted), result)
        self.assertIsNone(camera.get('Z30\\WL.CFG'))

    def refused(self, camera, reason):
        self.assertEqual((camera.request(), camera.requests), (hook.CANNOT_START, 0))
        self.assertEqual((camera.state['reason'], camera.state['phase'], camera.pool), (reason, IDLE, {}))

    def test_nothing_is_erased_when_a_file_cannot_be_kept(self):
        self.refused(self.camera(files={'Z30\\WL.CFG': b'x', 'Z30\\LUT\\LUT01.YF4': bytes(8 << 20 | 1)}), TOO_LARGE)
        camera = self.camera(files=FILES)
        camera.room = 1 << 20
        self.refused(camera, NO_MEMORY)
        camera = self.camera(files=FILES)
        at = next(lba for lba, data in camera.disk.items() if data == FILES['Z30\\WL.PATCH'][512 * 900:512 * 901])
        camera.broken = lambda kind, lba, n: kind == 'read' and lba <= at < lba + n
        self.refused(camera, READ_FAILED)

    def test_a_second_request_waits_for_the_first(self):
        camera = self.camera(files=FILES)
        self.assertEqual(camera.request(), SUCCESS)
        self.assertEqual((camera.request(), camera.state['reason']), (hook.CANNOT_START, STILL_BUSY))
        self.assertEqual((camera.requests, camera.state['phase'], len(camera.pool)), (1, READY, 1))
        camera.erase()
        camera.mounted()
        self.check(camera, FILES)

    def test_the_memory_goes_back_when_stock_says_no(self):
        camera = self.camera(files=FILES)
        camera.answer = 0x04370082
        self.assertEqual((camera.request(), camera.requests), (0x04370082, 1))
        self.assertEqual((camera.pool, camera.state['phase']), ({}, IDLE))
        camera.answer = SUCCESS
        camera.request()
        self.assertEqual(camera.mounted(SUCCESS, 7), 7)           # erased, but the card does not mount
        self.assertEqual((camera.pool, camera.state['phase']), ({}, IDLE))

    def test_a_format_that_failed_leaves_the_files(self):
        camera = self.camera(files=FILES)
        camera.request()
        before = dict(camera.disk)
        self.assertEqual(camera.mounted(5, SUCCESS), 5)
        self.check(camera, FILES)
        changed = [lba for lba in camera.disk if camera.disk[lba] != before.get(lba, bytes(512))]
        self.assertLess(len(changed), 40)                         # the log and its folder entry

    def test_a_card_that_loses_data(self):
        camera = self.camera(files=FILES)
        camera.request()
        camera.erase()
        lost, write = [], camera.write
        bad = FILES['Z30\\WL.CFG'][:512]

        def spoil(lba, n, at):
            if bytes(camera.u.mem_read(at, 512)) == bad and len(lost) < limit:
                lost.append(lba)                          # says yes, keeps something else
                camera.disk[lba] = b'?' * 512
                return 0
            return write(lba, n, at)
        for limit, failed in ((1, 0), (99, 1)):
            with self.subTest(limit=limit):
                lost.clear()
                camera.write = spoil
                camera.mounted()
                camera.write = write
                self.assertEqual((camera.state['failed'], camera.state['restored']), (failed, len(FILES) - failed))
                self.assertEqual(len(lost), 1 if limit == 1 else 2)          # it tries twice
                self.assertEqual('FAILED Z30\\WL.CFG' in camera.get('Z30\\WL-KEEP.LOG').decode(), bool(failed))
                camera.put('Z30\\WL.CFG', FILES['Z30\\WL.CFG'])
                camera.request()
                camera.erase()

    def test_other_slots_and_an_empty_card(self):
        camera = self.camera(files={'NOTES.TXT': b'mine'})
        self.assertEqual((camera.request(), camera.state['phase'], camera.pool), (SUCCESS, IDLE, {}))
        camera.erase()
        camera.mounted()
        self.assertIsNone(camera.get('Z30\\WL-KEEP.LOG'))
        camera.put('Z30\\WL.CFG', b'x')
        self.assertEqual((camera.request(slot=1), camera.state['phase']), (SUCCESS, IDLE))
        self.assertEqual((camera.request(callback=0), camera.state['phase']), (SUCCESS, IDLE))
        camera.request()
        self.assertEqual((camera.mounted(slot=1), camera.state['phase']), (SUCCESS, READY))

    def test_stack_use(self):
        camera = self.camera(files=FILES)
        for step in (camera.request, camera.mounted):
            camera.lowest = STACK
            step()
            self.assertLess(STACK - camera.lowest, 800)
            camera.erase() if step == camera.request else None

    def test_the_list_has_every_file_the_sources_name(self):
        text = '\n'.join(p.read_text(encoding='utf-8', errors='ignore') for p in (ROOT / 'src').rglob('*.py'))
        text += '\n'.join(p.read_text(encoding='utf-8', errors='ignore') for p in (ROOT / 'modules').rglob('*.c'))
        known = {name.split('\\')[-1] for name in hook.NAMES}
        found = set(re.findall(r'\bWL-[A-Z0-9]+\.(?:CFG|ON|CUBE|JSON)\b', text))
        self.assertGreater(len(found), 25)
        self.assertEqual(found - known, set())

    def test_registration(self):
        self.assertEqual(self.plan.image.read(hook.REQUEST, 10), hook.REQUEST_STOCK)
        self.assertEqual(self.plan.image.read(hook.MOUNTED, 10), hook.MOUNTED_STOCK)
        self.assertEqual(ui.STATE_BYTES, 4 * len(WORDS))
        self.assertEqual(self.report['features']['format_keep_control']['default'], 'OFF')
        self.assertEqual(hook.NAMES[:3], ('Z30\\WL.PATCH', 'Z30\\WL~1.PAT', 'Z30\\WL.PAT'))


if __name__ == '__main__':
    unittest.main()
