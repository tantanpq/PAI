#!/usr/bin/env python3
"""oc_stores.py — reads the four stores (claim register, spine,
run-loop registry, chief) into one StoreView each. Read-only: sqlite is
opened mode=ro&immutable=1 and nothing here writes."""
import copy
import datetime as _dt
import hashlib
import os
import pathlib
import sqlite3
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_CABINET = os.path.abspath(os.path.join(_HERE, "..", "cabinet"))
for _p in (_HERE, _CABINET):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import read_api  # noqa: E402  (packages/cabinet — THE rights model)
from oc_base import EngineError, UTC, fmt_ts, parse_ts  # noqa: E402

TERMINAL_STATES = frozenset(("closed", "done", "completed", "complete",
                             "failed", "cancelled", "canceled",
                             "superseded", "archived", "rejected"))


def _sqlite_ro(path):
    uri = pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro&immutable=1"
    return sqlite3.connect(uri, uri=True)


def _file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------ telemetry

def spine_task_producers(conn):
    """{task_id: (producer_id, kind)} — who CREATED each spine task.

    Primary evidence: the first committed envelope per task (ordered by
    received_at, producer_id, producer_seq). Fallback when the spine has
    no envelopes table: the first event per task (actor, kind). Titles
    are never consulted."""
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    out = {}
    if "envelopes" in tables:
        rows = conn.execute(
            "SELECT task_id, producer_id, kind FROM envelopes"
            " WHERE task_id IS NOT NULL AND lower(disposition)='committed'"
            " ORDER BY received_at, producer_id, producer_seq, envelope_id")
        for tid, prod, kind in rows:
            if tid not in out:
                out[tid] = (prod, kind)
    if "events" in tables:
        for tid, actor, kind in conn.execute(
                "SELECT task_id, actor, kind FROM events"
                " WHERE task_id IS NOT NULL ORDER BY seq"):
            if tid not in out:
                out[tid] = (actor, kind)
    return out


def is_telemetry(producer_kind, telemetry_producers, telemetry_kinds=()):
    if not producer_kind:
        return False
    prod, kind = producer_kind
    if prod in telemetry_producers:
        return True
    return bool(telemetry_kinds) and kind in telemetry_kinds


def is_open_state(state):
    return (state or "").strip().lower() not in TERMINAL_STATES


# ------------------------------------------------------------ stores

class StoreView:
    """One store as read for one request. `revision`, `observed_at`,
    `last_write` and `fresh` are CALLER-SCOPED: computed by
    Engine._visibility() from the items this session may see only
    (review finding 3). `store_last_write` is the store-level value,
    published only to system:read holders (verify {system})."""

    def __init__(self, name):
        self.name = name
        self.ok = False
        self.reason = None
        self.revision = None
        self.observed_at = None
        self.last_write = None
        self.store_last_write = None
        self.fresh = None
        self.pin_ok = None
        self.data = {}

    def source(self):
        return {"store": self.name, "revision": self.revision,
                "observed_at": fmt_ts(self.observed_at),
                "fresh": self.fresh}


TRUST_TIERS = ("external", "model", "tool", "curated", "user")
# Not the person's word and not approved by them: kept out of free recall
# unless asked for (include_unapproved), because a label does not stop a
# model from acting on what it reads.
UNAPPROVED = ("model", "external", "unknown")
RULE_PREFIX = "rule:"      # a standing rule the person confirmed
BOOT_RULES_MAX = 8


def _claim_trust(claim):
    """The claim's trust tier (packages/capsule/trust.py): None when the
    field is absent, 'unknown' when it holds anything else."""
    if not isinstance(claim, dict) or "trust" not in claim:
        return None
    t = claim["trust"]
    return t if isinstance(t, str) and t in TRUST_TIERS else "unknown"


def _is_rule(claim):
    return str(claim.get("entity") or "").strip().casefold().startswith(
        RULE_PREFIX)


def _before(t, as_of):
    return as_of is None or t is None or t <= as_of


def _load_claim_register(cfg, as_of, view):
    c = cfg.get("claim_register") or {}
    log = c.get("claims_log")
    mod_path = read_api._resolve_claimreg_path(c.get("claimreg_path"))
    if not log or not os.path.isfile(log):
        view.reason = "claims-log-not-found"
        return
    if not os.path.isfile(mod_path):
        view.reason = "claimreg-module-not-found"
        return
    pin = read_api._claimreg_pin()
    if pin is not None and _file_sha256(mod_path) != pin:
        view.pin_ok = False
        raise EngineError("E_PIN_MISMATCH",
                          "claimreg module does not match the deps.json pin")
    view.pin_ok = True if pin is not None else None
    try:
        mod = read_api._load_claimreg(mod_path, log)
        events = mod.load_events()
        claims_now = {}
        for cl in mod.fold(copy.deepcopy(events)):
            claims_now[cl["id"]] = cl
        tombstones = mod.forget_tombstones(copy.deepcopy(events))
    except read_api.ReadAPIError as e:
        raise EngineError("E_PIN_MISMATCH", str(e))
    except (Exception, SystemExit) as e:  # noqa: BLE001 — store down
        view.reason = f"claim-register-read-failed: {type(e).__name__}"
        return
    times = [parse_ts(ev.get("at")) for ev in events]
    sel = [ev for ev, t in zip(events, times) if _before(t, as_of)]
    all_times = [t for t in times if t is not None]
    admit_at, writer = {}, {}
    for ev in events:
        if ev.get("event") == "ADMIT" and isinstance(ev.get("claim"), dict):
            cid = ev["claim"].get("id")
            if cid and cid not in admit_at:
                admit_at[cid] = parse_ts(ev.get("at"))
                writer[cid] = ev.get("writer")
    claims = {}
    for cl in mod.fold(copy.deepcopy(sel)):
        cid = cl.get("id")
        if isinstance(cid, str) and "#dup" not in cid:
            claims[cid] = cl
    view.ok = True
    view.store_last_write = max(all_times) if all_times else None
    view.data = {"claims": claims, "claims_now": claims_now,
                 "tombstones": tombstones, "admit_at": admit_at,
                 "writer": writer}


def _load_vm_spine(cfg, as_of, view, telemetry_producers, telemetry_kinds):
    path = (cfg.get("vm_spine") or {}).get("db")
    if not path or not os.path.isfile(path):
        view.reason = "spine-db-not-found"
        return
    try:
        conn = _sqlite_ro(path)
        try:
            conn.row_factory = sqlite3.Row
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if "tasks" not in tables:
                view.reason = "spine-no-tasks-table"
                return
            tasks = [dict(r) for r in conn.execute(
                "SELECT * FROM tasks ORDER BY task_id")]
            conn.row_factory = None
            producers = spine_task_producers(conn)
            task_events = {}
            last = None
            if "events" in tables:
                for tid, kind, at in conn.execute(
                        "SELECT task_id, kind, at FROM events ORDER BY seq"):
                    t = parse_ts(at)
                    if t is not None and (last is None or t > last):
                        last = t
                    if tid is not None:
                        task_events.setdefault(tid, []).append((kind, t))
            attempts, results, evidence = {}, {}, {}
            if "attempts" in tables:
                for r in conn.execute(
                        "SELECT attempt_id, task_id, n, executor, started_at,"
                        " ended_at, exit_kind, receipt_ref, receipt_sha256"
                        " FROM attempts ORDER BY task_id, n, attempt_id"):
                    attempts.setdefault(r[1], []).append(r)
            if "results" in tables:
                for r in conn.execute(
                        "SELECT result_id, task_id, attempt_id, status,"
                        " recorded_at FROM results"
                        " ORDER BY task_id, recorded_at, result_id"):
                    results.setdefault(r[1], []).append(r)
            if "result_evidence" in tables:
                for r in conn.execute(
                        "SELECT result_id, level, ref, sha256 FROM"
                        " result_evidence ORDER BY result_id, level, ref"):
                    evidence.setdefault(r[0], []).append(r)
        finally:
            conn.close()
    except sqlite3.Error as e:
        view.reason = f"spine-read-failed: {type(e).__name__}"
        return
    view.ok = True
    rows = {}
    selected = {}
    for row in tasks:
        tid = row["task_id"]
        rows[tid] = row
        created = parse_ts(row.get("created_at"))
        if created is not None and (last is None or created > last):
            last = created
        if not _before(created, as_of):
            continue
        closed = parse_ts(row.get("closed_at"))
        if as_of is not None and closed is not None and closed > as_of:
            open_ = True  # closed only after as_of: open at as_of
        else:
            open_ = is_open_state(row.get("state")) and closed is None
        selected[tid] = {
            "row": row, "created_at": created, "closed_at": closed,
            "open": open_, "producer": producers.get(tid),
            "telemetry": is_telemetry(producers.get(tid),
                                      telemetry_producers, telemetry_kinds)}
    view.store_last_write = last
    view.data = {"rows": rows, "tasks": selected, "attempts": attempts,
                 "results": results, "evidence": evidence,
                 "task_events": task_events}


def _registry_last_at(lines_events):
    ts = [parse_ts(ev.get("at")) for ev in lines_events]
    ts = [t for t in ts if t is not None]
    return max(ts) if ts else None


def _load_home_runloop(cfg, as_of, view, registry):
    if registry is None:
        view.reason = "registry-unreadable"
        return
    lines, events, head = registry
    view.ok = True
    view.store_last_write = _registry_last_at(events)
    members = {}
    for i, ev in enumerate(events, start=1):
        m = ev.get("member") if isinstance(ev.get("member"), dict) else None
        if not m or m.get("system") != "home-runloop":
            continue
        if not _before(parse_ts(ev.get("at")), as_of):
            continue
        members.setdefault(m.get("id"), []).append((i, ev))
    view.data = {"members": members}


def _load_chief_live(cfg, as_of, view):
    path = (cfg.get("chief_live") or {}).get("db")
    if not path:
        view.reason = "not-configured"
        return
    if not os.path.isfile(path):
        view.reason = "chief-live-db-not-found"
        return
    try:
        conn = _sqlite_ro(path)
        try:
            conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        finally:
            conn.close()
    except sqlite3.Error as e:
        view.reason = f"chief-live-read-failed: {type(e).__name__}"
        return
    view.ok = True
    view.store_last_write = _dt.datetime.fromtimestamp(
        os.path.getmtime(path), UTC)
    view.data = {}
