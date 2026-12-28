"""Black-box checks for the local focus assistant, using only procedurally generated clips."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def invoke(*args, stdin="", module="cloudvfx.focus"):
    return subprocess.run([sys.executable, "-B", "-m", module, *args], input=stdin, text=True,
                          cwd=ROOT, capture_output=True, timeout=120, check=False)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class FocusCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        specs = []
        for name, seconds, color in (("plate", 3.5, "#9dc3ee"), ("short", 3.2, "#ffffff"),
                                     ("alternate", 3.5, "#592e49")):
            spec = cls.root / (name + ".json")
            spec.write_text(json.dumps({"name": name, "fps": 30, "width": 96, "height": 128,
                                        "scenes": [{"seconds": seconds, "background": color}]}))
            specs.append(spec)
        result = invoke("render", *specs, "-o", cls.root, module="cloudvfx")
        if result.returncode:
            raise RuntimeError(result.stderr)
        cls.plate = cls.root / "plate.mp4"
        cls.before = sha(cls.plate)

    def setUp(self):
        self.out = self.root / self._testMethodName
        self.out.mkdir()

    def tearDown(self):
        self.assertEqual(self.before, sha(self.plate))

    def ok(self, *args, **kwargs):
        result = invoke(*args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def refused(self, *args, message=None):
        result = invoke(*args)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")
        error = json.loads(result.stderr)["error"]
        self.assertTrue(error)
        if message:
            self.assertIn(message, error)

    def test_single_percentage_and_feather(self):
        for radius, pixels in (("15.3", 110), ("20%", 144), ("28", 202)):
            with self.subTest(radius=radius):
                png = self.out / (radius + ".png")
                data = self.ok(self.plate, "--radius", radius, "--feather", "6.8%",
                               "--preview", png)
                self.assertEqual(data["frame"], 45)
                self.assertEqual(data["radius_px"], pixels)
                self.assertEqual(data["feather_percent"], 6.8)
                self.assertEqual(Path(data["preview"]), png)
                with Image.open(png) as frame:
                    self.assertEqual((frame.mode, frame.size), ("RGB", (720, 1280)))

    def test_reject_bounds_before_publishing(self):
        dest = self.out / "bad.png"
        for flag, value in (("--radius", "0.099999999999999999"), ("--radius", "200.00000000000001"),
                            ("--radius", "NaN"), ("--radius", "1e999"), ("--feather", "100.01"),
                            ("--feather", "-1"), ("--frame", "90"), ("--frame", "-1")):
            with self.subTest(flag=flag, value=value):
                self.refused(self.plate, flag, value, "--preview", dest)
                self.assertEqual(list(self.out.iterdir()), [])

    def test_reject_clip_with_middle_but_no_last_frame(self):
        self.refused(self.root / "short.mp4", "--preview", self.out / "short.png",
                     message="short or invalid video")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_preview_never_overwrites(self):
        dest = self.out / "keep.png"
        dest.write_bytes(b"original")
        self.refused(self.plate, "--preview", dest)
        self.refused(self.plate, "--preview", self.plate)
        alias = self.out / "alias.png"
        alias.symlink_to(self.plate)
        self.refused(self.plate, "--preview", alias)
        self.assertTrue(alias.is_symlink())
        self.assertEqual(dest.read_bytes(), b"original")

    def test_guided_adjust_twice_and_cancel(self):
        result = invoke(stdin=f"{self.plate}\n20\n\na\n28\n7\nq\n")
        self.assertEqual(result.returncode, 130, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("144 px", result.stderr)
        self.assertIn("202 px", result.stderr)
        self.assertEqual(result.stderr.count("预览帧 45"), 2)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_save_reopen_swap_and_rollback(self):
        media = self.out / "片段"
        media.mkdir()
        first = media / "一 段.mp4"
        second = media / "二.mp4"
        first.write_bytes(self.plate.read_bytes())
        second.write_bytes((self.root / "alternate.mp4").read_bytes())
        v1, v2 = self.out / "v1.json", self.out / "v2.json"
        r = self.ok(first, "--radius", "20", "--feather", "8", "--save", v1)
        self.assertEqual(Path(r["saved"]), v1)
        old = sha(v1)
        spec = json.loads(v1.read_text(encoding="utf-8"))
        self.assertEqual(spec["scenes"][0]["video"], "片段/一 段.mp4")
        mask, ring = spec["scenes"][0]["labels"][:2]
        self.assertEqual((mask["size"], ring["size"], mask["feather"]), (.2, .2, .08))
        self.ok(v1, "--video", second, "--radius", "28", "--save", v2)
        two = json.loads(v2.read_bytes())
        self.assertEqual(two["scenes"][0]["video"], "片段/二.mp4")
        spec["scenes"][0]["video"] = "片段/二.mp4"
        mask["size"] = ring["size"] = .28
        self.assertEqual(two, spec)
        for key, args in (("before", [first, "--radius", "20", "--feather", "8"]),
                          ("old", [v1]), ("new", [v2])):
            self.ok(*args, "--preview", self.out / (key + ".png"))
        self.assertEqual(sha(self.out / "before.png"), sha(self.out / "old.png"))
        self.assertNotEqual(sha(self.out / "old.png"), sha(self.out / "new.png"))
        self.assertEqual(sha(v1), old)
        self.assertEqual(sha(first), self.before)
        self.assertEqual(sha(second), sha(self.root / "alternate.mp4"))

    def test_interactive_save_opens_in_original_cli(self):
        saved = self.root / "guided.json"
        opened = self.ok(stdin=f"{self.plate}\n20\n\na\n28\n7\ns\n{saved}\n")
        self.assertEqual(opened["radius_px"], 202)
        result = invoke("check", saved, module="cloudvfx")
        self.assertEqual(result.returncode, 0, result.stderr)
        meta = json.loads(result.stdout)
        self.assertEqual((meta["frames"], meta["fps"]), (90, 30))

    def test_cancel_preserves_existing_files_and_removes_temporary_previews(self):
        saved = self.root / "unchanged.json"
        self.ok(self.plate, "--radius", "20", "--save", saved)
        before = sha(saved)
        for line in ("28\n7\ns\nq\n", "28\n\n", "q\n"):
            with self.subTest(response=line):
                result = invoke(saved, stdin=line)
                self.assertEqual(result.returncode, 130, result.stderr)
                self.assertEqual(result.stdout, "")
                for path in result.stderr.splitlines():
                    if "预览帧 " in path:
                        self.assertFalse(Path(path.split(" · ")[-1]).exists())
                self.assertEqual(sha(saved), before)

    def test_refuse_existing_aliased_or_unsafe_destination(self):
        dest = self.root / "keep.json"
        dest.write_bytes(b"prior config")
        alias = self.root / "alias.json"
        alias.symlink_to(dest)
        for path in (dest, alias, self.plate, self.out / "outside.json"):
            with self.subTest(path=path):
                self.refused(self.plate, "--save", path)
        self.assertEqual(dest.read_bytes(), b"prior config")
        self.assertTrue(alias.is_symlink())
        self.assertEqual(list(self.out.iterdir()), [])

    def test_short_replacement_rejected_and_old_version_kept(self):
        existing = self.root / "safe.json"
        self.ok(self.plate, "--save", existing)
        before = sha(existing)
        new = self.root / "never.json"
        self.refused(existing, "--video", self.root / "short.mp4", "--save", new,
                     message="short or invalid video")
        self.assertEqual(sha(existing), before)
        self.assertFalse(new.exists())

    def test_unsupported_shape_and_invalid_json_not_silently_rewritten(self):
        src = self.root / "shape.json"
        out = self.root / "invalid-output.json"
        ref = (ROOT/"examples/focus.json").read_text(encoding="utf-8")
        d = json.loads(ref)
        d["scenes"][0]["labels"][1]["x"] = .2
        for text in (json.dumps(d), '{"scenes":[]}', "[]", "not-json",
                     ref.replace("0.153", "0.0009999999999999999999", 1),
                     ref.replace("0.153", "[[0, 0.153], [1, 0.28]]"),
                     ref.replace('"fps": 30', '"fps": 30, "fps": 30')):
            with self.subTest(source=text[:48]):
                src.write_text(text, encoding="utf-8")
                self.refused(src, "--save", out)
                self.assertFalse(out.exists())

    def test_guided_can_correct_a_bad_value_and_existing_target(self):
        old = self.root / "preserve.json"
        old.write_text("unchanged")
        target = self.root / "recovered.json"
        r = invoke(self.plate, stdin="0\n20\n110\n6.8\ns\npreserve.json\nrecovered.json\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("目标已存在", r.stderr)
        self.assertEqual(old.read_text(), "unchanged")
        self.assertEqual(Path(json.loads(r.stdout)["saved"]), target)
        self.assertEqual(json.loads(target.read_bytes())["scenes"][0]["labels"][0]["size"], .2)

    def test_lost_source_can_be_relinked_without_touching_the_old_file(self):
        spec = self.root / "offline.json"
        before = (ROOT / "examples/focus.json").read_bytes().replace(b"plate.mp4", b"missing.mp4")
        spec.write_bytes(before)
        out = self.root / "relinked.json"
        self.refused(spec, "--save", out)
        self.ok(spec, "--video", self.plate, "--save", out)
        self.assertEqual(json.loads(out.read_bytes())["scenes"][0]["video"], "plate.mp4")
        self.assertEqual(spec.read_bytes(), before)

    def test_percent_accuracy_and_unsupported_precision(self):
        for r, f in [("0.1", "0.1"), ("200%", "100%")]:
            dst = self.root / f"edge-{r}.json"
            self.ok(self.plate, "--radius", r, "--feather", f, "--save", dst)
            layers = json.loads(dst.read_bytes())["scenes"][0]["labels"]
            self.assertEqual(layers[0]["size"], float(r.strip("%"))/100)
            self.assertEqual(layers[1]["size"], layers[0]["size"])
            self.assertEqual(layers[0]["feather"], float(f.strip("%"))/100)
        neither = self.root / "too-precise.json"
        self.refused(self.plate, "--radius", "20.0000000000000000000000000000000001",
                     "--save", neither)
        self.assertFalse(neither.exists())

    def test_clean_preset_omits_example_titles_on_swap(self):
        saved = self.root / "no-titles.json"
        self.ok(ROOT / "examples/focus-only.json", "--video", self.plate, "--save", saved)
        original = json.loads((ROOT / "examples/focus.json").read_bytes())
        scene = original["scenes"][0]
        scene["labels"] = scene["labels"][:2]
        for layer in scene["labels"]:
            layer["size"] = .2
        self.assertEqual(json.loads(saved.read_bytes()), original)

    def test_save_race_refuses_overwrite(self):
        # Simulate a target appearing after the check but before the exclusive hard link.
        from contextlib import redirect_stderr
        from io import StringIO
        import os
        from unittest.mock import patch
        from cloudvfx import focus
        saved = self.root / "raced.json"
        original = os.link
        before = set(self.root.iterdir())

        def publish(src, dest):
            saved.write_bytes(b"another writer")
            original(src, dest)

        argv = ["focus", str(self.plate), "--save", str(saved)]
        with patch("sys.argv", argv), patch("cloudvfx.focus.os.link", side_effect=publish):
            with redirect_stderr(StringIO()) as errors:
                self.assertEqual(focus.main(), 2)
            self.assertTrue(json.loads(errors.getvalue())["error"])
        self.assertEqual(saved.read_bytes(), b"another writer")
        self.assertEqual(set(self.root.iterdir()), before | {saved})
