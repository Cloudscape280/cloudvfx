"""RGB frames throughout. Positions use frame fractions, lengths use the short side."""
import math
from functools import lru_cache

import cv2 as cv
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import sample, smooth

AA = cv.LINE_AA
FONTS = {
    "sans": ("DejaVuSans.ttf", 0),
    "bold": ("DejaVuSans-Bold.ttf", 0),
    "mono": ("DejaVuSansMono.ttf", 0),
    "serif": ("DejaVuSerif.ttf", 0),
    "cjk": ("NotoSansCJK-Regular.ttc", 2),
}


@lru_cache(maxsize=32)
def font(face, size):
    name, index = FONTS[face]
    try:
        return ImageFont.truetype(name, size, index=index)
    except OSError as exc:
        raise ValueError(f"install {name} or choose another font") from exc


def background(scene, w, h):
    start = np.float32(scene.background)
    delta = np.float32(scene.glow) - start
    y, x = np.ogrid[:h, :w]
    radius = ((x / w - .73) * 1.6)**2 + ((y / h - .46) * 1.25)**2
    amount = np.exp(-2.6 * radius).astype(np.float32)
    if np.any(delta):
        # Fixed subpixel dither breaks gradient banding without flickering.
        amount += np.random.default_rng(280).uniform(-.012, .012, (h, w))
    img = np.clip(start + amount[:, :, None] * delta, 0, 255).astype(np.uint8)
    if scene.grid:
        step = max(8, round(min(w, h) / 12))
        grid = np.zeros((h, w), np.uint8)
        grid[h // 2 % step::step, :] = 4
        grid[:, w // 2 % step::step] = 4
        for x in range(w // 2 % step, w, step):
            for y in range(h // 2 % step, h, step):
                cv.circle(grid, (x, y), 1, 24, -1, AA)
        cv.add(img, cv.cvtColor(grid, cv.COLOR_GRAY2RGB), dst=img)
    return img


def text(img, layer, center, size):
    face = font(layer["font"], max(1, round(size)))
    anchor = {"left": "lm", "right": "rm", "center": "mm"}[layer["align"]]
    label = layer["text"]
    left, top, right, bottom = face.getbbox(label, anchor=anchor)
    x, y = center
    h, w = img.shape[:2]
    x0, y0 = max(0, left + x - 2), max(0, top + y - 2)
    x1, y1 = min(w, right + x + 2), min(h, bottom + y + 2)
    if x1 <= x0 or y1 <= y0:
        return
    roi = img[y0:y1, x0:x1]
    canvas = Image.fromarray(roi)
    ImageDraw.Draw(canvas).text((x - x0, y - y0), label, font=face,
                                fill=layer["color"], anchor=anchor)
    roi[:] = np.asarray(canvas)


def bloom(img, ink, side):
    h, w = img.shape[:2]
    small = cv.resize(ink, (w // 4, h // 4), interpolation=cv.INTER_AREA)
    blur = cv.GaussianBlur(small, (0, 0), max(1, side / 230))
    cv.addWeighted(img, 1, cv.resize(blur, (w, h)), 1.9, 0, img)
    cv.add(img, ink, dst=img)


def trace(img, points, progress, color, accent, thickness, guides=None):
    """Trace a polyline by arc length with a bright moving tip and faint full path."""
    side = min(img.shape[:2])
    distances = np.r_[0., np.linalg.norm(np.diff(points, axis=0), axis=1).cumsum()]
    reach = progress * distances[-1]
    idx = np.searchsorted(distances, reach, side="right")
    tip = tuple(round(np.interp(reach, distances, axis)) for axis in points.T)
    ink = np.zeros_like(img)
    pts = np.rint(points * 16).astype(np.int32)
    cv.polylines(ink, [pts], False, tuple(int(c * .15) for c in color), 1, AA, 4)
    if guides is not None:
        x, y, size = guides
        dim = tuple(int(c * .22) for c in accent)
        for foot in [(tip[0], round(y + size)), (round(x - size), tip[1])]:
            cv.line(ink, foot, tip, dim, 1, AA)
            cv.circle(ink, foot, max(2, side // 230), accent, -1, AA)
    current = np.vstack([pts[:idx], np.array(tip) * 16]).astype(np.int32)
    cv.polylines(ink, [current], False, color, thickness, AA, 4)
    tail = np.searchsorted(distances, reach - .09 * distances[-1])
    cv.polylines(ink, [current[tail:]], False, (240, 252, 255), thickness, AA, 4)
    cv.circle(ink, tip, max(2, side // 80), accent, -1, AA)
    cv.circle(ink, tip, max(1, side // 245), (255, 255, 255), -1, AA)
    bloom(img, ink, side)


def knot(img, center, size, d, t):
    """Project a torus knot and depth-sort shaded tube segments."""
    angle = math.radians(sample(d["spin"], t))
    u = np.linspace(0, math.tau, 1201)
    v, w = u * d["a"], u * d["b"]
    r = .68 + .31 * np.cos(w)
    x, y, z = r * np.cos(v), r * np.sin(v), .31 * np.sin(w)
    tilt = .75 + .42 * math.sin(angle)
    y, z = y * math.cos(tilt) - z * math.sin(tilt), y * math.sin(tilt) + z * math.cos(tilt)
    x, y = x * math.cos(angle) - y * math.sin(angle), y * math.cos(angle) + x * math.sin(angle)
    scale = size / (1 - z * .24)
    points = np.column_stack([x, y]) * scale[:, None] + center
    # An emissive pulse travels along the tube, independent of camera rotation.
    phase = sample(d["progress"], t)
    pulse = np.exp(-(((u / math.tau - phase + .5) % 1 - .5) / .055)**2)
    tint = (.5 + .5 * np.cos(v + angle))[:, None]
    rgb = (1 - tint) * np.array(d["color"]) + tint * np.array(d["accent"])
    radius = np.maximum(2, scale * .055)
    depth = z * scale
    h, width = img.shape[:2]
    zbuf = np.full((h, width), -np.inf, np.float32)
    index = np.full((h, width), -1, np.int32)
    # Sweep a sphere down the centreline. Only the front surface wins each pixel.
    # Keep the working set small even for off-screen curves.
    for i, ((cx, cy), r, cz) in enumerate(zip(points, radius, depth)):
        l, top = max(0, int(cx - r)), max(0, int(cy - r))
        right, bottom = min(width, int(cx + r + 1)), min(h, int(cy + r + 1))
        if l >= right or top >= bottom:
            continue
        dx = np.arange(l, right, dtype=np.float32) - float(cx)
        dy = np.arange(top, bottom, dtype=np.float32) - float(cy)
        square = float(r * r) - dx**2 - dy[:, None]**2
        front = np.sqrt(np.maximum(square, 0)) + float(cz)
        old = zbuf[top:bottom, l:right]
        wins = (square >= 0) & (front > old)
        old[wins] = front[wins]
        index[top:bottom, l:right][wins] = i

    row, col = np.nonzero(index >= 0)
    hit = index[row, col]
    # Project normals onto the plane perpendicular to the tangent to remove
    # highlights from individual sphere stamps.
    centre = np.column_stack([points, depth])
    tangent = np.gradient(centre, axis=0)
    tangent /= np.maximum(np.linalg.norm(tangent, axis=1, keepdims=True), 1e-8)
    normal = np.column_stack([col, row, zbuf[row, col]]) - centre[hit]
    direction = tangent[hit]
    normal -= (normal * direction).sum(axis=1, keepdims=True) * direction
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-8)
    diffuse = np.maximum(0, (normal * [-.46, -.56, .68]).sum(axis=1))
    highlight = np.clip((normal * [-.29, -.34, .895]).sum(axis=1), 0, 1)**24
    rim = (1 - np.clip(normal[:, 2], 0, 1))**2
    light = (.35 + .7 * diffuse + .12 * z[hit])[:, None]
    surface = rgb[hit] * light + (125 * highlight + 46 * rim + 110 * pulse[hit])[:, None]
    glow = np.zeros_like(img)
    glow[row, col] = np.uint8(np.clip(surface * .14, 0, 255))
    bloom(img, glow, min(img.shape[:2]))
    img[row, col] = np.uint8(np.clip(surface, 0, 255))
    # Smooth the silhouette, without softening the whole scene.
    outline = np.uint8(index >= 0)
    edge = cv.morphologyEx(outline, cv.MORPH_GRADIENT, np.ones((3, 3), np.uint8))
    cv.copyTo(cv.GaussianBlur(img, (3, 3), .61), edge, img)


def paint(img, layers, t):
    h, w = img.shape[:2]
    side = min(w, h)
    for d in layers:
        alpha = sample(d["opacity"], t)
        if alpha <= 0:
            continue
        before = img.copy() if alpha < 1 else None
        kind = d["type"]
        x = round(sample(d["x"], t) * w)
        y = round(sample(d["y"], t) * h)
        size = side * sample(d["size"], t)
        thickness = max(1, round(side * d.get("width", .003)))
        if kind == "text":
            text(img, d, (x, y), size)
        elif kind == "focus":
            rows, cols = np.ogrid[:h, :w]
            distance = np.float32(np.hypot(cols - x, rows - y))
            mask = smooth(np.clip((distance - size) / (side * d["feather"]), 0, 1))
            img[:] = img + (np.float32(d["color"]) - img) * mask[:, :, None]
        elif kind == "ring":
            cv.circle(img, (x, y), round(size), d["color"], thickness, AA)
        elif kind == "knot":
            knot(img, (x, y), size, d, t)
        else:
            guides = None
            if kind == "lissajous":
                u = np.linspace(0, math.tau, 1601)
                phase = math.radians(sample(d["phase"], t))
                points = np.column_stack([np.sin(u * d["a"] + phase), -np.sin(u * d["b"])])
                guides = x, y, size
            else:
                points = np.array(d["points"])
            trace(img, points * size + (x, y), sample(d["progress"], t),
                  d["color"], d["accent"], thickness, guides)
        if before is not None:
            cv.addWeighted(img, alpha, before, 1 - alpha, 0, img)


def camera(img, zoom=1., x=.5, y=.5, roll=0.):
    if (zoom, x, y, roll) == (1, .5, .5, 0):
        return img
    h, w = img.shape[:2]
    matrix = cv.getRotationMatrix2D((x * w, y * h), roll, zoom)
    matrix[:, 2] += ((.5 - x) * w, (.5 - y) * h)
    return cv.warpAffine(img, matrix, (w, h), borderMode=cv.BORDER_REFLECT_101)


def compose(frame, scene, t):
    paint(frame, scene.layers, t)
    frame = camera(frame, **{key: sample(v, t) for key, v in scene.camera.items()})
    return frame


def transition(a, b, effect, t):
    if t <= 0:
        return a
    if t >= 1:
        return b
    p = smooth(t)
    if effect == "mix":
        return cv.addWeighted(a, 1 - p, b, p, 0)
    h, w = a.shape[:2]
    y, x = np.ogrid[:h, :w]
    if effect == "portal":
        a = camera(a, 1 + p * .65)
        b = camera(b, 1 + (1 - p) * .32)
        field = np.hypot(x - w / 2, y - h / 2) * (2 / math.hypot(w, h))
    else:
        field = .82 * x / w + .18 * y / h
    gap = np.float32(field) - (1.2 * p - .1)
    mask = smooth(np.clip(.5 - gap * 8, 0, 1))[:, :, None]
    edge = np.exp(-np.square(gap * 50))[:, :, None]
    frame = a * (1 - mask) + b * mask + edge * np.float32([56, 80, 96])
    return np.clip(frame, 0, 255).astype(np.uint8)
