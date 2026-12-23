#!/usr/bin/env python3
"""PAI Capsule v1: export, validate and import a portable bundle of one
person's PAI stores (contract: SPEC.md, schema: capsule.schema.v1.json).

  python -m packages.capsule.capsule validate BUNDLE_DIR
  python -m packages.capsule.capsule export --config CONFIG --out DIR [--id ID]
  python -m packages.capsule.capsule import BUNDLE_DIR --to DIR [--claimreg PATH]

(also `python -m packages.onecore.cli capsule ...`, the future `pai capsule`).
Stdlib only. Exit 0 = valid / done, 1 = invalid, 2 = usage or I/O error."""
import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA_PATH = os.path.join(HERE, "capsule.schema.v1.json")
SCHEMA_VERSION = "1.0.0"
SUPPORTED_MAJOR = 1
PRODUCER = {"tool": "pai-capsule", "version": SCHEMA_VERSION}
DECISION_TYPES = ("INTENT", "DECISION")
# engine settings that change what a capsule means (open work, decisions,
# conflicts, staleness): carried in manifest.settings, restored on import
SETTINGS = ("decision_types", "conflict_types", "telemetry_producers",
            "critical_stores", "stale_thresholds_s")

# bundle layout: relative path -> (kind, required)
LAYOUT = {
    "claims/events.jsonl": ("claim_events", True),
    "records/claims.jsonl": ("claim_view", True),
    "spine/spine.sql": ("spine_sql", True),
    "records/items.jsonl": ("spine_items", True),
    "registry/registry.jsonl": ("registry", True),
    "boot/l0_card.md": ("l0_card", True),
    "boot/agents.md": ("agents_card", False),
    "rooms/rooms.jsonl": ("rooms", False),
}
# one-way migrations from an older MAJOR to the next one: none yet (v1 is
# the first contract). A minor bump only adds optional fields/files.
MIGRATIONS = {}
LEVELS = ("house", "private", "secret-pointer")
DEFAULT_RIGHTS = ("boot", "recall", "verify", "level:house")


def level_of(rec):
    """The rights model of packages/cabinet/read_api.py: an ABSENT
    privacy field takes the namespace default (house, ratified for
    claim-register and vm-spine); a PRESENT value that is not a contract
    level (null, a typo, 'public') is 'unknown', which nobody may read
    and no export ever ships (deny by default)."""
    if "privacy" not in rec:
        return "house"
    v = rec["privacy"]
    return v if isinstance(v, str) and v in LEVELS else "unknown"


class CapsuleError(Exception):
    pass


# ------------------------------------------------------------ JSON Schema
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool,
          "null": type(None)}


def _is(v, t):
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, _TYPES[t])


def check(v, s, root, path="$"):
    """Errors of value v against schema s (the stdlib subset in the
    schema's description). Returns a list of 'path: message'."""
    if "$ref" in s:
        name = s["$ref"].split("/")[-1]
        return check(v, root["$defs"][name], root, path)
    errs = []
    if "oneOf" in s:
        ok = [i for i, sub in enumerate(s["oneOf"]) if not check(v, sub, root,
                                                                path)]
        if len(ok) != 1:
            errs.append(f"{path}: matches {len(ok)} of oneOf")
        return errs
    if "type" in s:
        ts = s["type"] if isinstance(s["type"], list) else [s["type"]]
        if not any(_is(v, t) for t in ts):
            return [f"{path}: expected {'/'.join(ts)}"]
    if "const" in s and v != s["const"]:
        errs.append(f"{path}: must be {s['const']!r}")
    if "enum" in s and v not in s["enum"]:
        errs.append(f"{path}: not one of {s['enum']}")
    if "pattern" in s and isinstance(v, str) and not re.search(s["pattern"],
                                                               v):
        errs.append(f"{path}: does not match {s['pattern']}")
    if "minimum" in s and _is(v, "number") and v < s["minimum"]:
        errs.append(f"{path}: below {s['minimum']}")
    if isinstance(v, dict):
        for k in s.get("required", []):
            if k not in v:
                errs.append(f"{path}: missing {k}")
        props = s.get("properties", {})
        extra = s.get("additionalProperties", True)
        for k, x in v.items():
            if k in props:
                errs += check(x, props[k], root, f"{path}.{k}")
            elif extra is False:
                errs.append(f"{path}: unknown field {k}")
            elif isinstance(extra, dict):
                errs += check(x, extra, root, f"{path}.{k}")
    if isinstance(v, list) and "items" in s:
        for i, x in enumerate(v):
            errs += check(x, s["items"], root, f"{path}[{i}]")
    return errs


def load_schema():
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        return json.load(f)


# ------------------------------------------------------------ helpers
def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _now():
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _jsonl(rows):
    return "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n"
                   for r in rows).encode("utf-8")


def _read_jsonl(b):
    out = []
    for n, line in enumerate(b.decode("utf-8").splitlines(), 1):
        if line.strip():
            try:
                out.append(json.loads(line))
            except ValueError as e:
                raise CapsuleError(f"line {n}: not JSON ({e})")
    return out


def _records(kind, b):
    if kind in ("claim_events", "claim_view", "spine_items", "registry",
                "rooms"):
        return sum(1 for ln in b.decode("utf-8").splitlines() if ln.strip())
    if kind == "spine_sql":
        return b.count(b"\nINSERT INTO \"tasks\"") + \
            (1 if b.startswith(b"INSERT INTO \"tasks\"") else 0)
    return 1


# ------------------------------------------------------------ the fold
def fold(events, decision_types=DECISION_TYPES):
    """Claim views from the claim-register event log, in admit order.
    ADMIT opens a claim (valid_from = its own valid_from, else the event
    time); INVALIDATE with `by` closes it as superseded by that claim,
    with reason 'forget' and no `by` it is forgotten (text dropped), else
    invalidated. LINK/UNLINK (cabinet links) do not change a claim."""
    views, order = {}, []
    for e in events:
        ev = e.get("event")
        if ev == "ADMIT":
            c = e["claim"]
            cid = c["id"]
            if cid in views:
                raise CapsuleError(f"claim {cid} admitted twice")
            views[cid] = {
                "ref": f"claim-register:{cid}", "id": cid,
                "type": c["type"], "entity": c["entity"],
                "text": c["claim"],
                "valid_from": c.get("valid_from") or e["at"],
                "valid_to": None, "superseded_by": None, "state": "current",
                "level": level_of(c),
                "source": c.get("source"),
                "is_decision": c["type"] in decision_types}
            order.append(cid)
        elif ev == "INVALIDATE":
            v = views.get(e["id"])
            if v is None:
                raise CapsuleError(f"INVALIDATE of unknown claim {e['id']}")
            v["valid_to"] = e["at"]
            if e.get("by"):
                v["superseded_by"] = f"claim-register:{e['by']}"
                v["state"] = "superseded"
            elif e.get("reason") == "forget":
                v["state"], v["text"] = "forgotten", None
            else:
                v["state"] = "invalidated"
    for v in views.values():
        sup = v["superseded_by"]
        if sup and sup.split(":", 1)[1] not in views:
            raise CapsuleError(f"{v['ref']} superseded by unknown {sup}")
    return [views[c] for c in order]


def spine_items(conn):
    have = {r[1] for r in conn.execute("PRAGMA table_info(tasks)")}
    cols = [c if c in have else "NULL" for c in (
        "task_id", "title", "state", "owner_surface", "program",
        "created_at", "closed_at", "privacy")]   # older spines: no privacy
    rows = conn.execute(f"SELECT {', '.join(cols)} FROM tasks "
                        "ORDER BY task_id").fetchall()
    # no privacy column = absent field (house); a NULL in the column is a
    # present-but-invalid value (unknown), as read_api reads the row
    return [{"ref": f"vm-spine:{t}", "task_id": t, "title": ti, "state": st,
             "owner": ow, "program": pr, "created_at": ca, "closed_at": cl,
             "level": level_of({"privacy": pv} if "privacy" in have else {})}
            for t, ti, st, ow, pr, ca, cl, pv in rows]


def spine_sql(db_path):
    """Deterministic text dump of the spine (sqlite iterdump)."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return ("\n".join(conn.iterdump()) + "\n").encode("utf-8")
    finally:
        conn.close()


_SQL_DENY = {getattr(sqlite3, n) for n in (
    "SQLITE_ATTACH", "SQLITE_DETACH") if hasattr(sqlite3, n)}
_SQL_PRAGMA_OK = {"foreign_keys"}   # iterdump writes PRAGMA foreign_keys=OFF


def _authorizer(action, arg1, arg2, dbname, source):
    """A bundle's SQL may create tables and insert rows, nothing else that
    reaches outside the target db (no ATTACH, no extension loading, no
    pragma beyond the one iterdump writes)."""
    if action in _SQL_DENY:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_PRAGMA and arg1 not in _SQL_PRAGMA_OK:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and arg2 == "load_extension":
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _run_sql(conn, sql_bytes):
    conn.set_authorizer(_authorizer)
    try:
        conn.executescript(sql_bytes.decode("utf-8"))
    finally:
        conn.set_authorizer(None)


def _sql_conn(sql_bytes):
    conn = sqlite3.connect(":memory:")
    _run_sql(conn, sql_bytes)
    return conn


# ------------------------------------------------------------ export

def share_levels(share):
    """`share` -> the set of levels an export may carry. Default house
    only; 'all' = every contract level. 'unknown' is never shareable."""
    if share in (None, "house"):
        return {"house"}
    if share == "all":
        return set(LEVELS)
    lv = set(share.split(",") if isinstance(share, str) else share)
    bad = lv - set(LEVELS)
    if bad:
        raise CapsuleError(f"not a level: {sorted(bad)}")
    return lv


def _mentions(text, ids):
    """True when one of `ids` occurs in `text` as a whole id (C-0012 is
    not C-00123)."""
    return any(re.search(re.escape(i) + r"(?![0-9])", text) for i in ids)


def _filter_claims(raw, allowed):
    """Drop every claim whose level is not allowed, with all events about
    it. A kept claim superseded by a dropped one stays closed but loses
    the pointer (state invalidated): the replacement's id is not shared.
    Returns (bytes, dropped ids); the bytes are untouched when nothing
    is dropped (lossless)."""
    events = _read_jsonl(raw)
    drop = {e["claim"]["id"] for e in events if e.get("event") == "ADMIT"
            and level_of(e["claim"]) not in allowed}
    if not drop:
        return raw, drop
    out = []
    for e in events:
        ev = e.get("event")
        if ev == "ADMIT" and e["claim"]["id"] in drop:
            continue
        if ev == "INVALIDATE":
            if e.get("id") in drop:
                continue
            if e.get("by") in drop:     # no note: it may name the new one
                e = {"event": "INVALIDATE", "at": e["at"], "id": e["id"],
                     "by": None, "reason": "superseded-unshared"}
            elif _mentions(json.dumps(e, ensure_ascii=False), drop):
                continue
        elif ev != "ADMIT" and _mentions(json.dumps(e, ensure_ascii=False),
                                         drop):
            continue
        out.append(e)
    return _jsonl(out), drop


def _filter_spine(sql, allowed):
    """Drop spine tasks whose level is not allowed, with every row of any
    table keyed by their task_id. Untouched (lossless) when nothing is
    dropped."""
    conn = _sql_conn(sql)
    try:
        drop = [i["task_id"] for i in spine_items(conn)
                if i["level"] not in allowed]
        if not drop:
            return sql, set()
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "ORDER BY name")]
        cols = {t: {r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')}
                for t in tables}
        rids = []           # results of a dropped task, and their evidence
        if "task_id" in cols.get("results", ()):
            q = ",".join("?" * len(drop))
            rids = [r[0] for r in conn.execute(
                f"SELECT result_id FROM results WHERE task_id IN ({q})",
                drop)]
        if "parent_task_id" in cols.get("tasks", ()):
            conn.executemany("UPDATE tasks SET parent_task_id = NULL "
                             "WHERE parent_task_id = ?", [(d,) for d in drop])
        for t in tables:
            if "task_id" in cols[t]:
                conn.executemany(f'DELETE FROM "{t}" WHERE task_id = ?',
                                 [(d,) for d in drop])
            if "result_id" in cols[t] and rids:
                conn.executemany(f'DELETE FROM "{t}" WHERE result_id = ?',
                                 [(r,) for r in rids])
        conn.commit()
        return ("\n".join(conn.iterdump()) + "\n").encode("utf-8"), set(drop)
    finally:
        conn.close()


def _filter_registry(raw, ids):
    """Drop registry events (cabinet links, forgets) whose member is a
    dropped record: its id does not leave the machine either. The kept
    events are re-chained (prev_hash) so the registry still verifies."""
    if not ids:
        return raw
    sys.path.insert(0, os.path.join(HERE, "..", "cabinet"))
    import registrar as R
    _, events = R.parse_registry_bytes(raw)
    out, head = [], R.GENESIS_HASH
    for ev in events:
        m = ev.get("member") if isinstance(ev.get("member"), dict) else {}
        if m.get("id") in ids or f"{m.get('system')}:{m.get('id')}" in ids:
            continue
        ev = dict(ev, prev_hash=head)
        line = R.serialize_event(ev).encode("utf-8")
        out.append(line)
        head = R.line_hash(line)
    kept = R.parse_registry_bytes(b"".join(ln + b"\n" for ln in out))
    R.verify_chain(*kept)
    R.fold_events(kept[1])
    return b"".join(ln + b"\n" for ln in out)


def export(config_path, out_dir, capsule_id=None, created_at=None,
           host_label=None, share=None):
    """Write a v1 bundle from a One Core config's stores. Rights filter,
    deny by default: only `share` levels leave the machine (default
    house; 'all' for a full private backup); 'unknown' never does.
    Within that, lossless: the event log is copied byte for byte when
    nothing is filtered, the spine as a SQL dump."""
    allowed = share_levels(share)
    with open(config_path, encoding="utf-8") as f:
        cfg = json.load(f)
    base = os.path.dirname(os.path.abspath(config_path))

    def p(x):
        if not x:
            return None
        x = os.path.expanduser(x)
        return x if os.path.isabs(x) else os.path.join(base, x)
    cr = cfg.get("claim_register") or {}
    boot = cfg.get("boot") or {}
    src = {"claims/events.jsonl": p(cr.get("claims_log")),
           "registry/registry.jsonl": p(cfg.get("registry_path")),
           "boot/l0_card.md": p(boot.get("l0_pack")),
           "boot/agents.md": p(boot.get("agents"))}
    data = {}
    for rel, path in src.items():
        if path and os.path.isfile(path):
            with open(path, "rb") as f:
                data[rel] = f.read()
        elif LAYOUT[rel][1]:
            raise CapsuleError(f"missing store for {rel}: {path}")
    db = p((cfg.get("vm_spine") or {}).get("db"))
    if not db or not os.path.isfile(db):
        raise CapsuleError(f"missing spine db: {db}")
    data["spine/spine.sql"] = spine_sql(db)
    data["claims/events.jsonl"], cdrop = _filter_claims(
        data["claims/events.jsonl"], allowed)
    data["spine/spine.sql"], sdrop = _filter_spine(data["spine/spine.sql"],
                                                   allowed)
    data["registry/registry.jsonl"] = _filter_registry(
        data["registry/registry.jsonl"],
        {f"claim-register:{c}" for c in cdrop}
        | {f"vm-spine:{t}" for t in sdrop})
    dtypes = list(cfg["decision_types"] if "decision_types" in cfg
                  else DECISION_TYPES)
    views = fold(_read_jsonl(data["claims/events.jsonl"]), tuple(dtypes))
    data["records/claims.jsonl"] = _jsonl(views)
    conn = _sql_conn(data["spine/spine.sql"])
    items = spine_items(conn)
    conn.close()
    data["records/items.jsonl"] = _jsonl(items)
    levels = sorted({v["level"] for v in views} | {i["level"] for i in items}
                    | {"house"})
    files = {}
    for rel, b in sorted(data.items()):
        os.makedirs(os.path.join(out_dir, os.path.dirname(rel)),
                    exist_ok=True)
        with open(os.path.join(out_dir, rel), "wb") as f:
            f.write(b)
        files[rel] = {"sha256": _sha(b), "bytes": len(b),
                      "records": _records(LAYOUT[rel][0], b),
                      "kind": LAYOUT[rel][0]}
    producer = dict(PRODUCER)
    if host_label:
        producer["host_label"] = host_label
    man = {"schema": "pai.capsule", "schema_version": SCHEMA_VERSION,
           "capsule_id": capsule_id or cfg.get("capsule") or "capsule",
           "created_at": created_at or _now(), "producer": producer,
           "rights": {"default_level": "house", "scopes": levels,
                      "excluded": sorted((set(LEVELS) | {"unknown"})
                                         - allowed)},
           "files": files,
           "provenance": {"source_capsule": str(cfg.get("capsule") or "")},
           "migrations": [],
           "settings": dict({k: cfg[k] for k in SETTINGS if k in cfg},
                            decision_types=dtypes)}
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8",
              newline="\n") as f:
        json.dump(man, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    return man


# ------------------------------------------------------------ validate
def validate(bundle_dir):
    """{'ok': bool, 'errors': [...], 'warnings': [...], 'counts': {...}}"""
    errs, warn, counts = [], [], {}
    root = load_schema()
    mp = os.path.join(bundle_dir, "manifest.json")
    try:
        with open(mp, encoding="utf-8") as f:
            man = json.load(f)
    except (OSError, ValueError) as e:
        return {"ok": False, "errors": [f"manifest.json: {e}"],
                "warnings": [], "counts": {}}
    if not isinstance(man, dict):
        return {"ok": False, "errors": ["manifest.json: not an object"],
                "warnings": [], "counts": {}}
    links = [os.path.relpath(os.path.join(dp, x), bundle_dir)
             for dp, ds, fs in os.walk(bundle_dir) for x in ds + fs
             if os.path.islink(os.path.join(dp, x))]
    if links:   # a link could make import read files outside the bundle
        return {"ok": False, "errors": [f"{x}: symlink not allowed"
                                        for x in links],
                "warnings": [], "counts": {}}
    ver = str(man.get("schema_version", ""))
    major = ver.split(".")[0]
    if major.isdigit() and int(major) != SUPPORTED_MAJOR:
        need = "migration" if int(major) < SUPPORTED_MAJOR else "newer tool"
        return {"ok": False, "errors": [f"schema_version {ver}: needs {need}"
                                        f" (this tool reads {SUPPORTED_MAJOR}"
                                        ".x)"], "warnings": [], "counts": {}}
    errs += [f"manifest {e}" for e in check(man, root["$defs"]["manifest"],
                                            root)]
    if ver and ver != SCHEMA_VERSION and not errs:
        warn.append(f"schema_version {ver} != {SCHEMA_VERSION}: unknown "
                    "optional fields are kept as-is")
    files = man.get("files") if isinstance(man.get("files"), dict) else {}
    data = {}
    for rel, (kind, required) in LAYOUT.items():
        if rel not in files:
            if required:
                errs.append(f"{rel}: required file not in manifest")
            continue
        fp = os.path.join(bundle_dir, rel)
        if not os.path.isfile(fp):
            errs.append(f"{rel}: listed but missing")
            continue
        with open(fp, "rb") as f:
            b = f.read()
        ent = files[rel] if isinstance(files[rel], dict) else {}
        if _sha(b) != ent.get("sha256"):
            errs.append(f"{rel}: sha256 mismatch")
        if len(b) != ent.get("bytes"):
            errs.append(f"{rel}: size {len(b)} != manifest {ent.get('bytes')}")
        try:
            nrec = _records(kind, b)
        except UnicodeDecodeError:
            errs.append(f"{rel}: not UTF-8")
            continue
        if nrec != ent.get("records"):
            errs.append(f"{rel}: {nrec} records != manifest "
                        f"{ent.get('records')}")
        data[rel] = b
    for rel in files:
        if rel not in LAYOUT:
            errs.append(f"{rel}: not a v1 bundle file")
    on_disk = set()
    for dp, _, fs in os.walk(bundle_dir):
        for fn in fs:
            on_disk.add(os.path.relpath(os.path.join(dp, fn), bundle_dir)
                        .replace(os.sep, "/"))
    for rel in sorted(on_disk - set(files) - {"manifest.json"}):
        errs.append(f"{rel}: on disk but not in manifest")
    rights = man.get("rights") if isinstance(man.get("rights"), dict) else {}
    scopes = set(rights.get("scopes") or [])

    def rows(rel, defname):
        if rel not in data:
            return []
        try:
            rs = _read_jsonl(data[rel])
        except (CapsuleError, UnicodeDecodeError) as e:
            errs.append(f"{rel}: {e}")
            return []
        for i, r in enumerate(rs, 1):
            errs.extend(f"{rel}:{i} {e}" for e in check(
                r, root["$defs"][defname], root)[:3])
        counts[rel] = len(rs)
        return rs
    events = rows("claims/events.jsonl", "claim_event")
    views = rows("records/claims.jsonl", "claim_view")
    items = rows("records/items.jsonl", "spine_item")
    for r in rows("rooms/rooms.jsonl", "room"):
        if isinstance(r, dict) and (r.get("level") or "house") not in scopes:
            errs.append(f"room {r.get('room_id')}: level not in "
                        "rights.scopes")
    settings = man.get("settings") if isinstance(man.get("settings"),
                                                 dict) else {}
    if "claims/events.jsonl" in data and not any(e.startswith("claims/events.jsonl") for e in errs):
        try:
            want = fold(events, tuple(settings.get("decision_types")
                                      or DECISION_TYPES))
            if [json.dumps(v, sort_keys=True) for v in want] != \
                    [json.dumps(v, sort_keys=True) for v in views]:
                errs.append("records/claims.jsonl: differs from the fold of "
                            "claims/events.jsonl")
        except CapsuleError as e:
            errs.append(f"claims/events.jsonl: {e}")
    for v in views:
        if v.get("valid_to") and str(v["valid_to"]) < str(v["valid_from"]):
            errs.append(f"{v.get('ref')}: valid_to before valid_from")
        if v.get("level") not in scopes:
            errs.append(f"{v.get('ref')}: level {v.get('level')} not in "
                        "rights.scopes")
    if "spine/spine.sql" in data:
        try:
            conn = _sql_conn(data["spine/spine.sql"])
            got = spine_items(conn)
            conn.close()
            if [json.dumps(x, sort_keys=True) for x in got] != \
                    [json.dumps(x, sort_keys=True) for x in items]:
                errs.append("records/items.jsonl: differs from spine/spine.sql")
        except (sqlite3.Error, UnicodeDecodeError) as e:
            errs.append(f"spine/spine.sql: {e}")
    for i in items:
        if i.get("level") not in scopes:
            errs.append(f"{i.get('ref')}: level {i.get('level')} not in "
                        "rights.scopes")
    counts["decisions"] = sum(1 for v in views if v.get("is_decision"))
    counts["superseded"] = sum(1 for v in views
                               if v.get("state") == "superseded")
    return {"ok": not errs, "errors": errs, "warnings": warn,
            "counts": counts}


# ------------------------------------------------------------ import
def import_bundle(bundle_dir, dest_dir, claimreg_path=None, rights=None):
    """Validate, then lay the bundle out as One Core stores under dest_dir
    and write dest_dir/config.json (relative paths). Returns its path."""
    if os.path.isdir(dest_dir) and os.listdir(dest_dir):
        raise CapsuleError(f"{dest_dir} is not empty: import into an empty "
                           "dir (nothing was written)")
    res = validate(bundle_dir)
    if not res["ok"]:
        raise CapsuleError("invalid bundle: " + "; ".join(res["errors"][:5]))
    with open(os.path.join(bundle_dir, "manifest.json"),
              encoding="utf-8") as f:
        man = json.load(f)

    def rd(rel):
        with open(os.path.join(bundle_dir, rel), "rb") as f:
            return f.read()

    def wr(rel, b):
        path = os.path.join(dest_dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b)
        return path
    wr("claim-register/claims.jsonl", rd("claims/events.jsonl"))
    wr("registry/REGISTRY.jsonl", rd("registry/registry.jsonl"))
    wr("boot/L0_PACK_CURRENT.md", rd("boot/l0_card.md"))
    has_agents = "boot/agents.md" in man["files"]
    if has_agents:
        wr("boot/AGENTS.md", rd("boot/agents.md"))
    db = os.path.join(dest_dir, "spine", "spine.db")
    os.makedirs(os.path.dirname(db), exist_ok=True)
    conn = sqlite3.connect(db)
    _run_sql(conn, rd("spine/spine.sql"))
    conn.commit()
    conn.close()
    return write_config(dest_dir, man["capsule_id"], claimreg_path,
                        has_agents, rights, man.get("settings"))


def write_config(dest_dir, capsule_id, claimreg_path=None, has_agents=False,
                 rights=None, settings=None):
    """dest_dir/config.json for the engine layout under dest_dir, every
    store path relative to it (the dir can move). The session reads
    house only unless `rights` says more."""
    if claimreg_path is None:
        sys.path.insert(0, os.path.join(HERE, "..", "cabinet"))
        import read_api
        claimreg_path = read_api._resolve_claimreg_path()
    cfg = {"registry_path": "registry/REGISTRY.jsonl",
           "claim_register": {"claims_log": "claim-register/claims.jsonl",
                              "claimreg_path": claimreg_path},
           "vm_spine": {"db": "spine/spine.db"},
           "chief_live": {"db": None},
           "boot": {"l0_pack": "boot/L0_PACK_CURRENT.md",
                    "agents": "boot/AGENTS.md" if has_agents else None},
           "boot_card_source": "L0_PACK",
           "trace_path": "trace/onecore-trace.jsonl",
           "critical_stores": ["claim-register", "vm-spine"],
           "decision_types": list(DECISION_TYPES),
           "session": {"seat": "local", "host": "local",
                       "rights": list(rights or DEFAULT_RIGHTS)},
           "capsule": capsule_id}
    cfg.update(settings or {})
    path = os.path.join(dest_dir, "config.json")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
        f.write("\n")
    return path


SPINE_SCHEMA = os.path.join(HERE, "spine_schema.sql")
EMPTY_CARD = """# L0 PACK

## CARD:IDENTITY
(Write who you are and how the assistant should talk to you.)

## CARD:FORBIDDEN
(Write what the assistant must never do without asking.)

## CARD:STATUS_RULE
Read live status first; check claims and tasks against it.
"""
EMPTY_AGENTS = """# AGENTS

## CARD:CLI
(Write which assistant or tool does what.)
"""


def init(dest_dir, capsule_id="capsule", claimreg_path=None):
    """A new, empty capsule: the engine layout (no claims, no tasks, an
    empty registry, a card to fill in) and its config.json. Refuses a
    non-empty dir. Returns the config path."""
    if os.path.isdir(dest_dir) and os.listdir(dest_dir):
        raise CapsuleError(f"{dest_dir} is not empty (nothing was written)")
    for rel in ("claim-register/claims.jsonl", "registry/REGISTRY.jsonl"):
        os.makedirs(os.path.dirname(os.path.join(dest_dir, rel)),
                    exist_ok=True)
        open(os.path.join(dest_dir, rel), "wb").close()
    os.makedirs(os.path.join(dest_dir, "boot"), exist_ok=True)
    with open(os.path.join(dest_dir, "boot", "L0_PACK_CURRENT.md"), "w",
              encoding="utf-8", newline="\n") as f:
        f.write(EMPTY_CARD)
    with open(os.path.join(dest_dir, "boot", "AGENTS.md"), "w",
              encoding="utf-8", newline="\n") as f:
        f.write(EMPTY_AGENTS)
    os.makedirs(os.path.join(dest_dir, "spine"), exist_ok=True)
    conn = sqlite3.connect(os.path.join(dest_dir, "spine", "spine.db"))
    with open(SPINE_SCHEMA, "rb") as f:
        _run_sql(conn, f.read())
    conn.commit()
    conn.close()
    return write_config(dest_dir, capsule_id, claimreg_path, has_agents=True)


# ------------------------------------------------------------ CLI
def main(argv=None):
    ap = argparse.ArgumentParser(prog="pai capsule",
                                 description="PAI Capsule v1 bundle tool")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate")
    p.add_argument("bundle")
    p = sub.add_parser("export")
    p.add_argument("--config", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--id")
    p.add_argument("--share", default="house",
                   help="levels to export: house (default), all, or a "
                        "comma list; unknown-level records never leave")
    p = sub.add_parser("init", help="create an empty capsule + config")
    p.add_argument("dir", nargs="?",
                   help="default: $PAI_HOME, else ~/.pai")
    p.add_argument("--id", default="capsule")
    p.add_argument("--claimreg")
    p = sub.add_parser("import")
    p.add_argument("bundle")
    p.add_argument("--to", required=True)
    p.add_argument("--claimreg")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "validate":
            r = validate(a.bundle)
            print(json.dumps(r, ensure_ascii=False, indent=1))
            return 0 if r["ok"] else 1
        if a.cmd == "export":
            if os.path.exists(a.out) and os.listdir(a.out):
                raise CapsuleError(f"{a.out} is not empty")
            m = export(a.config, a.out, a.id, share=a.share)
            print(json.dumps({"capsule_id": m["capsule_id"], "files": {
                k: v["records"] for k, v in m["files"].items()}}))
            return 0
        if a.cmd == "init":
            d = a.dir or os.path.abspath(os.path.expanduser(
                os.environ.get("PAI_HOME") or os.path.join("~", ".pai")))
            print(json.dumps({"config": init(d, a.id, a.claimreg)}))
            return 0
        path = import_bundle(a.bundle, a.to, a.claimreg)
        print(json.dumps({"config": path}))
        return 0
    except (CapsuleError, OSError) as e:
        print(json.dumps({"ok": False, "error": str(e)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
