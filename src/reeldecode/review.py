"""Two local cuts, one portable review. No downloads, config, model calls or server."""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import subprocess
import sys
from bisect import bisect_left
from importlib.resources import files
from pathlib import Path

from .taste import beat_times, parse_cuts


def _probe(path: Path, scene: float) -> dict:
    # Force the MP4 demuxer and local protocol. A playlist disguised as a
    # video must never initiate requests. Use presentation times, not 1/fps.
    source = ["-protocol_whitelist", "file", "-f", "mov", "-i", str(path.resolve())]
    probe = subprocess.run(["ffprobe", "-v", "error", *source, "-of", "json", "-show_entries",
                            "stream=index,codec_type,codec_name,duration,start_time:packet=stream_index,pts_time"],
                           capture_output=True, text=True, check=True)
    meta = json.loads(probe.stdout)
    video = next((s for s in meta["streams"] if s["codec_type"] == "video"), None)
    audio = next((s for s in meta["streams"] if s["codec_type"] == "audio"), None)
    if not video or video["codec_name"] != "h264" or (audio and audio["codec_name"] != "aac"):
        raise ValueError("Use H.264 MP4 files with AAC audio or no audio.")
    duration = float(video.get("duration", 0)) + float(video.get("start_time", 0))
    frames = sorted({float(p["pts_time"]) for p in meta["packets"]
                     if p["stream_index"] == video["index"] and "pts_time" in p and 0 <= float(p["pts_time"]) < duration})
    if not frames or not math.isfinite(duration):
        raise ValueError(f"No playable timeline in {path.name}.")
    result = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", *source, "-vf",
                             f"select='gt(scene,{scene})',showinfo", "-an", "-f", "null", "-"],
                            capture_output=True, text=True, check=True)
    # taste reports centiseconds. A rounded-down cut can display the *old*
    # frame, so bind each scene jump to the closest presentation timestamp.
    cuts = []
    for cut in parse_cuts(result.stderr):
        i = bisect_left(frames, cut)
        cuts.append(min(frames[max(0, i - 1):i + 1], key=lambda t: abs(cut - t)))
    return {"duration": duration, "audio": bool(audio), "frames": frames, "cuts": cuts}


def _render(paths: list[Path], scene: float) -> str:
    html = files("reeldecode").joinpath("templates", "taste_review.html").read_text(encoding="utf-8")
    clips = []
    for i, path in enumerate(paths):
        before = path.stat()
        clip = _probe(path, scene)
        raw = path.read_bytes()
        after = path.stat()
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
            raise ValueError(f"{path.name} changed during review. Finish rendering and retry.")
        clips.append(dict(clip, name=path.name, sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw)))
        html = html.replace(f"__MEDIA_{i}__", base64.b64encode(raw).decode("ascii"))
    beats = beat_times(clips[0]["duration"], clips[1]["duration"])
    data = json.dumps({"clips": clips, "beats": beats}, separators=(",", ":")).replace("<", r"\u003c")
    return html.replace("__REVIEW_DATA__", data)


def cmd_review(refs: list[str], ours: str, out: Path, scene: float) -> int:
    try:
        if len(refs) != 1 or not ours:
            raise ValueError("Give one local reference and --ours for a review.")
        paths = [Path(refs[0]), Path(ours)]
        if not all(p.suffix.lower() == ".mp4" and p.is_file() for p in paths):
            raise ValueError("Review requires two local MP4 files.")
        if not 0 <= scene <= 1:
            raise ValueError("--scene must be between 0 and 1.")
        if out.suffix.lower() != ".html" or out.exists():
            raise ValueError("Choose a new .html path. Existing files are never replaced.")
        html = _render(paths, scene)
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "x", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as stream:
            stream.write(html)
    except (OSError, ValueError, subprocess.CalledProcessError, KeyError) as exc:
        print(f"[taste] {exc}", file=sys.stderr)
        return 2
    print(f"[taste] private review embeds both original videos: {out}")
    return 0
