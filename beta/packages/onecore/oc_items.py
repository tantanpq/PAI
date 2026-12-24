#!/usr/bin/env python3
"""oc_items.py — one claim or task turned into a hit (text, state,
validity dates), shared by recall, boot and verify."""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from oc_base import fmt_ts, parse_ts  # noqa: E402
from oc_stores import _before, _claim_trust  # noqa: E402
from oc_rights import authorize, redact_refs  # noqa: E402



class ItemsMixin:
    # -------------------------------------------------- items

    @staticmethod
    def _claim_domain(claim):
        d = claim.get("domain")
        return d if isinstance(d, str) and d else "core"

    @staticmethod
    def _task_domain(row):
        d = row.get("program")
        return d if isinstance(d, str) and d else "core"

    def _claim_hit(self, session, resolver, view, cid, verdict, as_of):
        """Hit for an allowed claim. Text: current content (an
        invalidation is never undone by as_of), embedded refs redacted.
        valid_to / superseded_by only when the invalidation happened at
        or before as_of (no post-as_of fields)."""
        content = verdict.get("content")
        text = content.get("claim") if isinstance(content, dict) else None
        hit = {"kind": "item", "ref": f"claim-register:{cid}",
               "store": "claim-register", "span": "claim",
               "text": redact_refs(session, resolver, text),
               "revision": view.revision,
               "valid_from": fmt_ts(view.data["admit_at"].get(cid)),
               "privacy_level": verdict["level"]}
        trust = _claim_trust(content)
        if trust is not None:       # absent on claims written before tiers
            hit["trust"] = trust
        cur = view.data["claims_now"].get(cid) or {}
        inv = parse_ts(cur.get("invalid_at")) \
            if cur.get("status") == "superseded" else None
        if inv is not None and _before(inv, as_of):
            hit["valid_to"] = fmt_ts(inv)
            sup = cur.get("superseded_by")
            if sup and authorize(session, {"store": "claim-register",
                                           "id": sup},
                                 resolver)["decision"] == "allow":
                hit["superseded_by"] = f"claim-register:{sup}"
        return hit

    @staticmethod
    def _task_state_at(view, tid, as_of):
        """The task's state AS OF as_of, from data recorded by then only,
        so it (and the revision built on it) never moves for a fixed
        as_of (final review finding 5). A terminal state reached by
        as_of is final; otherwise RUNNING when an attempt / START / CLAIM
        was recorded by as_of, else UNTRACKED for untracked registrations
        and QUEUED for the rest. Without as_of: the live state."""
        t = view.data["rows"][tid]
        live = t.get("state")
        if as_of is None:
            return live
        closed = parse_ts(t.get("closed_at"))
        if closed is not None and closed <= as_of:
            return live
        started = any(
            (a[4] and _before(parse_ts(a[4]), as_of))
            for a in view.data["attempts"].get(tid, [])) or any(
            k in ("START", "CLAIM") and x is not None and x <= as_of
            for k, x in view.data["task_events"].get(tid, []))
        if started:
            return "RUNNING"
        if str(t.get("registration_class") or "").lower() == "untracked":
            return "UNTRACKED"
        return "QUEUED"

    def _task_hit(self, session, resolver, view, tid, verdict, as_of):
        t = view.data["tasks"][tid]
        content = verdict.get("content")
        title = content.get("title") if isinstance(content, dict) else None
        state = self._task_state_at(view, tid, as_of)
        owner = content.get("owner_surface") \
            if isinstance(content, dict) else None
        text = None if title is None else \
            f"{redact_refs(session, resolver, title)} [state={state}]" + \
            (f" [owner={redact_refs(session, resolver, str(owner))}]"
             if owner else "")
        hit = {"kind": "item", "ref": f"vm-spine:{tid}", "store": "vm-spine",
               "span": "title", "text": text, "revision": view.revision,
               "valid_from": fmt_ts(t["created_at"]),
               "privacy_level": verdict["level"]}
        closed = t["closed_at"]
        if closed is not None and _before(closed, as_of):
            hit["valid_to"] = fmt_ts(closed)
        return hit
