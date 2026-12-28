"""End-to-end test of the three focus radii. No external footage or network required."""
import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

import numpy as np
from PIL import Image

from verify_examples import ROOT, SAMPLES, decoded_samples, digest, invoke, probe


def measured_radius(pixels):
    # For the example only, the ring centre on frame 45 rounds to (454, 640).
    y, x = np.ogrid[:1280, :720]
    bins = np.rint(np.hypot(x - 454, y - 640)).astype(int).ravel()
    profile = np.bincount(bins, weights=pixels.mean(axis=2).ravel()) / np.bincount(bins)
    return 96 + int(np.argmax(profile[96:216]))


def verify(work: Path, save: Path | None):
    log = {"commands": [], "presets": {}}

    def cli(module, *args):
        start = time.monotonic()
        result = json.loads(invoke(sys.executable, "-B", "-m", module, *args))
        command = [module, *(str(a).replace(str(work), "$TEMP") for a in args)]
        log["commands"].append({"argv": command, "elapsed_s": round(time.monotonic() - start, 3)})
        return result

    for name in ("plate", "focus", "wide"):
        src = ROOT / "examples" / (name + ".json")
        shutil.copyfile(src, work / src.name)
    cli("cloudvfx", "render", work / "plate.json", "-o", work)
    plate = work / "plate.mp4"
    original = {p: digest(p) for p in work.iterdir()}
    log["input_sha256"] = digest(plate)
    for name, radius, px in (("small", "15.3", 110), ("medium", "20", 144), ("wide", "28", 202)):
        preset = work / f"saved-{name}.json"
        folder = work / name
        summary = cli("cloudvfx.focus", plate, "--radius", radius, "--save", preset)
        assert summary["radius_px"] == px
        original[preset] = digest(preset)
        expected = json.loads((work / "focus.json").read_bytes())
        for label in expected["scenes"][0]["labels"][:2]:
            label["size"] = {"small": .153, "medium": .20, "wide": .28}[name]
        assert json.loads(preset.read_bytes()) == expected
        if name != "medium":
            legacy = "focus" if name == "small" else "wide"
            assert expected == json.loads((work / (legacy + ".json")).read_bytes())
        job = cli("cloudvfx", "check", preset)
        assert (job["frames"], job["fps"], job["starts"]) == (90, 30, [0])
        cli("cloudvfx", "render", preset, "-o", folder)
        movie = folder / "focus.mp4"
        result = log["presets"][name] = probe(movie, (720, 1280), 90)
        result["mae_8bit"] = {}
        result["preview_sha256"] = {}
        for i, decoded in zip(SAMPLES, decoded_samples(movie), strict=True):
            direct = folder / f"direct-{i}.png"
            reopened = folder / f"again-{i}.png"
            cli("cloudvfx.focus", plate, "--radius", radius, "--preview", direct, "--frame", str(i))
            cli("cloudvfx.focus", preset, "--preview", reopened, "--frame", str(i))
            assert digest(direct) == digest(reopened), (name, i, "changed on reopening")
            with Image.open(direct) as im:
                assert im.mode == "RGB" and im.size == (720, 1280)
                pixels = np.asarray(im, dtype=np.int16)
            if i == 45:
                measured = measured_radius(pixels)
                assert measured == px, (name, measured, px)
                result["measured_radius_px"] = measured
            error = float(np.abs(pixels - decoded).mean())
            assert error <= 3, (name, i, error)
            result["mae_8bit"][i] = round(error, 6)
            result["preview_sha256"][i] = digest(direct)
            if save:
                shutil.copyfile(direct, save / f"{name}-{i:06d}.png")
        result["reopen_identical"] = True
        if save:
            shutil.copyfile(preset, save / preset.name)
        print(name, result["measured_radius_px"], result["mae_8bit"], flush=True)

    assert len({v["sha256"] for v in log["presets"].values()}) == 3
    assert all(digest(p) == before for p, before in original.items())
    log["originals_unchanged"] = True
    return log


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, help="new folder for results, presets and PNGs")
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O to enable assertions")
    if args.evidence:
        args.evidence.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        report = verify(Path(tmp), args.evidence)
    if args.evidence:
        with (args.evidence / "results.json").open("x", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
    print("PASS: 3 movies, 270 frame timestamps, 9 identical reopened previews.")


if __name__ == "__main__":
    main()
