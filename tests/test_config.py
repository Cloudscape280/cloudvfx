"""Regression tests for the input contract. Decimal literals go through json.loads unchanged."""
import json
import tempfile
import unittest
from decimal import Decimal, localcontext
from pathlib import Path

from cloudvfx.config import frames, parse


def layer_at(kind, field, literal):
    raw = ('{"name":"edge","scenes":[{"seconds":1,"layers":'
           '[{"type":"%s","%s":%s}]}]}' % (kind, field, literal))
    return parse(raw, Path.cwd()).scenes[0].layers[0][field]


class Bounds(unittest.TestCase):
    def test_inclusive_decimal_limits(self):
        for kind, key, literal in [
                ("focus", "size", "0.001"), ("focus", "size", "1e-3"),
                ("focus", "feather", "0.001"), ("focus", "feather", "1.00"),
                ("ring", "width", "0.0001"), ("ring", "width", "0.1"),
                ("ring", "width", "0.000100000000000000000001"),
                ("ring", "width", "0.09999999999999999999999")]:
            with self.subTest(field=key, literal=literal):
                self.assertEqual(layer_at(kind, key, literal), float(literal))

    def test_never_round_input_before_range_check(self):
        for kind, key, literal in [
                ("focus", "size", "0.000999999999999999999999999999"),
                ("focus", "size", "2.000000000000000000000000001"),
                ("focus", "feather", "1.000000000000000000000000001"),
                ("ring", "width", "0.000099999999999999999999999999"),
                ("ring", "width", "0.100000000000000001"),
                ("ring", "width", "0.1000000000000000000000000000000000001"),
                ("ring", "opacity", "-1e-999")]:
            with self.subTest(field=key, literal=literal):
                with self.assertRaisesRegex(ValueError, key):
                    layer_at(kind, key, literal)

    def test_keyframe_values_use_the_same_inclusive_bound(self):
        self.assertEqual(layer_at("focus", "size", "[[0,0.001],[1,2]]"),
                         [(0, .001), (1, 2)])
        for track in ("[[0,0.0009999999999999999999]]", "[[0,1],[0,1]]"):
            with self.assertRaises(ValueError):
                layer_at("focus", "size", track)

    def test_invalid_values_and_bool_are_not_numbers(self):
        for value in ("true", "false", "null", '"0.2"', "NaN", "Infinity", "-Infinity", "{}"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                layer_at("focus", "size", value)

    def test_lengths_around_the_half_frame(self):
        self.assertEqual(frames(Decimal("0.05"), 30), 2)
        self.assertEqual(frames(Decimal("0.04999999999999999999999999999999999"), 30), 1)
        self.assertEqual(frames(Decimal("0.05000000000000000000000000000000001"), 30), 2)
        with localcontext() as context:
            context.prec = 6
            self.assertEqual(frames(Decimal("0.049999999"), 30), 1)
            self.assertEqual(context.prec, 6)

    def test_frames_and_dimensions(self):
        with self.assertRaises(ValueError):
            frames(Decimal("0.0001"), 30)
        self.assertEqual(frames(Decimal("10.4"), 30), 312)
        for key, bad in [("width", 721), ("height", 1279), ("fps", 0),
                         ("fps", "30000/1001"), ("fps", True), ("fps", 30.0)]:
            data = {"name": "a", key: bad, "scenes": [{"seconds": 1}]}
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                parse(json.dumps(data), Path.cwd())

    def test_invalid_job(self):
        for data in ('{"name":"a","name":"b","scenes":[{"seconds":1}]}',
                     '{"name":"a","unknown":0,"scenes":[{"seconds":1}]}',
                     '{"name":"../x","scenes":[{"seconds":1}]}',
                     '{"name":"a","scenes":[{"seconds":1,"offset_frames":1}]}'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse(data, Path.cwd())

    def test_video_paths_stay_within_the_job_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "jobs"
            base.mkdir()
            outside = Path(tmp) / "outside.mp4"
            outside.touch()
            for path in ("../outside.mp4", str(outside), "missing.mp4"):
                data = {"name": "a", "scenes": [{"seconds": 1, "video": path}]}
                with self.subTest(path=path), self.assertRaises(ValueError):
                    parse(json.dumps(data), base)
