"""CloudVFX CLI. One JSON line per successful job, JSON errors on stderr."""
import argparse
import json
import sys
from pathlib import Path

import cv2 as cv

from .config import parse, require
from .media import preflight, render


def load(path):
    if path == "-":
        return parse(sys.stdin.read(1_000_001), Path.cwd())
    with Path(path).open(encoding="utf-8") as stream:
        return parse(stream.read(1_000_001), Path(path).resolve().parent)


def main():
    cli = argparse.ArgumentParser(prog="cloudvfx", description=__doc__)
    cli.add_argument("action", choices=["check", "render", "still"])
    cli.add_argument("jobs", nargs="+", help="one or more .json files, or - for stdin")
    cli.add_argument("-o", "--out", type=Path, default=Path("out"))
    cli.add_argument("--frame", type=int, help="zero-based frame index for still (default 0)")
    cli.add_argument("--replace", action="store_true", help="replace completed outputs atomically")
    args = cli.parse_args()
    cv.setNumThreads(2)
    try:
        require(args.action == "still" or args.frame is None, "--frame needs still")
        require(args.jobs.count("-") <= 1, "stdin can only be read once")
        jobs = [load(path) for path in args.jobs]
        require(len({j.name for j in jobs}) == len(jobs), "duplicate job name")
        sources = {s.video for j in jobs for s in j.scenes if s.video}
        frame = (args.frame or 0) if args.action == "still" else None
        suffix = ".mp4" if frame is None else f"-{frame:06d}.png"
        outputs = [args.out / (j.name + suffix) for j in jobs]
        for job, output in zip(jobs, outputs):
            preflight(job)
            if args.action != "check":
                require(frame is None or 0 <= frame < job.count, "frame outside timeline")
                require(output.resolve() not in sources, "output would overwrite input video")
                require(args.replace or not output.exists(), f"{output} exists, use --replace")
        for job, output in zip(jobs, outputs):
            report = {"name": job.name, "frames": job.count, "fps": job.fps,
                      "width": job.width, "height": job.height, "seconds": job.count / job.fps,
                      "starts": [s.start for s in job.scenes]}
            if args.action != "check":
                render(job, output, frame, args.replace)
                report["file"] = str(output)
            print(json.dumps(report, ensure_ascii=False), flush=True)
        return 0
    except (ValueError, OSError, RecursionError, ArithmeticError, cv.error) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
