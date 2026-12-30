# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the experimental auto-arm IMU-task tick (features/photo/auto_arm.py) and its build rules.

The tick is assembled at a test address with stub get / choice / Enhanced AF-C choice
functions and a stub enter-tracking function that records each call. The camera state
words (UI phase / state, photo backend, AF display, AF area, the three idle words, the
ms clock) are plain memory the test sets. Nothing here was run on a camera.
"""
import hashlib, struct, unittest
from pathlib import Path

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC
except ImportError:                                   # pragma: no cover
    Uc = None

from z30_extensions.assembly import assemble
from z30_extensions.features.photo import auto_arm as aa
from z30_extensions.features.photo import auto_arm_ui as ui

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
CODE, STACK, RET = 0x30000000, 0x2000F000, 0x30100000
GET, CHOICE, AFTRK, TRK3D = 0x30200000, 0x30200100, 0x30200200, 0x30200300
STATE = 0x20001000


@unittest.skipIf(Uc is None, 'needs unicorn')
class AutoArmTickTest(unittest.TestCase):
    def setUp(self, exclusive=True):
        self.make(exclusive)

    def make(self, exclusive):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for a, n in ((CODE, 0x1000), (0x20000000, 0x10000), (0x30200000, 0x1000), (RET, 0x1000),
                     (0xC1810000, 0x20000), (0xC18E0000, 0x10000), (0xC2010000, 0x10000), (0xC2370000, 0x10000), (0x10450000, 0x20000)):
            u.mem_map(a, n)
        raw = assemble(aa.tick_source(CHOICE, GET, (AFTRK, TRK3D) if exclusive else ()), CODE, aa.TICK_BYTES)
        u.mem_write(CODE, raw)
        self.menu, self.aftrk, self.trk3d, self.state_ok, self.calls, self.choice_calls = ui.ON, 0, 0, True, [], 0

        def ret(v):
            u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        def hook(uc, addr, size, _):
            if addr == GET:
                ret(STATE if self.state_ok else 0)
            elif addr == CHOICE:
                self.choice_calls += 1; ret(self.menu)
            elif addr == AFTRK:
                ret(self.aftrk)
            elif addr == TRK3D:
                ret(self.trk3d)
            elif addr == aa.ENTER_TRACKING:
                r0 = u.reg_read(UC_ARM_REG_R0)
                self.assertEqual(u.mem_read(r0, 1), b'\0')          # &byte 0, as the OK handler
                self.assertEqual(u.reg_read(UC_ARM_REG_SP) % 8, 0)   # AAPCS alignment at the call
                self.calls.append(self.now); ret(0)
        for a in (GET, CHOICE, AFTRK, TRK3D, aa.ENTER_TRACKING):
            u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)
        self.idle_photo_auto_area()

    def put8(self, a, v): self.u.mem_write(a, bytes([v]))
    def put32(self, a, v): self.u.mem_write(a, struct.pack('<I', v))
    def word(self, off): return struct.unpack('<I', self.u.mem_read(STATE + off, 4))[0]

    def idle_photo_auto_area(self):
        self.put8(aa.UI_PHASE, 1); self.put8(aa.UI_STATE, 0); self.put32(aa.PHOTO_BACKEND, 1)
        self.put8(aa.PHOTO_SEL, 0); self.u.mem_write(aa.AF_AREA, aa.AUTO_AREA_AFC.to_bytes(2, 'little'))
        for a in (aa.AF_BUSY, aa.BOX_SHOWN, aa.TRACKING) + aa.OVERLAY_BUSY:
            self.put32(a, 0)

    def tick(self, ms):
        self.now = ms
        self.put32(aa.MS_CLOCK, ms)
        u = self.u
        u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(CODE | 1, RET, count=10_000)

    def run_ticks(self, start, stop, step=50):
        for t in range(start, stop, step):
            self.tick(t)

    def test_arms_once_after_the_idle_settle(self):
        self.run_ticks(10_000, 10_250)              # 0..250 ms idle: not yet
        self.assertEqual(self.calls, [])
        self.run_ticks(10_250, 10_600)
        self.assertEqual(len(self.calls), 1)
        self.assertGreaterEqual(self.calls[0] - 10_000, aa.IDLE_MS)

    def test_retries_no_faster_than_the_retry_interval(self):
        self.run_ticks(10_000, 15_000)              # the box never shows
        gaps = [b - a for a, b in zip(self.calls, self.calls[1:])]
        self.assertGreaterEqual(len(self.calls), 3)
        self.assertTrue(all(g >= aa.RETRY_MS for g in gaps), gaps)

    def test_box_shown_stops_calls_and_resets_the_settle(self):
        self.run_ticks(10_000, 10_400)
        self.assertEqual(len(self.calls), 1)
        self.put32(aa.BOX_SHOWN, 1)
        self.run_ticks(10_400, 20_000)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.word(ui.IDLE_SINCE), 0)
        self.put32(aa.BOX_SHOWN, 0)                 # tracking ended / user backed out
        self.run_ticks(20_000, 20_250)
        self.assertEqual(len(self.calls), 1)        # settles again first
        self.run_ticks(20_250, 20_400)
        self.assertEqual(len(self.calls), 2)

    def test_never_acts_outside_idle_photo_auto_area(self):
        cases = [(aa.UI_PHASE, 0, 8), (aa.UI_PHASE, 3, 8), (aa.UI_STATE, 3, 8), (aa.PHOTO_BACKEND, 0, 32),
                 (aa.PHOTO_SEL, 1, 8), (aa.AF_AREA, 1, 8), (aa.AF_AREA, 3, 8),
                 (aa.AF_MODE, 0, 8), (aa.AF_MODE, 3, 8), (aa.AF_MODE, 4, 8),   # MF?, AF-A, AF-F
                 (aa.AF_BUSY, 1, 32), (aa.BOX_SHOWN, 1, 32), (aa.TRACKING, 1, 32),
                 (aa.OVERLAY_BUSY[0], 1, 32), (aa.OVERLAY_BUSY[1], 1, 32)]
        for addr, value, width in cases:
            with self.subTest(addr=hex(addr), value=value):
                self.make(True)
                (self.put8 if width == 8 else self.put32)(addr, value)
                self.run_ticks(10_000, 14_000)
                self.assertEqual(self.calls, [])

    def test_arms_in_auto_area_af_s_too(self):
        self.put8(aa.AF_MODE, aa.AF_S)
        self.run_ticks(10_000, 10_500)
        self.assertEqual(len(self.calls), 1)

    def test_menu_off_and_no_state_do_nothing(self):
        self.menu = ui.OFF
        self.run_ticks(10_000, 14_000)
        self.assertEqual(self.calls, [])
        self.make(True); self.state_ok = False
        self.run_ticks(10_000, 14_000)
        self.assertEqual(self.calls, [])

    def test_no_state_restores_once_after_boot_delay(self):
        self.state_ok = False
        self.run_ticks(0, aa.RESTORE_AFTER_MS)          # early boot: no SD access from the IMU task
        self.assertEqual(self.choice_calls, 0)
        self.tick(aa.RESTORE_AFTER_MS)                  # asks once (ensure creates the state)
        self.assertEqual(self.choice_calls, 1)
        self.assertEqual(self.calls, [])                # never acts on that tick
        self.state_ok = True
        self.run_ticks(aa.RESTORE_AFTER_MS + 50, aa.RESTORE_AFTER_MS + 600)
        self.assertEqual(len(self.calls), 1)            # a saved ON now works without opening the menu

    def test_enhanced_afc_on_wins(self):
        self.aftrk = 1
        self.run_ticks(10_000, 14_000)
        self.assertEqual(self.calls, [])
        self.aftrk = 0                              # Enhanced AF-C switched OFF: tracking box takes over
        self.run_ticks(14_000, 14_500)
        self.assertEqual(len(self.calls), 1)

    def test_enhanced_afc_on_does_not_hold_back_af_s(self):
        self.aftrk = 1
        self.put8(aa.AF_MODE, aa.AF_S)
        self.run_ticks(10_000, 10_500)
        self.assertEqual(len(self.calls), 1)        # AF-S: Enhanced AF-C never acts there
        self.make(True); self.aftrk = 1             # same, AF-C: held back
        self.run_ticks(10_000, 14_000)
        self.assertEqual(self.calls, [])

    def test_3d_tracking_shows_its_own_box_in_af_c_only(self):
        self.trk3d = 1                              # it brings the box up itself, from another task
        self.run_ticks(10_000, 14_000)
        self.assertEqual(self.calls, [])
        self.put8(aa.AF_MODE, aa.AF_S)              # AF-S: 3D tracking shows no box there
        self.run_ticks(14_000, 14_500)
        self.assertEqual(len(self.calls), 1)
        self.put8(aa.AF_MODE, aa.AF_C); self.trk3d = 0
        self.run_ticks(20_000, 20_500)
        self.assertEqual(len(self.calls), 2)        # switched OFF: the tracking box takes over

    def test_alone_no_exclusion_call(self):
        self.make(False)
        self.aftrk = self.trk3d = 1                 # never asked
        self.run_ticks(10_000, 10_500)
        self.assertEqual(len(self.calls), 1)

    def test_settle_survives_clock_wrap(self):
        self.run_ticks(0xFFFFFF00 - 400, 0xFFFFFF00, 50)
        self.run_ticks(0, 400, 50)                  # ms clock wraps
        self.assertLessEqual(len(self.calls), 2)
        self.assertGreaterEqual(len(self.calls), 1)


class AutoArmBuildRulesTest(unittest.TestCase):
    def test_experimental_not_in_full(self):
        from z30_extensions.build import FULL_FEATURES, EXPERIMENTAL_FEATURES, PRESETS
        self.assertIn('auto-arm', PRESETS)
        self.assertIn('auto-arm', EXPERIMENTAL_FEATURES)
        self.assertNotIn('auto-arm', FULL_FEATURES)

    def test_text_slots_and_page(self):
        from z30_extensions.features.menu.slots import BLOCKS, STOCK_SLOTS
        mine = {ui.PAGE.ROOT_SLOT, ui.PAGE.CURRENT_SLOT}
        self.assertEqual(mine, {202, 203})
        self.assertFalse(mine & STOCK_SLOTS)
        self.assertFalse(mine & {s for k, (b, n) in BLOCKS.items() if k != 'aarm' for s in range(b, b + n)})
        self.assertEqual(ui.DEFAULT, ui.OFF)
        self.assertEqual(ui.PAGE_INDEX, 986)   # 981 is level type on main (camera freeze, 2026-12-07)

    @unittest.skipUnless(SOURCE.is_file(), 'stock firmware not present')
    def test_builds_with_gyro_imu_embedding_and_af_tracker(self):
        from z30_extensions.container import extract_eg
        from z30_extensions.build import build
        stock = extract_eg(SOURCE.read_bytes())
        full, _ = build(stock, 'full')
        for combo in (['full', 'auto-arm'], ['full', 'auto-arm', 'imu-embedding'], ['full', 'auto-arm', 'net-priority']):
            with self.subTest(combo=combo):
                out, report = build(stock, combo)
                f = report['features']
                self.assertIn('auto_arm', f)
                self.assertIn(f['auto_arm']['tick'], f['imu_hook'].get('every_tick', []) if 'imu_hook' in f else
                              [f['auto_arm']['tick']])       # imu-embedding reports its own stub
                self.assertEqual(f['auto_arm']['exclusive_with'], ['Enhanced AF-C', '3D tracking'])
                self.assertNotEqual(hashlib.sha256(out).digest(), hashlib.sha256(full).digest())

    @unittest.skipUnless(SOURCE.is_file(), 'stock firmware not present')
    def test_card_build_ticks_from_the_card_imu_stub(self):
        from z30_extensions import card
        from z30_extensions.container import extract_eg
        stock = extract_eg(SOURCE.read_bytes())
        resident = card.build_resident(stock)
        patch, report = card.build_card(stock, ['full', 'auto-arm'], resident)
        f = report['features']
        self.assertIn(f['auto_arm']['tick'], f['imu_hook']['every_tick'])
        self.assertIn('imu-task-hook', [e.name for e in patch.edits])
        with self.assertRaisesRegex(ValueError, 'needs af-tracker or gyro-evr'):
            card.build_card(stock, ['auto-arm', 'photo-zebra'], resident)

    @unittest.skipUnless(SOURCE.is_file(), 'stock firmware not present')
    def test_a_saved_row_is_read_and_kept(self):
        """The AAR1 record keeps its layout: (unused, row, 0, 0)."""
        import sys
        sys.path.insert(0, str(ROOT / 'tools'))
        from verify_sound_settings import Fixture
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        from z30_extensions.host.config import CFG_CAMERA_PATH, pack_config, unpack_config
        stock = extract_eg(SOURCE.read_bytes())
        image, report = build(stock, ['shutter-sound', 'auto-arm'])
        f = {k: int(v, 16) for k, v in report['features']['auto_arm_control']['functions'].items()}
        for stored, row in ((0, ui.OFF), (1, ui.ON), (None, ui.OFF)):
            with self.subTest(stored=stored):
                files = {} if stored is None else {CFG_CAMERA_PATH: pack_config({ui.MAGIC: (0, stored, 0, 0)})}
                fx = Fixture(stock, image, report, files, properties={})
                self.assertEqual(fx.call(f['aarm_choice']), row)
                fx.u.mem_write(fx.call(f['aarm_get']), struct.pack('<I', 1 - row))
                self.assertEqual(fx.call(f['aarm_save']), 1)
                self.assertEqual(unpack_config(files[CFG_CAMERA_PATH])[ui.MAGIC], (0, 1 - row, 0, 0))

    def test_refused_with_the_card_mods_page(self):
        from z30_extensions.features.menu import framework
        with self.assertRaisesRegex(ValueError, 'same page number'):
            framework.add(object(), aarm=True, mods=True)

    @unittest.skipUnless(SOURCE.is_file(), 'stock firmware not present')
    def test_full_without_auto_arm_is_unchanged(self):
        """auto-arm adds nothing to full: upstream e587d80 merged with PR 106 (6c0da3d), plus the soft focus
        tag WSF1, the photo / movie fix in tracking3d/tracking.py, the photo LUT's CHROMA_PAIRS kernels and
        two payload fixes: gyro e-VR (frame during an IMU tick) and skin softening (shot without a face)."""
        from z30_extensions.container import extract_eg
        from z30_extensions.build import build
        out, _ = build(extract_eg(SOURCE.read_bytes()), 'full')
        self.assertEqual(hashlib.sha256(out).hexdigest()[:12], 'c1d3471b89df')


if __name__ == '__main__':
    unittest.main()
