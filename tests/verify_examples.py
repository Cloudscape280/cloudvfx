"""Run the actual CloudVFX commands against self-generated example media only."""
import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
SAMPLES = (0, 45, 89)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def invoke(*args):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=120, check=False)
    if p.returncode:
        raise RuntimeError(f"{args[0]} exited {p.returncode}: {p.stderr.decode(errors='replace')[:2000]}")
    return p.stdout


def probe(path, size, count):
    data = json.loads(invoke(
        "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-count_frames",
        "-show_entries", "stream=codec_type,codec_name,width,height,avg_frame_rate,"
        "time_base,nb_read_frames,duration:frame=pts,duration", "-of", "json", path))
    stream, = data["streams"]
    assert stream["codec_type"] == "video" and stream["codec_name"] == "h264"
    assert (stream["width"], stream["height"]) == size
    assert Fraction(stream["avg_frame_rate"]) == 30
    assert Fraction(stream["duration"]) == Fraction(count, 30)
    assert int(stream["nb_read_frames"]) == len(data["frames"]) == count
    tb = Fraction(stream["time_base"])
    for i, frame in enumerate(data["frames"]):
        assert frame["pts"] * tb == Fraction(i, 30), (path.name, i, frame)
        assert frame["duration"] * tb == Fraction(1, 30), (path.name, i, frame)
    return {"stream": stream, "all_pts_and_durations_checked": count, "sha256": digest(path)}


def decoded_samples(path):
    selector = "+".join(f"eq(n\\,{i})" for i in SAMPLES)
    raw = invoke("ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "2",
                 "-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0", "-i", path,
                 "-map", "0:v:0", "-vf", "select=" + selector, "-fps_mode", "passthrough",
                 "-pix_fmt", "rgb24", "-threads", "1", "-f", "rawvideo", "pipe:1")
    return np.frombuffer(raw, np.uint8).reshape(len(SAMPLES), 1280, 720, 3)


def verify(work, save, focus_only):
    report = {"cli": [], "outputs": {}, "preview_mae_8bit": {}}
    examples = work / "examples"
    examples.mkdir()
    names = ["plate", "focus", "wide"]
    if not focus_only:
        names.extend(["motion", "portrait"])
    for name in names:
        shutil.copyfile(ROOT / "examples" / (name + ".json"), examples / (name + ".json"))

    def cli(action, *args):
        start = time.monotonic()
        raw = invoke(sys.executable, "-B", "-m", "cloudvfx", action, *args)
        jobs = [json.loads(line) for line in raw.decode().splitlines()]
        # Strip local paths before JSON escaping (the project directory may use CJK).
        for job in jobs:
            if "file" in job:
                job["file"] = job["file"].replace(str(work), "$TEMP")
        record = {"argv": [action, *(str(a).replace(str(work), "$TEMP") for a in args)],
                  "jobs": jobs,
                  "elapsed_s": round(time.monotonic() - start, 3)}
        report["cli"].append(record)
        print(action, [j["name"] for j in jobs], record["elapsed_s"], flush=True)
        return jobs

    vertical = (720, 1280)
    outputs = report["outputs"]
    cli("render", examples / "plate.json", "-o", examples)
    plate = examples / "plate.mp4"
    outputs["plate"] = probe(plate, vertical, 105)
    if not focus_only:
        horizontal, portrait = cli("render", examples / "motion.json", examples / "portrait.json", "-o", work)
        assert (horizontal["name"], horizontal["frames"], horizontal["starts"]) == ("motion", 312, [0, 96, 192])
        assert (portrait["name"], portrait["frames"], portrait["starts"]) == ("portrait", 177, [0, 87])
        outputs["motion"] = probe(work / "motion.mp4", (1280, 720), 312)
        outputs["portrait"] = probe(work / "portrait.mp4", vertical, 177)

    middle = {}
    for preset, name in (("focus", "small"), ("wide", "wide")):
        config = examples / (preset + ".json")
        dest = work / name
        job, = cli("check", config)
        assert (job["name"], job["fps"], job["frames"]) == ("focus", 30, 90)
        for i in SAMPLES:
            cli("still", config, "--frame", str(i), "-o", dest)
        rendered, = cli("render", config, "-o", dest)
        assert rendered == {**job, "file": f"$TEMP/{name}/focus.mp4"}
        movie = dest / "focus.mp4"
        outputs[preset] = probe(movie, vertical, 90)
        errors = report["preview_mae_8bit"][preset] = {}
        for i, frame in zip(SAMPLES, decoded_samples(movie), strict=True):
            path = dest / f"focus-{i:06d}.png"
            with Image.open(path) as preview:
                assert preview.mode == "RGB" and preview.size == vertical
                pixels = np.asarray(preview, dtype=np.int16)
            error = float(np.abs(pixels - frame).mean())
            assert error <= 3, (preset, i, error)
            errors[i] = round(error, 6)
            if i == 45:
                middle[preset] = pixels
            if save:
                shutil.copyfile(path, save / f"{name}-{i:06d}.png")

    # Same center near (454, 640) at frame 45. Only the illuminated annulus changes.
    y, x = np.ogrid[:1280, :720]
    r = np.hypot(x - 454, y - 640)
    delta = np.abs(middle["wide"] - middle["focus"])
    assert not delta[r < 100].any() and not delta[r > 264].any()
    band = (r > 163) & (r < 196)
    report["annulus_change_8bit"] = round(float(delta[band].mean()), 4)
    assert middle["wide"][band].mean() > middle["focus"][band].mean() + 10

    cli("render", examples / "wide.json", "-o", work / "repeat")
    outputs["repeat"] = probe(work / "repeat" / "focus.mp4", vertical, 90)
    assert outputs["repeat"] == outputs["wide"]
    assert digest(plate) == outputs["plate"]["sha256"]
    report.update(input_unchanged=True, repeat_identical=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, help="new directory for JSON and six test frames")
    parser.add_argument("--focus-only", action="store_true", help="skip the motion and portrait examples")
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O to enable assertions")
    if args.evidence:
        args.evidence.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        report = verify(Path(tmp), args.evidence, args.focus_only)
    if args.evidence:
        with (args.evidence / "results.json").open("x", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
    print("PASS", list(report["outputs"]), report["preview_mae_8bit"])


if __name__ == "__main__":
    main()
