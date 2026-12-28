"""Check both reference presets without requiring pre-rendered video files."""
import json
from pathlib import Path
import tempfile
import unittest

from cloudvfx.config import parse, sample

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class FocusPresets(unittest.TestCase):
    def test_only_the_mask_and_ring_radii_differ(self):
        small = json.loads((EXAMPLES / "focus.json").read_bytes())
        wide = json.loads((EXAMPLES / "wide.json").read_bytes())
        for index, kind in enumerate(("focus", "ring")):
            label = small["scenes"][0]["labels"][index]
            self.assertEqual(label["type"], kind)
            self.assertEqual(label["size"], .153)
            label["size"] = .280
        self.assertEqual(small, wide)

    def test_circle_and_mask_stay_aligned(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "plate.mp4").touch()  # parse checks paths; video tests use real bytes.
            for preset, radius in (("focus", 110), ("wide", 202)):
                job = parse((EXAMPLES / (preset + ".json")).read_text(), base)
                scene, = job.scenes
                mask, ring = scene.labels[:2]
                self.assertEqual((job.fps, job.count, scene.offset), (30, 90, 10))
                for key in ("x", "y", "size", "opacity"):
                    self.assertEqual(mask[key], ring[key])
                self.assertEqual(round(mask["size"] * min(job.width, job.height)), radius)
                self.assertEqual([sample(mask["x"], t) for t in (0, .5, 1)], [.38, .63, .46])
                self.assertEqual([sample(mask["opacity"], t) for t in (0, .5, 1)], [0, .8, 0])
