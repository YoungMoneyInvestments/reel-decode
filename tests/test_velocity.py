from datetime import datetime, timedelta, timezone

from reeldecode import analysis, ideas, page
from reeldecode.config import Config
from reeldecode.store import Store, import_csv, load

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _post(days_old: float, views: int, sc: str) -> dict:
    return {"shortcode": sc, "posted_at": (NOW - timedelta(days=days_old)).isoformat(), "views": views}


def test_velocity_compares_a_post_with_posts_of_similar_age():
    # Old posts have big lifetime counts; a two-day-old post with fewer views can still be the outlier.
    rows = [_post(2, 40_000, "fresh_hit"), _post(3, 4_000, "y1"), _post(1.5, 3_000, "y2"), _post(2.5, 5_000, "y3"),
            _post(300, 200_000, "o1"), _post(320, 180_000, "o2"), _post(340, 220_000, "o3"), _post(360, 190_000, "o4")]
    analysis.velocity_flags(rows, NOW, k=3)
    by = {r["shortcode"]: r for r in rows}
    assert by["fresh_hit"]["vpd"] == 20_000.0
    assert by["fresh_hit"]["x_velocity"] > 5          # judged against y1-y3, not against the old hits
    assert 0.5 < by["o1"]["x_velocity"] < 2           # an old post is judged against old posts
    assert by["fresh_hit"]["views"] < by["o1"]["views"]  # lifetime views alone would have ranked it last


def test_posts_younger_than_two_days_get_no_velocity_multiple():
    # The newest post's only peers are older and slower per day, so it would always look like an outlier.
    rows = [_post(0.3, 900, "hours_old")] + [_post(d, 3_000, f"p{d}") for d in (3, 4, 5, 6, 7, 8)]
    analysis.velocity_flags(rows, NOW)
    by = {r["shortcode"]: r for r in rows}
    assert by["hours_old"]["vpd"] == 3_000.0 and by["hours_old"]["x_velocity"] is None
    assert by["p3"]["x_velocity"] is not None


def test_velocity_needs_dates_and_enough_posts():
    rows = [_post(2, 100, "a"), _post(3, 100, "b"), {"shortcode": "c", "views": 100}]
    analysis.velocity_flags(rows, NOW)
    assert all(r["x_velocity"] is None for r in rows)
    assert rows[2]["vpd"] is None


def test_views_history_gives_recent_gain_per_day():
    r = _post(10, 5_000, "a")
    r["views_history"] = [[(NOW - timedelta(days=7)).isoformat(), 1_000], [(NOW - timedelta(days=1)).isoformat(), 4_000]]
    analysis.velocity_flags([r], NOW)
    assert r["vpd_recent"] == 500.0


def test_import_stamps_when_views_were_read_and_keeps_history(tmp_path):
    cfg = Config(root=tmp_path, data=tmp_path / "data")
    csv1 = tmp_path / "a.csv"
    csv1.write_text("url,views,posted_at,views_at\nhttps://x.com/reel/ABC/,100,2026-11-01T00:00:00+00:00,2026-11-02T00:00:00+00:00\n")
    out = import_csv(cfg, csv1, "someone")
    csv1.write_text("url,views,posted_at,views_at\nhttps://x.com/reel/ABC/,900,2026-11-01T00:00:00+00:00,2026-11-09T00:00:00+00:00\n")
    import_csv(cfg, csv1, "someone")
    post = load(out)["posts"][0]
    assert post["views_at"] == "2026-11-09T00:00:00+00:00"
    assert post["views_history"] == [["2026-11-02T00:00:00+00:00", 100], ["2026-11-09T00:00:00+00:00", 900]]


def test_idea_cards_rank_by_velocity_and_cap_each_account():
    data = page.build(Store(Config(), page.demo_dir()), 0, 7, {"demo_creator"})
    assert any(r.get("xv") is not None for r in data["reels"])
    cards = ideas.idea_cards(data, min_x=1.5, limit=50, per_account=2)
    assert cards and all(c["score"] >= 1.5 for c in cards)
    assert [c["score"] for c in cards] == sorted((c["score"] for c in cards), reverse=True)
    counts: dict = {}
    for c in cards:
        counts[c["account"]] = counts.get(c["account"], 0) + 1
    assert max(counts.values()) <= 2
    md = ideas.cards_markdown(cards, 1.5)
    assert "similar age" in md and "ranked on:" in md
