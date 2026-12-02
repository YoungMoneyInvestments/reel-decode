"""OpenReply: is anything going to answer the comment keyword a script asks for?

A video that ends "Comment WORD and I'll send you X" needs a live comment-to-DM automation for WORD on
the account it posts to, or the comments get no reply. OpenReply (https://github.com/diwenne/openreply,
MIT, self-hosted) runs those automations. This module reads its read-only API (`GET /api/v1/campaigns`,
a workspace service key with scope `campaigns:read`) so the brief gate can check the keyword before you
film, and `reeldecode campaigns` can list what is live. It never creates, changes or activates a campaign.

Config (`[openreply]` in reeldecode.toml): `url`, `key_env` (default OPENREPLY_API_KEY) and optional
`[openreply.accounts]` mapping each handle to its OpenReply Instagram account id. With no `[openreply]`
section nothing here runs and the gate behaves as before. See docs/comment-keyword.md.
"""
from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlparse

from .config import Config, normalize

POSTED = {"posted", "reviewed"}


class OpenReplyUnavailable(Exception):
    """OpenReply could not be asked. Never read as "no campaign"."""


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _default_fetch(url: str, key: str) -> tuple[int, object]:
    try:
        import requests
    except ImportError:  # the read is one GET: the standard library is enough where requests is not installed
        return _urllib_fetch(url, key)
    r = requests.get(url, headers={"Authorization": f"Bearer {key}"}, timeout=15)
    try:
        body = r.json()
    except ValueError:
        body = None
    return r.status_code, body


def _urllib_fetch(url: str, key: str) -> tuple[int, object]:
    import json
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310 - scheme checked in campaigns()
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    return status, body


def campaigns(cfg: Config, fetch=None) -> list[dict]:
    """Every campaign in the key's workspace (up to 100, the API's cap). Raises OpenReplyUnavailable."""
    if not cfg.openreply_url:
        raise OpenReplyUnavailable("no [openreply] url in reeldecode.toml")
    u = urlparse(cfg.openreply_url)
    if u.scheme != "https" and not (u.scheme == "http" and _loopback(u.hostname or "")):
        raise OpenReplyUnavailable(f"refusing to send the key to {u.scheme}://{u.hostname}: use https (or a loopback http URL)")
    key = os.environ.get(cfg.openreply_key_env, "")
    if not key:
        raise OpenReplyUnavailable(f"{cfg.openreply_key_env} is not set (create a read-only key at /integrations)")
    try:
        status, body = (fetch or _default_fetch)(cfg.openreply_url.rstrip("/") + "/api/v1/campaigns", key)
    except Exception as exc:  # noqa: BLE001 - network failure is reported, never read as "nothing live"
        raise OpenReplyUnavailable(f"OpenReply unreachable at {cfg.openreply_url}: {type(exc).__name__}") from None
    reasons = {401: "the service key is invalid, revoked or expired (keys last at most 90 days)",
               403: "the service key lacks the campaigns:read scope",
               429: "rate limited (120 requests a minute per key); try again shortly",
               503: "OpenReply's rate limiter (Redis) is down, so it refuses every key request"}
    if status != 200:
        raise OpenReplyUnavailable(reasons.get(status, f"OpenReply answered HTTP {status}"))
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        raise OpenReplyUnavailable("OpenReply answered without a campaign list")
    return data


_CACHE: dict = {}


def cached_campaigns(cfg: Config) -> list[dict]:
    """campaigns(cfg), asked once per process for each OpenReply URL and key, so a gate run over many briefs
    makes one request. A failure is cached too and raised again: it never turns into "no campaign"."""
    k = (cfg.openreply_url, cfg.openreply_key_env, os.environ.get(cfg.openreply_key_env, ""))
    if k not in _CACHE:
        try:
            _CACHE[k] = campaigns(cfg)
        except OpenReplyUnavailable as exc:
            _CACHE[k] = exc
    hit = _CACHE[k]
    if isinstance(hit, OpenReplyUnavailable):
        raise hit
    return hit


def clear_cache() -> None:
    _CACHE.clear()


def state_of(c: dict) -> str:
    """"live" (answers any new post or the next reel), "active, one post only", or "off"."""
    return "live" if answers_new_post(c) else ("active, one post only" if c.get("isActive") else "off")


def handle_of(cfg: Config, c: dict) -> str:
    """The configured handle for a campaign's account, or "" when [openreply.accounts] does not map it."""
    names = {v: k for k, v in cfg.openreply_accounts.items()}
    return names.get(c.get("instagramAccountId") or "", "")


def answers_new_post(c: dict) -> bool:
    """True when the campaign fires on a post that does not exist yet (any post, or the next reel)."""
    return bool(c.get("isActive")) and bool(c.get("matchAnyPost") or c.get("pendingNextReel"))


def account_id(cfg: Config, handle: str) -> str:
    return cfg.openreply_accounts.get(normalize(handle), "")


def live_for(cfg: Config, handle: str, keyword: str, camps: list[dict]) -> tuple[bool, str]:
    """(answered, why not). Matches what OpenReply would fire on for a new post on @handle."""
    kw = keyword.strip().upper()
    hits = [c for c in camps if answers_new_post(c)
            and kw in {str(k).strip().upper() for k in (c.get("keywords") or [])}]
    acct = account_id(cfg, handle)
    if acct:
        mine = [c for c in hits if c.get("instagramAccountId") == acct]
        if mine:
            return True, ""
        where = sorted({("@" + handle_of(cfg, c)) if handle_of(cfg, c) else "another account" for c in hits})
        return False, (f"no active OpenReply campaign answers '{kw}' on new posts of @{normalize(handle)}"
                       + (f" (it is live only on {', '.join(where)})" if hits else ""))
    accounts = {c.get("instagramAccountId") for c in camps}
    if len(accounts) > 1:
        return False, (f"OpenReply serves {len(accounts)} accounts and @{normalize(handle)} is not mapped: "
                       "add it to [openreply.accounts] so the check knows which account's campaigns count")
    return (True, "") if hits else (False, f"no active OpenReply campaign answers '{kw}' on new posts")


def keyword_checks(d: dict, cfg: Config, camps: list[dict] | None = None, fetch=None) -> list[str]:
    """Gate failures for an unposted brief that asks for a comment keyword. Empty when OpenReply is not
    configured, the brief asks for something else, or it is already posted."""
    if not cfg.openreply_url:
        return []
    if d.get("url") or d.get("posted_at") or d.get("status") in POSTED:
        return []
    cta = (d.get("script") or {}).get("cta") or {}
    if cta.get("type") != "comment_keyword" or not cta.get("keyword"):
        return []
    kw = str(cta["keyword"]).upper()
    try:
        camps = camps if camps is not None else (campaigns(cfg, fetch) if fetch else cached_campaigns(cfg))
    except OpenReplyUnavailable as exc:
        return [f"keyword: could not check '{kw}' with OpenReply: {exc}"]
    # A trial posts on trial.account; its graduation is a new post that passes the gate again.
    handle = (d.get("trial") or {}).get("account") or d.get("account") or ""
    ok, why = live_for(cfg, handle, kw, camps)
    return [] if ok else [f"keyword: {why}; switch a campaign on in OpenReply or use another ask"]


def cmd_campaigns(cfg: Config, fetch=None) -> int:
    try:
        camps = campaigns(cfg, fetch)
    except OpenReplyUnavailable as exc:
        print(f"could not read OpenReply: {exc}")
        return 1
    if not camps:
        print("no campaigns in this workspace")
    for c in camps:
        who = "@" + handle_of(cfg, c) if handle_of(cfg, c) else c.get("instagramAccountId", "?")
        print(f"{state_of(c):22} {', '.join(str(k).upper() for k in c.get('keywords') or []):18} {who:24} {c.get('name', '')}")
    return 0
