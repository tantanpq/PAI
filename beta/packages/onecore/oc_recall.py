#!/usr/bin/env python3
"""oc_recall.py — the pai_recall verb: query, subject, open items,
latest claims, paging."""
import base64
import datetime as _dt
import json
import os
import sys
import unicodedata

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import jcs  # noqa: E402
from oc_base import (  # noqa: E402
    EngineError, STORES, UTC, fmt_ts, sha256_hex, split_ref, utc_ts)
from oc_lexicon import _idf_rank, expand_query, tokens  # noqa: E402
from oc_stores import (  # noqa: E402
    UNAPPROVED, _before, _claim_trust, is_open_state)
from oc_rights import authorize, redact_refs  # noqa: E402

RECALL_KINDS = ("claim", "task", "open_work", "member", "telemetry")
DEFAULT_RECALL_KINDS = ("claim", "task")
RECALL_MAX_BYTES_DEFAULT, RECALL_MAX_BYTES_CAP = 4096, 16384
RECALL_MAX_HITS_DEFAULT, RECALL_MAX_HITS_CAP = 10, 20
EMPTY_RECALL = {"hits": [], "conflicts": [], "total": 0, "flags": []}
OPEN_ITEMS_CAP = 50
LATEST_ENTITIES_CAP = 10
LATEST_OLDER_CAP = 5
LATEST_GROUP_MAX = 6


class RecallMixin:
    # -------------------------------------------------- pai_recall

    def _recall(self, session, inp, now, env, refs, extra):
        self._check_keys(inp, ("query", "subject_ref", "as_of", "kinds",
                               "max_bytes", "max_hits", "cursor",
                               "open_items", "latest_claims",
                               "include_unapproved"))
        want_all = inp.get("include_unapproved", bool(
            (self.cfg.get("trust") or {}).get("recall_unapproved", False)))
        if not isinstance(want_all, bool):
            raise EngineError("E_BAD_INPUT",
                              "include_unapproved must be a boolean")
        want_latest = inp.get("latest_claims", False)
        if not isinstance(want_latest, bool):
            raise EngineError("E_BAD_INPUT", "latest_claims must be a boolean")
        if want_latest and inp.get("subject_ref") is not None:
            raise EngineError("E_BAD_INPUT",
                              "latest_claims is for free recall, not "
                              "subject_ref")
        want_open = inp.get("open_items", False)
        if not isinstance(want_open, bool):
            raise EngineError("E_BAD_INPUT", "open_items must be a boolean")
        if want_open and inp.get("subject_ref") is not None:
            raise EngineError("E_BAD_INPUT",
                              "open_items is for free recall, not subject_ref")
        q = inp.get("query")
        subject = inp.get("subject_ref")
        if subject is not None and not isinstance(subject, str):
            raise EngineError("E_BAD_INPUT", "subject_ref must be a string")
        if q is not None and not isinstance(q, str):
            raise EngineError("E_BAD_INPUT", "query must be a string")
        if subject is None and (q is None or len(q.strip()) < 3):
            raise EngineError("E_BAD_INPUT",
                              "query must be at least 3 characters")
        if subject is not None and q is not None and len(q.strip()) < 3:
            raise EngineError("E_BAD_INPUT",
                              "query must be at least 3 characters")
        kinds = inp.get("kinds")
        if kinds is None:
            # A named reopen defaults to every kind; explicit kinds are
            # always applied (review finding 7).
            kinds = list(RECALL_KINDS if subject is not None
                         else DEFAULT_RECALL_KINDS)
        if not isinstance(kinds, list) or not kinds or any(
                k not in RECALL_KINDS for k in kinds):
            raise EngineError("E_BAD_INPUT",
                              f"kinds must be a non-empty subset of"
                              f" {list(RECALL_KINDS)}")
        max_bytes = inp.get("max_bytes", RECALL_MAX_BYTES_DEFAULT)
        max_hits = inp.get("max_hits", RECALL_MAX_HITS_DEFAULT)
        for name, v, cap in (("max_bytes", max_bytes, RECALL_MAX_BYTES_CAP),
                             ("max_hits", max_hits, RECALL_MAX_HITS_CAP)):
            if isinstance(v, bool) or not isinstance(v, int) or v < 1 \
                    or v > cap:
                raise EngineError("E_BAD_INPUT",
                                  f"{name} must be an integer 1..{cap}")
        cursor = inp.get("cursor")
        if cursor is not None and not isinstance(cursor, str):
            raise EngineError("E_BAD_INPUT", "cursor must be a string")
        as_of = self._as_of(inp)
        env["limits"]["max_bytes"] = max_bytes

        if subject is not None:
            sstore, sid = split_ref(subject)
            if sstore is None:
                raise EngineError("E_BAD_INPUT",
                                  "subject_ref must be '<store>:<id>'")
            critical = (sstore,)
        else:
            critical = self.critical
        # All stores are read so refs embedded in text can be authorized
        # against their own store; a named reopen reports only its store.
        views, resolver, _ = self._snapshot(STORES, as_of, now, session)
        if subject is not None:
            views = {sstore: views[sstore]}
        try:
            self._common(env, views, as_of)
            if subject is not None:
                data = self._recall_subject(session, resolver, views[sstore],
                                            sstore, sid, kinds, as_of)
                if data is not None:
                    trial = dict(data, flags=[])
                    if len(jcs.canonicalize(trial)) + 96 > max_bytes:
                        raise EngineError(
                            "E_LIMIT", "max_bytes too small for the hit")
                status, data = self._finish_status(views, critical, data,
                                                   set(), [], EMPTY_RECALL)
                env["status"], env["data"] = status, data
                if data is not None:
                    refs.extend(h["ref"] for h in data["hits"])
                return
            held = 0 if want_all else self._hold_unapproved(
                session, resolver, views, q, kinds)
            ranked, conflicts = self._recall_rank(session, resolver, views,
                                                  q, kinds, as_of)
            open_list, open_total = self._open_items(
                session, resolver, views, as_of) if want_open else (None, 0)
            latest = self._latest_claims(session, resolver, views, ranked,
                                         as_of) if want_latest else None
        finally:
            resolver.api.close()
        binding = sha256_hex(jcs.canonicalize({
            "q": q, "kinds": sorted(kinds), "as_of": env["as_of"],
            "rev": [s["revision"] for s in env["sources"]],
            "max_hits": max_hits, "max_bytes": max_bytes,
            "open_items": want_open, "latest_claims": want_latest,
            **({"all": True} if want_all else {})}))[:16]
        offset = 0
        if cursor is not None:
            try:
                c = json.loads(base64.urlsafe_b64decode(
                    cursor.encode("ascii") + b"==").decode("utf-8"))
                offset = int(c["o"])
                if c["b"] != binding or offset < 0:
                    raise ValueError
            except Exception:  # noqa: BLE001
                raise EngineError("E_BAD_INPUT",
                                  "cursor does not match this query/snapshot")
        if not ranked and not conflicts and open_list is None \
                and latest is None and not held:
            status, data = self._finish_status(views, critical, None,
                                               set(), [], EMPTY_RECALL)
            env["status"], env["data"] = status, data
            return
        page = []
        base = {"hits": [], "conflicts": [], "total": len(ranked),
                "flags": []}
        if held:        # how many matched, never their text or refs
            base["unapproved"] = held
        if latest is not None:
            keep_l = list(latest)
            while True:
                base["latest_claims"] = keep_l
                if len(jcs.canonicalize(base)) + 96 <= max_bytes // 2 \
                        or not keep_l:
                    break
                keep_l.pop()
            if len(jcs.canonicalize(base)) + 96 > max_bytes:
                raise EngineError("E_LIMIT",
                                  "max_bytes too small for latest_claims")
            for e in keep_l:
                refs.append(e["ref"])
                refs.extend(e["older"])
        if open_list is not None:
            # Newest first; keep what fits (half the budget when there are
            # hits to page too). open_total > len(open_items) shows a cut.
            room = max_bytes // 2 if ranked[offset:] else max_bytes
            keep = list(open_list)
            while True:
                base["open_items"], base["open_total"] = keep, open_total
                if len(jcs.canonicalize(base)) + 96 <= room or not keep:
                    break
                keep.pop()
            if len(jcs.canonicalize(base)) + 96 > max_bytes:
                raise EngineError("E_LIMIT",
                                  "max_bytes too small for open_items")
            refs.extend(o["ref"] for o in keep)

        def page_conflicts(hits):
            # Only conflicts touching a hit on this page: a page must not
            # spend its byte budget on conflicts about items it omits.
            on = {h["ref"] for h in hits}
            return [c for c in conflicts
                    if any(sd["ref"] in on for sd in c["sides"])]
        for hit in ranked[offset:]:
            if len(page) >= max_hits:
                break
            trial = dict(base, hits=page + [hit],
                         conflicts=page_conflicts(page + [hit]))
            # leave room for flags the status step may add
            if len(jcs.canonicalize(trial)) + 96 > max_bytes:
                break
            page.append(hit)
        if not page and ranked[offset:]:
            raise EngineError("E_LIMIT",
                              "max_bytes too small for the next hit")
        nxt = offset + len(page)
        if nxt < len(ranked):
            env["limits"]["next_cursor"] = base64.urlsafe_b64encode(
                jcs.canonicalize({"b": binding, "o": nxt})).decode(
                "ascii").rstrip("=")
            env["limits"]["truncated"] = True
        conflicts = page_conflicts(page)
        data = dict(base, hits=page, conflicts=conflicts)
        cand = {"CONFLICT"} if conflicts and len(env["sources"]) >= 2 \
            else set()
        status, data = self._finish_status(views, critical, data, cand, [])
        env["status"], env["data"] = status, data
        refs.extend(h["ref"] for h in page)
        for c in conflicts:
            refs.extend(s["ref"] for s in c["sides"])

    def _open_items(self, session, resolver, views, as_of):
        """Authoritative open-work list for answer checking: every
        authorized, non-telemetry vm-spine task whose state at as_of is
        not terminal, with its owner. Straight from the spine, not from
        any text. Newest first, capped at OPEN_ITEMS_CAP; returns
        (items, total). Check one ref exactly with a subject_ref reopen
        under kinds ["open_work"], which has no cap."""
        sp = views.get("vm-spine")
        if sp is None or not sp.ok:
            return [], 0
        out = []
        for tid in sorted(sp.data["allowed"]):
            t = sp.data["tasks"].get(tid)
            if t is None or t["telemetry"]:
                continue
            state = self._task_state_at(sp, tid, as_of)
            if not is_open_state(state):
                continue
            closed = t.get("closed_at")
            if closed is not None and _before(closed, as_of):
                continue
            v = authorize(session, {"store": "vm-spine", "id": tid},
                          resolver)
            if v["decision"] != "allow":
                continue
            content = v.get("content")
            owner = content.get("owner_surface") \
                if isinstance(content, dict) else None
            title = content.get("title") \
                if isinstance(content, dict) else None
            out.append({"ref": f"vm-spine:{tid}", "state": str(state),
                        "owner": None if owner is None else
                        redact_refs(session, resolver, str(owner)),
                        "title": None if title is None else
                        redact_refs(session, resolver, str(title)),
                        "_c": t["created_at"]})
        epoch = _dt.datetime(1970, 1, 1, tzinfo=UTC)
        out.sort(key=lambda o: (o["_c"] or epoch, o["ref"]), reverse=True)
        return [{k: v for k, v in o.items() if k != "_c"}
                for o in out[:OPEN_ITEMS_CAP]], len(out)

    def _latest_claims(self, session, resolver, views, ranked, as_of):
        """For the claim hits of this recall, which claim is the CURRENT
        one and which older claims it replaces, straight from the register
        fold (not from text). Per ranked claim hit, in ranked order:
          * a small entity (<= LATEST_GROUP_MAX claims): the newest
            current authorized claim of that entity; older = the entity's
            other claims, newest first;
          * a broad entity: the hit itself; older = the claims whose
            superseded_by chain leads to it.
        One entry per entity / claim, capped at LATEST_ENTITIES_CAP. The
        list is computed from the query's top claim hits and is the same
        on every cursor page (not per page)."""
        cr = views.get("claim-register")
        if cr is None or not cr.ok:
            return []
        allowed = cr.data["allowed"]
        # Only authorized claims exist for grouping, chains and counts, so
        # a denied claim can never change what this caller sees.
        claims = {cid: c for cid, c in cr.data["claims"].items()
                  if cid in allowed}
        admit = cr.data["admit_at"]
        epoch = _dt.datetime(1970, 1, 1, tzinfo=UTC)

        def ent(c):
            # identity-preserving key: accents kept (Hòa != Hoa)
            e = c.get("entity")
            return unicodedata.normalize("NFC", e).strip().casefold() \
                if isinstance(e, str) else ""

        def ok(cid):
            return cid in allowed

        def live(cid):
            # current exactly as ranked recall sees it: not superseded at
            # as_of and content not excluded (forgotten / invalidated now)
            return claims[cid].get("status") != "superseded" and \
                not allowed[cid].get("content_excluded")
        groups, preds = {}, {}
        for cid, c in claims.items():
            groups.setdefault(ent(c), []).append(cid)
            sup = c.get("superseded_by")
            if c.get("status") == "superseded" and isinstance(sup, str):
                preds.setdefault(sup, []).append(cid)

        def chain(cid):
            out, todo, seen = [], list(preds.get(cid, [])), {cid}
            while todo:
                x = todo.pop()
                if x in seen:
                    continue
                seen.add(x)
                out.append(x)
                todo.extend(preds.get(x, []))
            return out

        def newest_first(cids):
            return sorted(cids, key=lambda x: (admit.get(x) or epoch, x),
                          reverse=True)
        out, done = [], set()
        for h in ranked:
            if len(out) >= LATEST_ENTITIES_CAP:
                break
            st, cid = split_ref(h.get("ref", ""))
            if st != "claim-register" or cid not in claims:
                continue
            e = ent(claims[cid])
            group = groups.get(e, []) if e else []
            if e and len(group) <= LATEST_GROUP_MAX:
                key = ("e", e)
                allowed_g = [x for x in newest_first(group) if ok(x)]
                cur = [x for x in allowed_g if live(x)]
                if not cur:
                    continue
                top = cur[0]
                older = [x for x in allowed_g if x != top]
            else:
                key = ("c", cid)
                top = cid
                older = [x for x in newest_first(chain(cid)) if ok(x)]
            if key in done:
                continue
            done.add(key)
            c = claims[top]
            trust = _claim_trust(c)
            out.append({
                **({} if trust is None else {"trust": trust}),
                "entity": redact_refs(session, resolver,
                                      str(c.get("entity") or "")),
                "ref": f"claim-register:{top}",
                "type": None if c.get("type") is None else
                redact_refs(session, resolver, str(c["type"])),
                "valid_from": fmt_ts(admit.get(top)),
                "older": [f"claim-register:{x}" for x in
                          older[:LATEST_OLDER_CAP]]})
        return out

    def _recall_subject(self, session, resolver, view, store, sid, kinds,
                        as_of):
        """Named reopen: exactly that hit at the snapshot revision, under
        the same kinds filter as free recall. Denied, absent and
        filtered-out refs all return None (indistinguishable)."""
        if not view.ok:
            return None
        ref = f"{store}:{sid}"
        kind_ok = {"claim-register": "claim" in kinds,
                   "home-runloop": "member" in kinds}.get(store)
        verdict = authorize(session, {"store": store, "id": sid}, resolver)
        if verdict["decision"] == "tombstone":
            if store == "vm-spine":
                kind_ok = bool({"task", "open_work", "telemetry"} & set(kinds))
            if not kind_ok:
                return None
            return {"hits": [verdict["tombstone"]], "conflicts": [],
                    "total": 1, "flags": []}
        if verdict["decision"] != "allow":
            return None
        if store == "claim-register":
            if sid not in view.data["claims"] or not kind_ok:
                return None
            hit = self._claim_hit(session, resolver, view, sid, verdict, as_of)
        elif store == "vm-spine":
            t = view.data["tasks"].get(sid)
            if t is None or not self._task_in_kinds(t, kinds):
                return None
            hit = self._task_hit(session, resolver, view, sid, verdict, as_of)
        elif store == "home-runloop":
            if sid not in view.data["members"] or not kind_ok:
                return None
            first = view.data["members"][sid][0][1]
            hit = {"kind": "item", "ref": ref, "store": store,
                   "span": "member", "text": None,
                   "revision": view.revision,
                   "valid_from": utc_ts(first.get("at")),
                   "privacy_level": verdict["level"]}
        else:
            return None
        return {"hits": [hit], "conflicts": [], "total": 1, "flags": []}

    @staticmethod
    def _task_in_kinds(t, kinds):
        """Telemetry tasks only when "telemetry" is asked for explicitly;
        "open_work" admits only open non-telemetry tasks."""
        if t["telemetry"]:
            return "telemetry" in kinds
        if "task" in kinds:
            return True
        return "open_work" in kinds and t["open"]

    def _hold_unapproved(self, session, resolver, views, q, kinds):
        """Take the unapproved claims out of this recall (hits, latest,
        conflicts) and count the current ones that matched the query. An
        explicit subject_ref lookup still returns one, with its tier."""
        cr = views.get("claim-register")
        if cr is None or not cr.ok:
            return 0
        allq, keep, held = None, {}, 0
        for cid, v in cr.data["allowed"].items():
            claim = cr.data["claims"].get(cid) or v.get("content")
            if _claim_trust(claim) not in UNAPPROVED:
                keep[cid] = v
                continue
            if "claim" not in kinds or claim.get("status") == "superseded" \
                    or v.get("content_excluded"):
                continue
            if allq is None:
                allq = tokens(q)
                allq = allq | expand_query(q, allq)
            c = v.get("content") or {}
            held += bool(allq & tokens(" ".join(
                redact_refs(session, resolver, str(c.get(k) or ""))
                for k in ("claim", "entity"))))
        cr.data["allowed"] = keep
        return held

    def _recall_rank(self, session, resolver, views, q, kinds, as_of):
        """Matching and scoring run ONLY over items already allowed by
        authorize() (Engine._visibility), on their authorized content —
        never on a denied item (review finding 3: no timing channel)."""
        qt = tokens(q)
        alias = expand_query(q, qt)
        allq = qt | alias
        cands = []
        claims_hits = []
        cr = views.get("claim-register")
        if "claim" in kinds and cr is not None and cr.ok:
            for cid, v in sorted(cr.data["allowed"].items()):
                claim = cr.data["claims"].get(cid)
                if claim is None or claim.get("status") == "superseded" \
                        or v.get("content_excluded"):
                    continue  # absent at as_of / invalidated
                content = v.get("content") or {}
                hit = self._claim_hit(session, resolver, cr, cid, v, as_of)
                if hit["text"] is None:
                    continue
                # match on the REDACTED text the caller would see
                hay = tokens(" ".join([hit["text"]] + [
                    redact_refs(session, resolver, str(content.get(k) or ""))
                    for k in ("entity", "type", "domain", "source")]))
                if not allq & hay:
                    continue
                cands.append((hay, hit))
                claims_hits.append((hit, content))
        sp = views.get("vm-spine")
        if sp is not None and sp.ok:
            for tid, v in sorted(sp.data["allowed"].items()):
                t = sp.data["tasks"].get(tid)
                if t is None or not self._task_in_kinds(t, kinds):
                    continue
                content = v.get("content") or {}
                hit = self._task_hit(session, resolver, sp, tid, v, as_of)
                if hit["text"] is None:
                    continue
                hay = tokens(" ".join([hit["text"]] + [
                    redact_refs(session, resolver, str(content.get(k) or ""))
                    for k in ("program", "owner_surface")]))
                if not allq & hay:
                    continue
                cands.append((hay, hit))
        scored = _idf_rank(qt, cands, alias, length_norm=True)
        scored.sort(key=lambda sh: (-sh[0], sh[1]["store"], sh[1]["ref"],
                                    sh[1]["span"]))
        ranked = [h for _, h in scored]
        # Conflicts: authorized, current, same (entity, type) for a
        # single-valued claim type, overlapping validity at as_of.
        ctypes = set(self.cfg.get("conflict_types", ("STATUS",)))
        groups = {}
        for hit, claim in claims_hits:
            if claim.get("type") not in ctypes:
                continue
            key = (str(claim.get("entity") or "").strip().lower(),
                   claim.get("type"))
            groups.setdefault(key, []).append(hit)
        conflicts = []
        for (entity, ctype), hits in sorted(groups.items()):
            if len({h["text"] for h in hits}) < 2:
                continue
            conflicts.append({
                "subject": f"{entity}|{ctype}",
                "sides": [{"ref": h["ref"], "store": h["store"],
                           "revision": h["revision"],
                           "valid_from": h["valid_from"]}
                          for h in sorted(hits, key=lambda h: h["ref"])]})
        return ranked, conflicts
