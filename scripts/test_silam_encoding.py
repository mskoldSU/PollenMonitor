"""Edge and interpolation checks for experimental display encodings."""
import sys
from pathlib import Path
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchmark_silam_encoding as codec


class EncodingTests(unittest.TestCase):
    def test_log_concentration_keeps_zero_missing_and_low_values_distinct(self):
        source = np.array([np.nan, 0, 0.0001, 0.05, 0.1, 0.101, 2.3, 10_000], dtype=np.float32)
        wire, decoded, edge = codec.encode_field("concentration", source, "log16", 100)
        codes = np.frombuffer(wire, dtype="<u2")
        self.assertEqual(int(codes[0]), codec.LOG_MISSING)
        self.assertEqual(int(codes[1]), 0)
        self.assertGreater(int(codes[2]), 0)
        np.testing.assert_array_equal(np.isnan(decoded), np.isnan(source))
        self.assertEqual(decoded[1], 0)
        self.assertGreater(decoded[2], 0)
        self.assertLessEqual(np.max(np.abs(decoded[2:] - source[2:]) / source[2:]), 0.02)
        self.assertEqual(edge["clipped_high"], 0)
        self.assertEqual(edge["underflow"], 0)

    def test_two_significant_digits_preserves_specials_and_reports_category_crossing(self):
        source = np.array([np.nan, 0, 9.99, 10.01, 99.9, 100.1, 999, 1001], dtype=np.float32)
        wire, decoded, _ = codec.encode_field("concentration", source, "float32-2sig", 100)
        self.assertEqual(len(wire), source.nbytes)
        np.testing.assert_array_equal(np.isnan(decoded), np.isnan(source))
        stats = codec.ErrorStats(0.1, [10, 100, 1000, 15000])
        stats.update(source, decoded)
        self.assertEqual(stats.crossing_denominator, 7)
        self.assertGreater(stats.crossings, 0)

    def test_fixed_point_and_fraction_codecs_preserve_missing_and_bounds(self):
        heat = np.array([np.nan, 0, 1.234, 50], dtype=np.float32)
        _, decoded_heat, _ = codec.encode_field("heatSum", heat, "heat16", 10)
        np.testing.assert_array_equal(np.isnan(decoded_heat), np.isnan(heat))
        self.assertLessEqual(np.max(np.abs(decoded_heat[1:] - heat[1:])), 0.05)
        left = np.array([np.nan, 0, 0.5, 1], dtype=np.float32)
        wire8, decoded8, _ = codec.encode_field("pollenLeft", left, "left8", 100)
        wire16, decoded16, _ = codec.encode_field("pollenLeft", left, "left16", 100)
        self.assertEqual(np.frombuffer(wire8, dtype="u1")[0], 255)
        self.assertEqual(np.frombuffer(wire16, dtype="<u2")[0], 65535)
        np.testing.assert_array_equal(np.isnan(decoded8), np.isnan(left))
        np.testing.assert_array_equal(np.isnan(decoded16), np.isnan(left))
        self.assertEqual(decoded8[-1], 1)
        self.assertEqual(decoded16[-1], 1)

    def test_bilinear_quantization_error_respects_convex_stencil(self):
        source = np.arange(24, dtype=np.float32).reshape(2, 3, 4)
        _, decoded, _ = codec.encode_field("heatSum", source, "heat16", 10)
        original, quantized = codec.bilinear_samples(source, decoded,
            np.random.default_rng(42), points=8)
        self.assertEqual(len(original), 12)
        self.assertLessEqual(np.max(np.abs(original - quantized)), 0.05)


if __name__ == "__main__":
    unittest.main()
