# Comment-keyword DMs (OpenReply)

"Comment WORD and I'll send you the checklist" is one of the strongest asks a video can end on, but only if
something answers the comment. reel-decode does not send DMs. It checks your script's ask against
[OpenReply](https://github.com/diwenne/openreply), an MIT, self-hosted comment-to-DM tool that uses Meta's
official private-reply API. Then a "Comment WORD" ask cannot reach a phone with nothing behind it.

## The whole loop

1. **Script**: the brief's `script.cta` is `{type: comment_keyword, keyword: WORD, text: ..., deliverable: {sends, line}}`
   (middle and bottom of funnel only; a stranger is never sent to a DM). `deliverable.sends` is what the DM sends and
   `deliverable.line` is the line of the video it pays off, quoted word for word from the spoken script, the CTA text or
   the caption. The gate refuses an unposted comment-keyword brief without both, or whose line is not in the video:
   the spoken promise and the DM have to be the same thing ("I'll send you the checklist" needs a DM that sends the
   checklist, not a signup link).
2. **Campaign**: in OpenReply, a campaign for WORD on that Instagram account, set to fire on any post (or the next
   reel), with the DM that delivers what the video promised. Create it in OpenReply's dashboard; reel-decode
   never creates or changes campaigns.
3. **Gate**: `reeldecode gate check E###` fails an unposted brief whose keyword no live campaign answers, and says
   `could not check` (never "no campaign") when OpenReply cannot be asked.
4. **Proof**: comment WORD on one of your posts from a second account and wait for the DM before you post the video.
   OpenReply ignores your own account's comments and sends each person a campaign's DM only once.
5. **Read it**: `reeldecode campaigns` lists each campaign as live, active on one post only, or off.

A `gate check` over many briefs asks OpenReply once per run. A tool that wraps the gate can call
`openreply.cached_campaigns`, `state_of` and `handle_of` to compare OpenReply with its own campaign records.

## Set up

1. Deploy OpenReply (its `docs/setup.md`: your fork, a public HTTPS URL, PostgreSQL, Redis, the worker, and an
   Instagram connection through your own Meta app or Zernio).
2. In OpenReply, **API & MCP** (`/integrations`): create a read-only key (scope `campaigns:read`, up to 90 days).
   Put it in an environment variable, never in a file:

   ```bash
   export OPENREPLY_API_KEY=orp_...
   ```

3. In `reeldecode.toml`:

   ```toml
   [openreply]
   url = "https://replies.example.com"   # https, or http only on localhost
   key_env = "OPENREPLY_API_KEY"
   [openreply.accounts]                  # needed when one OpenReply serves more than one account
   your_handle = "acct_id_from_openreply"
   ```

   The account id is the `instagramAccountId` that `reeldecode campaigns` prints next to each campaign.

## What the gate counts as live

- The campaign is active, its keywords include WORD (any case), and it fires on any post or on the next reel. A
  campaign tied to one old post does not answer a new video.
- It belongs to the account the video posts to: `trial.account` when the brief has one, else `account`. A trial
  that graduates to another account is a new post and passes the gate again there.
- Posted briefs and other asks are not checked. With no `[openreply]` section, nothing changes.

## Errors

| Message | Meaning |
|---|---|
| `OPENREPLY_API_KEY is not set` | Export the key in the shell that runs the gate |
| `invalid, revoked or expired` | Keys last at most 90 days: make a new one |
| `rate limiter (Redis) is down` | OpenReply refuses every key request while Redis is down |
| `refusing to send the key` | The url is plain http on a remote host: use https |
| `not mapped` | One OpenReply serves several accounts: add the handle to `[openreply.accounts]` |

Campaign stats in OpenReply are per campaign, not per video, and its link-click count includes previews and repeat
clicks. Do not credit them to one reel.
