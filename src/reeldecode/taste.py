"""taste: turn 3-5 videos you want to edit like into a taste book (tastebook.md).

For each reference video: download it (yt-dlp), find every cut (ffmpeg scene detection), save a
frame just before and just after each cut, and (if Whisper is installed) transcribe with word
timestamps. Pacing is computed in code. The taste book states each rule with the video and the
timestamps it came from, so an editor or an agent driving an editing tool can follow it and a human
can check it.

Measured here: shot length, cuts per 10 s, cuts in the opening, longest hold, where the cuts fall
against the spoken words, and words per minute (words over the full length). NOT measured (frames are saved so you or a vision model can judge them): zooms,
captions, b-roll, sound effects. The taste book says so instead of inventing rules for them.

`--ours OURS.mp4` measures your own render the same way, tiles its frames under the reference's at matching
beats, and lists the pacing gaps (shot length, opening hold, cuts per 10 s, words per minute). Your render never
enters the reference medians.
"""
from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import sys
from pathlib import Path

SCENE = 0.3          # ffmpeg scene-change score above which a frame counts as a cut
MIN_SHOT = 0.25      # two cuts closer than this are one cut (flash frames, dissolves)
MAX_FRAMES = 40      # before/after frame pairs saved per video
GAP = 0.2            # --ours: a measure more than 20% off the reference median is a gap
TILE_W, TILE_H = 216, 384   # one beat frame in the --ours sheet (9:16)
OPENING_BEATS = (0.0, 1.0, 2.0, 3.0)        # seconds by the clock: where the opening hold shows
SHARE_BEATS = (0.25, 0.5, 0.75, 0.95)       # then shares of each video's own length
PTS = re.compile(r"pts_time:([0-9.]+)")


# ----------------------------------------------------------------- pure functions
def parse_cuts(showinfo_stderr: str, min_shot: float = MIN_SHOT) -> list[float]:
    cuts: list[float] = []
    for t in (float(m) for m in PTS.findall(showinfo_stderr)):
        if t > 0 and (not cuts or t - cuts[-1] >= min_shot):
            cuts.append(round(t, 2))
    return cuts


def shots(cuts: list[float], duration: float) -> list[tuple[float, float]]:
    edges = [0.0] + [c for c in cuts if 0 < c < duration] + [duration]
    return [(a, round(b - a, 2)) for a, b in zip(edges, edges[1:]) if b - a > 0]


def pacing(cuts: list[float], duration: float) -> dict:
    sh = shots(cuts, duration)
    lens = [length for _, length in sh]
    return {
        "duration": round(duration, 2), "cuts": len(cuts), "shots": len(sh),
        "avg_shot": round(duration / max(len(sh), 1), 2),
        "median_shot": round(statistics.median(lens), 2) if lens else 0.0,
        "cuts_per_10s": round(len(cuts) / duration * 10, 2) if duration else 0.0,
        "cuts_first_10s": sum(1 for c in cuts if c <= 10),
        "opening_hold": sh[0][1] if sh else duration,
        "longest": max(sh, key=lambda s: s[1]) if sh else (0.0, duration),
        "shortest": min(sh, key=lambda s: s[1]) if sh else (0.0, duration),
        "cut_times": cuts,
    }


def cuts_on_speech(cuts: list[float], sentences: list[dict], slack: float = 0.35) -> dict:
    """How many cuts land within `slack` seconds of a sentence start (a cut on the new thought)."""
    starts = [s["t"] for s in sentences]
    on = [c for c in cuts if any(abs(c - t) <= slack for t in starts)]
    return {"cuts": len(cuts), "on_sentence_start": len(on), "times": on[:6]}


def speech_rate(sentences: list[dict], duration: float) -> dict:
    """Words per minute over the full length of the video (pauses and silent ends count, as a viewer hears it)."""
    words = sum(int(s.get("words") or 0) for s in sentences)
    return {"words": words, "wpm": round(words / duration * 60, 1) if duration else None}


def _wpm(st: dict) -> float | None:
    return (st.get("speech") or {}).get("wpm")


def _fmt(v) -> str:
    return "not measured" if v is None else f"{v}"


def _ts(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def _med(vals: list[float]) -> float:
    return round(statistics.median(vals), 2) if vals else 0.0


def _video_log(s: dict) -> list[str]:
    x = s["pacing"]
    return [f"### {s['name']}", s.get("url", ""), "",
            f"- {x['duration']} s, {x['shots']} shots, average {x['avg_shot']} s, median {x['median_shot']} s",
            f"- cuts per 10 s: {x['cuts_per_10s']}; words per minute: {_fmt(_wpm(s))}",
            f"- cuts in first 10 s: {x['cuts_first_10s']}; opening hold {x['opening_hold']} s",
            f"- longest shot {x['longest'][1]} s at {_ts(x['longest'][0])}; "
            f"shortest {x['shortest'][1]} s at {_ts(x['shortest'][0])}",
            "- cuts at: " + (", ".join(_ts(c) for c in x["cut_times"]) or "none"), ""]


NO_CUT = ("no cut detected (one continuous shot, or cuts softer than the scene threshold); "
          "check the frames by eye")
_SHOT = {"average shot (s)": lambda x: x["avg_shot"], "opening hold (s)": lambda x: x["opening_hold"],
         "longest shot (s)": lambda x: x["longest"][1]}
_ADVICE = {"average shot (s)": ("ours holds shots longer", "ours cuts sooner"),   # (ours higher, ours lower)
           "opening hold (s)": ("ours holds the opening shot longer", "ours leaves the opening shot sooner"),
           "longest shot (s)": ("ours has a longer shot", ""),
           "cuts per 10 s": ("ours cuts more often", "ours cuts less often"),
           "words per minute": ("ours speaks faster", "ours speaks slower")}
LOW_RATE = 1.0       # cuts per 10 s under which a scene-threshold read is likely missing changes inside the frame


def pacing_gaps(refs: list[dict], ours: dict) -> list[dict]:
    """One row per measure: reference median, ours, gap (more than GAP off), and a note. Pure.

    A measure missing on either side is never a gap and never a zero: it is said in the note."""
    rows = []
    cut_refs = [s["pacing"] for s in refs if s["pacing"]["cuts"]]
    for metric, get in _SHOT.items():
        ref = _med([get(x) for x in cut_refs]) if cut_refs else None
        o = get(ours["pacing"]) if ours["pacing"]["cuts"] else None
        note = "" if o is not None else "ours: " + NO_CUT
        if ref is None:
            note = (note + "; " if note else "") + "references: " + NO_CUT
        rows.append({"metric": metric, "ref": ref, "ours": o, "note": note})
    rows.append({"metric": "cuts per 10 s", "ref": _med([s["pacing"]["cuts_per_10s"] for s in refs]),
                 "ours": ours["pacing"]["cuts_per_10s"], "note": ""})
    ref_w = [w for w in (_wpm(s) for s in refs) if w is not None]
    o_w = _wpm(ours)
    note = "; ".join(n for n, miss in (("ours not measured (no transcript)", o_w is None),
                                       ("references not measured (no transcript)", not ref_w)) if miss)
    rows.append({"metric": "words per minute", "ref": _med(ref_w) if ref_w else None, "ours": o_w, "note": note})
    for r in rows:
        ref, o = r["ref"], r["ours"]
        r["gap"] = ref is not None and o is not None and abs(o - ref) > GAP * max(ref, 0.01)
        if r["metric"] == "longest shot (s)" and r["gap"] and o < ref:
            r["gap"], r["note"] = False, "shorter than the references' longest: within the rule"   # a ceiling, not a target
        if r["gap"]:
            higher, lower = _ADVICE[r["metric"]]
            pct = round(100 * (o - ref) / ref) if ref else None
            r["note"] = (higher if o > ref else lower) + (f" ({'+' if o > ref else ''}{pct}%)" if pct is not None else "")
    return rows


def beat_times(ref_dur: float, ours_dur: float) -> list[tuple[str, float, float]]:
    """Matching beats: 0, 1, 2 and 3 s by the clock (the opening), then 25/50/75/95% of each video's own length.
    Each time is kept 0.05 s inside its video. Returns (label, reference time, our time)."""
    clamp = lambda t, d: round(max(0.0, min(t, d - 0.05)), 2)
    beats = [(_ts(t), clamp(t, ref_dur), clamp(t, ours_dur)) for t in OPENING_BEATS]
    beats += [(f"{round(f * 100)}%", clamp(f * ref_dur, ref_dur), clamp(f * ours_dur, ours_dur)) for f in SHARE_BEATS]
    return beats


def _ours_section(refs: list[dict], ours: dict, gaps: list[dict], tile: str | None, tiled_against: str | None,
                  beats: list[tuple[str, float, float]] | None) -> list[str]:
    scene = ours.get("scene", SCENE)
    lines = ["## Our cut against the references", "",
             f"Our render ({ours.get('url') or ours['name']}) measured the same way as the references: same scene "
             f"threshold ({scene}), same transcript. It is not part of the rules above. A measure more than "
             f"{round(GAP * 100)}% off the reference median is a gap.", ""]
    low = [s["name"] for s in [*refs, ours] if s["pacing"]["cuts_per_10s"] < LOW_RATE]
    if low:
        lines += [f"Read the shot rows with care: {', '.join(low)} measured under 1 cut per 10 s at scene {scene}. "
                  "In split-screen or layered formats a change inside one panel (a new card under a static webcam) "
                  "moves too little of the frame to count as a cut. Check the beat sheet, and rerun with a lower "
                  "--scene (0.1 to 0.2) before trusting average shot, opening hold or cuts per 10 s.", ""]
    lines += [
             "| measure | references (median) | ours | gap |", "|---|---|---|---|"]
    lines += [f"| {r['metric']} | {_fmt(r['ref'])} | {_fmt(r['ours'])} | {'GAP: ' if r['gap'] else ''}{r['note']} |"
              for r in gaps]
    hit = [r for r in gaps if r["gap"]]
    lines += ["", "Pacing gaps to close: " + ("; ".join(f"{r['metric']} ({r['note']})" for r in hit) if hit
                                              else f"none over {round(GAP * 100)}%.") + ""]
    if beats:
        lines += ["", "### Frames at matching beats", "",
                  f"Top row: {tiled_against} (the reference closest to ours in length). Bottom row: ours. Beats: "
                  "0, 1, 2 and 3 s by the clock, then 25%, 50%, 75% and 95% of each video's own length, left to right.",
                  "", "| beat | reference | ours |", "|---|---|---|"]
        lines += [f"| {lab} | {_ts(r)} | {_ts(o)} |" for lab, r, o in beats]
        if tile:
            lines += ["", f"![our frames under the reference's]({tile})"]
    return lines + ["", *_video_log(ours)]


def build_tastebook(stats: list[dict], ours: dict | None = None, gaps: list[dict] | None = None,
                    tile: str | None = None, tiled_against: str | None = None,
                    beats: list[tuple[str, float, float]] | None = None) -> str:
    """tastebook.md from per-video stats: {"name","url","pacing","speech"?}. Pure and deterministic.

    `ours` (with `gaps` from pacing_gaps) adds a section after the rules; the rules come from `stats` only."""
    if not stats:
        raise ValueError("no videos")
    p = [s["pacing"] for s in stats]
    asl = _med([x["avg_shot"] for x in p])
    first10 = _med([float(x["cuts_first_10s"]) for x in p])
    hold = _med([x["opening_hold"] for x in p])
    lines = ["# Taste book", "",
             f"Built from {len(stats)} reference video(s). Every number below was measured in code from the "
             "videos listed at the end; each rule cites a video and timestamps you can check.", "",
             "## Pacing rules", ""]
    ex = min(stats, key=lambda s: abs(s["pacing"]["avg_shot"] - asl))
    cuts = ex["pacing"]["cut_times"][:5]
    rate = _med([x["cuts_per_10s"] for x in p])
    rules = [f"**Cut about every {asl} s** (median average shot length across the references; "
             f"range {min(x['avg_shot'] for x in p)}-{max(x['avg_shot'] for x in p)} s). "
             f"Example, {ex['name']}: cuts at " + ", ".join(_ts(c) for c in cuts) + ".",
             f"**{rate} cuts per 10 s** (median; range {min(x['cuts_per_10s'] for x in p)}-"
             f"{max(x['cuts_per_10s'] for x in p)}).",
             f"**{int(first10) if first10 == int(first10) else first10} cuts in the first 10 seconds** (median).",
             f"**Hold the opening shot about {hold} s** before the first cut (median)."]
    long_ex = max(stats, key=lambda s: s["pacing"]["longest"][1])
    lt, ll = long_ex["pacing"]["longest"]
    rules.append(f"**No shot longer than {ll} s.** The longest in the references is {ll} s at "
                 f"{_ts(lt)} in {long_ex['name']}.")
    wp = [(s["name"], _wpm(s)) for s in stats if _wpm(s) is not None]
    if wp:
        rules.append(f"**Speak about {_med([w for _, w in wp])} words per minute** (median of {len(wp)} video(s) "
                     f"with a transcript; words over the full length; range {min(w for _, w in wp)}-"
                     f"{max(w for _, w in wp)}).")
    else:
        rules.append("**Words per minute: not measured** (no transcript; install Whisper to measure it).")
    sp = [(s["name"], s["speech"]) for s in stats if s.get("speech") and s["speech"]["cuts"]]
    if sp:
        on = sum(x["on_sentence_start"] for _, x in sp)
        tot = sum(x["cuts"] for _, x in sp)
        best_name, best = max(sp, key=lambda t: t[1]["on_sentence_start"])
        rules.append(f"**Put cuts on the new thought.** {on} of {tot} cuts ({round(100 * on / tot)}%) land within "
                     f"0.35 s of a sentence start. Example, {best_name}: " +
                     ", ".join(_ts(t) for t in best["times"]) + ".")
    lines += [f"{i}. {r}" for i, r in enumerate(rules, 1)]
    lines += ["", "## Not measured (judge from the saved frames)", "",
              "Zooms, on-screen captions, b-roll and sound effects are not detected automatically. The frames "
              "before and after every cut are saved under `frames/<video>/`. Add rules for them here after "
              "looking, with a timestamp from the video for each one, for example "
              "`zoom on the punchline: <video> 0:23.4`. An unverified rule is worse than none.", "",
              ""]
    if ours is not None:
        lines += _ours_section(stats, ours, gaps if gaps is not None else pacing_gaps(stats, ours), tile, tiled_against,
                               beats)
        lines.append("")
    lines += ["## Per-video log", ""]
    for s in stats:
        lines += _video_log(s)
    return "\n".join(lines).rstrip() + "\n"


# ----------------------------------------------------------------- tools (ffmpeg, yt-dlp, whisper)
def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def duration_of(path: Path) -> float:
    r = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    try:
        return float(r.stdout.strip())
    except ValueError as exc:
        raise RuntimeError(f"ffprobe could not read {path}: {r.stderr[:160]}") from exc


def detect_cuts(path: Path, scene: float = SCENE) -> list[float]:
    r = _run(["ffmpeg", "-hide_banner", "-i", str(path), "-vf", f"select='gt(scene,{scene})',showinfo",
              "-an", "-f", "null", "-"])
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg scene detection failed: {r.stderr[-200:]}")
    return parse_cuts(r.stderr)


def save_frames(path: Path, cuts: list[float], out: Path, pad: float = 0.15) -> int:
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for c in cuts[:MAX_FRAMES]:
        for tag, t in (("before", max(c - pad, 0)), ("after", c + pad)):
            r = _run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(path),
                      "-frames:v", "1", "-vf", "scale=360:-2", str(out / f"{c:07.2f}_{tag}.jpg")])
            n += r.returncode == 0
    return n


def tile_beats(ref: Path, ours: Path, beats: list[tuple[str, float, float]], out: Path) -> Path:
    """One sheet: the reference's frame at each beat on the top row, ours under it. ffmpeg only, no labels baked in
    (the taste book lists each beat's times)."""
    if len(beats) < 2:
        raise ValueError("need at least two beats to tile")
    out.parent.mkdir(parents=True, exist_ok=True)
    ins: list[str] = []
    for _, r, _o in beats:
        ins += ["-ss", f"{r:.2f}", "-i", str(ref)]
    for _, _r, o in beats:
        ins += ["-ss", f"{o:.2f}", "-i", str(ours)]
    n = len(beats)
    fit = (f"scale={TILE_W}:{TILE_H}:force_original_aspect_ratio=decrease,"
           f"pad={TILE_W}:{TILE_H}:(ow-iw)/2:(oh-ih)/2,setsar=1,trim=end_frame=1")
    parts = [f"[{i}:v]{fit}[v{i}]" for i in range(2 * n)]
    parts.append("".join(f"[v{i}]" for i in range(n)) + f"hstack=inputs={n}[top]")
    parts.append("".join(f"[v{i}]" for i in range(n, 2 * n)) + f"hstack=inputs={n}[bot]")
    parts.append("[top][bot]vstack=inputs=2[out]")
    r = _run(["ffmpeg", "-y", "-loglevel", "error", *ins, "-filter_complex", ";".join(parts), "-map", "[out]",
              "-frames:v", "1", "-q:v", "3", str(out)])
    if r.returncode != 0 or not out.exists():
        raise RuntimeError(f"ffmpeg could not tile the beat frames: {r.stderr[-300:]}")
    return out


def download(url: str, folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    r = _run(["yt-dlp", "-q", "--no-warnings", "-f", "best[ext=mp4]/best", "-o", str(folder / f"{name}.%(ext)s"), url])
    got = [f for f in folder.glob(f"{name}.*") if f.suffix not in (".part", ".ytdl")]
    if r.returncode != 0 or not got:
        raise RuntimeError(f"yt-dlp could not download {url}: {r.stderr[-200:]}")
    return got[0]


def transcribe_sentences(path: Path, model_name: str = "small.en") -> list[dict] | None:
    try:
        import whisper
    except ImportError:
        print("[taste] openai-whisper not installed: skipping cuts-vs-speech (pip install 'reel-decode[transcribe]')",
              file=sys.stderr)
        return None
    from .decode import sentences_from_words
    res = whisper.load_model(model_name).transcribe(str(path), language="en", word_timestamps=True, fp16=False)
    words = [w for s in res.get("segments") or [] for w in s.get("words") or []]
    return sentences_from_words(words)


def measure(path: Path, name: str, url: str, work: Path, model_name: str, scene: float = SCENE) -> dict:
    dur = duration_of(path)
    cuts = detect_cuts(path, scene)
    n = save_frames(path, cuts, work / "frames" / name)
    sents = transcribe_sentences(path, model_name)
    st = {"name": name, "url": url, "scene": scene, "pacing": pacing(cuts, dur)}
    if sents:
        st["speech"] = {**cuts_on_speech(cuts, sents), **speech_rate(sents, dur)}
    wpm = (st.get("speech") or {}).get("wpm")
    print(f"[taste] {name}: {dur:.1f}s, {len(cuts)} cuts ({st['pacing']['cuts_per_10s']} per 10 s), "
          f"{_fmt(wpm)} words/min, {n} frames", flush=True)
    return st


def cmd_taste(urls: list[str], out: Path, work: Path, model_name: str = "small.en", ours: str | None = None,
              scene: float = SCENE) -> int:
    if not 1 <= len(urls) <= 8:
        print("[taste] give 3 to 5 reference videos (1 to 8 accepted)", file=sys.stderr)
        return 2
    if ours and "://" not in ours and not Path(ours).exists():
        print(f"[taste] --ours: no such file {ours}", file=sys.stderr)
        return 2
    work.mkdir(parents=True, exist_ok=True)
    stats, paths = [], []
    for i, src in enumerate(urls, 1):
        name = f"ref{i}"
        path = Path(src) if Path(src).exists() else download(src, work / "video", name)
        stats.append(measure(path, name, src if "://" in src else "", work, model_name, scene))
        paths.append(path)
    extra: dict = {}
    if ours:
        opath = Path(ours) if Path(ours).exists() else download(ours, work / "video", "ours")
        ost = measure(opath, "ours", ours if "://" in ours else opath.name, work, model_name, scene)
        gaps = pacing_gaps(stats, ost)
        k = min(range(len(stats)), key=lambda j: abs(stats[j]["pacing"]["duration"] - ost["pacing"]["duration"]))
        beats = beat_times(stats[k]["pacing"]["duration"], ost["pacing"]["duration"])
        sheet = tile_beats(paths[k], opath, beats, work / "beats-ours.jpg")
        rel = os.path.relpath(sheet.resolve(), out.resolve().parent)
        extra = {"ours": ost, "gaps": gaps, "tile": rel, "tiled_against": stats[k]["name"], "beats": beats}
        (work / "ours-stats.json").write_text(json.dumps({"ours": ost, "gaps": gaps, "tiled_against": stats[k]["name"],
                                                          "beats": beats}, indent=1), encoding="utf-8")
        for r in gaps:
            print(f"[taste] {r['metric']}: references {_fmt(r['ref'])}, ours {_fmt(r['ours'])}"
                  f"{'  GAP ' if r['gap'] else '  '}{r['note']}".rstrip())
        print(f"[taste] beat sheet (top {stats[k]['name']}, bottom ours): {sheet}")
    out.write_text(build_tastebook(stats, **extra), encoding="utf-8")
    (work / "taste-stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(f"[taste] wrote {out}")
    return 0
