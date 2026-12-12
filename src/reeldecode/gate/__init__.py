"""The brief gate. Other tools that import these checks can test GATE_API to fail closed on an older copy.

GATE_API 1: brief.viewer_checks (the brief checks without lanes, originality or the keyword check),
openreply.cached_campaigns / state_of / handle_of, and [formula] read_command.
GATE_API 2: brief.viewer_checks refuses an unposted comment-keyword brief without script.cta.deliverable
{sends, line} (what the DM sends, and the line of the video it pays off, found in the script, CTA text or caption).
"""
GATE_API = 2
