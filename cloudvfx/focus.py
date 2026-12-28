"""预览并另存移动聚焦圈。仅用于离线、可信的本地 MP4 和单场景聚焦预设。"""
import argparse
from decimal import Decimal, localcontext
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

import cv2 as cv

from .config import Job, parse, require, unique
from .media import preflight, render, source

TEMPLATE = Path(__file__).resolve().parents[1] / "examples" / "focus.json"


def _percent(text: str | None, maximum: int) -> Decimal | None:
    if text is None:
        return None
    text = text.strip()
    require(len(text) <= 64 and re.fullmatch(r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)%?", text),
            "请输入十进制百分比，例如 20 或 20%")
    value = Decimal(text.removesuffix("%"))
    require(Decimal("0.1") <= value <= maximum, f"百分比范围为 0.1 到 {maximum}")
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, len(text))
        fraction = value / 100
    require(Decimal(str(float(fraction))) == fraction, "百分比精度过高，请减少小数位数")
    return fraction


def _ask(prompt: str) -> str:
    print(prompt, file=sys.stderr, end=" ", flush=True)
    answer = input().strip()
    if answer.lower() == "q":
        raise KeyboardInterrupt
    return answer


def _clip(path: Path) -> Path:
    require(path.suffix.lower() == ".mp4" and path.is_file(), "请选择现有的本地 MP4")
    return path.resolve(strict=True)


def _destination(path: Path, suffix: str) -> Path:
    require(path.suffix.lower() == suffix, f"目标需为新的 {suffix} 文件")
    require(not path.is_symlink() and not path.exists(), "目标已存在，请换一个名称")
    return path


def _encode(data: dict) -> str:
    # Preserve the numeric values of unrelated keyframes, even on a second save.
    text = json.dumps(data, default=float, allow_nan=False, ensure_ascii=False, indent=2) + "\n"
    require(json.loads(text, parse_float=Decimal) == data, "配置精度超出可安全另存的范围")
    return text


def _open(path: Path, replacement: Path | None) -> tuple[dict, Path]:
    if path.suffix.lower() == ".mp4":
        require(replacement is None, "--video 只用于给已有 JSON 换片")
        path, replacement = TEMPLATE, path
    require(path.suffix.lower() == ".json" and path.is_file(), "请选择已有聚焦 JSON 或 MP4")
    base = path.resolve(strict=True).parent
    with path.open(encoding="utf-8") as f:
        text = f.read(1_000_001)
    require(len(text) <= 1_000_000, "job too large")
    data = json.loads(text, parse_float=Decimal, object_pairs_hook=unique)
    scenes = data.get("scenes") if isinstance(data, dict) else None
    require(isinstance(scenes, list) and len(scenes) == 1 and isinstance(scenes[0], dict)
            and isinstance(scenes[0].get("video"), str), "需要一个带本地视频的单场景预设")
    if replacement is not None:
        video = _clip(replacement)
        base, scenes[0]["video"] = video.parent, video.name
    scene = parse(_encode(data), base).scenes[0]
    kinds = [label["type"] for label in scene.labels if label["type"] in ("focus", "ring")]
    require(kinds == ["focus", "ring"] and
            [label["type"] for label in scene.labels[:2]] == kinds,
            "labels 前两项须为唯一的 focus、ring 配对")
    mask, ring = scene.labels[:2]
    require(not isinstance(mask["size"], list) and
            all(mask[k] == ring[k] for k in ("size", "x", "y")),
            "需要半径固定且位置轨迹一致的聚焦圈")
    return data, base


def _job(data: dict, base: Path, frame: int) -> Job:
    job = parse(_encode(data), base)
    require(0 <= frame < job.count, f"预览帧须在 0 到 {job.count - 1} 之间")
    preflight(job)
    return job


def _ask_amount(label: str, current: Decimal | int, maximum: int) -> Decimal | None:
    shown = format(Decimal(current * 100).normalize(), "f")
    while True:
        answer = _ask(f"{label}百分比 0.1 至 {maximum} [{shown}]，回车保留，q 取消")
        try:
            return _percent(answer or None, maximum)
        except ValueError as exc:
            print(exc, file=sys.stderr)


def _adjust(data: dict, radius: Decimal | None, feather: Decimal | None) -> None:
    mask, ring = data["scenes"][0]["labels"][:2]
    if radius is not None:
        mask["size"] = ring["size"] = radius
    if feather is not None:
        mask["feather"] = feather


def _summary(job: Job, frame: int) -> dict:
    mask = job.scenes[0].labels[0]
    side = min(job.width, job.height)
    return {"frame": frame, "radius_px": round(side * mask["size"]),
            "radius_percent": round(mask["size"] * 100, 12),
            "feather_percent": round(mask["feather"] * 100, 12)}


def _save(data: dict, job: Job, dest: Path) -> dict:
    _destination(dest, ".json")
    folder = dest.parent.resolve(strict=True)
    video = job.scenes[0].video
    require(video.is_relative_to(folder), "请把新 JSON 放在视频所在目录或其上级目录")
    scene = {**data["scenes"][0], "video": video.relative_to(folder).as_posix()}
    text = _encode({**data, "scenes": [scene]})
    require(parse(text, folder) == job, "保存后配置不一致，已停止写入")
    # link publishes a complete file without replacing an existing path, even in a race.
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder) as tmp:
        tmp.write(text)
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, folder / dest.name)
    return {"saved": str(dest), "frames": job.count, "fps": job.fps}


def _run(args: argparse.Namespace) -> dict:
    path = args.input or Path(_ask("选择可信 MP4 或聚焦 JSON 路径，q 取消"))
    data, base = _open(path, args.video)
    _adjust(data, _percent(args.radius, 200), _percent(args.feather, 100))
    job = _job(data, base, args.frame)
    # A middle preview can succeed on an incomplete clip. Require its final frame too.
    with source(job, job.scenes[0], job.count - 1) as read:
        read()
    if args.preview:
        render(job, _destination(args.preview, ".png"), args.frame)
        return {**_summary(job, args.frame), "preview": str(args.preview)}
    if args.save:
        return {**_summary(job, args.frame), **_save(data, job, args.save)}

    with TemporaryDirectory(prefix="cloudvfx-") as temp:
        index = 0
        while True:
            mask = data["scenes"][0]["labels"][0]
            radius = _ask_amount("半径", mask.get("size", Decimal("0.3")), 200)
            feather = _ask_amount("羽化", mask.get("feather", Decimal("0.05")), 100)
            _adjust(data, radius, feather)
            job = _job(data, base, args.frame)
            index += 1
            path = Path(temp) / f"preview-{index}.png"
            render(job, path, args.frame)
            result = _summary(job, args.frame)
            print(f"预览帧 {args.frame} · 半径 {result['radius_px']} px · {path}", file=sys.stderr)
            while True:
                choice = _ask("a 再调，s 另存预设，q 取消并清理预览").lower()
                if choice == "a":
                    break
                if choice == "s":
                    folder = job.scenes[0].video.parent
                    while True:
                        name = _ask(f"新 JSON 文件名（保存到 {folder}）或完整路径，q 取消")
                        dest = folder / name if name == Path(name).name else Path(name)
                        try:
                            saved = _save(data, job, dest)
                        except (ValueError, OSError) as exc:
                            print(exc, file=sys.stderr)
                            continue
                        return {**result, **saved}
                print("请输入 a、s 或 q", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, nargs="?", help="可信本地 MP4 或聚焦 JSON，留空后按提示输入")
    parser.add_argument("--video", type=Path, help="给聚焦 JSON 换用本地 MP4")
    parser.add_argument("--radius", help="短边半径百分比 0.1 至 200，例如 20")
    parser.add_argument("--feather", help="短边羽化百分比 0.1 至 100，默认沿用当前值")
    parser.add_argument("--frame", type=int, default=45, help="从 0 开始的预览帧号")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--preview", type=Path, help="直接输出一张新的 PNG")
    output.add_argument("--save", type=Path, help="直接保存为新的 JSON，原配置不变")
    args = parser.parse_args()
    cv.setNumThreads(2)
    try:
        result = _run(args)
    except (KeyboardInterrupt, EOFError):
        print("\n已取消。", file=sys.stderr)
        return 130
    except (ValueError, OSError, ArithmeticError, RecursionError, cv.error) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
