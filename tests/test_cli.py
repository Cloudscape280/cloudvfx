"""Exercise the public CLI with tiny, local fixtures and check atomic failure."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Cli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.base = Path(temp.name)
        cls.spec = {"name": "plate", "width": 96, "height": 128,
                    "fps": 30, "scenes": [{"seconds": .1}]}
        result = cls.call("render", cls.write("plate", cls.spec), "-o", cls.base)
        if result.returncode != 0:
            raise RuntimeError(result.stderr)
        cls.plate = cls.base / "plate.mp4"
        cls.before = hashlib.sha256(cls.plate.read_bytes()).hexdigest()

    @classmethod
    def write(cls, name, data):
        job = cls.base / (name + ".json")
        job.write_text(json.dumps(data), encoding="utf-8")
        return job

    @staticmethod
    def call(*args, stdin=None):
        return subprocess.run([sys.executable, "-B", "-m", "cloudvfx", *args],
                              cwd=ROOT, text=True, input=stdin, capture_output=True,
                              timeout=120, check=False)

    def setUp(self):
        self.out = self.base / self._testMethodName
        self.out.mkdir()

    def tearDown(self):
        self.assertEqual(hashlib.sha256(self.plate.read_bytes()).hexdigest(), self.before)

    def job(self, name="copy", video="plate.mp4", seconds=.1):
        return self.write("input-" + name, {**self.spec, "name": name,
                          "scenes": [{"seconds": seconds, "video": video}]})

    def refused(self, *args, reason):
        r = self.call(*args, "-o", self.out)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertIn(reason, json.loads(r.stderr)["error"])
        self.assertEqual(list(self.out.iterdir()), [])

    def test_stdin_check_uses_exact_bounds(self):
        raw = ('{"name":"edge","scenes":[{"seconds":1,"layers":'
               '[{"type":"focus","size":0.001,"feather":0.001},'
               '{"type":"ring","width":0.0001}]}]}')
        r = self.call("check", "-", stdin=raw)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["frames"], 30)
        r = self.call("check", "-", stdin=raw.replace("0.0001", "0.100000000000000001"))
        self.assertEqual(r.returncode, 2)
        self.assertIn(".width", json.loads(r.stderr)["error"])

    def test_truncated_duration(self):
        self.refused("render", self.job(seconds=.2), reason="short or invalid video")

    def test_invalid_media(self):
        (self.base / "invalid.mp4").write_bytes(b"not an MP4\n")
        self.refused("render", self.job(video="invalid.mp4"), reason="short or invalid video")

    def test_existing_output_and_failed_replace(self):
        dst = self.out / "copy.mp4"
        dst.write_bytes(b"keep this")
        for replace, reason in [(False, "exists"), (True, "short or invalid video")]:
            args = (self.job(seconds=.5), "--replace") if replace else (self.job(),)
            r = self.call("render", *args, "-o", self.out)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn(reason, json.loads(r.stderr)["error"])
            self.assertEqual(dst.read_bytes(), b"keep this")
            self.assertEqual(list(self.out.iterdir()), [dst])

    def test_replace_valid_output(self):
        dst = self.out / "copy.mp4"
        dst.write_bytes(b"replace this")
        r = self.call("render", self.job(), "-o", self.out, "--replace")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(Path(json.loads(r.stdout)["file"]), dst)
        self.assertGreater(dst.stat().st_size, 100)
        self.assertEqual(list(self.out.iterdir()), [dst])

    def test_never_replace_video_even_in_batch(self):
        for jobs in [(self.job("plate"),), (self.job("new"), self.job("plate"))]:
            r = self.call("render", *jobs, "-o", self.base, "--replace")
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn("overwrite input", json.loads(r.stderr)["error"])
            self.assertFalse((self.base / "new.mp4").exists())

    def test_reject_input_alias(self):
        alias = self.out / "copy.mp4"
        alias.symlink_to(self.plate)
        r = self.call("render", self.job(), "-o", self.out, "--replace")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("overwrite input", json.loads(r.stderr)["error"])
        self.assertTrue(alias.is_symlink())

    def test_invalid_preview_index(self):
        for n in ("-1", "3"):
            self.refused("still", self.job(), "--frame", n, reason="outside timeline")

    def test_valid_last_preview(self):
        r = self.call("still", self.job(), "--frame", "2", "-o", self.out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(Path(json.loads(r.stdout)["file"]), self.out / "copy-000002.png")
        self.assertTrue((self.out / "copy-000002.png").read_bytes().startswith(b"\x89PNG"))

    def test_duplicate_batch_names(self):
        job = self.job()
        self.refused("render", job, job, reason="duplicate job name")
