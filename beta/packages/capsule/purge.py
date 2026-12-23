#!/usr/bin/env python3
"""pai forget C-0012 --purge --yes: remove a claim's text for good.

Marking a claim forgotten hides it but leaves its words in the log. This
rewrites the claim's own record (text, entity and source become
"[purged]"), closes it as forgotten, scrubs the copies PAI itself made
(PAI Lite files, the pending queue, the rule store) and then SEARCHES
the capsule folder and every store the config names for the old text. The receipt lists what was
changed and every file where the text is still found; the exit code is 1
while any is left. A text under MIN_SEARCH characters cannot be searched
for (it sits inside other words): the receipt says so and exits 1.

Files the person writes (boot card, inbox, chat exports, captured
prompts) are reported, never edited. Not covered, and said so in the
receipt: backups, capsule exports already made, files uploaded to a chat
app, disk blocks not yet reused, a paraphrase of the text elsewhere."""
import argparse
import json
import os
import shutil
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import capsule as C  # noqa: E402
import trust as T  # noqa: E402

GONE = "[purged]"
MIN_SEARCH = 8      # a shorter text is found inside unrelated words
NOT_COVERED = ["backups", "capsule exports already made",
               "files uploaded to a chat app", "unreused disk blocks",
               "paraphrases of the text"]


def _slugs(text):
    """Topic names rules.py makes from the words of a text."""
    import rules
    try:
        return {s for s in (rules.slug(text), rules.slug(" ".join(
            rules.content(text)[:4]))) if len(s) >= MIN_SEARCH}
    except rules.RuleError:
        return set()


def _forms(text):
    """The text as it may appear in a file: as is, JSON-escaped, with
    whitespace runs folded."""
    return _slugs(text) | {f for t in (text, " ".join(text.split())) for f in (
        t, json.dumps(t, ensure_ascii=False)[1:-1], json.dumps(t)[1:-1])}


def _db_has(path, text):
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        for (t,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"):
            for row in conn.execute('SELECT * FROM "%s"'
                                    % t.replace('"', '""')):
                if any(isinstance(v, str) and text in v for v in row):
                    return True
        return False
    finally:
        conn.close()


def search(roots, text):
    """Files still holding the text -> (found, unreadable)."""
    raw = [f.encode("utf-8") for f in _forms(text)]
    flat = " ".join(text.split())
    found, unread, seen = [], [], set()
    for root in roots:
        for d, _dirs, names in (os.walk(root) if os.path.isdir(root) else
                                [(os.path.dirname(root), [],
                                  [os.path.basename(root)])]):
            for n in sorted(names):
                p = os.path.join(d, n)
                rp = os.path.realpath(p)
                if rp in seen:
                    continue
                seen.add(rp)
                try:
                    with open(p, "rb") as f:
                        b = f.read()
                    hit = any(r in b for r in raw) or flat in " ".join(
                        b.decode("utf-8", "replace").split())
                    if not hit and b[:16] == b"SQLite format 3\x00":
                        hit = _db_has(p, text)
                    if hit:
                        found.append(p)
                except (OSError, sqlite3.Error):
                    unread.append(p)
    return found, unread


def _rewrite_log(log, cid, at):
    import userops
    with T.lock(log):
        events = userops._events(log)
        ev = next((e for e in events if e.get("event") == "ADMIT"
                   and e["claim"]["id"] == cid), None)
        if ev is None:
            raise C.CapsuleError(f"no claim {cid}")
        c = ev["claim"]
        if c["claim"] == GONE:
            raise C.CapsuleError(f"{cid} is already purged")
        text = c["claim"]
        c.update(claim=GONE, entity=GONE, source=GONE)
        events.append({"event": "INVALIDATE", "at": at, "id": cid,
                       "by": None, "reason": "forget", "note": "purged"})
        C.fold(events)
        tmp = log + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            for e in events:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, log)
        derived = [e["claim"]["id"] for e in events
                   if e.get("event") == "ADMIT" and cid in
                   ((e["claim"].get("origin") or {}).get("from") or [])]
    return text, derived


def _scrub_rows(path, text):
    """Blank every string that contains the text, in a PAI-made store."""
    if not os.path.isfile(path):
        return 0
    flat, n, slugs = " ".join(text.split()), 0, _slugs(text)

    def walk(x):
        nonlocal n
        if isinstance(x, str) and (
                flat in " ".join(x.split()) if len(flat) >= MIN_SEARCH
                else flat == " ".join(x.split())) \
                or isinstance(x, str) and x in slugs:
            n += 1
            return GONE
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        if isinstance(x, list):
            return [walk(v) for v in x]
        return x
    with T.lock(path):
        rows = [walk(r) for r in T.read_rows(path)]
        if n:
            T.write_rows(path, rows)
    return n


def purge(config, home, cid, tty=None):
    import userops
    T.require_user(config, "purging a claim", tty)
    log = userops._log(config)
    text, derived = _rewrite_log(log, cid, T.now())
    scrubbed = {}
    for rel in (("pending", "pending.jsonl"), ("learn", "rules.jsonl")):
        n = _scrub_rows(os.path.join(home, *rel), text)
        if n:
            scrubbed["/".join(rel)] = n
    for name in ("latest", "previous"):     # generated; nightly rebuilds it
        d = os.path.join(home, "lite", name)
        if os.path.isdir(d) and (len(text) < MIN_SEARCH
                                 or search([d], text)[0]):
            shutil.rmtree(d)
            scrubbed[f"lite/{name}"] = 1
    rep = os.path.join(home, "lint", "latest.json")     # generated too
    if len(text) >= MIN_SEARCH and os.path.isfile(rep) \
            and search([rep], text)[0]:
        os.unlink(rep)
        scrubbed["lint/latest.json"] = 1
    import rules
    if os.path.isfile(rules._md(home)) and rules.render(config, home):
        scrubbed["RULES.md"] = 1
    # the capsule folder, and any store the config keeps outside it
    cfg, p = userops._cfg(config)
    stores = [log, p(cfg.get("registry_path")), p(cfg.get("trace_path")),
              p((cfg.get("vm_spine") or {}).get("db")),
              p((cfg.get("boot") or {}).get("l0_pack")),
              p((cfg.get("boot") or {}).get("agents"))]
    searched = len(text) >= MIN_SEARCH
    found, unread = ([], []) if not searched else search([os.path.abspath(home)] + [
        s for s in stores if s and os.path.isfile(s)], text)
    return {"purged": cid, "changed": scrubbed, "still_in": found,
            "searched": searched,
            "unreadable": unread, "derived_claims_to_review": derived,
            "clean": searched and not found and not unread, "not_covered": NOT_COVERED}


def main(argv, config, home):
    ap = argparse.ArgumentParser(prog="pai forget")
    ap.add_argument("id")
    ap.add_argument("--purge", action="store_true", required=True)
    ap.add_argument("--yes", action="store_true",
                    help="required: the text cannot be brought back")
    a = ap.parse_args(argv)
    if not a.yes:
        raise C.CapsuleError("the text cannot be brought back: add --yes")
    r = purge(config, home, a.id)
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r["clean"] else 1
