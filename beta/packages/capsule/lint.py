#!/usr/bin/env python3
"""Find what is wrong in the memory. Proposes only: never edits.

  pai lint [--json] [--all]
  pai lint --files DIR [--max-age-days 7]   also check a folder of notes
  pai lint ignore L-1a2b3c4d                 stop showing one finding
  pai lint verified C-0012                   the person re-checked this fact

Findings (id = hash of the rule and what it is about, so an ignored one
stays ignored and comes back only when its subject changes):
  contradiction    two current claims on one entity with different text
  duplicate        two current claims saying the same thing
  old-ref          boot card / notes cite a claim that was replaced
  dead-ref         they cite a claim that does not exist
  unverified       a fact older than STALE_DAYS nobody re-checked
  unapproved       how many AI notes wait for approval (not recalled)
  unknown-trust    how many claims do not say who wrote them
  boot-size        the boot card costs more than BOOT_TOKENS every session
  rule-harmful / rule-stale   see rules.py
  dead-link, old-file          (--files) broken relative link; a STATUS /
                   HANDOVER / ROOM file older than --max-age-days

"contradiction" compares text only: two true facts on one entity also
show. It is a list to look through, not a verdict. Exit code is 0; the
report is also written to $PAI_HOME/lint/latest.json."""
import argparse
import datetime as _dt
import difflib
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import capsule as C  # noqa: E402
import trust as T  # noqa: E402

STALE_DAYS = 180
BOOT_TOKENS = 1000          # ~4 bytes a token
SAME_TEXT = 0.9
MAX_FILE = 1_000_000
REF = re.compile(r"\bC-\d{4,}\b")
LINK = re.compile(r"\]\(([^)\s#]+)(?:#[^)]*)?\)")
STATE_FILE = re.compile(r"(?:status|handover|handoff|room|now|current)",
                        re.I)
ORDER = ("rule-harmful", "contradiction", "old-ref", "dead-ref", "dead-link",
         "duplicate", "old-file", "rule-stale", "unverified", "boot-size",
         "unapproved", "unknown-trust")


def _finding(kind, about, detail, fix):
    key = hashlib.sha256(json.dumps([kind, about]).encode()).hexdigest()[:8]
    return {"id": "L-" + key, "kind": kind, "about": about,
            "detail": detail, "fix": fix}


def _age(day, today):
    try:
        return (_dt.date.fromisoformat(today)
                - _dt.date.fromisoformat(str(day)[:10])).days
    except ValueError:
        return 0


def _claims(config, home, today):
    import userops
    views = C.fold(userops._events(userops._log(config)))
    cur = [v for v in views if v["state"] == "current"]
    seen = {r["claim"]: r["at"] for r in T.read_rows(_verified(home))}
    by_ent, out = {}, []
    for v in cur:
        by_ent.setdefault(T.norm_entity(v["entity"]), []).append(v)
    for vs in by_ent.values():
        for i, a in enumerate(vs):
            for b in vs[i + 1:]:
                x, y = T.plain(a["text"]), T.plain(b["text"])
                # a changed number is a different fact however alike the
                # rest of the sentence is
                same = re.findall(r"\d+", x) == re.findall(r"\d+", y) and \
                    difflib.SequenceMatcher(None, x, y).ratio() >= SAME_TEXT
                out.append(_finding(
                    "duplicate" if same else "contradiction",
                    [a["id"], b["id"]],
                    f"{a['entity']}: \"{a['text'][:80]}\" / "
                    f"\"{b['text'][:80]}\"",
                    f"pai replace {a['id']} \"...\" if {b['id']} is the "
                    "newer truth"))
    for v in cur:
        if v["is_decision"]:
            continue            # a decision holds until it is replaced
        last = max(str(v["valid_from"]), seen.get(v["id"], ""))
        if _age(last, today) > STALE_DAYS:
            out.append(_finding(
                "unverified", [v["id"], last[:10]],
                f"{v['entity']}: not checked since {last[:10]}",
                f"pai lint verified {v['id']}, or replace it"))
    waiting = len(T.notes(config))
    if waiting:
        out.append(_finding("unapproved", [waiting],
                            f"{waiting} AI notes are not recalled until you "
                            "approve them", "pai pending notes"))
    unknown = T.counts(config)[T.UNKNOWN]
    if unknown:
        out.append(_finding("unknown-trust", [unknown],
                            f"{unknown} current claims do not say who wrote "
                            "them", "they are protected like your own; "
                            "pai pending approve C-... signs one"))
    return views, out


def _live(views, cid):
    """The current claim that replaced cid, or None."""
    v, hops = views.get(cid), 0
    while v and v["superseded_by"] and hops < 1000:
        v, hops = views.get(v["superseded_by"].split(":", 1)[1]), hops + 1
    return v["id"] if v and v["state"] == "current" else None


def _refs(text, name, views):
    out = []
    for cid in sorted(set(REF.findall(text))):
        v = views.get(cid)
        if v is None:
            out.append(_finding("dead-ref", [name, cid],
                                f"{name} cites {cid}, which does not exist",
                                "remove or correct the id"))
        elif v["state"] != "current":
            new = _live(views, cid)
            if new and new in text:
                continue        # it tells the history: old and new both
            out.append(_finding("old-ref", [name, cid],
                                f"{name} cites {cid} ({v['state']})",
                                f"use {new}" if new else "remove it"))
    return out


def _boot(config, views):
    import userops
    cfg, p = userops._cfg(config)
    out = []
    for key in ("l0_pack", "agents"):
        path = p((cfg.get("boot") or {}).get(key))
        if not path or not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        name = os.path.basename(path)
        out += _refs(text, name, views)
        tok = len(text.encode("utf-8")) // 4
        if tok > BOOT_TOKENS:
            out.append(_finding("boot-size", [name, tok // 250],
                                f"{name}: about {tok} tokens in every "
                                "session", "move detail out; keep the card "
                                "short"))
    return out


def _files(root, views, max_age, today):
    out = []
    for d, dirs, names in os.walk(root):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".")
                         and x != "node_modules")
        for n in sorted(names):
            if not n.lower().endswith(".md"):
                continue
            p = os.path.join(d, n)
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            if os.path.getsize(p) > MAX_FILE:
                continue
            with open(p, encoding="utf-8", errors="replace") as f:
                text = f.read()
            out += _refs(text, rel, views)
            for t in sorted(set(LINK.findall(text))):
                if re.match(r"[a-z][a-z0-9+.-]*:|/", t, re.I):
                    continue
                from urllib.parse import unquote
                if not os.path.exists(os.path.join(d, unquote(t))):
                    out.append(_finding("dead-link", [rel, t],
                                        f"{rel} links to {t}: not there",
                                        "fix or remove the link"))
            day = _dt.datetime.fromtimestamp(
                os.path.getmtime(p), _dt.timezone.utc).strftime("%Y-%m-%d")
            if STATE_FILE.search(os.path.splitext(n)[0]) \
                    and _age(day, today) > max_age:
                out.append(_finding("old-file", [rel, day],
                                    f"{rel}: last changed {day}",
                                    "refresh it or mark it as history"))
    return out


def _verified(home):
    return os.path.join(home, "lint", "verified.jsonl")


def _ignored(home):
    return os.path.join(home, "lint", "ignored.jsonl")


def report(config, home, files=None, max_age=7, today=None,
           show_ignored=False):
    import rules
    today = today or T.now()[:10]
    views, out = _claims(config, home, today)
    views = {v["id"]: v for v in views}
    out += _boot(config, views)
    for r in rules.listing(config, home, "confirmed", today):
        if r["health"] in ("harmful", "stale"):
            out.append(_finding(
                f"rule-{r['health']}", [r["id"], r["claim"]],
                f"{r['id']}: {r['statement'][:80]}",
                f"pai rule retire {r['id']}, or edit it"))
    if files:
        if not os.path.isdir(files):
            raise C.CapsuleError(f"not a folder: {files}")
        out += _files(files, views, max_age, today)
    skip = {r["id"] for r in T.read_rows(_ignored(home))}
    if not show_ignored:
        out = [f for f in out if f["id"] not in skip]
    out.sort(key=lambda f: (ORDER.index(f["kind"]), json.dumps(f["about"])))
    d = os.path.join(home, "lint")
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, "latest.json.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"at": T.now(), "findings": out}, f, ensure_ascii=False,
                  indent=1)
    os.replace(tmp, os.path.join(d, "latest.json"))
    return out


def _mark(path, row):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with T.lock(path):
        T.write_rows(path, T.read_rows(path) + [row])


def verified(config, home, cid, at=None, tty=None):
    T.require_user(config, "marking a fact as checked", tty)
    if cid not in T._current(config):
        raise C.CapsuleError(f"{cid} is not a current claim")
    _mark(_verified(home), {"claim": cid, "at": at or T.now()})
    return {"verified": cid}


def main(argv, config, home):
    if not config or not os.path.isfile(config):
        print(json.dumps({"ok": False, "error": "no PAI config yet: run "
                          "`pai init` first"}), file=sys.stderr)
        return 2
    try:
        if argv[:1] in (["ignore"], ["verified"]):
            ap = argparse.ArgumentParser(prog=f"pai lint {argv[0]}")
            ap.add_argument("id")
            a = ap.parse_args(argv[1:])
            if argv[0] == "verified":
                r = verified(config, home, a.id)
            else:
                T.require_user(config, "ignoring a finding")
                _mark(_ignored(home), {"id": a.id, "at": T.now()})
                r = {"ignored": a.id}
            print(json.dumps(r))
            return 0
        ap = argparse.ArgumentParser(prog="pai lint")
        ap.add_argument("--files")
        ap.add_argument("--max-age-days", type=int, default=7)
        ap.add_argument("--json", action="store_true")
        ap.add_argument("--all", action="store_true",
                        help="ignored findings too")
        a = ap.parse_args(argv)
        out = report(config, home, a.files, a.max_age_days,
                     show_ignored=a.all)
    except (C.CapsuleError, OSError, ValueError) as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False),
              file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(out, ensure_ascii=False))
    else:
        for f in out:
            print(f"{f['id']} {f['kind']}: {f['detail']}\n    -> {f['fix']}")
        print(f"{len(out)} findings")
    return 0
