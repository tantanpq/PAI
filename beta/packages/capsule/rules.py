#!/usr/bin/env python3
"""Standing rules: from what the person keeps asking for, to a rule they
signed, to a rule retired when it stops helping.

  pai rule scan                       find repeated wishes, propose rules
  pai rule list [--state S] [--json]  rules with their health
  pai rule show R-0001                the quotes behind it
  pai rule add "TEXT" [--topic T]     a rule the person states directly
  pai rule confirm R-0001 [--text T]  sign a proposed rule
  pai rule reject R-0001
  pai rule observe --ref P-0004 --quote "..." --topic T [--dont]
  pai rule applied R-0001 --outcome helped|hurt|neutral [--ref F-0003]
  pai rule retire R-0001
  pai rule sync                       take edits made in RULES.md

Path of a rule: prompt or feedback -> observation (a verbatim quote) ->
candidate -> confirmed -> retired. Enforced here:
  * An observation quotes the person word for word; a quote that is not
    in the source is refused.
  * A candidate needs 3 observations from 3 sessions on 2 days, all the
    person's own words. Text an AI, tool or web page wrote never counts.
  * If the newest wish on the topic points the other way, the topic is
    contested and nothing is proposed.
  * Only the person confirms, rejects, retires. A rejected rule comes back
    only after 3 further sessions ask for it.
  * A confirmed rule is a normal claim ("rule:<topic>") in the claim
    register: same history, same rights, same forget. There is no second
    store of truth, and the boot card shows it until it is retired.
  * `applied` with helped/hurt must point at feedback, a signal or a
    prompt. Health only suggests; it never removes a rule.

The scan is word patterns (Vietnamese and English), no model call. It
misses wishes said in other words; an assistant may add those with
`observe`, still quote-checked and still waiting for the person."""
import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import capsule as C  # noqa: E402
import trust as T  # noqa: E402

MIN_SESSIONS, MIN_DAYS = 3, 2
STALE_DAYS = 90
SAME_TOPIC = 0.6            # overlap needed to be the same topic
OUTCOMES = ("helped", "hurt", "neutral")
HEAD = ("# Rules\n\nEdit a line to change a rule, delete it to retire the "
        "rule, add `- text` for a new one, then run `pai rule sync`.\n\n")


class RuleError(C.CapsuleError):
    pass


def _p(home, name):
    return os.path.join(home, "learn", name + ".jsonl")


def _rows(home, name):
    return T.read_rows(_p(home, name))


# ------------------------------------------------------------ reading wishes

_DONT = re.compile(
    r"\b(?:khong duoc|dung co|dung bao gio|khong bao gio|khong can|"
    r"khong thich|khong muon|cam|never|don't|dont|do not|stop|no more|"
    r"avoid|hate)\b")
# unaccented "dung" is also "right" and "use": only with a verb after it,
# and only when the sentence was typed without accents
_DONT_BARE = re.compile(r"\bdung (?:hoi|lam|gui|noi|viet|them|tu y|de|xoa|"
                        r"doi|dich|mo|chay|bao)\b")
_DO = re.compile(
    r"\b(?:tu nay|tu gio|lan sau|luc nao cung|nho (?:la|phai)|bat buoc|"
    r"thich|muon|uu tien|always|from now on|next time|prefer|"
    r"make sure|i want|i like|luon(?= \w+ \w+)(?! (?:di|nhe|nha|nhe|ha)\b))"
    r"\b")
_STOP = set("""tu nay gio lan sau luc nao cung nho la phai bat buoc thich muon
uu tien luon khong duoc dung co bao can cam anh em chi ban minh toi thi ma va
cho voi cua nhe nha di a nua roi do nay kia khi mot cac nhung nhu vay the het
hay nen se dang da moi nua lai ra vao len xuong rat qua trong o de duoc gi
always never from now on next time prefer make sure i want like do not don't
dont stop no more avoid hate please you me my the a an to it is are be this
that and or of in for with when if so just your we our can will would should
""".split())


def _accented(s):
    return any(unicodedata.combining(c) for c in
               unicodedata.normalize("NFD", s)) or "đ" in s.lower()


def content(text):
    words = re.findall(r"[a-z0-9_.+#']+", T.plain(text))
    return [w for w in (x.strip(".'") for x in words)
            if len(w) > 1 and w not in _STOP]


def sentences(text):
    """The person's own sentences: no code blocks, no quoted lines."""
    text = re.sub(r"```.*?(?:```|$)", "\n", text, flags=re.S)
    for line in text.splitlines():
        if line.lstrip().startswith((">", "|", "#", "<")):
            continue
        for s in re.split(r"(?<=[.!?;])\s+", line):
            if s.strip():
                yield s.strip()


def wish(sentence):
    """'do' / 'dont' / None for one sentence."""
    if len(sentence) > 240 or sentence.endswith("?"):
        return None
    p = T.plain(sentence)
    nfc = unicodedata.normalize("NFC", sentence.lower())
    if re.search(r"\b(?:đừng|cấm)\b", nfc) or (
            _DONT.search(p) and not re.search(
                r"\b(?:cảm|cám|cắm)\b", nfc)) or (
            not _accented(sentence) and _DONT_BARE.search(p)):
        return "dont"
    return "do" if _DO.search(p) else None


def _overlap(a, b):
    a, b = set(a), set(b)
    n = len(a & b)
    return n / min(len(a), len(b)) if n >= 2 else 0.0


def _topic_for(words, obs):
    """The best-matching known topic, else a new name from the words."""
    best = max(((_overlap(words, o["words"]), o["topic"]) for o in obs),
               default=(0, None))
    if best[0] >= SAME_TOPIC:
        return best[1]
    return slug(" ".join(words[:4]))


def slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", T.plain(text)).strip("-")[:48].strip("-")
    if not s:
        raise RuleError("the topic needs at least one letter or digit")
    return s


def _sources(home):
    """Only the person's words: captured prompts, and feedback typed by
    the person at a terminal."""
    out = [dict(r, trust="user") for r in _rows(home, "raw")]
    out += [{"id": r["id"], "at": r["at"], "text": r["text"],
             "session": r.get("session") or "feedback-" + r["at"][:10],
             "trust": r.get("trust") or T.UNKNOWN}
            for r in _rows(home, "feedback")]
    return sorted(out, key=lambda r: (r["at"], r["id"]))


def _add_obs(rows, src, quote, sign, topic=None, by="scan"):
    words = content(quote)
    key = hashlib.sha256(
        f"{src['id']}\n{T.plain(quote)}".encode("utf-8")).hexdigest()[:16]
    if any(o["key"] == key for o in rows):
        return None
    row = {"id": T.next_id(rows, "O"), "at": src["at"], "ref": src["id"],
           "session": src["session"], "trust": src["trust"], "quote": quote,
           "sign": sign, "words": words, "key": key, "by": by,
           "topic": slug(topic) if topic else _topic_for(words, rows)}
    rows.append(row)
    return row


def observe(home, ref, quote, topic, sign):
    src = next((r for r in _sources(home) if r["id"] == ref), None)
    if src is None:
        raise RuleError(f"no source {ref}")
    if not quote.strip() or unicodedata.normalize("NFC", quote.strip()) \
            not in unicodedata.normalize("NFC", src["text"]):
        raise RuleError(f"the quote is not in {ref}, word for word")
    path = _p(home, "observations")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with T.lock(path):
        rows = T.read_rows(path)
        row = _add_obs(rows, src, quote.strip(), sign, topic, by="observe")
        T.write_rows(path, rows)
    return row


# ------------------------------------------------------------ candidates

def _evidence(obs, topic, since=None):
    """(state, sign, rows): 'ready', 'contested' or 'thin'."""
    ev = sorted((o for o in obs if o["topic"] == topic
                 and o["trust"] == "user"
                 and (since is None or o["at"] > since)),
                key=lambda o: (o["at"], o["id"]))
    if not ev:
        return "thin", None, []
    sign = ev[-1]["sign"]
    same = [o for o in ev if o["sign"] == sign]
    if len({o["session"] for o in same}) < MIN_SESSIONS \
            or len({o["at"][:10] for o in same}) < MIN_DAYS:
        return ("contested" if len(same) < len(ev) else "thin"), sign, same
    # a wish that flipped back and forth is not settled: the winning side
    # must hold the last MIN_SESSIONS sessions
    last = []
    for o in reversed(ev):
        if o["session"] not in {x["session"] for x in last}:
            last.append(o)
    if any(o["sign"] != sign for o in last[:MIN_SESSIONS]):
        return "contested", sign, same
    return "ready", sign, same


def scan(config, home):
    path = _p(home, "observations")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = 0
    with T.lock(path):
        obs = T.read_rows(path)
        for src in _sources(home):
            if src["trust"] != "user":
                continue
            for s in sentences(src["text"]):
                sign = wish(s)
                if sign and len(content(s)) >= 2 and _add_obs(
                        obs, src, s, sign):
                    new += 1
        if new:
            T.write_rows(path, obs)
    proposed, contested = [], []
    with T.lock(_p(home, "rules")):
        rules = _synced(config, _rows(home, "rules"))
        for topic in sorted({o["topic"] for o in obs}):
            past = [r for r in rules if r["topic"] == topic]
            if any(r["state"] == "candidate" for r in past):
                continue
            conf = next((r for r in past if r["state"] == "confirmed"), None)
            since = max((r["decided_at"] for r in past
                         if r.get("decided_at")), default=None)
            st, sign, ev = _evidence(obs, topic, since)
            if st == "contested":
                contested.append(topic)
            if st != "ready" or (conf and conf["sign"] == sign):
                continue
            row = {"id": T.next_id(rules, "R"), "topic": topic, "sign": sign,
                   "statement": ev[-1]["quote"], "state": "candidate",
                   "at": T.now(), "evidence": [o["id"] for o in ev],
                   "replaces": conf["id"] if conf else None, "claim": None}
            rules.append(row)
            proposed.append(row["id"])
        T.write_rows(_p(home, "rules"), rules)
    return {"new_observations": new, "proposed": proposed,
            "contested": contested}


# ------------------------------------------------------------ the register

def _views(config):
    import userops
    return {v["id"]: v for v in C.fold(userops._events(
        userops._log(config)))}


def _synced(config, rules):
    """The claim register decides: follow a claim replaced elsewhere,
    close a rule whose claim is gone."""
    views = _views(config)
    for r in rules:
        if r["state"] != "confirmed":
            continue
        v = views.get(r["claim"])
        while v and v["superseded_by"]:
            v = views.get(v["superseded_by"].split(":", 1)[1])
        if v is None or v["state"] != "current":
            r.update(state="retired", decided_at=r.get("decided_at")
                     or T.now())
        else:
            r.update(claim=v["id"], statement=v["text"])
    return rules


def _edit(config, home, fn):
    path = _p(home, "rules")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with T.lock(path):
        rules = _synced(config, T.read_rows(path))
        out = fn(rules)
        T.write_rows(path, rules)
    return out


def _get(rules, rid, *states):
    r = next((x for x in rules if x["id"] == rid), None)
    if r is None or r["state"] not in states:
        raise RuleError(f"{rid} is not {' or '.join(states)}")
    return r


def _admit(config, rules, row, text):
    import userops
    og = {"writer": "user", "rule": row["id"]}
    old = next((r for r in rules if r["topic"] == row["topic"]
                and r["state"] == "confirmed" and r is not row), None)
    if old:
        cid = userops.replace(config, old["claim"], text, "pai-rule",
                              trust="user", origin=og)
        old.update(state="retired", decided_at=T.now(), by=row["id"])
    else:
        cid = userops.add(config, T.RULE_PREFIX + row["topic"], text, True,
                          "pai-rule", trust="user", origin=og)
    row.update(state="confirmed", claim=cid, statement=text,
               decided_at=T.now())
    return {"rule": row["id"], "claim": cid,
            "replaced": old["id"] if old else None}


def _clean(text):
    text = " ".join((text or "").split())
    if not text:
        raise RuleError("a rule needs text")
    return text


def add(config, home, text, topic=None, tty=None):
    T.require_user(config, "adding a rule", tty)
    text = _clean(text)
    topic = slug(topic or " ".join(content(text)[:4]) or text)

    def fn(rules):
        row = {"id": T.next_id(rules, "R"), "topic": topic,
               "sign": wish(text) or "do", "statement": text,
               "state": "candidate", "at": T.now(), "evidence": [],
               "replaces": None, "claim": None}
        rules.append(row)
        return _admit(config, rules, row, text)
    return _edit(config, home, fn)


def confirm(config, home, rid, text=None, tty=None):
    T.require_user(config, "confirming a rule", tty)

    def fn(rules):
        row = _get(rules, rid, "candidate")
        return _admit(config, rules, row, _clean(text or row["statement"]))
    return _edit(config, home, fn)


def reject(config, home, rid, tty=None):
    T.require_user(config, "rejecting a rule", tty)

    def fn(rules):
        _get(rules, rid, "candidate").update(state="rejected",
                                             decided_at=T.now())
        return {"rejected": rid}
    return _edit(config, home, fn)


def _close(config, cid):
    import userops
    log = userops._log(config)
    with T.lock(log):
        userops._append(log, [{"event": "INVALIDATE", "at": T.now(),
                               "id": cid, "by": None,
                               "note": "rule retired"}])


def retire(config, home, rid, tty=None):
    T.require_user(config, "retiring a rule", tty)

    def fn(rules):
        row = _get(rules, rid, "confirmed")
        _close(config, row["claim"])
        row.update(state="retired", decided_at=T.now())
        return {"retired": rid}
    return _edit(config, home, fn)


# ------------------------------------------------------------ use and health

def applied(config, home, rid, outcome, ref=None, at=None, tty=None):
    if outcome not in OUTCOMES:
        raise RuleError(f"outcome must be one of {', '.join(OUTCOMES)}")
    _get(_synced(config, _rows(home, "rules")), rid, "confirmed")
    if outcome != "neutral":
        known = {r["id"] for n in ("feedback", "signals", "raw")
                 for r in _rows(home, n)}
        if ref not in known:
            raise RuleError(f"{outcome} needs --ref to feedback (F-), a "
                            "signal (S-) or a prompt (P-) that shows it")
    path = _p(home, "applications")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with T.lock(path):
        rows = T.read_rows(path)
        # one piece of evidence counts once, however often it is reported
        if ref and any(r["rule"] == rid and r["ref"] == ref for r in rows):
            raise RuleError(f"{ref} already counted for {rid}")
        row = {"id": T.next_id(rows, "A"), "at": at or T.now(), "rule": rid,
               "outcome": outcome, "ref": ref,
               "writer": T.ceiling(config, tty)}
        T.write_rows(path, rows + [row])
    return row


def health(row, uses, today=None):
    if row["state"] != "confirmed":
        return None
    n = {o: sum(1 for u in uses if u["outcome"] == o) for o in OUTCOMES}
    if n["hurt"] >= 2 and n["hurt"] > n["helped"]:
        return "harmful"
    last = max([row["decided_at"]] + [u["at"] for u in uses])
    today = today or T.now()[:10]
    if (_dt.date.fromisoformat(today)
            - _dt.date.fromisoformat(last[:10])).days > STALE_DAYS:
        return "stale"
    return "active" if uses else "fresh"


def listing(config, home, state=None, today=None):
    uses = _rows(home, "applications")
    out = []
    for r in _synced(config, _rows(home, "rules")):
        if state and r["state"] != state:
            continue
        u = [x for x in uses if x["rule"] == r["id"]]
        out.append({**r, "health": health(r, u, today), "uses": {
            o: sum(1 for x in u if x["outcome"] == o) for o in OUTCOMES}})
    return out


# ------------------------------------------------------------ RULES.md

def _md(home):
    return os.path.join(home, "RULES.md")


def _body(rows):
    return HEAD + "".join(f"- [{r['id']}] {r['statement']}\n" for r in rows)


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _mark(home):
    return os.path.join(home, "learn", "rules_md.sha256")


def edited(home):
    """RULES.md holds edits `sync` has not taken yet."""
    if not os.path.isfile(_md(home)):
        return False
    with open(_md(home), encoding="utf-8-sig") as f:
        text = f.read()
    try:
        with open(_mark(home), encoding="utf-8") as f:
            return f.read().strip() != _sha(text)
    except FileNotFoundError:
        return True


def render(config, home):
    """Write RULES.md unless the person has edited it."""
    if edited(home):
        return False
    text = _body(listing(config, home, "confirmed"))
    os.makedirs(os.path.join(home, "learn"), exist_ok=True)
    for path, body in ((_md(home), text), (_mark(home), _sha(text) + "\n")):
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(body)
    return True


def sync(config, home, tty=None):
    T.require_user(config, "taking edits from RULES.md", tty)
    if not edited(home):
        render(config, home)
        return {"changed": [], "retired": [], "added": []}
    with open(_md(home), encoding="utf-8-sig") as f:
        lines = [x.strip() for x in f if x.lstrip().startswith("- ")]
    keep, fresh = {}, []
    for ln in lines:
        m = re.match(r"^- \[(R-\d+)\]\s*(.*)$", ln)
        if not m:
            fresh.append(_clean(ln[2:]))
        elif m.group(1) in keep:
            raise RuleError(f"{m.group(1)} is on two lines of RULES.md")
        else:
            keep[m.group(1)] = _clean(m.group(2))
    live = {r["id"]: r for r in listing(config, home, "confirmed")}
    unknown = sorted(set(keep) - set(live))
    if unknown:
        raise RuleError(f"RULES.md names {', '.join(unknown)}, which "
                        "is not a confirmed rule; nothing was changed")
    out = {"changed": [], "retired": [], "added": []}

    def change(rules):
        import userops
        for rid, text in keep.items():
            row = _get(rules, rid, "confirmed")
            if row["statement"] != text:
                row["claim"] = userops.replace(
                    config, row["claim"], text, "RULES.md", trust="user",
                    origin={"writer": "user", "rule": rid})
                row.update(statement=text, sign=wish(text) or row["sign"])
                out["changed"].append(rid)
    _edit(config, home, change)
    for rid in sorted(set(live) - set(keep)):
        retire(config, home, rid, tty)
        out["retired"].append(rid)
    for text in fresh:
        out["added"].append(add(config, home, text, tty=tty)["rule"])
    os.unlink(_mark(home)) if os.path.isfile(_mark(home)) else None
    os.unlink(_md(home))            # its edits are in the register now
    render(config, home)
    return out


# ------------------------------------------------------------ CLI

def main(argv, config, home):
    if not config or not os.path.isfile(config):
        print(json.dumps({"ok": False, "error": "no PAI config yet: run "
                          "`pai init` first"}), file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(prog="pai rule")
    sub = ap.add_subparsers(dest="act", required=True)
    sub.add_parser("scan")
    p = sub.add_parser("list")
    p.add_argument("--state", choices=("candidate", "confirmed", "rejected",
                                       "retired"))
    p.add_argument("--json", action="store_true")
    for n in ("show", "reject", "retire"):
        sub.add_parser(n).add_argument("id")
    p = sub.add_parser("add")
    p.add_argument("text")
    p.add_argument("--topic")
    p = sub.add_parser("confirm")
    p.add_argument("id")
    p.add_argument("--text")
    p = sub.add_parser("observe")
    p.add_argument("--ref", required=True)
    p.add_argument("--quote", required=True)
    p.add_argument("--topic", required=True)
    p.add_argument("--dont", action="store_true")
    p = sub.add_parser("applied")
    p.add_argument("id")
    p.add_argument("--outcome", required=True, choices=OUTCOMES)
    p.add_argument("--ref")
    sub.add_parser("sync")
    a = ap.parse_args(argv)
    try:
        r = _run(a, config, home)
        if a.act in ("add", "confirm", "retire"):
            r["rules_md"] = ("updated" if render(config, home) else
                             "has your edits: run `pai rule sync`")
    except (C.CapsuleError, OSError, ValueError) as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False),
              file=sys.stderr)
        return 2
    if r is not None:
        print(json.dumps(r, ensure_ascii=False))
    return 0


def _run(a, config, home):
    if a.act == "scan":
        return scan(config, home)
    if a.act == "list":
        for r in listing(config, home, a.state):
            if a.json:
                print(json.dumps(r, ensure_ascii=False))
            else:
                u = r["uses"]
                print(f"{r['id']} [{r['state']}"
                      + (f", {r['health']}" if r["health"] else "")
                      + f"] {r['statement']} (quotes {len(r['evidence'])}, "
                      f"helped {u['helped']}, hurt {u['hurt']})")
        return None
    if a.act == "show":
        r = next((x for x in listing(config, home) if x["id"] == a.id), None)
        if r is None:
            raise RuleError(f"no {a.id}")
        r["quotes"] = [{k: o[k] for k in ("id", "at", "ref", "quote")}
                       for o in _rows(home, "observations")
                       if o["id"] in r["evidence"]]
        return r
    if a.act == "add":
        return add(config, home, a.text, a.topic)
    if a.act == "confirm":
        return confirm(config, home, a.id, a.text)
    if a.act == "reject":
        return reject(config, home, a.id)
    if a.act == "retire":
        return retire(config, home, a.id)
    if a.act == "observe":
        return {"observation": observe(home, a.ref, a.quote, a.topic,
                                       "dont" if a.dont else "do")}
    if a.act == "applied":
        return applied(config, home, a.id, a.outcome, a.ref)
    return sync(config, home)
