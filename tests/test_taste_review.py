"""Local review mode never downloads, transcribes or overwrites inputs."""

import base64
import hashlib
import json
import re

import pytest

from reeldecode import cli, review


def test_standalone_review(tmp_path, monkeypatch):
    monkeypatch.setattr(review, "_probe", lambda *_: {"duration": 5, "audio": True, "frames": [0, 1], "cuts": []})
    monkeypatch.setattr(cli, "_cfg", lambda *_: pytest.fail("review should not load config"))
    path = tmp_path / 'Reference <img onerror="oops">.mp4'
    path.write_bytes(b"local cut")
    out = tmp_path / "private.html"
    assert cli.main(["taste", str(path), "--ours", str(path), "--review", str(out)]) == 0
    html = out.read_text()
    assert html.count(base64.b64encode(path.read_bytes()).decode()) == 2
    assert str(tmp_path) not in html and '<img onerror="oops">' not in html
    assert "default-src 'none'" in html
    data = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', html).group(1))
    assert data["clips"][0]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert data["beats"][-1] == ["95%", 4.75, 4.75]
    assert path.read_bytes() == b"local cut"


@pytest.mark.parametrize("args", [[], ["--ours", "https://example.invalid/file.mp4"], ["x.mp4", "--ours", "x.mp4"]])
def test_reject_before_probe(tmp_path, args, monkeypatch):
    monkeypatch.setattr(review, "_probe", lambda *_: pytest.fail("expected early validation"))
    out = tmp_path / "private.html"
    assert cli.main(["taste", "https://example.invalid/clip.mp4", *args, "--review", str(out)]) == 2
    assert not out.exists()


def test_preserve_existing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(review, "_probe", lambda *_: pytest.fail("expected early validation"))
    a = tmp_path / "clip.mp4"
    a.write_bytes(b"original")
    out = tmp_path / "review.html"
    out.write_bytes(b"private notes")
    for target in [out, a]:
        assert cli.main(["taste", str(a), "--ours", str(a), "--review", str(target)]) == 2
    assert a.read_bytes() == b"original" and out.read_bytes() == b"private notes"


def test_probe_uses_presentation_order_and_lands_on_the_new_frame(tmp_path, monkeypatch):
    import subprocess

    meta = {
        "streams": [{"index": 0, "codec_type": "video", "codec_name": "h264", "duration": "1"}],
        "packets": [{"stream_index": 0, "pts_time": t} for t in [0, .433333, .2, .1]],
    }

    def run(cmd, **kwargs):
        assert cmd[cmd.index("-protocol_whitelist") + 1] == "file"
        assert cmd[cmd.index("-f") + 1] == "mov"
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(meta), stderr="pts_time:0.433333")

    monkeypatch.setattr(subprocess, "run", run)
    data = review._probe(tmp_path / "local.mp4", .3)
    assert data == {"audio": False, "duration": 1, "frames": [0, .1, .2, .433333], "cuts": [.433333]}


def test_reject_changed_input(tmp_path, monkeypatch):
    path = tmp_path / "render.mp4"
    path.write_bytes(b"unfinished")

    def writing(source, _scene):
        source.write_bytes(b"finished")
        return {"duration": 1}

    monkeypatch.setattr(review, "_probe", writing)
    out = tmp_path / "review.html"
    assert review.cmd_review([str(path)], str(path), out, .3) == 2
    assert not out.exists()


def test_normal_taste_route_unchanged(tmp_path, monkeypatch):
    from reeldecode import taste

    calls = []
    monkeypatch.setattr(taste, "cmd_taste", lambda *args: calls.append(args) or 0)
    monkeypatch.setattr(review, "_probe", lambda *_: pytest.fail("unexpected interactive review"))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["taste", "one.mp4", "two.mp4", "--ours", "draft.mp4", "--scene", ".15"]) == 0
    assert calls[0][0] == ["one.mp4", "two.mp4"]
    assert calls[0][-2:] == ("draft.mp4", .15)


@pytest.fixture
def handoff(tmp_path, monkeypatch):
    monkeypatch.setattr(review, "_probe", lambda *_: {"duration": 4, "audio": True, "frames": [0, 1, 2, 3], "cuts": []})
    packet = {"schema": "reeldecode.review.v1", "in_points": [1.5, 0], "notes": [
        {"alignment": "offset", "position": 1, "seconds": [2.5, 1], "beat": None, "in_points": [1.5, 0],
         "action": "Trim", "text": "</script>keep this", "reference_frame": 3, "ours_frame": 2,
         "reference_seconds": 2.5, "ours_seconds": 1}]}
    paths = []
    for role in ("reference", "ours"):
        path = tmp_path / (role + ".mp4")
        path.write_bytes(role.encode())
        paths.append(str(path))
        packet[role] = {"name": path.name, "sha256": hashlib.sha256(role.encode()).hexdigest(),
                        "duration": 4, "bytes": len(role)}
    out = tmp_path / "review.html"
    notes = tmp_path / "notes.json"

    def run(*args):
        notes.write_text(json.dumps(packet))
        return cli.main(["taste", paths[0], "--ours", paths[1], "--review", str(out), *args])
    return packet, run, out, str(notes)


@pytest.mark.parametrize("legacy", [True, False])
def test_embed_validated_notes(handoff, legacy):
    packet, run, out, notes = handoff
    if legacy:
        del packet["in_points"], packet["notes"][0]["in_points"]
        packet["notes"][0].update(alignment="clock", seconds=[1, 1], reference_seconds=1, reference_frame=2)
    assert run("--notes", notes) == 0
    html = out.read_text()
    assert "</script>keep" not in html
    data = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', html).group(1))
    assert data["preloaded"] == packet
    assert data["in_points"] == packet.get("in_points")


@pytest.mark.parametrize("field,value", [
    ("reference_frame", 2), ("ours_seconds", 1.1), ("reference_seconds", None), ("ours_frame", True),
    ("beat", "95%"), ("position", float("nan")), ("seconds", [1, 2]), ("in_points", [-1, 2]),
    ("text", "   "), ("action", "Approve"), ("alignment", "clock"),
    ("sha256", "forged"), ("name", "ours.mp4"), ("duration", 5), ("bytes", 0),
])
def test_reject_mislabelled_notes(handoff, field, value):
    packet, run, out, notes = handoff
    target = packet["reference"] if field in packet["reference"] else packet["notes"][0]
    target[field] = value
    assert run("--notes", notes) == 2
    assert not out.exists()


def test_align_options(handoff):
    _, run, out, _ = handoff
    for value in ["nan", "inf", "-1", "4"]:
        assert run("--ref-in", value) == 2
        assert not out.exists()
    assert run("--ours-in", "1.5") == 0
    assert '"in_points":[0,1.5]' in out.read_text()


def test_waveform():
    np = pytest.importorskip("numpy")
    speech = np.random.default_rng(14).normal(size=16000)
    assert review._alignment(speech, speech[1000:]) == [.25, 0]
    assert review._alignment(speech[1000:], speech) == [0, .25]
    tone = np.tile(speech[:1000], 16)
    with pytest.raises(ValueError):
        review._alignment(speech, speech[::-1])
    for unclear in [np.zeros_like(speech), tone, speech[:4000]]:
        with pytest.raises(ValueError):
            review._alignment(unclear, unclear)


def test_review_only_options_never_run_tastebook(monkeypatch):
    monkeypatch.setattr(cli, "_cfg", lambda *_: pytest.fail("unexpected taste book"))
    for args in [["--ref-in", "0"], ["--auto-align"], ["--notes", "notes.json"]]:
        assert cli.main(["taste", "a.mp4", "--ours", "b.mp4", *args]) == 2


def test_conflict_and_ambiguous_audio(handoff, monkeypatch):
    _, run, out, _ = handoff
    assert run("--auto-align", "--ref-in", "0") == 2
    np = pytest.importorskip("numpy")
    monkeypatch.setattr(review, "_waveform", lambda _: np.zeros(13000))
    assert run("--auto-align") == 2
    assert not out.exists()


def test_share_beat(handoff):
    packet, run, _, notes = handoff
    n = packet["notes"][0]
    del n["in_points"], packet["in_points"]
    n.update(alignment="share", beat="25%", seconds=[1, 1], reference_seconds=1, reference_frame=2)
    assert run("--notes", notes) == 0
