"""ideas: turn the videos that crushed their account's normal numbers into idea cards for YOUR next briefs.

An idea card keeps the STRUCTURE of an outlier (how it opens, what format it is, the order of the jobs
its sentences do, how long it runs) and the numbers that prove it was an outlier. It deliberately
keeps no script to reuse: the opener is shown as a reference, and a brief that lists the card in
`inspired_by` is checked by the gate for copied wording (see originality.py).
"""
from __future__ import annotations

import json
from pathlib import Path

MIN_X = 3.0          # a video at least this many times its account's normal is an outlier
PER_ACCOUNT = 3      # at most this many cards from one account, so one big creator cannot fill the list
RANKS = ("velocity", "median")


def _score(r: dict, rank: str) -> float | None:
    """velocity: views per day against the same account's posts of similar age (falls back to the same-year
    median multiple when the account has too few dated posts); median: the same-year median multiple only."""
    if rank == "velocity" and r.get("xv") is not None:
        return r["xv"]
    return r.get("xm")


def idea_cards(data: dict, min_x: float = MIN_X, limit: int = 20, include_yours: bool = False,
               rank: str = "velocity", per_account: int = PER_ACCOUNT) -> list[dict]:
    """Outlier cards from a page.build() dict, biggest multiple first. Pure and deterministic."""
    if rank not in RANKS:
        raise ValueError(f"rank must be one of {RANKS}")
    ours = {a["handle"] for a in data["accounts"] if a["ours"]}
    cards = []
    for r in data["reels"]:
        score = _score(r, rank)
        if score is None or score < min_x or not r.get("script") or not r.get("labels"):
            continue
        if r["a"] in ours and not include_yours:
            continue
        dv = r["dv"] or {}
        cards.append({
            "shortcode": r["sc"], "account": r["a"], "url": r.get("url"), "views": r.get("views"), "x_median": r.get("xm"),
            "x_velocity": r.get("xv"), "views_per_day": r.get("vpd"), "age_days": r.get("age"), "score": score,
            "hook_formula": r["labels"].get("hook_formula"), "format": r["labels"].get("format"),
            "viewer_payoff": r["labels"].get("viewer_payoff"), "register": r["labels"].get("register"),
            "seconds": dv.get("seconds"), "role_seq": dv.get("role_seq"),
            "proof_in_first_three": dv.get("proof_in_first_three"), "opener": r["script"][0][2],
            "production": r.get("prod"),
        })
    cards.sort(key=lambda c: (-c["score"], c["shortcode"]))
    if per_account:
        seen: dict[str, int] = {}
        kept = []
        for c in cards:
            seen[c["account"]] = seen.get(c["account"], 0) + 1
            if seen[c["account"]] <= per_account:
                kept.append(c)
        cards = kept
    return cards[:limit]


def _production_lines(p: dict | None) -> list[str]:
    """How the outlier was made (rea-video), so the remake keeps its craft, not its footage."""
    if not p:
        return []
    from .production import describe
    out = [f"- how it was made: {describe(p)}"]
    if p.get("remake") and p.get("made_reliable"):
        out.append(f"- remake route: {p['remake']}")
    if p.get("package"):
        out.append(f"- shot-by-shot breakdown: `{p['package']}` (camera, lighting, caption styles, sound cues per shot)")
    return out


def _rank_line(c: dict) -> str:
    bits = []
    if c.get("x_velocity") is not None:
        bits.append(f"{c['x_velocity']}x the views per day of its account's posts of similar age "
                    f"({c['views_per_day']:,.0f}/day at {c['age_days']} days)")
    if c.get("x_median") is not None:
        bits.append(f"{c['x_median']}x its account's same-year median")
    return "; ".join(bits) or "unranked"


def cards_markdown(cards: list[dict], min_x: float, rank: str = "velocity") -> str:
    how = ("views per day against the same account's posts of similar age (velocity), so a fresh post that is "
           "taking off ranks beside an old hit" if rank == "velocity" else "their own account's median for the same year")
    out = ["# Idea cards", "",
           f"Videos at least {min_x:g}x {how}. The structure is the idea; "
           "the wording is not yours to reuse. Write the script for your own audience and voice, then list the "
           "card's shortcode under `inspired_by:` in the brief so the gate can check it is not a copy.", ""]
    if not cards:
        out += [f"No outliers at {min_x:g}x yet. Decode more videos (`fetch`, `transcribe`, `anatomy`) or lower `--min-x`.", ""]
    for i, c in enumerate(cards, 1):
        out += [f"## {i}. {c['score']}x: @{c['account']} ({c['views']} views)", "",
                f"- {c['url']}",
                f"- ranked on: {_rank_line(c)}",
                f"- opens with: **{c['hook_formula']}**; format **{c['format']}**; payoff **{c['viewer_payoff']}**; "
                f"register {c['register']}",
                f"- {c['seconds']} s; sentence jobs in order `{c['role_seq']}` "
                "(H hook, S setup, T story, P proof, M method, Y payoff, C cta)",
                f"- proof in the first three sentences: {'yes' if c['proof_in_first_three'] else 'no'}",
                *_production_lines(c.get("production")),
                f"- their opener (reference only, do not reuse): \"{c['opener']}\"",
                f"- start yours: `reeldecode gate new E___ \"<your title>\" --variable hook --stage <tofu|mofu|bofu> "
                f"--account <you> --lane <lane>` then add `inspired_by: [{c['shortcode']}]`", ""]
    return "\n".join(out)


def cmd_ideas(data: dict, out: Path, min_x: float, limit: int, include_yours: bool,
              rank: str = "velocity", per_account: int = PER_ACCOUNT) -> int:
    cards = idea_cards(data, min_x, limit, include_yours, rank, per_account)
    out.mkdir(parents=True, exist_ok=True)
    (out / "ideas.json").write_text(json.dumps(cards, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "ideas.md").write_text(cards_markdown(cards, min_x, rank), encoding="utf-8")
    print(f"[ideas] {len(cards)} outlier(s) at {min_x:g}x or more, ranked by {rank} -> {out}/ideas.md")
    return 0
