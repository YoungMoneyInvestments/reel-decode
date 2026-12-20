"""A local caption read suggests places to listen. Never correct a user's video."""

import json
import re

import pytest

from reeldecode import cli, review


def test_reflow_does_not_invent_an_edit():
    from reeldecode.captions import compare_tracks

    first = ["Send it", "Send it", "to a friend", "to a friend", "this fall", "this fall"]
    second = ["Send", "Send", "it to a", "it to a", "friend this fall", "friend this fall"]
    assert compare_tracks(first, second) == []


def test_changes_keep_spelling_and_jump_to_a_shared_sample():
    from reeldecode.captions import compare_tracks

    first = ["Ask me", "Ask me", "about the stain", "about the stain", "this fall", "this fall", "this fall"]
    second = ["Ask me about", "Ask me about", "the train", "the train", "the train", "this fall", "this fall"]
    edits = compare_tracks(first, second)
    assert len(edits) == 1
    assert edits[0]["words"] == ["stain", "train"]
    assert edits[0]["position"] in (.5, .75)


def test_ignore_single_sample_and_joined_words_but_keep_numbers():
    from reeldecode.captions import compare_tracks

    assert compare_tracks(["ice cream", "ice cream", "noise"], ["icecream", "icecream", ""]) == []
    assert compare_tracks(["Ask 25", "Ask 25"], ["Ask 52", "Ask 52"])[0]["words"] == ["25", "52"]


def test_unmatched_text_and_non_overlapping_words_never_claim_a_shared_frame():
    from reeldecode.captions import compare_tracks

    edits = compare_tracks(["Find", "Find", "the train", "the train"], ["Take", "Take", "Take", "Take"])
    assert edits[0]["words"] == ["Find the train", "Take"]
    delayed = compare_tracks(["red", "red", "", ""], ["", "", "blue", "blue"])
    assert delayed[0]["together"] is False
    missing = compare_tracks(["Last word", "Last word"], ["Last", "Last"])
    assert missing[0]["words"] == ["word", ""]
    assert missing[0]["together"] is False


def test_mid_sentence_ocr_blanks_cannot_create_repeated_words():
    from reeldecode.captions import compare_tracks

    assert compare_tracks(["Go now", "Go now", "", "Go now", "Go now"], ["Go now"] * 5) == []


@pytest.mark.parametrize("raw", ["-1:20", "25:25", "99:101", "12:9", "55", "1.5:20", "20:30:50", "20:30;foo"])
def test_invalid_percentages_are_rejected(raw):
    from reeldecode.captions import band_limits

    with pytest.raises(ValueError, match="caption-band"):
        band_limits(raw)


def test_review_needs_explicit_alignment_and_a_real_read(tmp_path, monkeypatch, capsys):
    from reeldecode import captions

    monkeypatch.setattr(review, "_probe", lambda *_: {"duration": 1, "audio": False, "frames": [0, .1, .3, .6, .9], "cuts": []})
    ref = tmp_path / "first.mp4"
    ours = tmp_path / "second.mp4"
    target = tmp_path / "look.html"
    ref.write_bytes(b"ref")
    ours.write_bytes(b"ours")
    args = ["taste", str(ref), "--ours", str(ours), "--caption-band", "30:60"]
    assert cli.main(args) == 2
    assert "--review" in capsys.readouterr().err
    args.extend(["--review", str(target)])
    assert cli.main(args) == 2
    assert "--ref-in" in capsys.readouterr().err
    assert not target.exists()
    monkeypatch.setattr(captions, "read_track", lambda *args: [""] * 4)
    args.extend(["--ref-in", "0"])
    assert cli.main(args) == 2
    assert "readable" in capsys.readouterr().err
    assert not target.exists()
    monkeypatch.setattr(captions, "read_track", lambda path, *_: ["ten"] * 4 if path == ref else ["two"] * 4)
    assert cli.main(args) == 0
    doc = target.read_text()
    data = json.loads(re.search(r'id="data">(.*?)</script>', doc, re.DOTALL)[1])
    assert data["caption_scan"]["edits"][0]["words"] == ["ten", "two"]
    assert data["caption_scan"]["readable"] == [4, 4]
    assert data["caption_scan"]["points"] == [0, 0]


def test_skip_replaced_source_before_writing(tmp_path, monkeypatch):
    from reeldecode import captions

    monkeypatch.setattr(review, "_probe", lambda *_: {"duration": 1, "audio": False, "frames": [0, .25, .5, .75], "cuts": []})
    first = tmp_path / "first.mp4"
    second = tmp_path / "second.mp4"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    out = tmp_path / "look.html"

    def replaced(path, *_):
        if path == second:
            first.write_bytes(b"another file")
        return ["word"] * 4

    monkeypatch.setattr(captions, "read_track", replaced)
    assert review.cmd_review([str(first)], str(second), out, .5, points=[0, 0], caption_band="20:60") == 2
    assert not out.exists()


def test_decode_sample_times_and_confidence_filter():
    from reeldecode.captions import read_tsv, sample_frames

    assert sample_frames([0, .01, .22, .3, .33, .38, .65], .08, 3) == [1, 4, 5]
    header = "level\tconf\ttext\n"
    assert read_tsv(header + "5\t99\tCode\n5\t40\tjunk\n5\t94\tworks!\n") == "Code works!"
    with pytest.raises(ValueError, match="OCR"):
        read_tsv("broken output")


def test_checks_pts():
    from reeldecode.captions import selected_frames

    # The decoder must match the same frame presentation times as the player.
    assert selected_frames([.1, .3, .4], [.1, .10000001, .3, .4]) == [0, 0, 1, 2]
    with pytest.raises(ValueError, match="frame"):
        selected_frames([.1], [.1, .3])


def test_short_listen_reports_shifted_word_in_other_cut():
    from reeldecode.captions import compare_tracks

    left = ["Find this", "Find this", "today", "today", "", ""]
    right = ["Find", "Find", "that today", "that today", "", ""]
    assert compare_tracks(left, right) == [
        {"words": ["this", "that"], "position": .25, "other": .75, "together": False}
    ]


def test_recognize_fractions_and_omit_joined_spacing():
    from reeldecode.captions import compare_tracks

    assert not compare_tracks(["it's 3.5", "it's 3.5"], ["IT’S 3.5", "IT’S 3.5"])
    assert compare_tracks(["3.51", "3.51"], ["35.1", "35.1"])[0]["words"] == ["3.51", "35.1"]
