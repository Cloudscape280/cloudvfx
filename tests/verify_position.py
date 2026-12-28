"""Check the fixed focus on the project's own captioned portrait, using real CLI files."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

import numpy as np
from PIL import Image

from verify_examples import ROOT, SAMPLES, digest, invoke, probe

STROKE_FRAMES = (18, 45, 71)
POSITIONS = (("center", ("50", "50"), (360, 640)),
             ("offset", ("31.25", "62.5"), (225, 800)))


def selected_frames(movie, frames):
    selector = "+".join(f"eq(n\\,{i})" for i in frames)
    raw = invoke("ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "2",
                 "-filter_threads", "2", "-protocol_whitelist", "file", "-f", "mov",
                 "-enable_drefs", "0", "-i", movie, "-map", "0:v:0", "-vf", "select=" + selector,
                 "-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-threads", "1",
                 "-f", "rawvideo", "pipe:1")
    return dict(zip(frames, np.frombuffer(raw, np.uint8).reshape(len(frames), 1280, 720, 3),
                    strict=True))


def measure_ring(source, rendered, target):
    # Only the stroke substantially brightens this particular self-generated scene.
    gain = (rendered.astype(np.int16) - source).sum(axis=2)
    y, x = np.nonzero(gain > 3 * 45)
    assert len(x) > 900, "not enough visible stroke"
    # Fit x²+y²=2*cx*x+2*cy*y+c without using the requested centre or radius.
    a = np.column_stack([2*x, 2*y, np.ones_like(x)])
    cx, cy, c = np.linalg.lstsq(a, x*x + y*y, rcond=None)[0]
    radius = np.sqrt(c + cx*cx + cy*cy)
    error = np.hypot(cx - target[0], cy - target[1])
    assert error <= 1 and abs(radius - 144) <= 1, (cx, cy, radius, error)
    assert np.percentile(abs(np.hypot(x - cx, y - cy) - radius), 99) < 3
    return {"x": round(float(cx), 5), "y": round(float(cy), 5),
            "radius": round(float(radius), 5), "center_error": round(float(error), 5),
            "stroke_samples": int(len(x))}


def subtitle_mask(raw):
    subset = raw[180:280, 140:580]
    return subset.mean(axis=2) >= 185


def subtitle_mean(frame, mask):
    return float(frame[180:280, 140:580][mask].mean())


def png(path):
    with Image.open(path) as image:
        assert (image.mode, image.size) == ("RGB", (720, 1280))
        return np.asarray(image)


def verify(work: Path, evidence: Path | None) -> dict:
    log = {"commands": [], "positions": {}}

    def cli(module, *args):
        start = time.monotonic()
        argv = [module, *map(str, args)]
        result = json.loads(invoke(sys.executable, "-B", "-m", *argv))
        command = [a.replace(str(work), "$TEMP") for a in argv]
        log["commands"].append({"argv": command, "elapsed_s": round(time.monotonic() - start, 3)})
        return result

    for name in ("plate.json", "portrait.json", "focus-only.json"):
        shutil.copyfile(ROOT / "examples" / name, work / name)
    for name in ("plate", "portrait"):
        cli("cloudvfx", "render", work / (name + ".json"), "-o", work)
    movie = work / "portrait.mp4"
    log["source"] = probe(movie, (720, 1280), 177)
    raw = selected_frames(movie, (28, 54, 55, 56, 81))
    moving = work / "moving.json"
    cli("cloudvfx.focus", work / "focus-only.json", "--video", movie, "--save", moving)
    spec = json.loads(moving.read_bytes())
    assert spec["scenes"][0]["offset_frames"] == 10
    # Compare a label-free still with independent presentation-order frame selection.
    spec["scenes"][0]["labels"] = []
    bare = work / "bare.json"
    bare.write_text(json.dumps(spec), encoding="utf-8")
    cli("cloudvfx", "still", bare, "--frame", 45, "-o", work)
    reference = png(work / "focus-000045.png")
    matched = [n for n in (54, 55, 56) if np.array_equal(raw[n], reference)]
    assert matched == [55], matched
    mask = subtitle_mask(reference)
    count = int(mask.sum())
    mask_sha = hashlib.sha256(mask.astype(np.uint8).tobytes()).hexdigest()
    expected = "7068661d062df69ee96df0d38f91c6683a02e3966c6ce5840d2a29da2c2f8937"
    assert count == 7046 and mask_sha == expected, ("fixture or font differs", count, mask_sha)
    baseline = work / "original.png"
    cli("cloudvfx.focus", moving, "--preview", baseline)
    log["reference"] = {"source_index": 55, "output_index": 45, "matching_indices": matched,
                        "samples": count, "input_mean": subtitle_mean(reference, mask),
                        "old_preview_mean": subtitle_mean(png(baseline), mask),
                        "mask_sha256": mask_sha}
    before = {p: digest(p) for p in work.iterdir() if p.is_file()}
    indices = sorted(set(SAMPLES + STROKE_FRAMES))
    for name, xy, expected in POSITIONS:
        preset, folder = work / (name + ".json"), work / name
        params = ("--center", *xy, "--darken", "40", "--radius", "20")
        cli("cloudvfx.focus", moving, *params, "--save", preset)
        before[preset] = digest(preset)
        cli("cloudvfx", "render", preset, "-o", folder)
        path = folder / "focus.mp4"
        record = log["positions"][name] = probe(path, (720, 1280), 90)
        decoded = selected_frames(path, indices)
        record.update(measurements={}, mae_8bit={}, preview_sha256={})
        for i in indices:
            direct = folder / f"direct-{i}.png"
            reopened = folder / f"again-{i}.png"
            cli("cloudvfx.focus", moving, *params, "--frame", i, "--preview", direct)
            cli("cloudvfx.focus", preset, "--frame", i, "--preview", reopened)
            assert digest(direct) == digest(reopened), (name, i, "reopen differs")
            record["preview_sha256"][i] = digest(direct)
            preview = png(direct)
            error = float(np.abs(preview.astype(np.int16) - decoded[i]).mean())
            assert error <= 3, (name, i, error)
            record["mae_8bit"][i] = round(error, 6)
            if i in STROKE_FRAMES:
                reference = raw[i + 10]
                record["measurements"][i] = {
                    "preview": measure_ring(reference, preview, expected),
                    "decoded": measure_ring(reference, decoded[i], expected)}
                y, x = np.ogrid[:1280, :720]
                core = (x - expected[0])**2 + (y - expected[1])**2 <= 139**2
                assert np.array_equal(preview[core], reference[core])
            if i == 45:
                means = [subtitle_mean(frame, mask) for frame in (preview, decoded[i])]
                assert min(means) >= 145, (name, means)
                record["subtitle_mean"] = dict(zip(("preview", "decoded"), means))
            if evidence:
                shutil.copyfile(direct, evidence / f"{name}-{i}.png")
                Image.fromarray(decoded[i]).save(evidence / f"{name}-decoded-{i}.png")
        if evidence:
            shutil.copyfile(preset, evidence / preset.name)
        print(name, record["subtitle_mean"], record["mae_8bit"], flush=True)
    assert all(digest(p) == old for p, old in before.items())
    log["inputs_unchanged"] = True
    return log


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, help="new folder for results and inspection frames")
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O to enable assertions")
    if args.evidence:
        args.evidence.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as temp:
        report = verify(Path(temp), args.evidence)
    if args.evidence:
        with (args.evidence / "results.json").open("x", encoding="utf-8") as out:
            json.dump(report, out, indent=2)
    print("PASS: 2 positions, 180 timestamps, 10 reopened previews, 6 pairs of ring fits.")


if __name__ == "__main__":
    main()
