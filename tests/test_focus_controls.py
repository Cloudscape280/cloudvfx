"""Exercise the public CLI with a generated clip. No user footage or network."""
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image

from test_focus_cli import ROOT, invoke, sha


class FocusControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.work = Path(tmp.name)
        spec = cls.work / "plate.json"
        spec.write_text(json.dumps({"name": "plate", "fps": 30, "width": 96, "height": 128,
                                    "scenes": [{"seconds": 3.5, "background": "#ffffff"}]}))
        result = invoke("render", spec, "-o", cls.work, module="cloudvfx")
        if result.returncode:
            raise RuntimeError(result.stderr)
        cls.clip = cls.work / "plate.mp4"
        cls.source = cls.work / "moving.json"
        cls.source.write_bytes((ROOT / "examples/focus-only.json").read_bytes())
        cls.original = {p: sha(p) for p in (cls.clip, cls.source)}

    def setUp(self):
        self.out = self.work / self._testMethodName
        self.out.mkdir()

    def tearDown(self):
        self.assertEqual({p: sha(p) for p in self.original}, self.original)

    def preview(self, *args, name="result"):
        path = self.out / (name + ".png")
        p = invoke(self.source, *args, "--preview", path)
        self.assertEqual(p.returncode, 0, p.stderr)
        with Image.open(path) as im:
            return json.loads(p.stdout), np.asarray(im)

    def test_center_uses_width_height_and_short_side(self):
        cases = (("50", "50", [360, 640]), ("31.25%", "62.5", [225, 800]))
        for i, (x, y, expected) in enumerate(cases):
            result, rgb = self.preview("--center", x, y, "--darken", "40%", name=str(i))
            self.assertEqual(result["center_px"], expected)
            self.assertEqual(result["radius_px"], 144)
            self.assertEqual(result["darken_peak_percent"], 40)
            cx, cy = expected
            self.assertGreater(rgb[cy, cx].mean(), 246)
            self.assertTrue(145 <= rgb[32, 32].mean() <= 162)
            # On a white field the cyan stroke lies outside the unchanged centre.
            self.assertGreater(int(rgb[cy, cx + 144, 2]) - int(rgb[cy, cx + 144, 0]), 42)

    def test_independent_darkening_preserves_core_and_ring(self):
        frames = []
        for level in ("0", "40", "100"):
            meta, img = self.preview("--center", "50", "50", "--darken", level, name=level)
            self.assertEqual(meta["darken_peak_percent"], int(level))
            frames.append(img)
        a, b, c = frames
        self.assertGreater(a[12, 12].mean(), b[12, 12].mean())
        self.assertGreater(b[12, 12].mean(), c[12, 12].mean())
        for img in (b, c):
            self.assertTrue(np.array_equal(a[640, 360:505], img[640, 360:505]))
        for frame in ("0", "89"):
            _, first = self.preview("--frame", frame, name="old" + frame)
            _, other = self.preview("--center", "32", "70", "--darken", "100",
                                    "--frame", frame, name="new" + frame)
            self.assertTrue(np.array_equal(first, other))

    def test_bounds_and_missing_coordinate_refuse_output(self):
        for options in (("--center", "100.000000000000001", "30"), ("--center", "0", "-0.1"),
                        ("--center", "55"), ("--center", "NaN", "5"),
                        ("--darken", "100.00000000000000001"), ("--darken", "-0.1"),
                        ("--darken", "0.12345678900000000000001"), ("--darken", "inf")):
            with self.subTest(options=options):
                result = invoke(self.source, *options, "--save", self.out / "invalid.json")
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertFalse(list(self.out.iterdir()))
        result, _ = self.preview("--center", "0", "100%")
        self.assertEqual(result["center_px"], [0, 1280])

    def test_prompt_correct_and_cancel_on_same_frame(self):
        session = "\n\np\n101\n31.25\n62.5\nd\n-1\n40\nq\n"
        p = invoke(self.source, "--frame", "18", stdin=session)
        self.assertEqual((p.returncode, p.stdout), (130, ""), p.stderr)
        self.assertEqual(p.stderr.count("预览帧 18"), 3, p.stderr)
        self.assertGreaterEqual(p.stderr.count("百分比"), 5)
        self.assertIn("(225, 800)", p.stderr)
        self.assertIn("40%", p.stderr)
        for line in p.stderr.splitlines():
            if "预览帧 " in line:
                self.assertFalse(Path(line.split(" · ")[-1]).exists())

    def save(self, source, name, *args):
        saved = self.work / (name + ".json")
        p = invoke(source, *args, "--save", saved)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(Path(json.loads(p.stdout)["saved"]), saved)
        return saved, json.loads(saved.read_bytes())

    def test_only_requested_fields_change_and_restore_exact_motion(self):
        expected = json.loads(self.source.read_bytes())
        mask, stroke = expected["scenes"][0]["labels"]
        fixed, result = self.save(self.source, "fixed", "--center", "31.25", "62.5")
        before = sha(fixed)
        for layer in (mask, stroke):
            layer.update(x=.3125, y=.625)
        self.assertEqual(result, expected)
        dim, result = self.save(fixed, "dim", "--darken", "40")
        dim_sha = sha(dim)
        mask["opacity"] = [[0, 0], [.2, .4], [.8, .4], [1, 0]]
        self.assertEqual(result, expected)
        _, restored = self.save(dim, "moving-again", "--motion-from", self.source)
        original = json.loads(self.source.read_bytes())
        original["scenes"][0]["labels"][0]["opacity"] = mask["opacity"]
        self.assertEqual(original, restored)
        self.assertEqual((sha(fixed), sha(dim)), (before, dim_sha))

    def test_custom_motion_from_old_json_does_not_relink_video(self):
        original = json.loads(self.source.read_bytes())
        for label in original["scenes"][0]["labels"]:
            label["x"] = .4
            label["y"] = [[0, .2], [.25, .8], [1, .6]]
        original["scenes"][0]["video"] = "moved-away.mp4"
        other = self.out / "原路线.json"
        other.write_text(json.dumps(original))
        prior = sha(other)
        fixed, expected = self.save(self.source, "custom-fixed", "--center", "50", "50",
                                    "--radius", "28", "--feather", "8", "--darken", "25")
        _, actual = self.save(fixed, "custom-restored", "--motion-from", other)
        for dst, src in zip(expected["scenes"][0]["labels"], original["scenes"][0]["labels"]):
            for k in ("x", "y"):
                dst[k] = src[k]
        self.assertEqual(actual, expected)
        self.assertEqual(sha(other), prior)
        for bad in ([fixed], [self.clip], [other, "--center", "1", "2"]):
            dest = self.work / "never.json"
            p = invoke(fixed, "--motion-from", *bad, "--save", dest)
            self.assertEqual(p.returncode, 2, p.stderr)
            self.assertFalse(dest.exists())

    def test_fade_shape_and_unrelated_fields_survive(self):
        source = self.work / "custom-curve.json"
        data = json.loads((ROOT / "examples/focus.json").read_bytes())
        mask, ring = data["scenes"][0]["labels"][:2]
        data["scenes"][0]["video"] = "./plate.mp4"
        mask["opacity"] = [[0, 0], [.1, .2], [.5, .6], [.75, .8], [1, 0]]
        ring["opacity"] = .72
        source.write_text(json.dumps(data))
        prior = sha(source)
        _, saved = self.save(source, "custom-dim", "--darken", "40")
        mask["opacity"] = [[0, 0], [.1, .1], [.5, .3], [.75, .4], [1, 0]]
        self.assertEqual(data, saved)
        self.assertEqual(sha(source), prior)
        off, _ = self.save(source, "custom-off", "--darken", "0")
        output = self.work / "ambiguous.json"
        p = invoke(off, "--darken", "60", "--save", output)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertFalse(output.exists())

    def test_zero_reversible_on_stock_preset_and_constant_mask(self):
        off, obj = self.save(self.source, "off", "--darken", "0")
        values = obj["scenes"][0]["labels"][0]["opacity"]
        self.assertEqual(values, [[0, 0], [.2, 0], [.8, 0], [1, 0]])
        _, restored = self.save(off, "back", "--darken", "80")
        self.assertEqual(restored, json.loads(self.source.read_bytes()))
        constant = self.work / "constant.json"
        obj["scenes"][0]["labels"][0]["opacity"] = .8
        constant.write_text(json.dumps(obj))
        _, saved = self.save(constant, "constant-dim", "--darken", "25")
        obj["scenes"][0]["labels"][0]["opacity"] = .25
        self.assertEqual(saved, obj)

    def test_interactive_restore_save_and_cancellation(self):
        fixed, _ = self.save(self.source, "saved-fixed", "--center", "25", "65")
        prior = sha(fixed)
        p = invoke(fixed, stdin="\n\nm\n\ns\nsaved-fixed.json\nrecovered-motion.json\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("目标已存在", p.stderr)
        reopened = Path(json.loads(p.stdout)["saved"])
        self.assertEqual(json.loads(reopened.read_bytes()), json.loads(self.source.read_bytes()))
        for session in ("\n\np\n34\nq\n", "\n\nd\n", "\n\nm\nq\n", "\n\np\n31.25\n62.5\nd\n40\ns\nq\n"):
            with self.subTest(session=session):
                p = invoke(fixed, stdin=session)
                self.assertEqual((p.returncode, p.stdout), (130, ""))
                for line in p.stderr.splitlines():
                    if "预览帧 " in line:
                        self.assertFalse(Path(line.split(" · ")[-1]).exists())
        self.assertEqual(sha(fixed), prior)

    def test_collision_does_not_replace_any_file(self):
        kept = self.out / "kept.png"
        kept.write_bytes(b"existing output")
        for flag, path in (("--save", self.source), ("--save", self.clip), ("--preview", kept)):
            p = invoke(self.source, "--center", "30", "60", "--darken", "40", flag, path)
            self.assertEqual(p.returncode, 2, p.stderr)
        self.assertEqual(kept.read_bytes(), b"existing output")
