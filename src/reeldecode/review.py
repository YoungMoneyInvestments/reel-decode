"""Two local cuts, one portable review. No downloads, config, model calls or server."""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import subprocess
import sys
from bisect import bisect_left, bisect_right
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


def _alignment(ref, ours) -> list[float]:
    """Global audio lag, positive when the reference starts earlier."""
    import numpy as np

    reject = "No clear audio match. Set --ref-in and --ours-in manually."
    if min(len(ref), len(ours)) < 8000:
        raise ValueError(reject)
    ref, ours = ref - ref.mean(), ours - ours.mean()
    scale = np.linalg.norm(ref) * np.linalg.norm(ours)
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError(reject)
    size = len(ref) + len(ours) - 1
    n = 1 << (size - 1).bit_length()
    # Normalize by full track energy. A tiny matching fragment should not win.
    scores = np.fft.irfft(np.fft.rfft(ref, n) * np.fft.rfft(ours[::-1], n), n)[:size] / scale
    peak = int(scores.argmax())
    lag = peak - len(ours) + 1
    overlap = min(len(ref) - max(0, lag), len(ours) - max(0, -lag))
    if (overlap < max(8000, .65 * min(len(ref), len(ours))) or scores[peak] < .8
            or scores[np.abs(np.arange(size) - peak) > 400].max() > scores[peak] - .08):
        raise ValueError(reject)
    return [max(0, lag) / 4000, max(0, -lag) / 4000]


def _waveform(path: Path):
    try:
        import numpy as np
    except ImportError as exc:
        raise ValueError("--auto-align needs NumPy. Alternatively set --ref-in and --ours-in.") from exc
    # Fill initial gaps to retain the same time origin as the player.
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-i",
           str(path.resolve()), "-map", "0:a:0", "-af", "aresample=4000:first_pts=0",
           "-ac", "1", "-f", "f32le", "-"]
    return np.frombuffer(subprocess.check_output(cmd), dtype="<f4").astype(float)


def _number(x) -> bool:
    return type(x) in (float, int) and abs(x) < math.inf


def _points(points, clips) -> bool:
    return (isinstance(points, list) and len(points) == 2
            and all(_number(x) and 0 <= x < c["duration"] for x, c in zip(points, clips)))


def _valid_note(note, clips, beats) -> bool:
    if not isinstance(note, dict):
        return False
    t, mode, text = note.get("position"), note.get("alignment"), note.get("text")
    points = note.get("in_points")
    if (mode not in ("offset", "clock", "share") or not _number(t)
            or (not _points(points, clips) if mode == "offset" else "in_points" in note)
            or note.get("action") not in ("Keep", "Trim", "Change", "Move", "Remove")
            or not isinstance(text, str) or not text.strip() or len(text.encode("utf-16-le")) > 6000
            or not isinstance(note.get("seconds"), list) or len(note["seconds"]) != 2):
        return False
    end = (min(c["duration"] - p for c, p in zip(clips, points)) if points
           else max(c["duration"] for c in clips))
    if not 0 <= t <= end:
        return False
    if note.get("beat") is not None:
        index = next((i for i, b in enumerate(beats) if b[0] == note["beat"]), None)
        if index is None:
            return False
        share = note["beat"].endswith("%")
        at = float(note["beat"][:-1]) * end / 100 if share else min(index, end)
        if (mode != "offset" and (mode == "share") != share) or abs(t - at) > 1e-7:
            return False
    for i, (clip, role) in enumerate(zip(clips, ("reference", "ours"))):
        s = points[i] + t if points else t * clip["duration"] / end if mode == "share" else t
        s = min(s, clip["frames"][-1])
        for value in [note["seconds"][i], note.get(role + "_seconds")]:
            if not _number(value) or abs(value - s) > 1e-7:
                return False
        frame = note.get(role + "_frame")
        if type(frame) is not int or frame != max(1, bisect_right(clip["frames"], s + 1e-6)):
            return False
    return True


def _load_notes(path: Path, clips, beats) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("schema") != "reeldecode.review.v1"
            or not isinstance(data.get("notes"), list)
            or ("in_points" in data and not _points(data["in_points"], clips))):
        raise ValueError("Invalid notes or alignment.")
    for role, clip in zip(("reference", "ours"), clips):
        meta = data.get(role)
        if (meta != {k: clip[k] for k in ("name", "sha256", "bytes", "duration")}
                or not _number(meta["duration"]) or type(meta["bytes"]) is not int):
            raise ValueError(f"Notes do not match the {role} file.")
    if not all(_valid_note(note, clips, beats) for note in data["notes"]):
        raise ValueError("Invalid edit note, beat, frame or timecode.")
    # Never include unrelated private fields in a portable copy.
    keys = ("alignment", "position", "in_points", "seconds", "beat", "action", "text", "reference_frame",
            "ours_frame", "reference_seconds", "ours_seconds")
    packet = {k: data[k] for k in ("schema", "reference", "ours", "in_points") if k in data}
    packet["notes"] = [{k: n[k] for k in keys if k in n} for n in data["notes"]]
    return packet


def _render(paths: list[Path], scene: float, points, auto: bool, notes: Path | None, caption_band=None) -> str:
    html = files("reeldecode").joinpath("templates", "taste_review.html").read_text(encoding="utf-8")
    clips, audio = [], []
    for i, path in enumerate(paths):
        before = path.stat()
        clip = _probe(path, scene)
        if auto:
            if not clip["audio"]:
                raise ValueError("--auto-align requires sound in both videos.")
            audio.append(_waveform(path))
        raw = path.read_bytes()
        after = path.stat()
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
            raise ValueError(f"{path.name} changed during review. Finish rendering and retry.")
        clips.append(dict(clip, name=path.name, sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw)))
        html = html.replace(f"__MEDIA_{i}__", base64.b64encode(raw).decode("ascii"))
    beats = beat_times(clips[0]["duration"], clips[1]["duration"])
    packet = _load_notes(notes, clips, beats) if notes else None
    if auto:
        points = _alignment(*audio)
    elif packet and points is None:
        points = packet.get("in_points")
    if points is not None:
        if not _points(points, clips):
            raise ValueError("Set each in-point in seconds inside its video.")
        print(f"[taste] aligned at reference {points[0]:g}s and our cut {points[1]:g}s")
    payload = {"clips": clips, "beats": beats, "in_points": points, "preloaded": packet}
    if auto:
        from .listening import scan as listening_scan

        cues = listening_scan(audio, points, clips)
        payload["listening"] = cues
        print(f"[taste] outside the overlap: {len(cues['edges'])} sections. "
              f"Possible sound changes inside: {len(cues['changes'])}. Listen before deciding.")
    if caption_band is not None:
        from .captions import band_limits, scan
        if points is None:
            raise ValueError("Align captions with --auto-align, saved in-points or --ref-in 0 for matching clocks.")
        payload["caption_scan"] = scan(paths, clips, points, band_limits(caption_band))
        for path, clip in zip(paths, clips):
            if hashlib.sha256(path.read_bytes()).hexdigest() != clip["sha256"]:
                raise ValueError(f"{path.name} changed during the caption scan. Finish rendering and retry.")
        print(f"[taste] {len(payload['caption_scan']['edits'])} possible caption differences to check.")
    if packet:
        payload["session"] = hashlib.sha256(json.dumps(packet).encode()).hexdigest()
    data = json.dumps(payload, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    return html.replace("__REVIEW_DATA__", data)


def cmd_review(refs: list[str], ours: str, out: Path, scene: float, *,
               points=None, auto=False, notes: Path | None = None, caption_band: str | None = None) -> int:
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
        if auto and points is not None:
            raise ValueError("Use either --auto-align or explicit in-points.")
        html = _render(paths, scene, points, auto, notes, caption_band)
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "x", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as stream:
            stream.write(html)
    except (OSError, ValueError, subprocess.SubprocessError, KeyError) as exc:
        print(f"[taste] {exc}", file=sys.stderr)
        return 2
    print(f"[taste] private review embeds both original videos: {out}")
    return 0
