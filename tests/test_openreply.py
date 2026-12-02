import pytest
from test_brief import full_script

from reeldecode import openreply
from reeldecode.config import Config
from reeldecode.gate import brief

ACCT_A, ACCT_B = "acct_demo_a", "acct_demo_b"


def camp(kw, acct=ACCT_A, active=True, any_post=True, next_reel=False):
    return {"id": f"c_{kw}_{acct}", "name": f"{kw} demo", "isActive": active, "matchAnyPost": any_post,
            "pendingNextReel": next_reel, "keywords": [kw], "instagramAccountId": acct}


def cfg(accounts=None, url="https://replies.example.test"):
    c = Config()
    c.openreply_url = url
    c.openreply_accounts = accounts if accounts is not None else {"demo_creator": ACCT_A}
    return c


def brief_asking(kw="PAN", account="demo_creator"):
    d = full_script()
    d["script"]["cta"] = {"type": "comment_keyword", "keyword": kw, "text": f"Comment {kw}"}
    d["account"] = account
    return d


def fetch_returning(status, body):
    calls = []

    def f(url, key):
        calls.append((url, key))
        return status, body
    f.calls = calls
    return f


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("OPENREPLY_API_KEY", "orp_test_not_a_real_key")
    openreply.clear_cache()
    yield
    openreply.clear_cache()


def test_no_openreply_section_changes_nothing():
    assert openreply.keyword_checks(brief_asking(), Config()) == []


def test_live_keyword_on_the_right_account_passes():
    assert openreply.keyword_checks(brief_asking(), cfg(), camps=[camp("pan")]) == []


def test_inactive_or_single_post_campaign_does_not_answer_a_new_video():
    for c in (camp("PAN", active=False), camp("PAN", any_post=False)):
        fails = openreply.keyword_checks(brief_asking(), cfg(), camps=[c])
        assert fails and "no active OpenReply campaign answers 'PAN'" in fails[0]


def test_next_reel_campaign_answers():
    assert openreply.keyword_checks(brief_asking(), cfg(), camps=[camp("PAN", any_post=False, next_reel=True)]) == []


def test_keyword_live_only_on_another_account_fails():
    c = cfg({"demo_creator": ACCT_A, "demo_other": ACCT_B})
    fails = openreply.keyword_checks(brief_asking(), c, camps=[camp("PAN", acct=ACCT_B)])
    assert fails and "it is live only on @demo_other" in fails[0]
    unmapped = camp("PAN", acct="acct_demo_c")
    fails = openreply.keyword_checks(brief_asking(), c, camps=[unmapped])
    assert fails and "it is live only on another account" in fails[0]


def test_unmapped_handle_with_several_accounts_refuses_to_guess():
    fails = openreply.keyword_checks(brief_asking(), cfg({}), camps=[camp("PAN"), camp("X", acct=ACCT_B)])
    assert fails and "not mapped" in fails[0]


def test_unmapped_single_account_workspace_is_fine():
    assert openreply.keyword_checks(brief_asking(), cfg({}), camps=[camp("PAN")]) == []


def test_trial_is_checked_on_the_account_it_posts_to():
    d = brief_asking()
    d["trial"] = {"account": "demo_other"}
    c = cfg({"demo_creator": ACCT_A, "demo_other": ACCT_B})
    fails = openreply.keyword_checks(d, c, camps=[camp("PAN")])
    assert len(fails) == 1 and "@demo_other" in fails[0]
    assert openreply.keyword_checks(d, c, camps=[camp("PAN", acct=ACCT_B)]) == []


def test_posted_brief_and_other_asks_are_not_checked():
    d = brief_asking()
    d["url"] = "https://example.test/p/1"
    assert openreply.keyword_checks(d, cfg(), camps=[]) == []
    d = full_script()
    d["script"]["cta"] = {"type": "question", "text": "What do you do?"}
    assert openreply.keyword_checks(d, cfg(), camps=[]) == []


@pytest.mark.parametrize("status,needle", [(401, "expired"), (403, "campaigns:read"), (429, "rate limited"),
                                           (503, "Redis"), (500, "HTTP 500")])
def test_api_errors_say_could_not_check_never_no_campaign(status, needle):
    fails = openreply.keyword_checks(brief_asking(), cfg(), fetch=fetch_returning(status, {"error": "x"}))
    assert fails and fails[0].startswith("keyword: could not check 'PAN'") and needle in fails[0]


def test_unreachable_is_could_not_check():
    def boom(url, key):
        raise ConnectionError("refused")
    fails = openreply.keyword_checks(brief_asking(), cfg(), fetch=boom)
    assert fails and "could not check" in fails[0] and "unreachable" in fails[0]


def test_missing_key_is_could_not_check(monkeypatch):
    monkeypatch.delenv("OPENREPLY_API_KEY")
    fails = openreply.keyword_checks(brief_asking(), cfg(), fetch=fetch_returning(200, {"data": []}))
    assert fails and "OPENREPLY_API_KEY is not set" in fails[0]


def test_key_never_sent_over_plain_http_to_a_remote_host():
    f = fetch_returning(200, {"data": [camp("PAN")]})
    fails = openreply.keyword_checks(brief_asking(), cfg(url="http://replies.example.test"), fetch=f)
    assert fails and "refusing" in fails[0] and f.calls == []
    assert openreply.keyword_checks(brief_asking(), cfg(url="http://127.0.0.1:3100"), fetch=f) == []
    assert f.calls[0] == ("http://127.0.0.1:3100/api/v1/campaigns", "orp_test_not_a_real_key")


def test_gate_check_includes_the_keyword_check():
    d = brief_asking()
    d["funnel"]["stage"] = "bofu"
    orig = openreply.campaigns
    try:
        openreply.campaigns = lambda c, fetch=None: []
        assert any(f.startswith("keyword: no active OpenReply campaign") for f in brief.brief_checks(d, cfg()))
    finally:
        openreply.campaigns = orig


def test_campaigns_command_lists_states(capsys):
    body = {"data": [camp("PAN"), camp("OLD", active=False), camp("ONE", any_post=False)]}
    assert openreply.cmd_campaigns(cfg(), fetch=fetch_returning(200, body)) == 0
    out = capsys.readouterr().out
    assert "live" in out and "@demo_creator" in out and "off" in out and "one post only" in out


def test_config_reads_openreply_section(tmp_path):
    from reeldecode import config
    p = tmp_path / "reeldecode.toml"
    p.write_text('[openreply]\nurl = "https://replies.example.test"\n[openreply.accounts]\n"@Demo_Creator" = "acct_demo_a"\n')
    c = config.load(str(p))
    assert c.openreply_url == "https://replies.example.test" and c.openreply_key_env == "OPENREPLY_API_KEY"
    assert c.openreply_accounts == {"demo_creator": "acct_demo_a"}


def test_a_gate_run_asks_openreply_once_and_remembers_a_failure():
    calls = []
    orig = openreply.campaigns

    def counting(c, fetch=None):
        calls.append(1)
        return [camp("PAN")]
    try:
        openreply.campaigns = counting
        for _ in range(3):
            assert openreply.keyword_checks(brief_asking(), cfg()) == []
        assert len(calls) == 1
        openreply.clear_cache()

        def down(c, fetch=None):
            calls.append(1)
            raise openreply.OpenReplyUnavailable("OpenReply unreachable at x: ConnectionError")
        openreply.campaigns = down
        for _ in range(2):
            fails = openreply.keyword_checks(brief_asking(), cfg())
            assert fails and fails[0].startswith("keyword: could not check 'PAN'")
        assert len(calls) == 2   # the failure was cached, not retried per brief
    finally:
        openreply.campaigns = orig


def test_state_and_handle_helpers():
    c = cfg({"demo_creator": ACCT_A})
    assert openreply.state_of(camp("A")) == "live"
    assert openreply.state_of(camp("A", any_post=False)) == "active, one post only"
    assert openreply.state_of(camp("A", active=False)) == "off"
    assert openreply.handle_of(c, camp("A")) == "demo_creator"
    assert openreply.handle_of(c, camp("A", acct=ACCT_B)) == ""


def test_stdlib_fetch_reads_campaigns_without_requests():
    import http.server
    import threading

    seen = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen["auth"] = self.headers.get("Authorization")
            code = 200 if self.headers.get("Authorization") == "Bearer orp_test_not_a_real_key" else 401
            body = b'{"data": [{"keywords": ["PAN"]}]}' if code == 200 else b'{"error": "no"}'
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_port}/api/v1/campaigns"
        assert openreply._urllib_fetch(url, "orp_test_not_a_real_key") == (200, {"data": [{"keywords": ["PAN"]}]})
        assert openreply._urllib_fetch(url, "wrong")[0] == 401
    finally:
        srv.shutdown()
