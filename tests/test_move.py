"""Black-box two-point editing and preview tests. Trusted synthetic MP4 only."""
import json
from pathlib import Path
import tempfile
import unittest

from test_focus_cli import ROOT, invoke, sha


MOVE = ("--move", "20", "50", "50", "70", "31.25", "62.5")


class TwoPointMove(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        spec = cls.root / "clip.json"
        spec.write_text(json.dumps({"name": "plate", "fps": 30, "width": 96, "height": 128,
                                    "scenes": [{"seconds": 3.5, "background": "#739c88"}]}))
        p = invoke("render", spec, "-o", cls.root, module="cloudvfx")
        if p.returncode:
            raise RuntimeError(p.stderr)
        cls.clip = cls.root / "plate.mp4"
        cls.source = cls.root / "移动模板.json"
        cls.source.write_bytes((ROOT / "examples/focus-only.json").read_bytes())
        cls.input_hash = (sha(cls.clip), sha(cls.source))

    def setUp(self):
        self.temp = self.root / self._testMethodName
        self.temp.mkdir()

    def tearDown(self):
        self.assertEqual((sha(self.clip), sha(self.source)), self.input_hash)

    def ok(self, *args, stdin=""):
        p = invoke(*args, stdin=stdin)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_three_previews_match_single_frames(self):
        previews = self.temp / "三 帧"
        info = self.ok(self.source, *MOVE, "--preview-three", previews)
        self.assertEqual([x["frame"] for x in info["previews"]], [20, 45, 70])
        self.assertEqual(len(list(previews.iterdir())), 3)
        for row in info["previews"]:
            frame = row["frame"]
            single = self.temp / f"control-{frame}.png"
            self.ok(self.source, *MOVE, "--preview", single, "--frame", str(frame))
            self.assertEqual(sha(single), sha(Path(row["preview"])))

    def test_holds_and_eases_instead_of_constant_speed(self):
        for frame, x, y in ((18, 360, 640), (20, 360, 640), (32, 340.40448, 663.22432),
                            (45, 292.5, 720), (58, 244.59552, 776.77568),
                            (70, 225, 800), (71, 225, 800)):
            out = self.temp / f"{frame}.png"
            meta = self.ok(self.source, *MOVE, "--frame", str(frame), "--preview", out)
            self.assertEqual(meta["radius_px"], 144)
            px, py = meta["center_px"]
            self.assertLessEqual((px - x)**2 + (py - y)**2, 1)

    def test_bad_inputs_do_not_publish(self):
        for row in ("70 50 50 20 30 60", "20 50 50 20 30 60", "-1 0 50 70 30 60",
                    "0 0 50 90 30 60", "2.5 0 50 70 30 60", "0 0 50 70 30 NaN",
                    "0 100.00000000000001 50 89 30 60", "0 0 50 70 30 -0.01", "0 0 0 89"):
            with self.subTest(row=row):
                p = invoke(self.source, "--move", *row.split(), "--preview-three", self.temp / "bad")
                self.assertEqual((p.returncode, p.stdout), (2, ""), p.stderr)
        for conflict in (("--center", "25", "50"), ("--motion-from", self.source), ("--frame", "45")):
            p = invoke(self.source, *MOVE, *conflict, "--preview-three", self.temp / "conflict")
            self.assertEqual(p.returncode, 2, p.stderr)
        self.assertEqual(list(self.temp.iterdir()), [])

    def test_full_range_odd_midpoint_and_adjacent_frames(self):
        for start, end, expected in (("0", "89", [0, 44, 89]), ("7", "8", [7, 7, 8])):
            out = self.temp / start
            data = self.ok(self.source, "--move", start, "0", "15%", end, "100%", "15",
                           "--preview-three", out)
            self.assertEqual([v["frame"] for v in data["previews"]], expected)
            self.assertEqual(len(list(out.iterdir())), 3)

    def test_guided_motion_cancel_cleans_all_previews(self):
        p = invoke(self.source, stdin="\n\nt\n20 50 50\n70 31.25 62.5\nq\n")
        self.assertEqual((p.returncode, p.stdout), (130, ""), p.stderr)
        rows = [line for line in p.stderr.splitlines() if "预览帧 " in line]
        self.assertEqual(len(rows), 4, p.stderr)
        for line, frame in zip(rows, (45, 20, 45, 70), strict=True):
            self.assertIn(f"预览帧 {frame} ", line)
            self.assertFalse(Path(line.split(" · ")[-1]).exists())

    def test_save_reopen_and_return_to_original_track(self):
        path, back = self.root / "定稿.json", self.root / "原路线.json"
        self.ok(self.source, *MOVE, "--save", path)
        state = sha(path)
        original = json.loads(self.source.read_bytes())
        expected = json.loads(self.source.read_bytes())
        for label in expected["scenes"][0]["labels"][:2]:
            label["x"] = [[20/89, .5], [70/89, .3125]]
            label["y"] = [[20/89, .5], [70/89, .625]]
        self.assertEqual(json.loads(path.read_bytes()), expected)
        direct = self.ok(self.source, *MOVE, "--preview-three", self.temp / "direct")
        reopened = self.ok(path, "--preview-three", self.temp / "again")
        for a, b in zip(direct["previews"], reopened["previews"], strict=True):
            self.assertEqual(sha(Path(a["preview"])), sha(Path(b["preview"])))
        self.ok(path, "--motion-from", self.source, "--save", back)
        self.assertEqual(json.loads(back.read_bytes()), original)
        self.assertEqual(sha(path), state)

    def test_prompt_recovers_after_error_and_retains_other_settings(self):
        preset = self.root / "custom.json"
        session = "28\n8\nd\n40\nt\n20 50 50\n20 45 70\nt\n20 50 50\n70 31.25 62.5\ns\ncustom.json\n"
        result = invoke(self.source, stdin=session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("晚于", result.stderr)
        mask, ring = json.loads(preset.read_bytes())["scenes"][0]["labels"]
        self.assertEqual((mask["size"], ring["size"], mask["feather"]), (.28, .28, .08))
        self.assertEqual(mask["opacity"], [[0, 0], [.2, .4], [.8, .4], [1, 0]])
        self.assertEqual(ring["opacity"], [[0, 0], [.2, .8], [.8, .8], [1, 0]])
        self.assertEqual(mask["x"], ring["x"])
        self.assertEqual(mask["y"], ring["y"])
        self.assertEqual(len(mask["x"]), 2)

    def test_no_overwrite_and_no_output_on_cancel(self):
        marker = self.temp / "start-000020.png"
        marker.write_bytes(b"previous")
        for args in (("--preview-three", self.temp), ("--save", self.source),
                     ("--save", self.clip), ("--preview", marker)):
            p = invoke(self.source, *MOVE, *args)
            self.assertEqual(p.returncode, 2, p.stderr)
        self.assertEqual(marker.read_bytes(), b"previous")
        self.assertEqual(list(self.temp.iterdir()), [marker])
        for session in ("\n\nt\nq\n", "\n\nt\n20 50 50\n", "\n\nt\n20 50 50\n70 10 10\ns\nq\n"):
            p = invoke(self.source, stdin=session)
            self.assertEqual((p.returncode, p.stdout), (130, ""), p.stderr)

    def test_cancelled_second_render_removes_only_new_trio(self):
        from unittest.mock import patch
        from cloudvfx import focus
        from cloudvfx.config import parse

        job = parse(self.source.read_text(), self.root)
        for layer in job.scenes[0].labels:
            layer["x"] = [(0, .1), (1, .9)]
            layer["y"] = [(0, .9), (1, .1)]
        calls = []

        def interrupted(job, path, frame):
            calls.append(frame)
            # Interrupt just after the renderer publishes a complete PNG.
            path.write_bytes(b"frame")
            if len(calls) == 2:
                raise KeyboardInterrupt

        keep = self.temp / "prior.png"
        keep.write_bytes(b"prior")
        with patch.object(focus, "render", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                focus._preview_three(job, self.temp / "frames")
        self.assertEqual(calls, [0, 44])
        self.assertEqual(list(self.temp.iterdir()), [keep])
        self.assertEqual(keep.read_bytes(), b"prior")

    def test_short_custom_duration_and_motion_restore(self):
        short = self.root / "short.json"
        plan = json.loads(self.source.read_bytes())
        plan["scenes"][0]["seconds"] = 1
        short.write_text(json.dumps(plan))
        saved = self.root / "short-move.json"
        self.ok(short, "--move", "2", "25", "25", "21", "75", "25", "--save", saved)
        reports = self.ok(saved, "--preview-three", self.temp / "short")
        self.assertEqual([x["frame"] for x in reports["previews"]], [2, 11, 21])
        fixed, recovered = self.root / "short-fixed.json", self.root / "short-recovered.json"
        self.ok(saved, "--center", "45", "50", "--save", fixed)
        self.ok(fixed, "--motion-from", saved, "--save", recovered)
        self.assertEqual(sha(recovered), sha(saved))
