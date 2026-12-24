#!/usr/bin/env python3
"""oc_base.py — what every One Core module shares: error types, UTC time,
the Session, the config file and its startup check, ref splitting.
No store, no scoring, no rights decision lives here."""
import datetime as _dt
import hashlib
import json
import os
import re
import uuid

SCHEMA_VERSION = "pai.v1.1"
VERBS = ("pai_boot", "pai_recall", "pai_verify")
VERB_RIGHT = {"pai_boot": "boot", "pai_recall": "recall",
              "pai_verify": "verify"}
STORES = ("claim-register", "vm-spine", "home-runloop", "chief-live")

STATUS_ORDER = ("ERROR", "NO_ACCESS", "PARTIAL", "CONFLICT", "STALE",
                "NOT_FOUND", "OK")
STATUS_CODE = {"PARTIAL": "E_PARTIAL", "CONFLICT": "E_CONFLICT",
               "STALE": "E_STALE", "NOT_FOUND": "E_NOT_FOUND",
               "NO_ACCESS": "E_RIGHTS"}
ERROR_CODES = ("E_BAD_INPUT", "E_SCHEMA", "E_AUTH", "E_TIMEOUT", "E_LIMIT",
               "E_PIN_MISMATCH", "E_SOURCE_DOWN", "E_INTERNAL")

IDENTITY_KEYS = frozenset(("seat", "surface", "host", "actor", "rights",
                           "whoami"))

DEFAULT_STALE_S = {
    "claim-register": 24 * 3600,
    "vm-spine": 3600,
    "home-runloop": 3600,
    "chief-live": 15 * 60,
    "capsule": 26 * 3600,
    "rooms": 7 * 24 * 3600,
}
DEFAULT_TELEMETRY_PRODUCERS = ("vm-cron-tap", "vm-dispatch-tap")
DEFAULT_CRITICAL = ("claim-register", "vm-spine")
ENVELOPE_MAX_BYTES = 4096  # boot / verify data budget

_AS_OF_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,9})?Z$")


class EngineError(Exception):
    """A request-level failure mapped to status ERROR."""

    def __init__(self, code, message):
        super().__init__(message)
        assert code in ERROR_CODES, code
        self.code = code
        self.message = message


class NoAccess(Exception):
    pass


# ------------------------------------------------------------ time

UTC = _dt.timezone.utc


def parse_ts(s):
    """ISO-8601 -> aware UTC datetime, or None when absent/unparsable.
    A naive timestamp is read as UTC."""
    if not isinstance(s, str) or not s.strip():
        return None
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        d = _dt.datetime.fromisoformat(t)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=UTC)
    return d.astimezone(UTC)


def fmt_ts(d):
    return None if d is None else d.astimezone(UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def utc_ts(s):
    """Normalize any ISO timestamp string to UTC `...Z` (None stays None;
    an unparsable value becomes None)."""
    return fmt_ts(parse_ts(s))


# ------------------------------------------------------------ session

class Session:
    """An AUTHENTICATED caller identity, built by a wrapper from its own
    configuration — never from tool/CLI arguments."""

    def __init__(self, seat, surface, host, rights, session_id=None,
                 turn_id=1, authenticated=True):
        self.seat = seat
        self.surface = surface
        self.host = host
        self.rights = frozenset(rights or ())
        self.session_id = session_id or ("ss-" + uuid.uuid4().hex[:16])
        self.turn_id = int(turn_id)
        self.authenticated = bool(authenticated)

    def valid(self):
        return (self.authenticated
                and all(isinstance(v, str) and v
                        for v in (self.seat, self.surface, self.host)))

    def levels(self):
        return {r[len("level:"):] for r in self.rights
                if r.startswith("level:")}

    def actor(self):
        return {"seat": self.seat, "surface": self.surface,
                "host": self.host}


def session_from_config(block, surface, session_id=None, turn_id=1):
    """Wrapper helper: the session block of a wrapper's config file.
    `surface` is fixed by the wrapper itself (cli / mcp)."""
    if not isinstance(block, dict):
        return None
    return Session(seat=block.get("seat"), surface=surface,
                   host=block.get("host"), rights=block.get("rights", ()),
                   session_id=session_id or block.get("session_id"),
                   turn_id=turn_id, authenticated=True)


# ------------------------------------------------------------ config

_PATH_KEYS = (("registry_path",), ("trace_path",),
              ("claim_register", "claims_log"),
              ("claim_register", "claimreg_path"),
              ("vm_spine", "db"), ("chief_live", "db"),
              ("boot", "l0_pack"), ("boot", "agents"))


def load_config(path):
    """Read a JSON config; relative store paths resolve against the
    config file's directory."""
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    base = os.path.dirname(os.path.abspath(path))
    for keys in _PATH_KEYS:
        holder = cfg
        for k in keys[:-1]:
            holder = holder.get(k) if isinstance(holder, dict) else None
        if isinstance(holder, dict) and isinstance(holder.get(keys[-1]), str):
            p = os.path.expanduser(holder[keys[-1]])
            if not os.path.isabs(p):
                p = os.path.normpath(os.path.join(base, p))
            holder[keys[-1]] = p
    return cfg


# ------------------------------------------------------------ helpers

def sha256_hex(b):
    return hashlib.sha256(b).hexdigest()


def _has_identity_key(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k.lower() in IDENTITY_KEYS:
                return k
            hit = _has_identity_key(v)
            if hit:
                return hit
    elif isinstance(obj, list):
        for v in obj:
            hit = _has_identity_key(v)
            if hit:
                return hit
    return None


def split_ref(ref):
    """'<store>:<native id>' -> (store, id). Native ids may contain ':'."""
    if not isinstance(ref, str):
        return None, None
    for s in STORES:
        if ref.startswith(s + ":") and len(ref) > len(s) + 1:
            return s, ref[len(s) + 1:]
    return None, None


# ------------------------------------------------------------ config guard

_SIDE_SUFFIXES = ("", "-wal", "-shm", "-journal", ".lock")


def _norm(p):
    return os.path.normcase(os.path.realpath(os.path.abspath(p)))


def _same_file(a, b):
    try:
        return os.path.exists(a) and os.path.exists(b) \
            and os.path.samefile(a, b)
    except OSError:
        return False


def config_problems(cfg):
    """Startup validation. The trace sink is the engine's ONLY write
    path, so it must never resolve to (or inside) a configured store or
    card source — or a store's SQLite / lock sidecar (review finding 5)."""
    problems = []
    trace = cfg.get("trace_path")
    if not trace:
        return problems
    if not isinstance(trace, str):
        return ["trace_path must be a string"]
    t = _norm(trace)
    stores = []
    for keys in (("registry_path",), ("claim_register", "claims_log"),
                 ("claim_register", "claimreg_path"), ("vm_spine", "db"),
                 ("chief_live", "db"), ("boot", "l0_pack"),
                 ("boot", "agents")):
        holder = cfg
        for k in keys:
            holder = holder.get(k) if isinstance(holder, dict) else None
        if isinstance(holder, str) and holder:
            stores.append((".".join(keys), _norm(holder)))
    for name, s in stores:
        for suf in _SIDE_SUFFIXES:
            target = _norm(s + suf) if suf else s
            # path equality/containment AND file identity (st_dev +
            # st_ino via samefile): a hard link to a store has a
            # different path but is the same file (final finding 2).
            if t == target or t.startswith(target + os.sep) \
                    or _same_file(trace, target):
                problems.append(f"trace_path aliases store {name}")
                break
    return problems
