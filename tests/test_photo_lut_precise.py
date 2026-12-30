# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Capture compiler regressions, including the original .cube parsing path."""
import hashlib
from pathlib import Path
import tempfile
import unittest

import numpy as np

from z30_extensions.host import photo_lut as lut


class PreciseCaptureTest(unittest.TestCase):
    def test_identity_cube_to_dltp(self):
        text = 'LUT_3D_SIZE 2\n' + ''.join(
            f'{r} {g} {b}\n' for b in range(2) for g in range(2) for r in range(2))
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'identity.cube'
            source.write_text(text, encoding='ascii')
            target = source.with_suffix('.YF4')
            info = lut.build_dltp_from_cube_text(text, target, precise=True, pairs=False)
            header, _, raw = lut.read_table_file(target)
        self.assertEqual(info['bytes'], lut.DLTP_RGB65_FILE_BYTES)
        self.assertEqual(hashlib.sha256(raw).digest(), header[16:48])
        self.assertFalse(info['mipu']['flags'] & lut.MIPU_FLAG_DIRECT_ISP)
        words = np.frombuffer(raw, '<u4').reshape(256, 256, 256)
        y = np.arange(256)[None, :]
        u = np.arange(256)[:, None] - 128
        count = 0
        for cr in range(256):
            v = cr - 128
            r, g, b = y + 1.402*v, y - .344136*u - .714136*v, y + 1.772*u
            valid = (r >= 0) & (r <= 255) & (g >= 0) & (g <= 255) & (b >= 0) & (b <= 255)
            expected = y + ((u + 128) << 8) + (cr << 16)
            self.assertFalse(np.any(valid & (words[cr] != expected)), cr)
            count += np.count_nonzero(valid)
        self.assertEqual(count, 3917576)
        np.testing.assert_array_equal(words[128, 128], 0x808000 + np.arange(256))

    def test_pairs_file(self):
        """The file the camera's kernels get by default: what they make of it is the cube's colour, the
        odd rows repeat the even ones, and half of the table's data need not be read."""
        self.assertTrue(lut.CHROMA_PAIRS)
        n = 9
        rows = [((r / 8) ** 1.2, .1 + .8 * g / 8, (b / 8) ** .8) for b in range(n) for g in range(n) for r in range(n)]
        text = f'LUT_3D_SIZE {n}\n' + ''.join('%.9f %.9f %.9f\n' % row for row in rows)
        exact = np.frombuffer(lut.generate_precise_payload(n, rows), np.uint8).reshape(256, 256, 256, 4)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'look.cube'
            source.write_text(text, encoding='ascii')
            target = source.with_suffix('.YF4')
            info = lut.build_yf4_file(source, target, precise=True)
            header, _, raw = lut.read_table_file(target)
        whole = lut.compress_yf4_payload_to_dltp(exact.tobytes(), with_stats=True)[1]
        self.assertLess(info['used_bytes'], .56 * whole['used_bytes'])
        self.assertEqual(info['bytes'], lut.DLTP_RGB65_FILE_BYTES)
        self.assertEqual(hashlib.sha256(raw).digest(), header[16:48])
        t = np.frombuffer(raw, np.uint8).reshape(256, 256, 256, 4)
        even = t[0::2, 0::2]
        for i, j in ((0, 1), (1, 0), (1, 1)):
            np.testing.assert_array_equal(t[i::2, j::2], even)
        # Two neighbours of one chroma and nearly one luma, as plut_apply_nv16 maps them, against the exact table.
        rng = np.random.default_rng(3)
        ys, cb, cr = rng.integers(16, 240, (2, 200000)), *rng.integers(96, 161, (2, 200000))
        ys[1] = ys[0] + rng.integers(-2, 3, 200000)
        a, b = (t[cr & ~1, cb & ~1, y].astype(int) for y in ys)
        c, d = (exact[cr, cb, y].astype(int) for y in ys)
        self.assertLessEqual(max(np.abs(a[:, 0] - c[:, 0]).max(), np.abs(b[:, 0] - d[:, 0]).max()), 1)
        got = np.minimum(255, ((a[:, 1:3] + b[:, 1:3] + 1) >> 1) + np.stack((cb & 1, cr & 1), 1))
        error = got - (c[:, 1:3] + d[:, 1:3]) / 2
        self.assertLessEqual(np.abs(error).max(), 2)
        self.assertLess(np.abs(error.mean(0)).max(), .1)             # no colour cast

    def test_pairs_of_a_finished_table(self):
        exact = np.zeros((256, 256, 256, 4), np.uint8)
        cr, cb = np.arange(256)[:, None, None], np.arange(256)[None, :, None]
        exact[..., 0], exact[..., 1], exact[..., 2] = np.arange(256), cb, cr
        t = np.frombuffer(lut.pair_payload(exact.tobytes()), np.uint8).reshape(exact.shape)
        np.testing.assert_array_equal(t[..., 0], exact[..., 0])
        np.testing.assert_array_equal(t[..., 1], np.broadcast_to(cb & ~1, t.shape[:3]))     # + the bit = Cb
        np.testing.assert_array_equal(t[..., 2], np.broadcast_to(cr & ~1, t.shape[:3]))

    def test_non_linear_native_grid(self):
        # Knots at thirds cannot all be represented on the legacy 65-point grid.
        rows = [((b/3)**2, (r/3)**2, (g/3)**2)
                for b in range(4) for g in range(4) for r in range(4)]
        words = np.frombuffer(lut.generate_precise_payload(4, rows), '<u4').reshape(256, 256, 256)

        def curve(x):
            t = min(3, max(0, x / 85))
            i = min(2, int(t))
            return 255 * (i*i + (2*i+1)*(t-i)) / 9

        for y, u, v in [(85, 0, 0), (170, 0, 0), (100, 21, -13), (200, -100, 90), (0, -128, 127)]:
            r, g, b = curve(y + 1.772*u), curve(y + 1.402*v), curve(y - .344136*u - .714136*v)
            luma = .299*r + .587*g + .114*b
            values = (luma, 128 + (b-luma)/1.772, 128 + (r-luma)/1.402)
            expected = sum(min(255, int(x + .5)) << (8*i) for i, x in enumerate(values))
            self.assertEqual(words[v+128, u+128, y], expected)

    def test_invalid_inputs(self):
        with self.assertRaisesRegex(ValueError, 'Non-finite'):
            lut.generate_precise_payload(2, [(float('nan'), 0, 0)] * 8)
        with self.assertRaisesRegex(ValueError, 'cube'):
            lut.build_yf4_file('test.NP3', 'unused.YF4', precise=True)
