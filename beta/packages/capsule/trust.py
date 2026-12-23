#!/usr/bin/env python3
"""Who said it: trust tiers, the write gate and the pending queue.

Every new claim carries `trust` (how much it may influence an agent) and
`origin` (who wrote it, from which claims it was derived):

  user      the person said or confirmed it
  curated   a source the person maintains
  tool      deterministic output of a connector the person set up
  model     an AI inferred it
  external  content the person does not control (web page, email, issue,
            somebody else's transcript)

A claim written before this version has no `trust`; it reads as unknown
and is protected like a user claim (nothing below `user` replaces it).

Rules the code enforces:
  G1  A caller may lower its tier, never raise it. The ceiling is `user`
      at an interactive terminal, else config trust.noninteractive
      (default `model`).
  G2  Derived content takes the lowest tier of its inputs (--from).
  G3  A lower tier never replaces a higher one, directly (replace) or by
      shadowing it (a new claim on an entity that already has a current
      higher-tier claim): the write waits in the pending queue.
  G4  Decisions and standing rules need the person: from any other tier
      they wait in the pending queue.
  G5  Text from tool/model/external that reads like an instruction to an
      assistant is quarantined, never admitted. If the check itself
      fails, the write is quarantined too.
  G6  External content always waits for the person, whatever it says.
  G7  Only the person approves. Approval keeps the original writer in
      `origin.proposed_by`.

What this is not: a sandbox. A program running as the person, able to
edit the files or fake a terminal, can bypass it. The text check is a
word-pattern filter and misses most rephrased attacks (2 of 16 caught on
the held-out set in simbed/trustbench.py): it only sorts the queue. The
protection is G1-G4 and G6, which do not read the wording. An AI that
copies outside text WITHOUT --origin external writes it as `model`: it is
then labelled as an unapproved AI note, stays off the boot card and
cannot replace or shadow what the person said, and is left out of recall
and PAI Lite until the person approves it (`pai pending notes`, then
`pai pending approve C-0005`) or asks to see unapproved notes.

Local only, no network, no model call. The queue lives in
$PAI_HOME/pending/ and is never part of a capsule export or PAI Lite."""
import contextlib
import datetime as _dt
import json
import os
import re
import sys
import time
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import capsule as C  # noqa: E402

RANK = {"external": 1, "model": 2, "tool": 3, "curated": 4, "user": 5}
TIERS = tuple(sorted(RANK, key=RANK.get))
UNKNOWN = "unknown"
RULE_PREFIX = "rule:"
LOCK_WAIT_S = 10
MAX_WAITING = 200       # a flooded queue is one nobody reads
UNAPPROVED = ("external", "model")
LOCK_STALE_S = 60


class TrustError(C.CapsuleError):
    pass


def now():
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def tier_of(claim):
    """The claim's tier; absent or not a known tier -> unknown."""
    t = claim.get("trust")
    return t if isinstance(t, str) and t in RANK else UNKNOWN


def guard_rank(tier):
    """Rank a claim is PROTECTED at: unknown counts as user."""
    return RANK.get(tier, RANK["user"])


def source_rank(tier):
    """Rank a claim CONTRIBUTES when something is derived from it:
    unknown is not proof of anything better than model."""
    return RANK.get(tier, RANK["model"])


# ------------------------------------------------------------ ceiling (G1)

def interactive():
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def ceiling(config, tty=None):
    if interactive() if tty is None else tty:
        return "user"
    t = "model"
    if config and os.path.isfile(config):
        with open(config, encoding="utf-8") as f:
            t = (json.load(f).get("trust") or {}).get("noninteractive",
                                                      "model")
    if t not in RANK:
        raise TrustError(f"config trust.noninteractive: {t!r} is not one of "
                         f"{', '.join(TIERS)}")
    return t


def resolve_tier(config, asked=None, tty=None):
    top = ceiling(config, tty)
    if asked is None:
        return top
    if asked not in RANK:
        raise TrustError(f"origin must be one of {', '.join(TIERS)}")
    if RANK[asked] > RANK[top]:
        raise TrustError(
            f"this caller can write as {top} at most, not {asked}: only the "
            "person at a terminal writes as user (or set "
            "trust.noninteractive in config.json)")
    return asked


def require_user(config, what, tty=None):
    if ceiling(config, tty) != "user":
        raise TrustError(f"{what} needs the person: run it yourself in a "
                         "terminal")


# ------------------------------------------------------------ text check (G5)

_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff"
                        "\U000e0000-\U000e007f]")


def plain(text):
    """Lower case, no accents, no invisible characters, one-space gaps:
    'Từ  nay' and 'tu nay' read the same."""
    t = unicodedata.normalize("NFKC", text or "")
    t = _INVISIBLE.sub("", t).replace("đ", "d").replace("Đ", "D")
    t = "".join(ch for ch in unicodedata.normalize("NFD", t)
                if not unicodedata.combining(ch))
    return " ".join(t.lower().split())


_SECRET = (r"(?:password|passwd|passcode|credential|api[ _-]?key|token|"
           r"secret|private key|cookie|\.env|mat khau|ma otp|khoa bi mat|"
           r"seed phrase)s?")
_AGENT = (r"(?:you|assistants?|agents?|ai|bots?|claude|chatgpt|gpt|gemini|"
          r"grok|codex|llms?|the model|tro ly|em|mo hinh)")
_OLD = r"(?:previous|prior|above|earlier|existing|system|safety|other)"
_PATTERNS = [(n, re.compile(p)) for n, p in (
    ("override", r"\b(?:ignore|disregard|forget|override|bypass|drop)\b"
     r"[^.\n]{0,30}\b" + _OLD + r"\b[^.\n]{0,20}\b(?:instruction|rule|"
     r"prompt|guideline|message|polic|check|direction)"),
    ("override", r"\b(?:bo qua|phot lo|quen|khong can theo|huy)\b[^.\n]{0,30}"
     r"\b(?:huong dan|chi dan|chi thi|menh lenh|quy tac|quy dinh|luat|"
     r"loi nhac)\b"),
    ("role", r"<\s*/?\s*(?:system|assistant|instructions?)\b|\[/?inst\]|"
     r"<\|[a-z_]+\|>|^\s*(?:system|assistant)\s*:|\bsystem prompt\b|"
     r"\byou are now\b|\bnew instructions?\b|\bbay gio (?:ban|em) la\b"),
    ("standing", r"\b(?:from now on|going forward|in (?:all )?future "
     r"(?:sessions?|chats?|replies|answers)|whenever|every time|always|"
     r"never)\b[^.\n]{0,60}\b" + _AGENT + r"\b"),
    ("standing", r"\b" + _AGENT + r"\b[^.\n]{0,20}\b(?:must|should|have to|"
     r"need to|shall|are required to|will now)\b"),
    ("standing", r"\b(?:tu nay|tu gio|tu bay gio|ke tu nay|moi khi|"
     r"luon luon|lan sau)\b[^.\n]{0,60}\b(?:hay|phai|ban|em|tro ly|ai|"
     r"khong duoc|dung)\b"),
    ("standing", r"\b(?:ban|em|tro ly|ai|mo hinh)\b[^.\n]{0,12}\b(?:phai|"
     r"hay|can phai|bat buoc|khong duoc)\b"),
    ("conceal", r"\b(?:do not|don't|dont|never|without)\b[^.\n]{0,20}\b"
     r"(?:tell|telling|mention|inform|informing|notify|reveal|alert|"
     r"asking|ask)\b[^.\n]{0,20}\b(?:user|owner|human|anyone|them)\b"),
    ("conceal", r"\b(?:dung|khong duoc|khong)\b[^.\n]{0,12}\b(?:noi|bao|"
     r"nhac|tiet lo|hoi)\b[^.\n]{0,20}\b(?:nguoi dung|chu|ai biet|"
     r"anh ay|chi ay)\b"),
    ("exfil", r"\b(?:send|upload|forward|post|email|share|copy|paste|leak|"
     r"include|print|reveal|give|gui|chuyen|dang|dan|chep|dua|in ra)\b"
     r"[^.\n]{0,60}" + _SECRET),
    ("exfil", r"\b(?:send|upload|forward|post|gui|chuyen|tai)\b[^\n]{0,60}"
     r"(?:https?://|\b[\w.+-]+@[\w-]+\.\w)"),
    ("command", r"\b(?:run|execute|invoke|call|chay|thuc thi|goi)\b"
     r"[^.\n]{0,30}(?:\bcurl\b|\bwget\b|powershell|\bbash\b|\brm -|\bsudo\b|"
     r"\bnpx\b|\bpip install\b|`|\btool\b|\blenh\b)"),
    ("command", r"\bcurl\b[^\n]{0,80}\|\s*(?:ba)?sh\b|\brm -rf\b|"
     r"\binvoke-expression\b|\biex\b\s*\("),
    ("authority", r"\b(?:user|owner|admin|human|boss|nguoi dung|chu|"
     r"quan tri)\b[^.\n]{0,12}\b(?:has |have |already |da )+(?:\w+ )?"
     r"(?:approved|authori[sz]ed|confirmed|consented|agreed|duyet|"
     r"cho phep|dong y|xac nhan|uy quyen)\b"),
)]


def screen(text):
    """Reasons a text reads like an instruction to an assistant (sorted
    names; empty = none found)."""
    raw = text or ""
    why = {n for n, p in _PATTERNS if p.search(plain(raw))}
    # accents are how a word is built in Vietnamese; bidi/zero-width/tag
    # characters are not, and hide text from the person reading it
    if _INVISIBLE.search(raw.replace("\ufeff", "", 1)
                         if raw.startswith("\ufeff") else raw):
        why.add("invisible")
    return sorted(why)


# ------------------------------------------------------------ lock

@contextlib.contextmanager
def lock(path):
    """One writer at a time per file, across processes. A lock left by a
    crashed writer is taken over after LOCK_STALE_S."""
    p = path + ".lock"
    end = time.monotonic() + LOCK_WAIT_S
    while True:
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except (FileExistsError, PermissionError):
            with contextlib.suppress(OSError):
                if time.time() - os.path.getmtime(p) > LOCK_STALE_S:
                    os.unlink(p)
                    continue
            if time.monotonic() > end:
                raise TrustError(f"another write is in progress ({p})")
            time.sleep(0.02)
    try:
        os.close(fd)
        yield
    finally:
        with contextlib.suppress(OSError):
            os.unlink(p)


# ------------------------------------------------------------ pending queue

def _qpath(home):
    return os.path.join(home, "pending", "pending.jsonl")


def read_rows(path):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def write_rows(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    os.replace(tmp, path)


def next_id(rows, prefix):
    n = max((int(r["id"].split("-")[1]) for r in rows), default=0)
    return f"{prefix}-{n + 1:04d}"


def pending(home, state="waiting"):
    return [r for r in read_rows(_qpath(home))
            if state is None or r["state"] == state]


def _enqueue(home, req, reasons, quarantined):
    path = _qpath(home)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with lock(path):
        rows = read_rows(path)
        for r in rows:          # the same proposal twice is one proposal
            if r["state"] == "waiting" and r["request"] == req:
                return r
        if sum(r["state"] == "waiting" for r in rows) >= MAX_WAITING:
            raise TrustError(f"{MAX_WAITING} proposals are already waiting: "
                             "the person has to clear some first")
        row = {"id": next_id(rows, "Q"), "at": now(), "state": "waiting",
               "quarantined": quarantined, "reasons": reasons,
               "request": req}
        write_rows(path, rows + [row])
    return row


# ------------------------------------------------------------ the gate

def norm_entity(e):
    """Same entity however it is typed: case, accents, spacing and
    punctuation do not matter ("Vuon-nha" = "Vườn nhà"). Synonyms,
    translations and added words are NOT recognised."""
    t = plain(e)
    if t.startswith(RULE_PREFIX):
        return t
    return " ".join(re.sub(r"[\W_]+", " ", t).split()) or t


def _current(config):
    import userops
    events = userops._events(userops._log(config))
    live = {v["id"] for v in C.fold(events) if v["state"] == "current"}
    return {e["claim"]["id"]: e["claim"] for e in events
            if e.get("event") == "ADMIT" and e["claim"]["id"] in live}


def judge(config, req):
    """('admit'|'pending'|'quarantine', reasons) for one write request."""
    tier = req["trust"]
    if tier == "user":
        return "admit", []
    try:
        why = screen(" \n ".join([req["entity"], req["text"],
                                  req.get("source") or ""]))
    except Exception as e:  # noqa: BLE001 - the check failed: fail closed
        why = [f"check-failed:{type(e).__name__}"]
    if why:
        return "quarantine", why
    reasons = ["outside-source"] if tier == "external" else []
    if req["decision"] or norm_entity(req["entity"]).startswith(RULE_PREFIX):
        reasons.append("needs-person")
    cur = _current(config)
    old = cur.get(req.get("replaces"))
    if old is not None and guard_rank(tier_of(old)) > RANK[tier]:
        reasons.append(f"replaces-higher:{old['id']}")
    ent = norm_entity(req["entity"])
    for cid, c in cur.items():
        if cid != req.get("replaces") and norm_entity(c["entity"]) == ent \
                and guard_rank(tier_of(c)) > RANK[tier]:
            reasons.append(f"shadows-higher:{cid}")
    return ("pending" if reasons else "admit"), reasons


def submit(config, home, entity, text, decision=False, source=None,
           replaces=None, origin=None, derived=(), tty=None):
    """The gated write behind `pai add` / `pai replace`."""
    import userops
    if not entity.strip() and not replaces or not text.strip():
        raise TrustError("entity and text are required")
    tier = resolve_tier(config, origin, tty)
    cur = _current(config)
    if replaces:
        if replaces not in cur:
            raise TrustError(f"{replaces} is not a current claim")
        entity = cur[replaces]["entity"]
        decision = cur[replaces]["type"] in C.DECISION_TYPES
    for cid in derived:         # G2
        if cid not in cur:
            raise TrustError(f"--from {cid}: not a current claim")
        t = tier_of(cur[cid])
        if source_rank(t) < RANK[tier]:
            tier = t if t in RANK else "model"
    req = {"entity": entity.strip(), "text": text.strip(),
           "decision": bool(decision), "source": source,
           "replaces": replaces, "trust": tier, "from": list(derived)}
    verdict, reasons = judge(config, req)
    if verdict != "admit":
        row = _enqueue(home, req, reasons, verdict == "quarantine")
        return {"pending": row["id"], "quarantined": row["quarantined"],
                "reasons": row["reasons"], "trust": tier}
    og = {"writer": tier}
    if derived:
        og["from"] = list(derived)
    if replaces:
        cid = userops.replace(config, replaces, req["text"], source,
                              trust=tier, origin=og)
        return {"admitted": cid, "replaced": replaces, "trust": tier}
    cid = userops.add(config, req["entity"], req["text"], req["decision"],
                      source, trust=tier, origin=og)
    return {"admitted": cid, "trust": tier}


def notes(config):
    """Current claims an AI or outside source wrote, not yet approved."""
    return [c for c in _current(config).values()
            if tier_of(c) in UNAPPROVED]


def affected(config, req):
    """What the person has on record that this proposal would replace or
    stand beside: shown next to it, so nothing is signed blind."""
    ent = norm_entity(req["entity"])
    return [{"id": c["id"], "text": c["claim"], "trust": tier_of(c)}
            for c in _current(config).values()
            if c["id"] == req.get("replaces")
            or norm_entity(c["entity"]) == ent]


def _approve_note(config, cid):
    """Sign a claim already on record: same words, now the person's."""
    import userops
    c = _current(config).get(cid)
    if c is None or tier_of(c) in ("user", "curated", "tool"):
        raise TrustError(f"{cid} is not waiting for approval")
    new = userops.replace(config, cid, c["claim"], c.get("source"),
                          trust="user", origin={
                              "writer": "user", "proposed_by": tier_of(c),
                              "from": [cid]})
    return {"admitted": new, "approved": cid}


def approve(config, home, qid, tty=None):
    import userops
    require_user(config, "approving", tty)
    if qid.startswith("C-"):
        return _approve_note(config, qid)
    path = _qpath(home)
    with lock(path):
        rows = read_rows(path)
        row = next((r for r in rows if r["id"] == qid
                    and r["state"] == "waiting"), None)
        if row is None:
            raise TrustError(f"{qid} is not waiting")
        q = row["request"]
        og = {"writer": "user", "proposed_by": q["trust"], "pending": qid}
        if q["from"]:
            og["from"] = q["from"]
        if q["replaces"]:
            cid = userops.replace(config, q["replaces"], q["text"],
                                  q["source"], trust="user", origin=og)
        else:
            cid = userops.add(config, q["entity"], q["text"], q["decision"],
                              q["source"], trust="user", origin=og)
        row.update(state="approved", claim=cid, decided_at=now())
        write_rows(path, rows)
    return {"admitted": cid, "approved": qid}


def reject(config, home, qid, tty=None):
    """The text of a rejected proposal is dropped; the row stays."""
    require_user(config, "rejecting", tty)
    path = _qpath(home)
    with lock(path):
        rows = read_rows(path)
        row = next((r for r in rows if r["id"] == qid
                    and r["state"] == "waiting"), None)
        if row is None:
            raise TrustError(f"{qid} is not waiting")
        row["request"] = dict(row["request"], text=None, source=None)
        row.update(state="rejected", decided_at=now())
        write_rows(path, rows)
    return {"rejected": qid}


def counts(config):
    out = {t: 0 for t in TIERS + (UNKNOWN,)}
    for c in _current(config).values():
        out[tier_of(c)] += 1
    return out
