"""Frame streaming with bounded buffering and atomic, per-file publication."""
import os
import shutil
import subprocess
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryFile

import cv2 as cv
import numpy as np
from PIL import Image

from . import art
from .config import require, smooth

FFMPEG = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror"]


def preflight(job):
    require(shutil.which("ffmpeg"), "ffmpeg missing from PATH")
    for scene in job.scenes:
        for layer in scene.layers + scene.labels:
            if layer["type"] == "text":
                art.font(layer["font"], 24)


def diagnostics(log):
    log.seek(0)
    return log.read(2048).decode(errors="replace").strip()


@contextmanager
def source(job, scene, offset):
    w, h = job.width, job.height
    if scene.video is None:
        yield art.background(scene, w, h).copy
        return
    filters = (f"fps={job.fps},trim=start_frame={scene.offset + offset},"
               f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1")
    cmd = FFMPEG + [
        "-threads", "2", "-filter_threads", "2", "-protocol_whitelist", "file",
        "-f", "mov", "-enable_drefs", "0", "-i", str(scene.video),
        "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", filters, "-pix_fmt", "rgb24",
        "-frames:v", str(scene.count - offset), "-threads", "1", "-f", "rawvideo", "pipe:1",
    ]
    with TemporaryFile() as log, subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=log) as proc:
        def read():
            buffer = bytearray(w * h * 3)
            if proc.stdout.readinto(buffer) != len(buffer):
                raise ValueError(f"{scene.video.name}: short or invalid video. {diagnostics(log)}")
            return np.frombuffer(buffer, np.uint8).reshape(h, w, 3)
        try:
            yield read
        finally:
            proc.stdout.close()
            if proc.poll() is None:
                proc.terminate()


def timeline(job, first=0, stop=None):
    """At most two scenes are active. Direct stills skip unrelated scenes."""
    stop = job.count if stop is None else stop
    require(0 <= first < stop <= job.count, f"frame outside 0..{job.count - 1}")
    with ExitStack() as stack:
        active = {}
        for i in range(first, stop):
            result = None
            fade = 1
            for j, scene in enumerate(job.scenes):
                local = i - scene.start
                if not 0 <= local < scene.count:
                    continue
                if j not in active:
                    scope = stack.enter_context(ExitStack())
                    active[j] = scope, scope.enter_context(source(job, scene, local))
                scope, read = active[j]
                t = local / max(1, scene.count - 1)
                img = art.compose(read(), scene, t)
                if result is None:
                    result = img
                    labels, label_time = scene.labels, t
                else:
                    u = local / (scene.overlap - 1)
                    result = art.transition(result, img, scene.transition, u)
                    # Keep screen text out of lens distortion and prevent double titles.
                    fade = smooth(abs(2 * u - 1))
                    if u >= .5:
                        labels, label_time = scene.labels, t
                if local == scene.count - 1:
                    scope.close()
                    del active[j]
            if labels and fade > 0:
                if fade == 1:
                    art.paint(result, labels, label_time)
                else:
                    overlay = result.copy()
                    art.paint(overlay, labels, label_time)
                    result = cv.addWeighted(result, 1 - fade, overlay, fade, 0)
            yield result


def encode(job, path):
    cmd = FFMPEG + [
        "-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", f"{job.width}x{job.height}",
        "-framerate", str(job.fps), "-i", "pipe:0", "-an", "-map_metadata", "-1",
        "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "16",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-y", str(path),
    ]
    with TemporaryFile() as log, subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=log) as proc:
        try:
            for image in timeline(job):
                proc.stdin.write(image.tobytes())
            proc.stdin.close()
            if proc.wait():
                raise ValueError("ffmpeg encode failed: " + diagnostics(log))
        except BrokenPipeError as exc:
            proc.wait()
            raise ValueError("ffmpeg closed pipe: " + diagnostics(log)) from exc
        finally:
            if proc.poll() is None:
                proc.terminate()


def render(job, output: Path, frame=None, replace=False):
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, suffix=output.suffix, delete=False) as f:
        temp = Path(f.name)
    try:
        if frame is None:
            encode(job, temp)
        else:
            with ExitStack() as stack:
                frames = timeline(job, frame, frame + 1)
                stack.callback(frames.close)
                Image.fromarray(next(frames)).save(temp)
        if replace:
            os.replace(temp, output)
        else:
            os.link(temp, output)
    finally:
        temp.unlink(missing_ok=True)
