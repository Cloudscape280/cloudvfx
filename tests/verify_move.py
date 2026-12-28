"""Verify the exported two-point move against a closed-form reference on trusted footage."""
import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

import numpy as np
from PIL import Image

from verify_examples import ROOT, digest, invoke, probe
from verify_position import measure_ring, png, selected_frames, subtitle_mask, subtitle_mean

MOVE = ("--move", "20", "50", "50", "70", "31.25", "62.5")
SAMPLES = (18, 20, 32, 45, 58, 70, 71)


def target(i):
    # Independent rational reference in output frames, including the two holds.
    u = Fraction(max(0, min(i - 20, 50)), 50)
    weight = 3*u**2 - 2*u**3
    return float(360 - 135*weight), float(640 + 160*weight)


def verify(work: Path, evidence: Path | None):
    log = {"commands": [], "trajectory": {}, "samples": {}}

    def cli(module, *args):
        argv = [module, *map(str, args)]
        start = time.monotonic()
        result = json.loads(invoke(sys.executable, "-B", "-m", *argv))
        log["commands"].append({"argv": [v.replace(str(work), "$TEMP") for v in argv],
                                "elapsed_s": round(time.monotonic() - start, 3)})
        return result

    for name in ("plate", "portrait", "focus-only"):
        shutil.copyfile(ROOT / "examples" / (name + ".json"), work / (name + ".json"))
    for name in ("plate", "portrait"):
        cli("cloudvfx", "render", work / (name + ".json"), "-o", work)
    video = work / "portrait.mp4"
    before, moved = work / "moving.json", work / "move.json"
    cli("cloudvfx.focus", work / "focus-only.json", "--video", video, "--darken", 40,
        "--save", before)
    original = {p: digest(p) for p in work.iterdir()}
    cli("cloudvfx.focus", before, *MOVE, "--save", moved)
    original[moved] = digest(moved)
    log["input_sha256"], log["job_sha256"] = digest(video), digest(moved)
    expected = json.loads(before.read_bytes())
    for layer in expected["scenes"][0]["labels"]:
        layer["x"] = [[20/89, .5], [70/89, .3125]]
        layer["y"] = [[20/89, .5], [70/89, .625]]
    assert json.loads(moved.read_bytes()) == expected
    cli("cloudvfx", "render", moved, "-o", work)
    output = work / "focus.mp4"
    log["output"] = probe(output, (720, 1280), 90)
    previews = cli("cloudvfx.focus", moved, "--preview-three", work / "three")["previews"]
    three = {item["frame"]: Path(item["preview"]) for item in previews}
    assert list(three) == [20, 45, 70]
    # Decode small batches, keeping memory independent of the duration of an external clip.
    last = None
    for first in range(18, 72, 9):
        indices = list(range(first, first + 9))
        raw = selected_frames(video, [i + 10 for i in indices])
        movie = selected_frames(output, indices)
        for i in indices:
            source, decoded = raw[i + 10], movie[i]
            xy = target(i)
            fit = measure_ring(source, decoded, xy)
            here = round(fit["x"]), round(fit["y"])
            if last is not None:
                assert here[0] <= last[0] and here[1] >= last[1], (i, last, here)
            last = here
            log["trajectory"][i] = {"expected": xy, "decoded": fit}
            if i not in SAMPLES:
                continue
            direct, again = work / f"direct-{i}.png", work / f"reopened-{i}.png"
            cli("cloudvfx.focus", before, *MOVE, "--frame", i, "--preview", direct)
            cli("cloudvfx.focus", moved, "--frame", i, "--preview", again)
            assert digest(direct) == digest(again), (i, "reopen mismatch")
            if i in three:
                assert digest(direct) == digest(three[i])
            rgb = png(direct)
            preview = measure_ring(source, rgb, xy)
            error = float(np.abs(rgb.astype(np.int16) - decoded).mean())
            assert error <= 3, (i, error)
            y, x = np.ogrid[:1280, :720]
            core = (x - xy[0])**2 + (y - xy[1])**2 <= 139**2
            assert np.array_equal(source[core], rgb[core]), (i, "mask intrudes into the core")
            log["samples"][i] = {"preview": preview, "mae_8bit": round(error, 6),
                                 "png_sha256": digest(direct)}
            if i == 45:
                mask = subtitle_mask(source)
                sha = hashlib.sha256(mask.astype(np.uint8).tobytes()).hexdigest()
                assert sha == "7068661d062df69ee96df0d38f91c6683a02e3966c6ce5840d2a29da2c2f8937", \
                    "Reference pixels differ. Check font and codec versions."
                log["subtitle"] = {"count": int(mask.sum()), "mask_sha256": sha,
                                   "source": subtitle_mean(source, mask),
                                   "preview": subtitle_mean(rgb, mask),
                                   "decoded": subtitle_mean(decoded, mask)}
                assert min(log["subtitle"][k] for k in ("preview", "decoded")) >= 145
            if evidence:
                shutil.copyfile(direct, evidence / f"preview-{i}.png")
                Image.fromarray(decoded).save(evidence / f"decoded-{i}.png")
    assert len(log["trajectory"]) == 54 and tuple(log["samples"]) == SAMPLES
    restored = work / "restored.json"
    cli("cloudvfx.focus", moved, "--motion-from", before, "--save", restored)
    assert digest(restored) == digest(before)
    assert all(digest(path) == old for path, old in original.items())
    log.update(unchanged=True, restored=True, monotone_pixels=True)
    if evidence:
        shutil.copyfile(moved, evidence / moved.name)
    return log


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, help="new directory for measurements and frames")
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O to enable assertions")
    if args.evidence:
        args.evidence.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as temp:
        log = verify(Path(temp), args.evidence)
    if args.evidence:
        with (args.evidence / "results.json").open("x", encoding="utf-8") as out:
            json.dump(log, out, indent=2)
    print("PASS: 90 frame timestamps, 54 decoded ring fits, 7 reopened previews, exact restore.")
    print("Worst 8-bit RGB MAE:", max(row["mae_8bit"] for row in log["samples"].values()))


if __name__ == "__main__":
    main()
