#!/usr/bin/env python3
"""Everyday commands for a person running PAI on their own machine.

  pai add "ENTITY" "TEXT" [--decision] [--source S]   admit one claim
  pai replace C-0012 "TEXT" [--source S]              new claim replaces old
      both take --origin user|curated|tool|model|external and --from C-1,C-2;
      a write below the person's level may wait instead (see trust.py)
  pai pending [list|show Q-0001|approve Q-0001 ...|reject Q-0001 ...]
  pai pending notes                                   AI notes not approved
                                                      (approve C-0005 ...)
  pai forget C-0012 --purge --yes                     remove the text for good
  pai chats import EXPORT.zip|conversations.json      list chats to review
  pai doctor                                          check the install
  pai nightly                                         validate + refresh Lite
                                                      + rule scan + lint

All of them work on the capsule of the one config (--config,
$PAI_ONECORE_CONFIG, else $PAI_HOME/config.json). Nothing here uses the
network. `chats import` only READS an export you downloaded from ChatGPT
or Claude and writes a local review list ($PAI_HOME/inbox/chats.md): no
chat text becomes a claim until you `pai add` it yourself, and the inbox
is never part of a capsule export or PAI Lite."""
import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import capsule as C  # noqa: E402
import trust as T  # noqa: E402

DECISION_TYPE = "INTENT"        # the claim register's decision type
FACT_TYPE = "STATUS"


def _now():
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cfg(path):
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    base = os.path.dirname(os.path.abspath(path))

    def p(x):
        if not x:
            return None
        x = os.path.expanduser(x)
        return x if os.path.isabs(x) else os.path.join(base, x)
    return cfg, p


def _log(config):
    cfg, p = _cfg(config)
    return p((cfg.get("claim_register") or {}).get("claims_log"))


def _events(log):
    if not os.path.isfile(log):
        return []
    with open(log, "rb") as f:
        return C._read_jsonl(f.read())


def _next_id(events):
    n = [int(e["claim"]["id"][2:]) for e in events
         if e.get("event") == "ADMIT"
         and re.match(r"^C-\d+$", e["claim"].get("id", ""))]
    return f"C-{(max(n) + 1) if n else 1:04d}"


def _append(log, rows):
    """Append events, then fold the whole log: a bad append is rolled
    back (the file is truncated to its old size). Call it under
    trust.lock(log) when another process may write too."""
    size = os.path.getsize(log) if os.path.isfile(log) else 0
    with open(log, "a", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    try:
        C.fold(_events(log))
    except C.CapsuleError:
        with open(log, "r+b") as f:
            f.truncate(size)
        raise


def add(config, entity, text, decision=False, source=None, at=None,
        trust=None, origin=None):
    """Admit one claim, ungated (the CLI goes through trust.submit)."""
    log = _log(config)
    with T.lock(log):
        cid = _next_id(_events(log))
        body = {"id": cid, "type": DECISION_TYPE if decision else FACT_TYPE,
                "entity": entity.strip(), "claim": text.strip(),
                "status": "current", "source": source or "pai-add"}
        if trust:
            body["trust"] = trust
        if origin:
            body["origin"] = origin
        _append(log, [{"event": "ADMIT", "at": at or _now(),
                       "writer": "pai-add", "claim": body}])
    return cid


def replace(config, old_id, text, source=None, at=None, trust=None,
            origin=None):
    log = _log(config)
    with T.lock(log):
        events = _events(log)
        views = {v["id"]: v for v in C.fold(events)}
        old = views.get(old_id)
        if old is None or old["state"] != "current":
            raise C.CapsuleError(f"{old_id} is not a current claim")
        raw = next(e["claim"] for e in events if e.get("event") == "ADMIT"
                   and e["claim"]["id"] == old_id)
        cid = _next_id(events)
        at = at or _now()
        body = {"id": cid, "type": raw["type"], "entity": raw["entity"],
                "claim": text.strip(), "status": "current",
                "source": source or "pai-replace"}
        if "privacy" in raw:
            body["privacy"] = raw["privacy"]
        if trust:
            body["trust"] = trust
        if origin:
            body["origin"] = origin
        _append(log, [{"event": "ADMIT", "at": at, "writer": "pai-replace",
                       "claim": body},
                      {"event": "INVALIDATE", "at": at, "id": old_id,
                       "by": cid, "note": "replaced"}])
    return cid


# ------------------------------------------------------------ chats

def _load_export(path):
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            name = next((n for n in z.namelist()
                         if n.rsplit("/", 1)[-1] == "conversations.json"),
                        None)
            if name is None:
                raise C.CapsuleError("no conversations.json in the zip")
            return json.loads(z.read(name).decode("utf-8-sig"))
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def _day(v):
    if isinstance(v, (int, float)):
        return _dt.datetime.fromtimestamp(v, _dt.timezone.utc).strftime(
            "%Y-%m-%d")
    return str(v or "")[:10]


def parse_chats(data):
    """ChatGPT (mapping of message nodes) and Claude (chat_messages)
    exports -> [{date, title, messages, first}] (first user message,
    cut to 200 chars)."""
    out = []
    for c in data if isinstance(data, list) else []:
        if not isinstance(c, dict):
            continue
        if "mapping" in c:                                   # ChatGPT
            msgs = []
            for node in (c.get("mapping") or {}).values():
                m = (node or {}).get("message") or {}
                role = (m.get("author") or {}).get("role")
                parts = (m.get("content") or {}).get("parts") or []
                text = " ".join(p for p in parts if isinstance(p, str))
                if role in ("user", "assistant") and text.strip():
                    msgs.append((m.get("create_time") or 0, role, text))
            msgs.sort(key=lambda x: x[0] or 0)
            title, date = c.get("title"), _day(c.get("create_time"))
        elif "chat_messages" in c:                           # Claude
            msgs = [(m.get("created_at"), m.get("sender"),
                     m.get("text") or "") for m in c["chat_messages"]
                    if (m.get("text") or "").strip()]
            msgs = [(t, "user" if s == "human" else s, x)
                    for t, s, x in msgs]
            title, date = c.get("name"), _day(c.get("created_at"))
        else:
            continue
        first = next((x for _, r, x in msgs if r == "user"), "")
        out.append({"date": date, "title": " ".join(
            str(title or "(untitled)").split()), "messages": len(msgs),
            "first": " ".join(first.split())[:200]})
    return sorted(out, key=lambda r: r["date"], reverse=True)


def chats_import(path, home):
    chats = parse_chats(_load_export(path))
    inbox = os.path.join(home, "inbox")
    os.makedirs(inbox, exist_ok=True)
    dest = os.path.join(inbox, "chats.md")
    lines = ["# Chats to review (local only, never exported)", "",
             f"From {os.path.basename(path)} · {len(chats)} chats · "
             f"{_now()[:10]}", "",
             "Nothing here is a claim yet. For anything worth keeping, run "
             '`pai add "ENTITY" "TEXT"` (add `--decision` for a decision).',
             ""]
    for c in chats:
        lines.append(f"- {c['date']} · {c['title']} · {c['messages']} msgs"
                     + (f"\n  > {c['first']}" if c["first"] else ""))
    with open(dest, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return {"chats": len(chats), "inbox": dest}


# ------------------------------------------------------------ doctor

def doctor(config, app_root=None):
    """[(status, check, detail)], status OK / WARN / FAIL."""
    out = []
    v = sys.version_info
    out.append(("OK" if v >= (3, 10) else "FAIL", "python",
                f"{v.major}.{v.minor}.{v.micro}"))
    sys.path.insert(0, os.path.join(HERE, "..", "cabinet"))
    import read_api
    cr = read_api._resolve_claimreg_path()
    if not os.path.isfile(cr):
        out.append(("FAIL", "claim module", f"missing: {cr}"))
    else:
        pin = read_api._claimreg_pin()
        with open(cr, "rb") as f:
            got = hashlib.sha256(f.read()).hexdigest()
        out.append(("OK" if pin in (None, got) else "FAIL", "claim module",
                    "pin ok" if pin in (None, got) else "sha256 != pin"))
    try:
        import zoneinfo
        zoneinfo.ZoneInfo("America/Los_Angeles")
        out.append(("OK", "time zones", "available"))
    except Exception:  # noqa: BLE001
        out.append(("WARN", "time zones",
                    f'missing: "{sys.executable}" -m pip install tzdata'))
    if not config or not os.path.isfile(config):
        out.append(("FAIL", "config", f"none (run: pai init) {config or ''}"))
        return out
    out.append(("OK", "config", config))
    cfg, p = _cfg(config)
    for name, path in (("claims", p(cfg["claim_register"]["claims_log"])),
                       ("registry", p(cfg["registry_path"])),
                       ("spine", p(cfg["vm_spine"]["db"])),
                       ("boot card", p(cfg["boot"]["l0_pack"]))):
        out.append(("OK" if path and os.path.isfile(path) else "FAIL", name,
                    path or "-"))
    try:
        n = len(C.fold(_events(p(cfg["claim_register"]["claims_log"]))))
        out.append(("OK", "claim log", f"{n} claims fold cleanly"))
        out.append(("OK", "trust", ", ".join(
            f"{t} {k}" for t, k in T.counts(config).items() if k) or "-"))
    except Exception as e:  # noqa: BLE001
        out.append(("FAIL", "claim log", str(e)[:120]))
    try:
        conn = sqlite3.connect(f"file:{p(cfg['vm_spine']['db'])}?mode=ro",
                               uri=True)
        conn.execute("SELECT count(*) FROM tasks").fetchone()
        conn.close()
        out.append(("OK", "spine", "readable"))
    except Exception as e:  # noqa: BLE001
        out.append(("FAIL", "spine", str(e)[:120]))
    try:
        sys.path.insert(0, os.path.join(HERE, "..", "onecore"))
        import engine
        eng = engine.Engine(engine.load_config(config))
        ses = engine.session_from_config(cfg.get("session"), "cli")
        env = eng.call("pai_boot", ses, {})
        out.append(("OK" if env["status"] in ("OK", "STALE", "DEGRADED")
                    else "FAIL", "boot", env["status"]
                    + (f" {env['error']['message']}" if env.get("error")
                       else "")))
    except Exception as e:  # noqa: BLE001
        out.append(("FAIL", "boot", str(e)[:120]))
    return out


# ------------------------------------------------------------ nightly

class _Stop(Exception):
    pass


def _upkeep(config, home):
    """Propose-only: new rule candidates, the lint report, RULES.md. A
    failure here is reported and never fails the nightly."""
    out = {}
    try:
        import lint
        import rules
        r = rules.scan(config, home)
        out["rules_proposed"] = len(r["proposed"])
        out["rules_md"] = "updated" if rules.render(config, home) \
            else "has unsynced edits"
        out["pending"] = len(T.pending(home))
        out["lint"] = len(lint.report(config, home))
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)[:200]
    return out


def nightly(config, home):
    """Validate the capsule (export to a temp bundle + validate), then
    refresh PAI Lite into $PAI_HOME/lite/latest (the old one becomes
    lite/previous), then propose rules and lint. Logs one line to $PAI_HOME/logs/nightly.log."""
    import lite
    tmp = tempfile.mkdtemp(prefix="pai-nightly-")
    res = {"at": _now()}
    try:
        b = os.path.join(tmp, "bundle")
        C.export(config, b)
        v = C.validate(b)
        res["valid"] = v["ok"]
        if not v["ok"]:          # keep the last good PAI Lite files
            res.update(ok=False, error="; ".join(v["errors"][:3]))
            raise _Stop()
        new = os.path.join(tmp, "lite")
        res["lite"] = lite.export(config, new)
        ld = os.path.join(home, "lite")
        os.makedirs(ld, exist_ok=True)
        latest, prev = os.path.join(ld, "latest"), os.path.join(ld, "previous")
        if os.path.isdir(latest):
            if os.path.isdir(prev):
                shutil.rmtree(prev)       # generated files, rebuilt nightly
            os.replace(latest, prev)
        shutil.copytree(new, latest)
        res["ok"] = bool(v["ok"])
        res["upkeep"] = _upkeep(config, home)
    except _Stop:
        pass
    except Exception as e:  # noqa: BLE001
        res.update(ok=False, error=str(e)[:200])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(os.path.join(home, "logs"), exist_ok=True)
    with open(os.path.join(home, "logs", "nightly.log"), "a",
              encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(res, ensure_ascii=False) + "\n")
    return res


# ------------------------------------------------------------ CLI

def main(cmd, argv, config, home):
    needs_config = cmd in ("add", "replace", "nightly", "pending", "forget")
    if needs_config and (not config or not os.path.isfile(config)):
        print(json.dumps({"ok": False, "error": "no PAI config yet: run "
                          "`pai init` first"}), file=sys.stderr)
        return 2
    try:
        return _main(cmd, argv, config, home)
    except (C.CapsuleError, OSError, ValueError) as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False),
              file=sys.stderr)
        return 2


def _main(cmd, argv, config, home):
    if cmd in ("add", "replace"):
        ap = argparse.ArgumentParser(prog=f"pai {cmd}")
        ap.add_argument("entity" if cmd == "add" else "id")
        ap.add_argument("text")
        if cmd == "add":
            ap.add_argument("--decision", action="store_true")
        ap.add_argument("--source")
        ap.add_argument("--origin", choices=T.TIERS)
        ap.add_argument("--from", dest="derived", default="")
        a = ap.parse_args(argv)
        derived = [x for x in a.derived.split(",") if x]
        if cmd == "add":
            r = T.submit(config, home, a.entity, a.text, a.decision,
                         a.source, origin=a.origin, derived=derived)
        else:
            r = T.submit(config, home, "", a.text, source=a.source,
                         replaces=a.id, origin=a.origin, derived=derived)
            if "admitted" in r and r["trust"] == "user":
                import learn    # a replace is the person correcting PAI
                learn.signal(home, "correction",
                             {"replaced": a.id, "by": r["admitted"]})
        print(json.dumps(r, ensure_ascii=False))
        return 0
    if cmd == "pending":
        ap = argparse.ArgumentParser(prog="pai pending")
        ap.add_argument("act", nargs="?", default="list",
                        choices=["list", "show", "approve", "reject",
                                 "notes"])
        ap.add_argument("id", nargs="*")
        a = ap.parse_args(argv)
        if a.act == "list":
            for r in T.pending(home):
                q = r["request"]
                # a quarantined text may be aimed at the AI reading this
                # list: it is shown only by `pending show`
                print(json.dumps({
                    "id": r["id"], "trust": q["trust"],
                    "quarantined": r["quarantined"], "reasons": r["reasons"],
                    "entity": None if r["quarantined"] else q["entity"],
                    "text": None if r["quarantined"] else q["text"],
                    "replaces": q["replaces"],
                    # ids only: an AI may be reading this list
                    "on_record_now": [x["id"] for x in
                                      T.affected(config, q)]},
                    ensure_ascii=False))
            return 0
        if a.act == "notes":
            # the same words an AI may be reading here are kept out of
            # recall, so only the person gets them printed
            T.require_user(config, "reading unapproved notes")
            for c in T.notes(config):
                print(json.dumps({"id": c["id"], "trust": T.tier_of(c),
                                  "entity": c["entity"],
                                  "text": c["claim"]}, ensure_ascii=False))
            return 0
        if not a.id:
            raise T.TrustError(f"pending {a.act} needs an id")
        if a.act == "show":
            T.require_user(config, "reading a waiting proposal")
            hit = [r for r in T.pending(home, None) if r["id"] in a.id]
            if not hit:
                raise T.TrustError(f"no {', '.join(a.id)}")
            for r in hit:
                if r["state"] == "waiting":
                    r["on_record_now"] = T.affected(config, r["request"])
                print(json.dumps(r, ensure_ascii=False, indent=1))
            return 0
        if a.act == "approve" and len(a.id) > 1 and any(
                r["quarantined"] for r in T.pending(home)
                if r["id"] in a.id):
            raise T.TrustError("a quarantined proposal is approved on its "
                               "own, after `pai pending show`")
        fn = T.approve if a.act == "approve" else T.reject
        for q in a.id:
            print(json.dumps(fn(config, home, q)))
        return 0
    if cmd == "forget":
        import purge
        return purge.main(argv, config, home)
    if cmd == "chats":
        ap = argparse.ArgumentParser(prog="pai chats")
        ap.add_argument("action", choices=["import"])
        ap.add_argument("export")
        a = ap.parse_args(argv)
        print(json.dumps(chats_import(a.export, home), ensure_ascii=False))
        return 0
    if cmd == "doctor":
        rows = doctor(config)
        for st, name, detail in rows:
            print(f"[{st:4}] {name}: {detail}")
        failed = [name for st, name, _d in rows if st == "FAIL"]
        if failed and home:
            import learn
            learn.signal(home, "doctor_fail", {"checks": failed})
        return 1 if failed else 0
    if cmd == "nightly":
        r = nightly(config, home)
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r.get("ok") else 1
    raise SystemExit(f"unknown command {cmd}")
