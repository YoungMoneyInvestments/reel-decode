"""Optional local comparison of light, burned-in subtitles in two aligned edits.

Sample at four points a second. Keep only text seen more than once, then
compare the word sequences across line breaks. The output is a listening
aid. It can miss words or mistake a picture for type.
"""

from __future__ import annotations

import csv
import math
import re
import subprocess
import tempfile
from bisect import bisect_right
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

HZ = 4


def band_limits(raw: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d{1,3}):(\d{1,3})", raw)
    if match:
        top, bottom = map(int, match.groups())
        if 0 <= top < bottom <= 100:
            return top, bottom
    raise ValueError("Give --caption-band TOP:BOTTOM as percentages down the picture, e.g. 45:65.")


def sample_frames(frames: list[float], start: float, count: int) -> list[int]:
    # Choose the same presentation timestamps as the HTML frame counter.
    return [max(0, bisect_right(frames, start + k / HZ + 1e-6) - 1) for k in range(count)]


def selected_frames(decoded: list[float], wanted: list[float]) -> list[int]:
    # showinfo reports six significant digits. Fail closed on index shifts
    # (e.g. leading negative video timestamps), never attach text to a guess.
    i = 0
    indexes = []
    for index, t in enumerate(wanted):
        if index == 0 or not math.isclose(t, wanted[index - 1], abs_tol=1e-7):
            if i >= len(decoded) or not math.isclose(decoded[i], t, rel_tol=6e-6, abs_tol=1e-6):
                raise ValueError("The caption frame timestamps differ from the player. Inspect the edit manually.")
            i += 1
        indexes.append(i - 1)
    if i != len(decoded):
        raise ValueError("Unexpected number of caption frames.")
    return indexes


def read_tsv(text: str) -> str:
    rows = csv.DictReader(text.splitlines(), delimiter="\t", quoting=csv.QUOTE_NONE)
    if not {"level", "conf", "text"}.issubset(rows.fieldnames or []):
        raise ValueError("Missing Tesseract OCR output.")
    return " ".join(r["text"] for r in rows if r["level"] == "5" and float(r["conf"]) >= 72 and r["text"])


def read_track(path: Path, frames: list[float], start: float, count: int, band: tuple[int, int]) -> list[str]:
    top, bottom = band
    indices = sample_frames(frames, start, count)
    results = []
    # Bounded batches keep temporary pictures and filter arguments small.
    for pos in range(0, count, 240):
        batch = indices[pos:pos + 240]
        select = "+".join(f"eq(n,{n})" for n in dict.fromkeys(batch))
        crop = f"crop=iw:ih*{bottom-top}/100:0:ih*{top}/100"
        filters = (f"select='{select}',showinfo,{crop},scale='min(iw,1080)':-1,"
                   "format=gray,lut=y='if(gt(val,185),0,255)'")
        with tempfile.TemporaryDirectory(prefix="caption-scan-") as tmp:
            run = subprocess.run([
                "ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-xerror", "-copyts",
                "-protocol_whitelist", "file", "-f", "mov", "-i", str(path.resolve()),
                "-map", "0:v:0", "-vf", filters, "-fps_mode", "passthrough", "-frames:v",
                str(len(set(batch))), str(Path(tmp) / "%04d.png"),
            ], capture_output=True, text=True, check=True, timeout=180)
            times = [float(t) for t in re.findall(r"\[Parsed_showinfo_[^\]]+\]\s+n:\s*\d+\s+pts:\s*-?\d+\s+pts_time:(\S+)", run.stderr)]
            lookup = selected_frames(times, [frames[n] for n in batch])
            readings = []
            for i in range(len(times)):
                picture = Path(tmp) / f"{i + 1:04d}.png"
                out = subprocess.run(["tesseract", str(picture), "stdout", "-l", "eng", "--psm", "6", "tsv"],
                                     capture_output=True, text=True, check=True, timeout=30)
                readings.append(read_tsv(out.stdout))
            results.extend(readings[i] for i in lookup)
    return results


@dataclass
class Word:
    label: str
    seen: set[int]

    @property
    def key(self):
        return self.label.casefold().replace("’", "'")


def _track(samples: list[str]) -> list[Word]:
    lines: list[tuple[list[str], set[int]]] = []
    previous = -1
    for i, line in enumerate(samples):
        words = re.findall(r"[\w]+(?:['’.-][\w]+)*", line)
        if not words:
            continue
        if lines and lines[-1][0] == words and i - previous <= 2:
            lines[-1][1].add(i)
        else:
            lines.append((words, {i}))
        previous = i
    return [Word(word, seen) for words, seen in lines if len(seen) >= 2 for word in words]


def _middle(positions: set[int]) -> float:
    return sorted(positions)[len(positions) // 2] / HZ


def compare_tracks(left: list[str], right: list[str]) -> list[dict]:
    a, b = _track(left), _track(right)
    matcher = SequenceMatcher(None, [w.key for w in a], [w.key for w in b], autojunk=False)
    edits = []
    for op, i, j, k, m in matcher.get_opcodes():
        if op == "equal":
            continue
        chunks = a[i:j], b[k:m]
        if "".join(w.key for w in chunks[0]) == "".join(w.key for w in chunks[1]):
            continue
        first, second = [set().union(*(word.seen for word in chunk)) for chunk in chunks]
        common = first & second
        edits.append({
            "words": [" ".join(w.label for w in chunk) for chunk in chunks],
            "position": _middle(common or first or second),
            "together": bool(common),
            "other": _middle(second) if first and second and not common else None,
        })
    return edits


def scan(paths, clips, points, band):
    count = math.ceil(min(c["duration"] - t for c, t in zip(clips, points)) * HZ)
    tracks = [read_track(path, c["frames"], t, count, band) for path, c, t in zip(paths, clips, points)]
    if not all(_track(track) for track in tracks):
        raise ValueError("No repeated readable text in one or both cuts. Check the band and light subtitle color.")
    return {"band": band, "points": points, "sample_count": count,
            "readable": [sum(bool(t) for t in track) for track in tracks], "edits": compare_tracks(*tracks)}
