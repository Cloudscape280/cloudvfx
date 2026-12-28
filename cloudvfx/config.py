"""Strict JSON input. Resolve every edit point to frames before opening media."""
import json
import re
from dataclasses import dataclass
from decimal import Decimal, localcontext
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fields(obj, allowed, at):
    require(isinstance(obj, dict), f"{at} must be an object")
    unknown = obj.keys() - set(allowed.split())
    require(not unknown, f"{at}: unknown keys {sorted(unknown)}")


def number(x, low, high, at):
    # Compare JSON decimals against the written limits, before converting to float.
    if isinstance(x, Decimal):
        low, high = Decimal(str(low)), Decimal(str(high))
    require(type(x) in (float, int, Decimal) and low <= x <= high,
            f"{at} must be a number in [{low}, {high}]")
    return float(x)


def integer(x, low, high, at):
    require(type(x) is int and low <= x <= high,
            f"{at} must be an integer in [{low}, {high}]")
    return x


def frames(seconds, fps):
    number(seconds, 0, 600, "seconds")
    # Preserve decimal JSON times, including products just below a whole frame.
    duration = Decimal(str(seconds))
    with localcontext() as ctx:
        # Avoid rounding to a half-frame just before the final integer rounding.
        ctx.prec = max(ctx.prec, len(duration.as_tuple().digits) + len(str(fps)))
        ticks = duration * fps
        count = int(ticks.to_integral_value(rounding="ROUND_HALF_UP"))
    require(count > 0, "seconds must round to at least one frame")
    return count


def track(value, low, high, at):
    if not isinstance(value, list):
        return number(value, low, high, at)
    require(1 <= len(value) <= 128, f"{at}: expected 1..128 keyframes")
    result = []
    for pair in value:
        require(isinstance(pair, list) and len(pair) == 2, f"{at}: expected [time, value]")
        t = number(pair[0], 0, 1, at)
        require(not result or t > result[-1][0], f"{at}: times must strictly increase")
        result.append((t, number(pair[1], low, high, at)))
    return result


def smooth(u):
    return u * u * (3 - 2 * u)


def sample(curve, t):
    if not isinstance(curve, list):
        return curve
    if t <= curve[0][0]:
        return curve[0][1]
    for (a, start), (b, end) in zip(curve, curve[1:]):
        if t <= b:
            return start + (end - start) * smooth((t - a) / (b - a))
    return curve[-1][1]


def color(value):
    require(isinstance(value, str) and re.fullmatch("#[0-9a-fA-F]{6}", value),
            "expected #RRGGBB color")
    return tuple(bytes.fromhex(value[1:]))


def layer(raw, at):
    require(isinstance(raw, dict), f"{at} must be an object")
    kind = raw.get("type")
    options = {
        "text": "text font align",
        "ring": "width",
        "focus": "feather",
        "path": "width points progress",
        "lissajous": "a b phase progress",
        "knot": "a b spin progress",
    }
    require(isinstance(kind, str) and kind in options, f"{at}: invalid layer type")
    common = "type x y size opacity color "
    if kind in ("lissajous", "knot", "path"):
        common += "accent "
    fields(raw, common + options[kind], at)
    d = {"type": kind, "color": color(raw.get("color", "#ffffff")),
         "accent": color(raw.get("accent", "#ff965c"))}
    for key, default, lo, hi in [("x", .5, -2, 3), ("y", .5, -2, 3),
                                 ("size", .07 if kind == "text" else .3, .001, 2),
                                 ("opacity", 1, 0, 1)]:
        d[key] = track(raw.get(key, default), lo, hi, at + "." + key)
    if kind == "text":
        value = raw.get("text")
        require(isinstance(value, str) and 0 < len(value) <= 180 and value.isprintable(),
                f"{at}: text needs 1..180 printable characters")
        d["text"] = value
        d["font"] = raw.get("font", "sans")
        d["align"] = raw.get("align", "left")
        require(d["font"] in ("sans", "bold", "mono", "serif", "cjk"), f"{at}: bad font")
        require(d["align"] in ("left", "center", "right"), f"{at}: bad align")
    if kind == "focus":
        d["feather"] = number(raw.get("feather", .05), .001, 1, at + ".feather")
        d["color"] = color(raw.get("color", "#030815"))
    if kind in ("ring", "path"):
        d["width"] = number(raw.get("width", .003), .0001, .1, at + ".width")
    if kind == "path":
        points = raw.get("points")
        require(isinstance(points, list) and 2 <= len(points) <= 2048, f"{at}: need 2..2048 points")
        d["points"] = []
        for p in points:
            require(isinstance(p, list) and len(p) == 2, f"{at}: expected [x, y]")
            d["points"].append([number(v, -4, 4, at) for v in p])
    if kind in ("lissajous", "knot", "path"):
        d["progress"] = track(raw.get("progress", [[0, 0], [1, 1]]), 0, 1, at)
    if kind in ("lissajous", "knot"):
        for k, default in [("a", 2), ("b", 3)]:
            d[k] = integer(raw.get(k, default), 1, 12, at + "." + k)
        key = "phase" if kind == "lissajous" else "spin"
        d[key] = track(raw.get(key, 45 if key == "phase" else [[0, 0], [1, 120]]),
                       -3600, 3600, at + "." + key)
    return d


@dataclass
class Scene:
    start: int
    count: int
    overlap: int
    transition: str
    background: tuple
    glow: tuple
    grid: bool
    video: Path | None
    offset: int
    camera: dict
    layers: list
    labels: list


@dataclass
class Job:
    name: str
    width: int
    height: int
    fps: int
    scenes: list

    @property
    def count(self):
        last = self.scenes[-1]
        return last.start + last.count


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def parse(source, base):
    require(len(source) <= 1_000_000, "job too large")
    data = json.loads(source, parse_float=Decimal, object_pairs_hook=unique,
                      parse_constant=lambda x: require(False, f"invalid number {x}"))
    fields(data, "name width height fps scenes", "job")
    name = data.get("name")
    require(isinstance(name, str) and re.fullmatch("[A-Za-z0-9_-]{1,80}", name), "invalid name")
    w = integer(data.get("width", 1280), 64, 3840, "width")
    h = integer(data.get("height", 720), 64, 3840, "height")
    require(w % 2 == h % 2 == 0 and w * h <= 3840 * 2160, "need even dimensions up to 4K area")
    fps = integer(data.get("fps", 30), 1, 120, "fps")
    raw = data.get("scenes")
    require(isinstance(raw, list) and 1 <= len(raw) <= 80, "expected 1..80 scenes")
    scenes = []
    end = 0
    for i, s in enumerate(raw):
        at = f"scenes[{i}]"
        fields(s, "seconds transition background glow grid video offset_frames camera layers labels", at)
        count = frames(s.get("seconds"), fps)
        overlap, effect = 0, "cut"
        if "transition" in s:
            tr = s["transition"]
            fields(tr, "type seconds", at + ".transition")
            effect = tr.get("type")
            require(effect in ("portal", "sweep", "mix"), f"{at}: invalid transition")
            overlap = frames(tr.get("seconds"), fps)
            require(i and 2 <= overlap <= min(count, scenes[-1].count - scenes[-1].overlap),
                    f"{at}: transition needs 2+ frames, two scenes and no triple overlap")
        bg = color(s.get("background", "#07121e"))
        glow = color(s.get("glow", s.get("background", "#07121e")))
        grid = s.get("grid", False)
        require(type(grid) is bool, f"{at}: grid must be boolean")
        video = None
        offset = integer(s.get("offset_frames", 0), 0, 3600 * fps, at + ".offset_frames")
        require(not offset or "video" in s, f"{at}: offset_frames requires video")
        if "video" in s:
            file = s["video"]
            require(isinstance(file, str) and not Path(file).is_absolute(), f"{at}: use relative video")
            video = (base / file).resolve()
            require(video.is_relative_to(base.resolve()) and video.suffix.lower() == ".mp4"
                    and video.is_file(), f"{at}: expected local .mp4 under job directory")
            require(not any(k in s for k in ("background", "glow", "grid")),
                    f"{at}: choose either video or generated background")
        camera = s.get("camera", {})
        fields(camera, "x y zoom roll", at + ".camera")
        motion = {k: track(camera.get(k, d), lo, hi, at + ".camera." + k)
                  for k, d, lo, hi in [("x", .5, 0, 1), ("y", .5, 0, 1),
                                       ("zoom", 1, 1, 10), ("roll", 0, -360, 360)]}
        groups = []
        for k in ("layers", "labels"):
            items = s.get(k, [])
            require(isinstance(items, list) and len(items) <= 64, f"{at}: invalid {k}")
            groups.append([layer(item, f"{at}.{k}[{j}]") for j, item in enumerate(items)])
        scenes.append(Scene(end - overlap, count, overlap, effect, bg, glow, grid,
                            video, offset, motion, *groups))
        end += count - overlap
        require(end <= 600 * fps, "job exceeds 600 seconds")
    return Job(name, w, h, fps, scenes)
