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
