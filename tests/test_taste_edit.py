import shutil
import subprocess

import pytest

from reeldecode import edit, jev, taste

SHOWINFO = "n:0 pts_time:0.4 x\nn:1 pts_time:0.5 y\nn:2 pts_time:2.1 z\nn:3 pts_time:4.0 w"


def test_parse_cuts_merges_flash_frames():
    assert taste.parse_cuts(SHOWINFO) == [0.4, 2.1, 4.0]


def test_pacing_and_shots():
    p = taste.pacing([2.0, 4.0], 6.0)
    assert p["shots"] == 3 and p["avg_shot"] == 2.0 and p["cuts_first_10s"] == 2
    assert p["opening_hold"] == 2.0 and p["longest"][1] == 2.0


def test_tastebook_cites_videos_and_admits_gaps():
    st = [{"name": "ref1", "url": "u", "pacing": taste.pacing([1.8, 3.6, 5.4], 7.2),
           "speech": taste.cuts_on_speech([1.8, 3.6, 5.4], [{"t": 1.9}, {"t": 5.3}])}]
    md = taste.build_tastebook(st)
    assert "Cut about every 1.8 s" in md and "ref1" in md and "0:01.8" in md
    assert "2 of 3 cuts" in md and "Not measured" in md
    with pytest.raises(ValueError):
        taste.build_tastebook([])


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_detect_cuts_on_a_real_clip(tmp_path):
    f = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=red:s=160x90:d=1:r=10",
                    "-f", "lavfi", "-i", "color=blue:s=160x90:d=1:r=10", "-f", "lavfi", "-i", "color=green:s=160x90:d=1:r=10",
                    "-filter_complex", "[0][1][2]concat=n=3", "-y", str(f)], check=True)
    cuts = taste.detect_cuts(f)
    assert len(cuts) == 2 and abs(cuts[0] - 1.0) < 0.2 and abs(cuts[1] - 2.0) < 0.2
    assert abs(taste.duration_of(f) - 3.0) < 0.2


def _fake(lines, verdicts):
    """Answers each call by the line it asks about: make_plan calls from a thread pool, so call order
    is not line order (it differs on Python 3.13). Repeated lines take their answers in order."""
    queue: dict[str, list] = {}
    for ln, v in zip(lines, verdicts):
        queue.setdefault(ln, []).append(v)

    def call(payload, key):
        v, w, r = queue[payload["state"]["line"]].pop(0)
        return {"answers": {"verdict": {"choice": v}, "where": {"choice": w}, "reason": {"choice": r}}}
    return call


def test_plan_applies_in_order():
    lines = ["Hook line.", "Throat clearing.", "Takeaway buried.", "Ask."]
    plan = edit.make_plan(lines, "k", _fake(lines, [("keep", "stay", "does_its_job"), ("delete", "stay", "weak"),
                                              ("move", "after_hook", "buries_the_point"),
                                              ("keep", "stay", "does_its_job")]))
    assert [p["n"] for p in edit.apply_order(plan)] == [1, 3, 4]
    assert "deleted 1" in edit.change_list(plan)


def test_move_that_goes_nowhere_is_a_keep_and_stay_is_forced_for_keep():
    plan = edit.make_plan(["a"], "k", _fake(["a"], [("move", "stay", "weak")]))
    assert plan[0]["verdict"] == "keep"
    plan = edit.make_plan(["a"], "k", _fake(["a"], [("keep", "end", "does_its_job")]))
    assert plan[0]["where"] == "stay"


def test_missing_answer_fails_closed():
    with pytest.raises(jev.JevError):
        edit.make_plan(["a"], "k", lambda p, k: {"answers": {"verdict": {"choice": "keep"}}})


def test_repeated_line_keeps_its_first_copy_and_odd_keeps_are_flagged():
    lines = ["Same idea.", "Um, so.", "Same idea."]
    plan = edit.make_plan(lines, "k",
                          _fake(lines, [("delete", "stay", "repeats"), ("keep", "stay", "weak"),
                                 ("delete", "stay", "repeats")]))
    assert [p["verdict"] for p in plan] == ["keep", "keep", "delete"]
    assert plan[1]["flag"] and "Check by hand" in edit.change_list(plan)


# ------------------------------------------------ cuts per 10 s, words per minute, --ours (pacing gaps, beat tiles)
def _ref(name, cuts, dur, wpm_words=None):
    st = {"name": name, "url": "", "pacing": taste.pacing(cuts, dur)}
    if wpm_words is not None:
        sents = [{"t": 0.0, "words": wpm_words}]
        st["speech"] = {**taste.cuts_on_speech(cuts, sents), **taste.speech_rate(sents, dur)}
    return st


def test_pacing_reports_cuts_per_10s_like_visual():
    assert taste.pacing([2.0, 4.0], 6.0)["cuts_per_10s"] == 3.33
    assert taste.pacing([], 30.0)["cuts_per_10s"] == 0.0


def test_speech_rate_is_words_over_full_duration():
    sents = [{"t": 0.0, "words": 10}, {"t": 3.0, "words": 20}]
    assert taste.speech_rate(sents, 60.0) == {"words": 30, "wpm": 30.0}
    assert taste.speech_rate(sents, 0.0) == {"words": 30, "wpm": None}


def test_tastebook_states_cut_rate_and_wpm_and_says_when_wpm_is_missing():
    md = taste.build_tastebook([_ref("ref1", [2.0, 4.0, 6.0], 10.0, wpm_words=30)])
    assert "3.0 cuts per 10 s" in md and "180.0 words per minute" in md
    assert "- cuts per 10 s: 3.0; words per minute: 180.0" in md
    md = taste.build_tastebook([_ref("ref1", [2.0, 4.0, 6.0], 10.0)])
    assert "words per minute: not measured" in md and "180.0" not in md


def test_pacing_gaps_name_each_gap_and_skip_what_was_not_measured():
    refs = [_ref("ref1", [2.0, 4.0, 6.0, 8.0], 10.0, wpm_words=30), _ref("ref2", [2.0, 4.0, 6.0, 8.0], 10.0, wpm_words=30)]
    ours = _ref("ours", [6.0], 10.0)                       # one cut, no transcript
    rows = {r["metric"]: r for r in taste.pacing_gaps(refs, ours)}
    assert rows["cuts per 10 s"]["ref"] == 4.0 and rows["cuts per 10 s"]["ours"] == 1.0 and rows["cuts per 10 s"]["gap"]
    assert rows["opening hold (s)"]["ours"] == 6.0 and rows["opening hold (s)"]["gap"]
    assert rows["words per minute"]["ours"] is None and not rows["words per minute"]["gap"]
    assert not rows["longest shot (s)"]["gap"] or rows["longest shot (s)"]["ours"] > rows["longest shot (s)"]["ref"]
    tight = {r["metric"]: r for r in taste.pacing_gaps([_ref("ref1", [8.0], 20.0)], _ref("ours", [2.0, 4.0, 6.0, 8.0, 10.0], 12.0))}
    assert tight["longest shot (s)"]["ours"] < tight["longest shot (s)"]["ref"] and not tight["longest shot (s)"]["gap"]
    assert "not measured" in rows["words per minute"]["note"]
    same = {r["metric"]: r for r in taste.pacing_gaps(refs, _ref("ours", [2.0, 4.0, 6.0, 8.0], 10.0, wpm_words=30))}
    assert not any(r["gap"] for r in same.values())


def test_no_cut_in_our_render_is_said_not_reported_as_a_shot_length():
    refs = [_ref("ref1", [2.0, 4.0], 6.0)]
    rows = {r["metric"]: r for r in taste.pacing_gaps(refs, _ref("ours", [], 6.0))}
    assert rows["average shot (s)"]["ours"] is None and "no cut detected" in rows["average shot (s)"]["note"]
    assert rows["cuts per 10 s"]["ours"] == 0.0 and rows["cuts per 10 s"]["gap"]


def test_beat_times_opening_by_second_then_by_share_of_length():
    beats = taste.beat_times(40.0, 20.0)
    assert [b[0] for b in beats][:4] == ["0:00.0", "0:01.0", "0:02.0", "0:03.0"]
    assert beats[4][1:] == (10.0, 5.0) and beats[-1][1:] == (38.0, 19.0)
    short = taste.beat_times(2.0, 1.5)
    assert all(r <= 2.0 - 0.05 + 1e-9 and o <= 1.5 - 0.05 + 1e-9 for _, r, o in short)


def test_ours_section_is_added_without_touching_the_reference_rules():
    refs = [_ref("ref1", [2.0, 4.0, 6.0, 8.0], 10.0, wpm_words=30)]
    plain = taste.build_tastebook(refs)
    ours = _ref("ours", [6.0], 10.0, wpm_words=10)
    beats = taste.beat_times(10.0, 10.0)
    md = taste.build_tastebook(refs, ours=ours, gaps=taste.pacing_gaps(refs, ours), tile="taste-work/beats.jpg",
                               tiled_against="ref1", beats=beats)
    rules = lambda m: m.split("## Pacing rules")[1].split("## Not measured")[0]
    assert rules(md) == rules(plain)
    assert "## Our cut against the references" in md and "taste-work/beats.jpg" in md and "ref1" in md
    assert "| cuts per 10 s | 4.0 | 1.0 |" in md and "| 0:03.0 |" in md
    assert "### ours" not in plain


def test_cli_taste_has_ours_flag(capsys):
    from reeldecode import cli
    with pytest.raises(SystemExit):
        cli.main(["taste", "--help"])
    assert "--ours" in capsys.readouterr().out


def _clip(path, colors, dur=1):
    ins = []
    for c in colors:
        ins += ["-f", "lavfi", "-i", f"color={c}:s=180x320:d={dur}:r=10"]
    n = len(colors)
    subprocess.run(["ffmpeg", "-loglevel", "error", *ins, "-filter_complex", "".join(f"[{i}]" for i in range(n)) +
                    f"concat=n={n}", "-y", str(path)], check=True)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_tile_beats_puts_reference_row_over_our_row(tmp_path):
    ref, ours = tmp_path / "r.mp4", tmp_path / "o.mp4"
    _clip(ref, ["red", "blue", "green", "white"])
    _clip(ours, ["black", "yellow", "gray", "purple"])
    beats = taste.beat_times(taste.duration_of(ref), taste.duration_of(ours))
    out = taste.tile_beats(ref, ours, beats, tmp_path / "beats.jpg")
    assert out.exists()
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0", str(out)], capture_output=True, text=True, check=True)
    w, h = (int(x) for x in r.stdout.strip().split(","))
    assert (w, h) == (taste.TILE_W * len(beats), taste.TILE_H * 2)


def test_gap_notes_describe_ours_and_low_cut_rates_carry_a_scene_caveat():
    refs = [_ref("ref1", [14.2, 16.2], 51.5)]                 # 0.39 cuts per 10 s: a split-screen read at scene 0.3
    ours = _ref("ours", [5.1, 17.8, 32.7], 38.9)
    rows = {r["metric"]: r for r in taste.pacing_gaps(refs, ours)}
    assert "ours cuts more often" in rows["cuts per 10 s"]["note"]
    assert "ours leaves the opening shot sooner" in rows["opening hold (s)"]["note"]
    md = taste.build_tastebook(refs, ours={**ours, "scene": 0.3}, gaps=list(rows.values()))
    assert "under 1 cut per 10 s" in md and "--scene" in md and "ref1" in md
    fast = [_ref("ref1", [2.0, 4.0, 6.0, 8.0], 10.0)]
    assert "under 1 cut per 10 s" not in taste.build_tastebook(fast, ours=_ref("ours", [2.0, 4.0, 6.0, 8.0], 10.0))


def test_cli_taste_has_scene_flag(capsys):
    from reeldecode import cli
    with pytest.raises(SystemExit):
        cli.main(["taste", "--help"])
    assert "--scene" in capsys.readouterr().out
