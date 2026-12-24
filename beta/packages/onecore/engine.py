#!/usr/bin/env python3
"""engine.py — PAI One Core P1 engine: the ONE library behind pai_boot,
pai_recall and pai_verify (spec PAI_ONE_CORE_SPEC_P0_SCHEMA_V1_1 §2).

CLI (cli.py) and MCP (mcp_server.py) are thin wrappers: they build an
authenticated Session from their own configuration and call
`Engine.call(verb, session, input)`. Nothing else differs.

Invariants this module enforces (spec §2.1–2.8):

- Identity (seat / surface / host) comes ONLY from the Session object.
  Any identity key (seat, surface, host, actor, rights, whoami) anywhere
  in caller input is ERROR E_BAD_INPUT.
- Rights: ONE function, `authorize(session, item, resolver)`, decides
  every item before it can reach any output field (hit content, refs,
  pointers, counts, superseded_by, conflicts, verify refs, card lines).
  The rights model is packages/cabinet/read_api.py's, reused by import:
  effective level = explicit `privacy` field, else namespace default,
  unknown = no read; forgotten members surface only as rule-6
  tombstones; invalidated (superseded) claims serve no content. The
  CURRENT rights/forget/invalidate state is always used — a past as_of
  selects facts, it never restores old rights or forgotten content.
- Stores are wrapped read-only, no new store: claim-register (claims.jsonl
  through the deps.json-pinned claimreg fold, loaded by read_api's own
  pinned loader), vm-spine (sqlite mode=ro&immutable=1), home-runloop
  (cabinet registry only — membership, never content), chief-live
  (sqlite read-only; no namespace default exists, so its items are
  `unknown` and never readable — it contributes health only).
- Telemetry (spec §1.7 #3): a spine task whose CREATING envelope (first
  committed envelope for the task) — or, without an envelopes table,
  whose first event — comes from a producer listed in
  config.telemetry_producers is telemetry. Telemetry tasks are never
  counted as open work, never appear in the boot card's open-items
  block and never appear in recall results unless kinds includes
  "telemetry". Classification uses producer_id / event kind only, never
  title text. Source rows are never modified.
- Every call appends one trace record (session_id, turn_id, verb,
  input sha256, status, returned refs) to config.trace_path (JSONL).

Stdlib only.
"""
import copy
import datetime as _dt
import os
import sys
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
_CABINET = os.path.abspath(os.path.join(_HERE, "..", "cabinet"))
for _p in (_HERE, _CABINET):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import jcs  # noqa: E402
import read_api  # noqa: E402  (packages/cabinet — THE rights model)
import registrar as R  # noqa: E402  (read functions only)
# Everything the old single-file engine offered stays importable from here.
from oc_base import (  # noqa: E402,F401
    DEFAULT_CRITICAL, DEFAULT_STALE_S, DEFAULT_TELEMETRY_PRODUCERS,
    ENVELOPE_MAX_BYTES, ERROR_CODES, EngineError, IDENTITY_KEYS, NoAccess,
    SCHEMA_VERSION, STATUS_CODE, STATUS_ORDER, STORES, Session, UTC, VERBS,
    VERB_RIGHT, _AS_OF_RE, _PATH_KEYS, _SIDE_SUFFIXES, _has_identity_key,
    _norm, _same_file, config_problems, fmt_ts, load_config, parse_ts,
    session_from_config, sha256_hex, split_ref, utc_ts)
from oc_lexicon import (  # noqa: E402,F401
    _ALIASES, _BM25_B, _BM25_K1, _FOLD_FORMS, _GLOSS_ACC, _GLOSS_FOLD,
    _GLOSS_HAND, _GLOSS_MAX, _GLOSS_SRC, _STOPWORDS, _TOKEN_RE,
    _accent_key, _idf_rank, _load_gloss_file, expand, expand_query, fold,
    gloss, tokens)
from oc_stores import (  # noqa: E402,F401
    BOOT_RULES_MAX, RULE_PREFIX, StoreView, TERMINAL_STATES, TRUST_TIERS,
    UNAPPROVED, _before, _claim_trust, _file_sha256, _is_rule,
    _load_chief_live, _load_claim_register, _load_home_runloop,
    _load_vm_spine, _registry_last_at, _sqlite_ro, is_open_state,
    is_telemetry, spine_task_producers)
from oc_rights import (  # noqa: E402,F401
    REDACTED, Resolver, SnapshotReadAPI, _CLAIM_ID_RE, _REF_SCAN_RE,
    _TASK_ID_RE, authorize, item_of_ref, redact_refs, ref_allowed,
    refs_in_text)
from oc_items import ItemsMixin  # noqa: E402,F401
from oc_recall import (  # noqa: E402,F401
    DEFAULT_RECALL_KINDS, EMPTY_RECALL, LATEST_ENTITIES_CAP,
    LATEST_GROUP_MAX, LATEST_OLDER_CAP, OPEN_ITEMS_CAP, RECALL_KINDS,
    RECALL_MAX_BYTES_CAP, RECALL_MAX_BYTES_DEFAULT, RECALL_MAX_HITS_CAP,
    RECALL_MAX_HITS_DEFAULT, RecallMixin)
from oc_boot import (  # noqa: E402,F401
    BootMixin, CARD_MAX_BYTES, CARD_SECTIONS, CARD_VERSION, _SECTION_RE,
    _short_rev)
from oc_verify import DEFAULT_WRITERS, VerifyMixin  # noqa: E402,F401


# ------------------------------------------------------------ engine

class Engine(RecallMixin, BootMixin, VerifyMixin, ItemsMixin):
    def __init__(self, config):
        self.cfg = dict(config)
        self.telemetry_producers = frozenset(
            self.cfg.get("telemetry_producers", DEFAULT_TELEMETRY_PRODUCERS))
        self.telemetry_kinds = frozenset(self.cfg.get("telemetry_kinds", ()))
        self.critical = tuple(self.cfg.get("critical_stores", DEFAULT_CRITICAL))
        th = dict(DEFAULT_STALE_S)
        th.update(self.cfg.get("stale_thresholds_s") or {})
        self.stale_s = th
        self.config_problems = config_problems(self.cfg)

    # -------------------------------------------------- clock

    def now(self):
        fixed = self.cfg.get("clock")
        if fixed:
            return parse_ts(fixed)
        return _dt.datetime.now(UTC).replace(microsecond=0)

    # -------------------------------------------------- snapshot

    def _read_registry(self):
        path = self.cfg.get("registry_path")
        if not path or not os.path.isfile(path):
            return None
        try:
            lines, events = R.read_registry(path)
            R.verify_chain(lines, events)
        except R.RegistryError:
            return None
        return lines, events, (R.head_of(lines) if lines else R.GENESIS_HASH)

    def _snapshot(self, stores, as_of, now, session):
        registry = self._read_registry()
        if registry is None:
            # Registry-side forgets live there: without it no rights
            # decision can be made safely. Fail closed.
            raise EngineError("E_SOURCE_DOWN",
                              "cabinet registry (rights source) unreadable")
        views = {}
        for name in stores:
            v = StoreView(name)
            if name == "claim-register":
                _load_claim_register(self.cfg, as_of, v)
            elif name == "vm-spine":
                _load_vm_spine(self.cfg, as_of, v, self.telemetry_producers,
                               self.telemetry_kinds)
            elif name == "home-runloop":
                _load_home_runloop(self.cfg, as_of, v, registry)
            elif name == "chief-live":
                _load_chief_live(self.cfg, as_of, v)
            views[name] = v
        try:
            api = SnapshotReadAPI(registry, views)
        except (read_api.ReadAPIError, R.RegistryError):
            raise EngineError("E_SOURCE_DOWN",
                              "cabinet registry (rights source) unreadable")
        resolver = Resolver(api, views)
        self._visibility(session, views, resolver, as_of, now)
        return views, resolver, registry

    def _visibility(self, session, views, resolver, as_of, now):
        """Authorize EVERY item of every readable store up front (before
        any matching/scoring — no content-dependent work on items the
        caller may not see), then derive the caller-scoped revision,
        observed_at and freshness from the allowed items only."""
        for name, v in views.items():
            if not v.ok:
                continue
            allowed, fp, times_asof, times_all = {}, [], [], []
            if name == "claim-register":
                for cid in sorted(v.data["claims_now"]):
                    d = authorize(session, {"store": name, "id": cid},
                                  resolver)
                    if d["decision"] != "allow":
                        continue
                    allowed[cid] = d
                    cur = v.data["claims_now"][cid]
                    t_adm = v.data["admit_at"].get(cid)
                    t_inv = parse_ts(cur.get("invalid_at"))
                    times_all += [t for t in (t_adm, t_inv) if t]
                    past = v.data["claims"].get(cid)
                    if past is not None:
                        inv = parse_ts(past.get("invalid_at")) \
                            if past.get("status") == "superseded" else None
                        times_asof += [t for t in (t_adm, inv) if t]
                        fp.append([cid, fmt_ts(t_adm), fmt_ts(inv)])
            elif name == "vm-spine":
                for tid in sorted(v.data["rows"]):
                    d = authorize(session, {"store": name, "id": tid},
                                  resolver)
                    if d["decision"] != "allow":
                        continue
                    allowed[tid] = d
                    ts = self._task_times(v, tid)
                    times_all += ts
                    t = v.data["tasks"].get(tid)
                    if t is not None:
                        tas = [x for x in ts if _before(x, as_of)]
                        times_asof += tas
                        fp.append([tid, self._task_state_at(v, tid, as_of),
                                   sorted(fmt_ts(x) for x in tas)])
            elif name == "home-runloop":
                for mid in sorted(v.data["members"]):
                    d = authorize(session, {"store": name, "id": mid},
                                  resolver)
                    if d["decision"] != "allow":
                        continue
                    allowed[mid] = d
                    ts = [parse_ts(e.get("at"))
                          for _, e in v.data["members"][mid]]
                    ts = [t for t in ts if t]
                    times_all += ts
                    times_asof += ts
                    fp.append([mid, sorted(fmt_ts(t) for t in ts)])
            v.data["allowed"] = allowed
            v.revision = f"{name}:" + sha256_hex(jcs.canonicalize(fp))
            v.observed_at = max(times_asof) if times_asof else None
            v.last_write = max(times_all) if times_all else None
            if v.last_write is None:
                v.fresh = None  # nothing visible: freshness unknown
            else:
                age = (now - v.last_write).total_seconds()
                v.fresh = age <= self.stale_s.get(name, 0)

    @staticmethod
    def _task_times(view, tid):
        row = view.data["rows"][tid]
        ts = [parse_ts(row.get("created_at")), parse_ts(row.get("closed_at"))]
        for a in view.data["attempts"].get(tid, []):
            ts += [parse_ts(a[4]), parse_ts(a[5])]
        for r in view.data["results"].get(tid, []):
            ts.append(parse_ts(r[4]))
        for _k, t in view.data["task_events"].get(tid, []):
            ts.append(t)
        return [t for t in ts if t is not None]

    # -------------------------------------------------- status

    def _finish_status(self, views, critical, data, candidates, flags,
                       empty=None):
        """Apply the §2.3 matrix + precedence. Returns (status, data)."""
        searched = list(views)
        crit = [s for s in critical if s in views]
        down = [s for s in searched if not views[s].ok]
        crit_down = [s for s in crit if not views[s].ok]
        if crit and len(crit_down) == len(crit):
            raise EngineError("E_SOURCE_DOWN",
                              "all critical sources unavailable: "
                              + ", ".join(crit_down))
        for s in down:
            if s not in crit_down:
                flags.append(f"NONCRITICAL_UNAVAILABLE:{s}")
        stale = [s for s in crit if views[s].ok and views[s].fresh is False]
        for s in searched:
            if s not in crit and views[s].ok and views[s].fresh is False:
                flags.append(f"NONCRITICAL_STALE:{s}")
        states = set(candidates)
        if crit_down:
            states.add("PARTIAL")
        if stale:
            states.add("STALE")
        if data is None:
            states.add("NOT_FOUND")
        if not states:
            states.add("OK")
        ordered = [s for s in STATUS_ORDER if s in states]
        status = ordered[0]
        if status == "STALE" and data is None:
            # STALE outranks NOT_FOUND and must carry data: the verb's
            # empty shape (identical for absent and unauthorized refs).
            data = copy.deepcopy(empty) if empty is not None \
                else {"flags": []}
        if data is not None:
            data["flags"] = sorted(set(data.get("flags", [])) | set(flags)
                                   | {s for s in ordered[1:] if s != "OK"})
        return status, data

    # -------------------------------------------------- entry point

    def call(self, verb, session, inp):
        """Run one verb. Always returns a complete envelope dict."""
        now = self.now()
        generated_at = fmt_ts(_dt.datetime.now(UTC)
                              if not self.cfg.get("clock") else now)
        trace = {"trace_id": "tr-" + uuid.uuid4().hex[:16],
                 "session_id": getattr(session, "session_id", None),
                 "turn_id": getattr(session, "turn_id", None),
                 "request_id": None}
        env = {"schema_version": SCHEMA_VERSION, "verb": verb,
               "trace": trace,
               "actor": session.actor() if isinstance(session, Session)
               else {"seat": None, "surface": None, "host": None},
               "status": None, "as_of": None, "generated_at": generated_at,
               "coverage": {"searched": [], "unavailable": []},
               "sources": [],
               "limits": {"data_bytes": 0, "max_bytes": ENVELOPE_MAX_BYTES,
                          "truncated": False, "next_cursor": None},
               "verification": "NONE", "data": None, "error": None}
        refs, extra = [], {}
        try:
            input_bytes = jcs.canonicalize(inp)
        except (jcs.JCSError, TypeError, ValueError):
            input_bytes = repr(inp).encode("utf-8", "replace")
        # re-checked on every call: a link can appear after startup
        self.config_problems = config_problems(self.cfg)
        if self.config_problems:
            env.update(status="ERROR", data=None, sources=[],
                       error={"code": "E_INTERNAL",
                              "message": "invalid engine config: "
                                         + "; ".join(self.config_problems)})
            env["limits"]["data_bytes"] = len(jcs.canonicalize(None))
            return env  # no trace write: the trace path itself is unsafe
        try:
            if isinstance(inp, dict) and isinstance(inp.get("request_id"),
                                                    str):
                trace["request_id"] = inp["request_id"][:128]
            if verb not in VERBS:
                raise EngineError("E_BAD_INPUT", f"unknown verb: {verb!r}")
            if not isinstance(session, Session) or not session.valid():
                raise EngineError("E_AUTH", "no authenticated session")
            if not isinstance(inp, dict):
                raise EngineError("E_BAD_INPUT", "input must be an object")
            bad = _has_identity_key(inp)
            if bad:
                raise EngineError(
                    "E_BAD_INPUT",
                    f"identity key {bad!r} is not accepted in input;"
                    " identity comes from the authenticated session")
            if VERB_RIGHT[verb] not in session.rights:
                raise NoAccess()
            handler = {"pai_boot": self._boot, "pai_recall": self._recall,
                       "pai_verify": self._verify}[verb]
            handler(session, inp, now, env, refs, extra)
        except NoAccess:
            env.update(status="NO_ACCESS", data=None, sources=[],
                       error={"code": "E_RIGHTS",
                              "message": "session lacks the right for this"
                                         " verb/scope"})
            refs.clear()
        except EngineError as e:
            env.update(status="ERROR", data=None, sources=[],
                       error={"code": e.code, "message": e.message})
            env["limits"]["next_cursor"] = None
            env["limits"]["truncated"] = False
            refs.clear()
        except Exception as e:  # noqa: BLE001 — never leak a traceback
            env.update(status="ERROR", data=None, sources=[],
                       error={"code": "E_INTERNAL",
                              "message": f"{type(e).__name__}"})
            refs.clear()
        if env["status"] not in ("ERROR", "NO_ACCESS") \
                and env["status"] != "OK" and env["error"] is None:
            env["error"] = {"code": STATUS_CODE[env["status"]],
                            "message": env["status"].lower().replace("_", " ")}
        env["limits"]["data_bytes"] = len(jcs.canonicalize(env["data"]))
        self._trace(env, verb, input_bytes, refs, extra)
        return env

    # -------------------------------------------------- trace

    def _trace(self, env, verb, input_bytes, refs, extra):
        path = self.cfg.get("trace_path")
        if not path:
            return
        rec = {"at": env["generated_at"],
               "trace_id": env["trace"]["trace_id"],
               "session_id": env["trace"]["session_id"],
               "turn_id": env["trace"]["turn_id"],
               "request_id": env["trace"]["request_id"],
               "surface": env["actor"]["surface"],
               "verb": verb, "input_sha256": sha256_hex(input_bytes),
               "status": env["status"],
               "error_code": (env["error"] or {}).get("code"),
               "refs": sorted(set(refs))}
        rec.update(extra)
        if config_problems(self.cfg):  # last check right before writing
            return
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(jcs.canonical_str(rec) + "\n")

    # -------------------------------------------------- input helpers

    @staticmethod
    def _check_keys(inp, allowed):
        extra = sorted(set(inp) - set(allowed) - {"request_id"})
        if extra:
            raise EngineError("E_BAD_INPUT", f"unknown input keys: {extra}")
        if "request_id" in inp and not isinstance(inp["request_id"], str):
            raise EngineError("E_BAD_INPUT", "request_id must be a string")

    @staticmethod
    def _as_of(inp):
        v = inp.get("as_of")
        if v is None:
            return None
        if not isinstance(v, str) or not _AS_OF_RE.match(v):
            raise EngineError("E_BAD_INPUT",
                              "as_of must be UTC ISO-8601 ending in Z")
        return parse_ts(v)

    def _common(self, env, views, as_of):
        env["coverage"] = {
            "searched": sorted(views),
            "unavailable": sorted(s for s, v in views.items() if not v.ok)}
        srcs = [views[s].source() for s in sorted(views) if views[s].ok]
        env["sources"] = srcs
        if as_of is not None:
            env["as_of"] = fmt_ts(as_of)
        else:
            obs = [views[s].observed_at for s in views
                   if views[s].ok and views[s].observed_at is not None]
            env["as_of"] = fmt_ts(max(obs)) if obs else None


def call(config, verb, session, inp):
    """Module-level convenience: Engine(config).call(...)."""
    return Engine(config).call(verb, session, inp)
