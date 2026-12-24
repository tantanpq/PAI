#!/usr/bin/env python3
"""oc_verify.py — the pai_verify verb: one ref's evidence and lifecycle,
or the health of the whole system."""
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from oc_base import (  # noqa: E402
    EngineError, NoAccess, STORES, fmt_ts, parse_ts, split_ref, utc_ts)
from oc_items import ItemsMixin  # noqa: E402
from oc_rights import (  # noqa: E402
    authorize, item_of_ref, ref_allowed, refs_in_text)

DEFAULT_WRITERS = {"claim-register": "claimreg.py",
                   "vm-spine": "spine-writer-shadow-1a",
                   "home-runloop": None, "chief-live": None}


class VerifyMixin:
    # -------------------------------------------------- pai_verify

    def _verify(self, session, inp, now, env, refs, extra):
        if "system" in inp:
            self._check_keys(inp, ("system",))
            if inp["system"] is not True:
                raise EngineError("E_BAD_INPUT", "system must be true")
            if "system:read" not in session.rights:
                raise NoAccess()
            return self._verify_system(session, now, env)
        self._check_keys(inp, ("ref", "as_of"))
        ref = inp.get("ref")
        store, nid = split_ref(ref)
        if store is None:
            raise EngineError("E_BAD_INPUT",
                              "verify needs {ref, as_of?} with ref"
                              " '<store>:<id>' or {system: true}")
        as_of = self._as_of(inp)
        # claim-register and vm-spine are always read too, so refs
        # EMITTED in evidence can be authorized against their own store
        # (review finding 2); coverage/status concern the asked store.
        load = STORES
        views_all, resolver, registry = self._snapshot(load, as_of, now,
                                                       session)
        views = {store: views_all[store]}
        try:
            self._common(env, views, as_of)
            data = self._verify_ref(session, resolver, views[store], store,
                                    nid, as_of)
        finally:
            resolver.api.close()
        found = data is not None
        # A denied or absent ref is never echoed back — not in data, not
        # in the trace (review finding 4).
        status, data = self._finish_status(
            views, (store,), data, set(), [],
            {"ref": None, "lifecycle": "UNVERIFIED", "evidence": [],
             "flags": []})
        env["status"], env["data"] = status, data
        if found:
            refs.append(ref)

    def _authorized_evidence(self, session, resolver, evidence, as_of):
        """Keep an evidence entry only if (a) every ref it would emit —
        the whole `ref` (normalized) and every ref-like token embedded in
        `ref`, `evidence_id` or `owner` — is allowed for this caller
        (review findings 2 / final 3), and (b) with as_of, it was read
        back at or before as_of (no post-as_of evidence, final 5).
        Plain file pointers belong to the already-authorized parent."""
        out = []
        for e in evidence:
            if as_of is not None:
                rb = parse_ts(e.get("readback_at"))
                if rb is None or rb > as_of:
                    continue
            item = item_of_ref(e.get("ref"))
            if item is not None and authorize(
                    session, item, resolver)["decision"] != "allow":
                continue
            toks = []
            for k in ("ref", "evidence_id", "owner"):
                toks += refs_in_text(e.get(k))
            if not all(ref_allowed(session, resolver, t) for t in toks):
                continue
            out.append(e)
        return out

    def _verify_ref(self, session, resolver, view, store, nid, as_of):
        if not view.ok:
            return None
        ref = f"{store}:{nid}"
        verdict = authorize(session, {"store": store, "id": nid}, resolver)
        if verdict["decision"] == "tombstone":
            return {"ref": ref, "lifecycle": "UNVERIFIED", "evidence": [],
                    "tombstone": verdict["tombstone"], "flags": ["FORGOTTEN"]}
        if verdict["decision"] != "allow":
            return None
        if store == "vm-spine":
            if nid not in view.data["tasks"]:
                return None
            return self._lifecycle_task(
                view, nid, as_of,
                lambda ev: self._authorized_evidence(session, resolver, ev,
                                                     as_of))
        if store == "claim-register":
            if nid not in view.data["claims"]:
                return None
            content = verdict.get("content")
            flags = ["NOT_A_WORK_ITEM"]
            ev = []
            if isinstance(content, dict) and content.get("source"):
                ev.append({"evidence_id": ref,
                           "owner": view.data["writer"].get(nid),
                           "kind": "claim_source",
                           "ref": content.get("source"), "sha256": None,
                           "readback_at": fmt_ts(
                               view.data["admit_at"].get(nid))})
            if verdict.get("content_excluded"):
                flags.append("SUPERSEDED")
            return {"ref": ref, "lifecycle": "UNVERIFIED",
                    "evidence": self._authorized_evidence(session, resolver,
                                                          ev, as_of),
                    "flags": flags}
        if store == "home-runloop":
            if nid not in view.data["members"]:
                return None
            ev = []
            for line_no, e in view.data["members"][nid]:
                m = re.match(r"^sha256:([0-9a-f]{64})@(.+)$",
                             str(e.get("evidence") or ""))
                ev.append({"evidence_id": f"registry-line-{line_no}",
                           "owner": e.get("actor"),
                           "kind": f"registry_{str(e.get('type')).lower()}",
                           "ref": e.get("cabinet_id"),
                           "sha256": m.group(1) if m else None,
                           "readback_at": utc_ts(m.group(2)) if m else None})
            return {"ref": ref, "lifecycle": "UNVERIFIED",
                    "evidence": self._authorized_evidence(session, resolver,
                                                          ev, as_of),
                    "flags": ["REGISTRY_ONLY"]}
        return None

    @staticmethod
    def _lifecycle_task(view, tid, as_of=None, evidence_filter=None):
        """Lifecycle AT as_of: attempts, receipts, results and evidence
        recorded after as_of are invisible, and a task closed after as_of
        was still open then (review finding 6)."""
        t = view.data["tasks"][tid]
        row = t["row"]

        def seen(ts):
            if as_of is None:
                return True
            d = parse_ts(ts)
            return d is not None and d <= as_of

        attempts = [a for a in view.data["attempts"].get(tid, [])
                    if seen(a[4])]
        results = [r for r in view.data["results"].get(tid, [])
                   if seen(r[4])]
        # same as-of state the recall text and the revision use
        state = (ItemsMixin._task_state_at(view, tid, as_of) or "") \
            .strip().upper()
        started = any(a[4] for a in attempts) or any(
            k in ("START", "CLAIM") and t_ is not None
            and (as_of is None or t_ <= as_of)
            for k, t_ in view.data["task_events"].get(tid, []))
        evidence = []
        for (aid, _t, _n, executor, st, ended, _x, rref, rsha) in attempts:
            if rref and seen(ended or st):
                evidence.append({"evidence_id": aid, "owner": executor,
                                 "kind": "attempt_receipt", "ref": rref,
                                 "sha256": rsha,
                                 "readback_at": utc_ts(ended or st)})
        last_status = None
        for (rid, _t, _a, rstatus, recorded) in results:
            last_status = (rstatus or "").strip().upper()
            for (_r, level, eref, esha) in view.data["evidence"].get(rid, []):
                evidence.append({"evidence_id": f"{rid}:{level}",
                                 "owner": row.get("owner_surface"),
                                 "kind": level, "ref": eref, "sha256": esha,
                                 "readback_at": utc_ts(recorded)})
        # The lifecycle is computed ONLY from evidence the caller may see
        # (final review finding 4): a REVIEWED / OWNER_ACCEPTED claim
        # always comes with its visible evidence.
        if evidence_filter is not None:
            evidence = evidence_filter(evidence)
        levels = {str(e["kind"] or "").strip().lower() for e in evidence
                  if e["kind"] != "attempt_receipt"}
        running_states = ("RUNNING", "CLAIMED", "STARTED")
        if last_status is not None:
            if last_status in ("FAILED", "ERROR"):
                lc = "FAILED"
            elif last_status in ("CANCELLED", "CANCELED"):
                lc = "CANCELLED"
            elif "owner_accepted" in levels:
                lc = "OWNER_ACCEPTED"
            elif "reviewed" in levels:
                lc = "REVIEWED"
            else:
                lc = "RESULT_AVAILABLE"
        elif state in ("CANCELLED", "CANCELED"):
            lc = "CANCELLED"
        elif state == "FAILED":
            lc = "FAILED"
        elif started or (as_of is None and state in running_states):
            lc = "RUNNING_OBSERVED"
        elif state in ("QUEUED", "REGISTERED", "") or (
                as_of is not None and state in running_states):
            lc = "QUEUED"
        else:
            lc = "UNVERIFIED"
        evidence.sort(key=lambda e: (e["evidence_id"], e["kind"]))
        flags = ["TELEMETRY"] if t["telemetry"] else []
        return {"ref": f"vm-spine:{tid}", "lifecycle": lc,
                "evidence": evidence, "flags": flags}

    def _verify_system(self, session, now, env):
        views, resolver, _ = self._snapshot(STORES, None, now, session)
        resolver.api.close()
        self._common(env, views, None)
        writers = dict(DEFAULT_WRITERS)
        writers.update(self.cfg.get("writers") or {})
        stores = []
        for s in sorted(views):
            v = views[s]
            reasons = []
            # Store-level health (system:read scope): the store's own
            # last write, not the caller-scoped view used in sources.
            lw = v.store_last_write if v.ok else None
            fresh = None
            if lw is not None:
                fresh = (now - lw).total_seconds() <= self.stale_s.get(s, 0)
            entry = {"name": s, "fresh": fresh, "last_write": fmt_ts(lw),
                     "writer": writers.get(s), "pin_ok": None}
            if not v.ok:
                reasons.append(f"unavailable: {v.reason}")
            elif lw is None:
                reasons.append("no write timestamp observed")
            if entry["writer"] is None:
                reasons.append("writer not established (P0a ledger)")
            if s == "claim-register" and v.pin_ok is not None:
                entry["pin_ok"] = v.pin_ok
            else:
                reasons.append("no pin defined for this store"
                               if s != "claim-register"
                               else "pin not checked")
            if reasons:
                entry["unknown_reason"] = "; ".join(reasons)
            stores.append(entry)
        data = {"whoami": {"seat": session.seat, "surface": session.surface,
                           "host": session.host,
                           "rights": sorted(session.rights)},
                "clock_skew_ms": {"VM_HOME": None,
                                  "unknown_reason": "no VM clock probe in"
                                                    " P1 (read-only, no"
                                                    " network)"},
                "stores": stores, "flags": []}
        status, data = self._finish_status(views, self.critical, data,
                                           set(), [])
        env["status"], env["data"] = status, data
