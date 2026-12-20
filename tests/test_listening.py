"""Audio edit cues are tied to the two original timelines, never a transcription."""
import json
import re

import numpy as np
import pytest

from reeldecode import review


def audio(seconds):
    return np.random.default_rng(1319).normal(scale=.08, size=round(seconds*4000))


def scan(a, b, points=(0, 0), lengths=None):
    from reeldecode.listening import scan as inspect
    clips = [{"duration": n} for n in lengths or (len(a)/4000, len(b)/4000)]
    return inspect([a, b], list(points), clips)


def test_opening_and_tail_are_outside_the_shared_interval():
    ref = audio(10)
    ours = ref[8200:-560]
    result = scan(ref, ours, (2.05, 0))
    assert result["edges"] == [
        {"kind": "opening", "source": 0, "start": 0, "end": 2.05},
        {"kind": "ending", "source": 0, "start": 9.86, "end": 10},
    ]
    assert result["changes"] == []
    assert [e["source"] for e in scan(ours, ref, (0, 2.05))["edges"]] == [1, 1]


def test_find_gap_and_replacement_despite_a_high_global_match():
    ref = audio(12)
    ours = ref[2400:].copy()
    ours[8000:9280] = 0
    ours[12000:13280] = audio(.32)
    assert review._alignment(ref, ours) == [.6, 0]
    result = scan(ref, ours, (.6, 0))
    assert result["changes"] == [
        {"kind": "ours_quieter", "start": 2., "end": 2.32},
        {"kind": "different", "start": 3., "end": 3.32},
    ]
    assert scan(ours, ref, (0, .6))["changes"][0]["kind"] == "reference_quieter"


def test_gain_background_and_single_short_click_do_not_create_edits():
    ref = audio(4)
    ours = ref * .3 + 1e-5
    ours[4000:4096] = 0
    ref[8000:] = 1e-6
    ours[8000:] = 0
    result = scan(ref, ours, lengths=[4, 4.021])
    assert result["changes"] == result["edges"] == []


def test_raw_audio_ends_early_but_pictures_do_not():
    ref = audio(5)
    result = scan(ref, ref[:-1600], lengths=[5, 5])
    assert result["edges"] == []
    assert result["changes"] == [{"kind": "ours_quieter", "start": 4.6, "end": 5}]


def test_no_match_claim_for_quiet_inputs_or_incomplete_windows():
    ref = np.zeros(8000)
    assert scan(ref, ref)["changes"] == []
    assert scan(ref, ref, lengths=[2, 2.02])["edges"] == []
    assert scan(audio(1), np.zeros(4000), lengths=[.076, .076])["changes"] == []


def test_never_advance_past_the_visible_movie():
    ref = audio(6)
    ours = ref.copy()
    ours[12000:] = 0
    assert scan(ref, ours, lengths=[3.01, 3.01])["changes"] == []


def test_diff_within_a_short_end_keeps_the_remainder():
    ref = audio(3.102)
    ours = ref.copy()
    ours[12000:] = 0
    result = scan(ref, ours)
    assert result["changes"] == [{"kind": "ours_quieter", "start": 3., "end": pytest.approx(3.102)}]


def test_render_packs_only_positions_for_automatic_alignment(tmp_path, monkeypatch):
    a, b = tmp_path / "one.mp4", tmp_path / "two.mp4"
    a.write_bytes(b"test1")
    b.write_bytes(b"test2")
    ref = audio(6)
    ours = ref[4000:].copy()
    ours[4000:4800] = 0
    monkeypatch.setattr(review, "_probe", lambda p, _scene: {
        "duration": 6 if p == a else 5, "audio": True, "frames": [0, 1, 2], "cuts": []})
    monkeypatch.setattr(review, "_waveform", lambda p: ref if p == a else ours)

    def load(auto):
        html = review._render([a, b], .3, None, auto, None)
        return json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', html).group(1))

    assert "listening" not in load(False)
    report = load(True)["listening"]
    assert set(report) == {"edges", "changes", "points"}
    assert report["points"] == [1, 0]
    assert report["changes"] == [{"kind": "ours_quieter", "start": 1, "end": 1.2}]
