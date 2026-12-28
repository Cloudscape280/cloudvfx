"""预览并另存移动或固定聚焦圈。仅用于离线、可信的本地 MP4 和单场景聚焦预设。"""
import argparse
from contextlib import ExitStack
from decimal import Decimal, localcontext
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

import cv2 as cv

from .config import Job, parse, require, sample, unique
from .media import preflight, render, source

TEMPLATE = Path(__file__).resolve().parents[1] / "examples" / "focus.json"


def _percent(text: str, maximum: int, *, allow_zero: bool = False) -> Decimal:
    text = text.strip()
    require(len(text) <= 64 and re.fullmatch(r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)%?", text),
            "请输入十进制百分比，例如 20 或 20%")
    value = Decimal(text.removesuffix("%"))
    low = Decimal(0) if allow_zero else Decimal("0.1")
    require(low <= value <= maximum, f"百分比范围为 {low} 到 {maximum}")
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


def _open(path: Path, replacement: Path | None) -> tuple[dict, Path, int]:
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
    return data, base, scene.count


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
            return _percent(answer, maximum) if answer else None
        except ValueError as exc:
            print(exc, file=sys.stderr)


def _adjust(data: dict, radius: Decimal | None, feather: Decimal | None) -> None:
    mask, ring = data["scenes"][0]["labels"][:2]
    if radius is not None:
        mask["size"] = ring["size"] = radius
    if feather is not None:
        mask["feather"] = feather


def _ask_level(label: str) -> Decimal:
    while True:
        try:
            return _percent(_ask(f"{label}百分比 0 至 100，q 取消"), 100, allow_zero=True)
        except ValueError as exc:
            print(exc, file=sys.stderr)


def _center(data: dict, x: Decimal, y: Decimal) -> None:
    for layer in data["scenes"][0]["labels"][:2]:
        layer["x"], layer["y"] = x, y


def _point(fields: list[str], count: int) -> tuple[int, Decimal, Decimal]:
    require(len(fields) == 3, "依次输入帧号、X 和 Y 百分比，用空格分隔")
    index, x, y = fields
    require(re.fullmatch(r"[0-9]{1,10}", index) and int(index) < count,
            f"输出帧号须为 0 至 {count - 1} 的整数")
    return int(index), _percent(x, 100, allow_zero=True), _percent(y, 100, allow_zero=True)


def _move(data: dict, count: int, start: list[str], end: list[str]) -> None:
    first, x0, y0 = _point(start, count)
    last, x1, y1 = _point(end, count)
    require(first < last, "终点帧须晚于起点帧")
    # Use the same zero-based frame / (count - 1) time as media.timeline.
    # Serialize the shortest round-trippable decimal for each time.
    a, b = (Decimal(str(i / (count - 1))) for i in (first, last))
    for layer in data["scenes"][0]["labels"][:2]:
        layer["x"] = [[a, x0], [b, x1]]
        layer["y"] = [[a, y0], [b, y1]]


def _move_frames(job: Job) -> tuple[int, int, int] | None:
    mask = job.scenes[0].labels[0]
    x, y = mask["x"], mask["y"]
    if not all(isinstance(axis, list) and len(axis) == 2 for axis in (x, y)):
        return None
    if [t for t, _ in x] != [t for t, _ in y]:
        return None
    first, last = (round(t * (job.count - 1)) for t, _ in x)
    if first >= last:
        return None
    return first, (first + last) // 2, last


def _restore_motion(data: dict, base: Path, preset: Path) -> None:
    """Copy only the position keys. Never use the reference preset's media."""
    require(preset.suffix.lower() == ".json", "请指定旧版移动聚焦 JSON")
    scene = data["scenes"][0]
    old, _, _ = _open(preset, base / scene["video"])
    controls = old["scenes"][0]["labels"][:2]
    axes = (controls[0].get("x"), controls[0].get("y"))
    require(any(isinstance(axis, list) and len({v for _, v in axis}) > 1 for axis in axes),
            "指定的预设没有移动路线")
    for dst, src in zip(scene["labels"][:2], controls, strict=True):
        for key in ("x", "y"):
            if key in src:
                dst[key] = src[key]
            else:
                dst.pop(key, None)  # An omitted coordinate defaults to 50%.


def _peak(curve):
    return max(v for _, v in curve) if isinstance(curve, list) else curve


def _darken(data: dict, amount: Decimal) -> None:
    """Set peak mask opacity, preserving knot times and the independent stroke."""
    mask, ring = data["scenes"][0]["labels"][:2]
    curve = mask.get("opacity", 1)
    peak = _peak(curve)
    if amount == peak:
        return
    if not isinstance(curve, list):
        mask["opacity"] = amount
        return
    if peak == 0:
        # A zeroed track no longer encodes a fade shape. Use the matching
        # stroke envelope only when the two timelines agree.
        stroke = ring.get("opacity")
        require(isinstance(stroke, list) and _peak(stroke) > 0 and
                [t for t, _ in stroke] == [t for t, _ in curve],
                "全零遮罩无可复用的淡变曲线，请从原配置调整")
        curve, peak = stroke, _peak(stroke)
    mask["opacity"] = [[t, Decimal(str(float(amount * v / peak)))] for t, v in curve]


def _summary(job: Job, frame: int) -> dict:
    mask = job.scenes[0].labels[0]
    side = min(job.width, job.height)
    t = frame / max(1, job.count - 1)
    return {"frame": frame, "radius_px": round(side * mask["size"]),
            "center_px": [round(job.width * sample(mask["x"], t)),
                          round(job.height * sample(mask["y"], t))],
            "darken_peak_percent": round(_peak(mask["opacity"]) * 100, 12),
            "radius_percent": round(mask["size"] * 100, 12),
            "feather_percent": round(mask["feather"] * 100, 12)}


def _preview_three(job: Job, directory: Path) -> list[dict]:
    indices = _move_frames(job)
    require(indices is not None, "请先设置两点移动，或重开包含两点路线的 JSON")
    require(not directory.exists() and not directory.is_symlink(), "请指定尚不存在的预览目录")
    previews = []
    with ExitStack() as cleanup:
        directory.mkdir(mode=0o700, parents=True)
        cleanup.callback(directory.rmdir)
        for name, frame in zip(("start", "middle", "end"), indices, strict=True):
            path = directory / f"{name}-{frame:06d}.png"
            # This new private directory is ours. Register before render:
            # Ctrl+C can land after the PNG is linked but before it returns.
            cleanup.callback(path.unlink, missing_ok=True)
            render(job, path, frame)
            previews.append({**_summary(job, frame), "preview": str(path)})
        cleanup.pop_all()
    return previews


def _save(data: dict, base: Path, job: Job, dest: Path) -> dict:
    _destination(dest, ".json")
    folder = dest.parent.resolve(strict=True)
    video = job.scenes[0].video
    require(video.is_relative_to(folder), "请把新 JSON 放在视频所在目录或其上级目录")
    scene = data["scenes"][0]
    if folder != base:
        scene = {**scene, "video": video.relative_to(folder).as_posix()}
    text = _encode({**data, "scenes": [scene]})
    require(parse(text, folder) == job, "保存后配置不一致，已停止写入")
    # link publishes a complete file without replacing an existing path, even in a race.
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder) as tmp:
        tmp.write(text)
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, folder / dest.name)
    return {"saved": str(dest), "frames": job.count, "fps": job.fps}


def _ask_save(data: dict, base: Path, job: Job) -> dict:
    folder = job.scenes[0].video.parent
    while True:
        name = _ask(f"新 JSON 文件名（保存到 {folder}）或完整路径，q 取消")
        dest = folder / name if name == Path(name).name else Path(name)
        try:
            return _save(data, base, job, dest)
        except (ValueError, OSError) as exc:
            print(exc, file=sys.stderr)


def _run(args: argparse.Namespace) -> dict:
    path = args.input or Path(_ask("选择可信 MP4 或聚焦 JSON 路径，q 取消"))
    data, base, count = _open(path, args.video)
    require(args.preview_three is None or args.frame is None, "--preview-three 不能与 --frame 合用")
    frame = args.frame if args.frame is not None else (45 if count > 45 else (count - 1) // 2)
    _adjust(data, _percent(args.radius, 200) if args.radius is not None else None,
            _percent(args.feather, 100) if args.feather is not None else None)
    if args.center:
        x, y = args.center
        _center(data, _percent(x, 100, allow_zero=True), _percent(y, 100, allow_zero=True))
    elif args.move:
        _move(data, count, args.move[:3], args.move[3:])
    elif args.motion_from:
        _restore_motion(data, base, args.motion_from)
    if args.darken is not None:
        _darken(data, _percent(args.darken, 100, allow_zero=True))
    job = _job(data, base, frame)
    # A middle preview can succeed on an incomplete clip. Require its final frame too.
    with source(job, job.scenes[0], job.count - 1) as read:
        read()
    if args.preview_three:
        return {"previews": _preview_three(job, args.preview_three)}
    if args.preview:
        render(job, _destination(args.preview, ".png"), frame)
        return {**_summary(job, frame), "preview": str(args.preview)}
    if args.save:
        return {**_summary(job, frame), **_save(data, base, job, args.save)}

    with TemporaryDirectory(prefix="cloudvfx-") as temp:
        index = 0
        choice = "a"
        while True:
            if choice == "a":
                mask = data["scenes"][0]["labels"][0]
                radius = _ask_amount("半径", mask.get("size", Decimal("0.3")), 200)
                feather = _ask_amount("羽化", mask.get("feather", Decimal("0.05")), 100)
                _adjust(data, radius, feather)
            job = _job(data, base, frame)
            index += 1
            if choice == "t" or (args.frame is None and _move_frames(job)):
                previews = _preview_three(job, Path(temp) / f"move-{index}")
            else:
                path = Path(temp) / f"preview-{index}.png"
                render(job, path, frame)
                previews = [{**_summary(job, frame), "preview": str(path)}]
            for row in previews:
                print(f"预览帧 {row['frame']} · 半径 {row['radius_px']} px · "
                      f"圆心 {tuple(row['center_px'])} · 遮暗峰值 {row['darken_peak_percent']:g}% · "
                      f"{row['preview']}", file=sys.stderr)
            result = _summary(job, previews[len(previews) // 2]["frame"])
            while True:
                choice = _ask("a 半径和羽化，p 固定圆心，t 两点移动，d 遮暗，m 恢复移动，s 另存，q 取消").lower()
                if choice == "s":
                    return {**result, **_ask_save(data, base, job)}
                try:
                    if choice == "p":
                        _center(data, _ask_level("横向 X（画面宽）"), _ask_level("纵向 Y（画面高）"))
                    elif choice == "t":
                        start = _ask(f"起点，输入帧号 0 至 {count - 1} 和 X、Y 百分比，如 20 50 50").split()
                        end = _ask("终点，输入更晚的帧号和 X、Y 百分比，如 70 31.25 62.5").split()
                        _move(data, count, start, end)
                    elif choice == "d":
                        _darken(data, _ask_level("圈外遮暗峰值"))
                    elif choice == "m":
                        path = _ask("原移动 JSON 路径，回车用示例路线，q 取消")
                        _restore_motion(data, base, Path(path) if path else TEMPLATE)
                    elif choice != "a":
                        print("请输入 a、p、t、d、m、s 或 q", file=sys.stderr)
                        continue
                    break
                except (ValueError, OSError) as exc:
                    print(exc, file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, nargs="?", help="可信本地 MP4 或聚焦 JSON，留空后按提示输入")
    parser.add_argument("--video", type=Path, help="给聚焦 JSON 换用本地 MP4")
    parser.add_argument("--radius", help="短边半径百分比 0.1 至 200，例如 20")
    parser.add_argument("--feather", help="短边羽化百分比 0.1 至 100，默认沿用当前值")
    position = parser.add_mutually_exclusive_group()
    position.add_argument("--center", nargs=2, metavar=("X", "Y"),
                          help="固定圆心，依次输入画面宽和高的百分比，各为 0 至 100")
    position.add_argument("--move", nargs=6, metavar=("START", "X1", "Y1", "END", "X2", "Y2"),
                          help="两个从零计的输出帧和坐标百分比，例如 20 50 50 70 31.25 62.5")
    position.add_argument("--motion-from", type=Path, metavar="JSON",
                          help="从旧移动预设恢复 X/Y 路线，保留当前素材和其他参数")
    parser.add_argument("--darken", help="圈外遮暗峰值百分比 0 至 100，保留描边强度")
    parser.add_argument("--frame", type=int, help="从 0 开始的单帧预览，默认 45，短片取中间帧")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--preview", type=Path, help="直接输出一张新的 PNG")
    output.add_argument("--preview-three", type=Path, metavar="DIR",
                        help="在新目录生成两点路线的起点、中点和终点 PNG")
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
