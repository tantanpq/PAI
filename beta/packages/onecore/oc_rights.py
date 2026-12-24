#!/usr/bin/env python3
"""oc_rights.py — THE rights gate: authorize(session, item, resolver)
decides every item before any output field; refs a caller may not see are
redacted. The rules themselves are packages/cabinet/read_api.py's."""
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_CABINET = os.path.abspath(os.path.join(_HERE, "..", "cabinet"))
for _p in (_HERE, _CABINET):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import read_api  # noqa: E402  (packages/cabinet — THE rights model)
import registrar as R  # noqa: E402  (read functions only)
from oc_base import STORES, utc_ts  # noqa: E402

_CLAIM_ID_RE = re.compile(r"^C-\d{4,}$")
_TASK_ID_RE = re.compile(r"^sp-[A-Za-z0-9][A-Za-z0-9._-]*$")


# ------------------------------------------------------------ authorize

class SnapshotReadAPI(read_api.ReadAPI):
    """read_api's rights rules evaluated over THIS request's single
    snapshot read.

    The rule code (explicit field > namespace default > unknown, forget
    tombstones, invalidation bars, registry-side forgets) is read_api's
    own, inherited unchanged. Only the two native-row fetches are bound
    to the bytes the engine already read, so no second store read exists
    that could fail (or disagree) and silently fall back to the
    namespace default (review finding 1: fail-open on a second spine
    read). A store missing from the snapshot yields no row / no claim,
    and authorize() denies such items (fail closed)."""

    def __init__(self, registry, views):
        # The cabinet registry is likewise NOT re-read: the base
        # constructor gets no registry ("" never exists -> empty), and
        # the registry-derived state is rebuilt from the (lines, events)
        # the engine already read and chain-verified for this request
        # (final review finding 1). tests/test_review_fixes.py pins this
        # state equal to a plain ReadAPI over the same file.
        super().__init__(registry_path="", claims_log_path=None,
                         spine_db_path=None, claimreg_path=None)
        lines, events, head = registry
        self._state = R.fold_events(events)
        self._forgotten_registry = R.forgotten_members(events)
        self.registry_head = head
        self.registry_lines = len(lines)
        self._index = {}
        for cab, cdata in self._state["cabinets"].items():
            for m in cdata["members"]:
                self._index.setdefault((m["system"], m["id"]), []).append({
                    "cabinet_id": cab, "relation": m["relation"],
                    "registry_line": m["registry_line"], "kind": m["kind"]})
        for lst in self._index.values():
            lst.sort(key=lambda e: e["registry_line"])
        self._snap = views

    def _load_claims(self):
        v = self._snap.get("claim-register")
        if v is None or not v.ok:
            return {}, {}
        return v.data["claims_now"], v.data["tombstones"]

    def _spine_row(self, task_id):
        v = self._snap.get("vm-spine")
        if v is None or not v.ok:
            self._spine_unavailable = "vm-spine not in this snapshot"
            return None
        row = v.data["rows"].get(task_id)
        return dict(row) if row is not None else None


class Resolver:
    """Request-scoped wrapper over ONE SnapshotReadAPI (current rights
    state). Caches resolve() per (store, id)."""

    def __init__(self, api, views):
        self.api = api
        self.views = views
        self._cache = {}

    def store_ok(self, store):
        v = self.views.get(store)
        return v is not None and v.ok

    def resolve(self, store, native_id):
        key = (store, native_id)
        if key not in self._cache:
            if store in read_api.CONTRACT_NAMESPACE:
                self._cache[key] = self.api.resolve(store, native_id)
            else:
                # A store outside read_api's namespaces: the same rule —
                # no explicit field observed, no ratified default ->
                # unknown -> no read entitlement.
                default = read_api.NAMESPACE_DEFAULTS.get(store)
                self._cache[key] = {
                    "system": store, "id": native_id, "forgotten": False,
                    "effective_privacy": default or "unknown",
                    "content": None}
        return self._cache[key]


def item_of_ref(ref):
    """An emitted reference string -> the item it names, or None.
    Normalized first (surrounding whitespace, store-prefix case);
    '<store>:<id>' always; bare claim ids (C-0001) and bare spine task
    ids (sp-...) too, so a ref can never slip past authorize() by
    dropping its store prefix or padding it."""
    if not isinstance(ref, str):
        return None
    r = ref.strip()
    head, sep, tail = r.partition(":")
    if sep and head.strip().lower() in STORES and tail.strip():
        return {"store": head.strip().lower(), "id": tail.strip()}
    if _CLAIM_ID_RE.match(r.upper()):
        return {"store": "claim-register", "id": r.upper()}
    if _TASK_ID_RE.match(r):
        return {"store": "vm-spine", "id": r}
    return None


_REF_SCAN_RE = re.compile(
    r"(?i)\b(?:claim-register|vm-spine|home-runloop|chief-live)\s*:\s*"
    r"[^\s,;'\"()\[\]{}<>]+"
    r"|\bC-\d{4,}\b"
    r"|\bsp-[A-Za-z0-9][A-Za-z0-9._-]*[A-Za-z0-9]")
REDACTED = "[ref-redacted]"


def refs_in_text(text):
    """Every reference-like token embedded anywhere in a string."""
    if not isinstance(text, str):
        return []
    return [m.group(0) for m in _REF_SCAN_RE.finditer(text)]


def ref_allowed(session, resolver, token):
    item = item_of_ref(token)
    return item is not None and authorize(session, item,
                                          resolver)["decision"] == "allow"


def redact_refs(session, resolver, text):
    """Replace every embedded ref the caller may not see — forbidden,
    forgotten or nonexistent alike, so redaction reveals nothing — with
    REDACTED (final review finding 3)."""
    if not isinstance(text, str):
        return text
    return _REF_SCAN_RE.sub(
        lambda m: m.group(0) if ref_allowed(session, resolver, m.group(0))
        else REDACTED, text)


def authorize(session, item, resolver):
    """THE rights gate (spec §2.4). `item` = {"store", "id"}.

    Returns {"decision": "allow"|"deny"|"tombstone", ...}:
      allow     -> level, content (current; None when invalidated or
                   registry-only), content_excluded
      tombstone -> tombstone (rule-6 closed set) — only to be emitted
                   when the caller asked for that ref by name
      deny      -> nothing; callers must treat the item as nonexistent.

    Fails CLOSED: an item whose store is not readable in this snapshot,
    or whose native record cannot be found there, is denied — a missing
    record never inherits the namespace default.
    """
    if not session or not session.valid():
        return {"decision": "deny"}
    store = item["store"]
    if not resolver.store_ok(store):
        return {"decision": "deny"}
    res = resolver.resolve(store, item["id"])
    if res.get("forgotten"):
        t = res.get("tombstone") or {}
        return {"decision": "tombstone",
                "tombstone": {"kind": "tombstone",
                              "ref": f"{store}:{item['id']}",
                              "store": store,
                              "forgotten_at": utc_ts(t.get("forget_at")),
                              "actor": t.get("actor"), "text": None}}
    if store == "vm-spine" and res.get("content") is None:
        return {"decision": "deny"}          # no row in the snapshot
    if store == "claim-register" and res.get("content") is None \
            and not res.get("content_excluded"):
        return {"decision": "deny"}          # not in the current fold
    if store == "home-runloop" and not res.get("member"):
        return {"decision": "deny"}
    level = res.get("effective_privacy")
    if level not in read_api.LEVELS or level not in session.levels():
        return {"decision": "deny"}
    return {"decision": "allow", "level": level,
            "content": res.get("content"),
            "content_excluded": res.get("content_excluded"),
            "resolved": res}
