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
import base64
import copy
import datetime as _dt
import hashlib
import json
import math
import os
import pathlib
import re
import sqlite3
import unicodedata
import sys
import unicodedata
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
_CABINET = os.path.abspath(os.path.join(_HERE, "..", "cabinet"))
for _p in (_HERE, _CABINET):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import jcs  # noqa: E402
import read_api  # noqa: E402  (packages/cabinet — THE rights model)
import registrar as R  # noqa: E402  (read functions only)

SCHEMA_VERSION = "pai.v1.1"
CARD_VERSION = "card.v1"
CARD_MAX_BYTES = 2048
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
TERMINAL_STATES = frozenset(("closed", "done", "completed", "complete",
                             "failed", "cancelled", "canceled",
                             "superseded", "archived", "rejected"))
DEFAULT_WRITERS = {"claim-register": "claimreg.py",
                   "vm-spine": "spine-writer-shadow-1a",
                   "home-runloop": None, "chief-live": None}

RECALL_KINDS = ("claim", "task", "open_work", "member", "telemetry")
DEFAULT_RECALL_KINDS = ("claim", "task")
RECALL_MAX_BYTES_DEFAULT, RECALL_MAX_BYTES_CAP = 4096, 16384
RECALL_MAX_HITS_DEFAULT, RECALL_MAX_HITS_CAP = 10, 20
ENVELOPE_MAX_BYTES = 4096  # boot / verify data budget
EMPTY_RECALL = {"hits": [], "conflicts": [], "total": 0, "flags": []}
OPEN_ITEMS_CAP = 50
LATEST_ENTITIES_CAP = 10
LATEST_OLDER_CAP = 5
LATEST_GROUP_MAX = 6

_AS_OF_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,9})?Z$")
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_CLAIM_ID_RE = re.compile(r"^C-\d{4,}$")
_TASK_ID_RE = re.compile(r"^sp-[A-Za-z0-9][A-Za-z0-9._-]*$")

CARD_SECTIONS = {  # block -> (file key, section name)
    1: ("l0_pack", "IDENTITY"),
    2: ("l0_pack", "FORBIDDEN"),
    3: ("l0_pack", "STATUS_RULE"),
    4: ("agents", "CLI"),
}
_SECTION_RE = re.compile(r"^##\s*CARD:([A-Z_]+)\s*$")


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


# Function words (Vietnamese folded + English) that carry no topic:
# matching on them ranks every item alike and buries the real hit.
_STOPWORDS = frozenset("""
a and are as at be by for from has have is it of or that this was were what
when where which who why will with did does
va cac mot nay dang se khong gi ai nhu trong tren hoac
""".split())


def fold(text):
    """Lowercase and strip Vietnamese diacritics (đ -> d) so a query
    typed with or without accents matches the same stored text."""
    t = (text or "").lower().replace("\u0111", "d")
    t = unicodedata.normalize("NFD", t)
    return "".join(ch for ch in t if unicodedata.category(ch) != "Mn")


def tokens(text):
    return {t for t in _TOKEN_RE.findall(fold(text))
            if len(t) >= 2 and t not in _STOPWORDS}


# Folded Vietnamese <-> English aliases for PAI vocabulary. Stored text
# mixes both languages; a query in one must reach items in the other.
# Alias terms score at half weight so literal matches still lead.
_ALIASES = {
    "quyet": ("decision", "decided", "rule", "locked"),
    "chot": ("decision", "decided", "locked", "approved", "final"),
    "luat": ("rule", "policy"),
    "duyet": ("approved", "approve", "approval"),
    "viec": ("task", "work", "job"),
    "mo": ("open", "queued", "pending"),
    "cho": ("queued", "pending", "waiting", "blocked"),
    "xong": ("done", "closed", "completed", "finished"),
    "lam": ("owner", "assigned", "run"),
    "phu": ("owner",), "trach": ("owner",),
    "nguon": ("source", "evidence"),
    "doi": ("changed", "replaced", "superseded", "switched"),
    "thay": ("replaced", "superseded", "instead"),
    "cu": ("old", "previous", "superseded"),
    "moi": ("new", "latest", "current"),
    "lich": ("schedule", "cron", "daily", "calendar"),
    "may": ("machine", "host"),
    "nha": ("home",),
    "tien": ("money", "price", "payment", "budget"),
    "ban": ("sell", "sale", "listing"),
    "mua": ("buy", "purchase"),
    "dang": ("publish", "post"),
    "xoa": ("delete", "remove"),
    "cam": ("forbidden", "never", "banned"),
    "kiem": ("verify", "check", "test"),
    "bao": ("report",),
    "loi": ("error", "failed", "bug"),
    "sua": ("fix", "repair"),
    "decision": ("quyet", "chot"), "task": ("viec",), "open": ("mo",),
    "owner": ("phu", "trach"), "source": ("nguon",), "done": ("xong",),
}


def expand(qt):
    """Alias terms for a query token set (minus the literal terms)."""
    out = set()
    for t in qt:
        out.update(_ALIASES.get(t, ()))
    return out - qt


# Folded Vietnamese words/phrases -> English terms. Stored claims are
# mostly English while questions are mostly Vietnamese; single syllables
# are too ambiguous to translate, so the gloss is keyed on whole words
# (1-3 syllables, longest match first). Generic work/ops vocabulary only.
_GLOSS_SRC = """
quyet dinh: decision decided ruling
phe duyet: approved approval
dong y: approved accepted
chap thuan: approved accepted
tu choi: rejected refused
bac bo: rejected
huy bo: cancelled removed
thay doi: changed change switched
thay the: replaced superseded instead
chuyen sang: switched moved
cap nhat: updated update
sua doi: changed correction
dinh chinh: correction corrected
nguon goc: source origin
nguon du lieu: source data
bang chung: evidence proof
chung cu: evidence proof
xac minh: verified verify verification
kiem chung: verified verification
kiem tra: check verify test
kiem thu: test tests
thu nghiem: trial test pilot
danh gia: review evaluation scoring
cham diem: scoring grading
ket qua: result results
bao cao: report
nhiem vu: task
cong viec: task work job
dang mo: open
mo lai: reopen reopened
dang chay: running
dang cho: pending waiting awaiting
cho duyet: pending approval awaiting
hoan thanh: done completed complete finished
da xong: done completed
da dong: closed
dong lai: closed
tam dung: paused hold
bi chan: blocked blocker
vuong mac: blocked blocker
uu tien: priority
thoi han: deadline due
lich trinh: schedule scheduled
hang ngay: daily
moi ngay: daily
hang tuan: weekly
buoi sang: morning
buoi toi: evening
ban dem: nightly night
may chu: server host
may tinh: machine computer
may nha: home machine
o dia: drive disk
thu muc: folder directory
ma nguon: code repo source
kho ma: repo
dang ky: register registry
nhat ky: log ledger
ban ghi: record records
bo nho: memory
tri nho: memory
ngu canh: context
quyen han: rights authority permission
quyen truy cap: access permission
rieng tu: privacy private
bi mat: secret private
mat khau: password secret
cong khai: public published
dang bai: post publish
dang tai: publish upload
ban hang: sale sell listing
phien ban: version revision
mua hang: buy purchase
thanh toan: payment paid
ngan sach: budget
chi phi: cost
gia ca: price
khach hang: customer
don hang: order
san pham: product
hinh anh: photo image
chup anh: photo
sua loi: fix bug
khac phuc: fix repair
khoi phuc: recovery restore
sao luu: backup
ket noi: connect connection
dang nhap: login
tai khoan: account
nguoi dung: user
chu so huu: owner
so huu: owner
phu trach: owner assigned
nguoi giu: owner holds
giao cho: assigned
tu dong: auto automatic
thu cong: manual
ban dau: original initial first
truoc day: before previous earlier
hien hanh: current
hien tai: current now
moi nhat: latest newest current
gan nhat: latest recent last
cuoi cung: final last
lan dau: first
bo qua: skip bypass
chinh xac: exact correct
quy tac: rule
quy trinh: process procedure
chinh sach: policy
quy dinh: rule policy
gioi han: limit
han muc: quota limit
bao mat: security secure
an toan: safe security
canh bao: warning alert
giam sat: monitor watch
theo doi: track watch monitor
thong bao: notification notice
tin nhan: message
du an: project
ke hoach: plan
muc tieu: goal target
giai doan: phase stage
lo trinh: roadmap plan
tai lieu: document docs
huong dan: guide brief
tom tat: summary digest
chien luoc: strategy
nghien cuu: research
dao tao: training
huan luyen: training
mo hinh: model
tac tu: agent
cong cu: tool tools
ky nang: skill skills
ung dung: app
trinh duyet: browser chrome
cai dat: install installed config
cau hinh: config
moi truong: environment
cau hoi: question questions
tra loi: answer reply
du lieu: data
so lieu: numbers data metric
do luong: measurement measured
nguong: threshold
dat yeu cau: pass passed
dat chuan: pass passed
that bai: fail failed failure
thanh cong: success passed
on dinh: stable
tam thoi: temporary
vinh vien: permanent
ban sao: copy backup
trung lap: duplicate
phu thuoc: dependency depends
xung dot: conflict
mau thuan: conflict contradiction
dong bo: sync mirror
tai len: upload
tai xuong: download
ban giao: handoff
thi truong: market
danh sach: list
hang doi: queue
tien do: progress status
trang thai: status state
tinh trang: status state
van de: issue problem
rui ro: risk
su co: incident failure
cuoc hop: meeting
hom nay: today
hom qua: yesterday
ngay mai: tomorrow
tuan truoc: week previous
tuan nay: week
"""
def _accent_key(text):
    """Lowercase NFC syllables with diacritics kept: 'bí mật' (secret)
    and 'bị mất' (lost) must stay different words."""
    return " ".join(_TOKEN_RE.findall(
        unicodedata.normalize("NFC", (text or "").lower())))


# Two tables: _GLOSS_ACC is keyed on accented words (used when the query
# word carries diacritics); _GLOSS_FOLD on folded words (used only for a
# query word typed without any accent). Folded keys collide across
# meanings, so the folded table keeps multi-syllable entries only.
# The hand list (_GLOSS_SRC, folded) also serves accented words whose
# folded form is unambiguous in the accented table.
_GLOSS_ACC, _GLOSS_FOLD, _GLOSS_HAND = {}, {}, {}
for _line in _GLOSS_SRC.strip().splitlines():
    _k, _v = _line.split(":", 1)
    _GLOSS_HAND.setdefault(_k.strip(), set()).update(_v.split())
    _GLOSS_FOLD.setdefault(_k.strip(), set()).update(_v.split())


def _load_gloss_file(path):
    """gloss_vi_en.tsv: '<vietnamese>\t<english>' per line. Generated once
    from a list of common English words used in the stores (names,
    identifiers and sensitive words removed), never from questions or
    items: it is query-side vocabulary and names no item. Matching still
    runs only over authorized items. A missing file leaves the built-in
    gloss alone."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return
    for line in lines:
        vi, sep, en = line.partition("\t")
        terms = {t for t in _TOKEN_RE.findall(fold(en)) if len(t) >= 2
                 and t not in _STOPWORDS}
        key = _accent_key(vi)
        if not (sep and key and terms):
            continue
        _GLOSS_ACC.setdefault(key, set()).update(terms)
        if len(key.split()) >= 2:
            _GLOSS_FOLD.setdefault(fold(key), set()).update(terms)


_load_gloss_file(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "gloss_vi_en.tsv"))
_GLOSS_MAX = max(len(k.split()) for k in list(_GLOSS_ACC) + list(_GLOSS_FOLD))
_FOLD_FORMS = {}
for _k in _GLOSS_ACC:
    _FOLD_FORMS.setdefault(fold(_k), set()).add(_k)


def gloss(text):
    """English terms for the Vietnamese words in text: every 1..3-word
    window that is a gloss entry contributes (overlaps allowed, so a
    longer entry never hides a shorter one). A window typed with
    diacritics is looked up accented; one typed without any accent is
    looked up folded (multi-word entries only)."""
    seq = _accent_key(text).split()
    out = set()
    for i in range(len(seq)):
        for n in range(1, min(_GLOSS_MAX, len(seq) - i) + 1):
            w = " ".join(seq[i:i + n])
            f = fold(w)
            if f == w:
                out |= _GLOSS_FOLD.get(f, set())
            else:
                out |= _GLOSS_ACC.get(w, set())
                if _FOLD_FORMS.get(f, {w}) <= {w}:
                    out |= _GLOSS_HAND.get(f, set())
    return out


def expand_query(q, qt=None):
    """Alias terms for a query string: word aliases plus the gloss."""
    if qt is None:
        qt = tokens(q)
    return (expand(qt) | gloss(q)) - qt


_BM25_K1, _BM25_B = 1.2, 0.75


def _idf_rank(qt, cands, alias=frozenset(), length_norm=False):
    """Score candidates by IDF-weighted query-term overlap. cands is
    [(hay_tokens, hit)]. IDF is computed over the candidate pool (the
    items the caller may see), so rare topic words outrank common ones.
    Alias terms (expand()) count half. With length_norm, a long item's
    score is scaled down BM25-style (k1/b, term frequency 1), so a short
    item that is about the query is not buried under long items that
    mention everything. Scores are rounded so ordering is deterministic
    across platforms."""
    n = len(cands)
    allq = qt | alias
    df = {}
    for hay, _ in cands:
        for t in allq & hay:
            df[t] = df.get(t, 0) + 1
    avg = (sum(len(h) for h, _ in cands) / n) if n else 1.0
    out = []
    for hay, hit in cands:
        m = qt & hay
        ma = (alias & hay) - m
        if not m and not ma:
            continue
        score = sum(math.log(1.0 + n / df[t]) for t in m) + \
            0.5 * sum(math.log(1.0 + n / df[t]) for t in ma)
        if length_norm and avg > 0:
            score *= (_BM25_K1 + 1) / (1 + _BM25_K1 * (
                1 - _BM25_B + _BM25_B * len(hay) / avg))
        out.append((round(score, 9), hit))
    return out


def _sqlite_ro(path):
    uri = pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro&immutable=1"
    return sqlite3.connect(uri, uri=True)


def _file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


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


def _short_rev(rev):
    """Card-friendly revision: sha256 revisions shortened to 12 hex."""
    store, _, val = (rev or "").partition(":")
    return f"{store}:{val[:12]}" if len(val) == 64 else rev


def split_ref(ref):
    """'<store>:<native id>' -> (store, id). Native ids may contain ':'."""
    if not isinstance(ref, str):
        return None, None
    for s in STORES:
        if ref.startswith(s + ":") and len(ref) > len(s) + 1:
            return s, ref[len(s) + 1:]
    return None, None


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


# ------------------------------------------------------------ engine

class Engine:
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

    # -------------------------------------------------- items

    @staticmethod
    def _claim_domain(claim):
        d = claim.get("domain")
        return d if isinstance(d, str) and d else "core"

    @staticmethod
    def _task_domain(row):
        d = row.get("program")
        return d if isinstance(d, str) and d else "core"

    def _claim_hit(self, session, resolver, view, cid, verdict, as_of):
        """Hit for an allowed claim. Text: current content (an
        invalidation is never undone by as_of), embedded refs redacted.
        valid_to / superseded_by only when the invalidation happened at
        or before as_of (no post-as_of fields)."""
        content = verdict.get("content")
        text = content.get("claim") if isinstance(content, dict) else None
        hit = {"kind": "item", "ref": f"claim-register:{cid}",
               "store": "claim-register", "span": "claim",
               "text": redact_refs(session, resolver, text),
               "revision": view.revision,
               "valid_from": fmt_ts(view.data["admit_at"].get(cid)),
               "privacy_level": verdict["level"]}
        trust = _claim_trust(content)
        if trust is not None:       # absent on claims written before tiers
            hit["trust"] = trust
        cur = view.data["claims_now"].get(cid) or {}
        inv = parse_ts(cur.get("invalid_at")) \
            if cur.get("status") == "superseded" else None
        if inv is not None and _before(inv, as_of):
            hit["valid_to"] = fmt_ts(inv)
            sup = cur.get("superseded_by")
            if sup and authorize(session, {"store": "claim-register",
                                           "id": sup},
                                 resolver)["decision"] == "allow":
                hit["superseded_by"] = f"claim-register:{sup}"
        return hit

    @staticmethod
    def _task_state_at(view, tid, as_of):
        """The task's state AS OF as_of, from data recorded by then only,
        so it (and the revision built on it) never moves for a fixed
        as_of (final review finding 5). A terminal state reached by
        as_of is final; otherwise RUNNING when an attempt / START / CLAIM
        was recorded by as_of, else UNTRACKED for untracked registrations
        and QUEUED for the rest. Without as_of: the live state."""
        t = view.data["rows"][tid]
        live = t.get("state")
        if as_of is None:
            return live
        closed = parse_ts(t.get("closed_at"))
        if closed is not None and closed <= as_of:
            return live
        started = any(
            (a[4] and _before(parse_ts(a[4]), as_of))
            for a in view.data["attempts"].get(tid, [])) or any(
            k in ("START", "CLAIM") and x is not None and x <= as_of
            for k, x in view.data["task_events"].get(tid, []))
        if started:
            return "RUNNING"
        if str(t.get("registration_class") or "").lower() == "untracked":
            return "UNTRACKED"
        return "QUEUED"

    def _task_hit(self, session, resolver, view, tid, verdict, as_of):
        t = view.data["tasks"][tid]
        content = verdict.get("content")
        title = content.get("title") if isinstance(content, dict) else None
        state = self._task_state_at(view, tid, as_of)
        owner = content.get("owner_surface") \
            if isinstance(content, dict) else None
        text = None if title is None else \
            f"{redact_refs(session, resolver, title)} [state={state}]" + \
            (f" [owner={redact_refs(session, resolver, str(owner))}]"
             if owner else "")
        hit = {"kind": "item", "ref": f"vm-spine:{tid}", "store": "vm-spine",
               "span": "title", "text": text, "revision": view.revision,
               "valid_from": fmt_ts(t["created_at"]),
               "privacy_level": verdict["level"]}
        closed = t["closed_at"]
        if closed is not None and _before(closed, as_of):
            hit["valid_to"] = fmt_ts(closed)
        return hit

    # -------------------------------------------------- pai_recall

    def _recall(self, session, inp, now, env, refs, extra):
        self._check_keys(inp, ("query", "subject_ref", "as_of", "kinds",
                               "max_bytes", "max_hits", "cursor",
                               "open_items", "latest_claims",
                               "include_unapproved"))
        want_all = inp.get("include_unapproved", bool(
            (self.cfg.get("trust") or {}).get("recall_unapproved", False)))
        if not isinstance(want_all, bool):
            raise EngineError("E_BAD_INPUT",
                              "include_unapproved must be a boolean")
        want_latest = inp.get("latest_claims", False)
        if not isinstance(want_latest, bool):
            raise EngineError("E_BAD_INPUT", "latest_claims must be a boolean")
        if want_latest and inp.get("subject_ref") is not None:
            raise EngineError("E_BAD_INPUT",
                              "latest_claims is for free recall, not "
                              "subject_ref")
        want_open = inp.get("open_items", False)
        if not isinstance(want_open, bool):
            raise EngineError("E_BAD_INPUT", "open_items must be a boolean")
        if want_open and inp.get("subject_ref") is not None:
            raise EngineError("E_BAD_INPUT",
                              "open_items is for free recall, not subject_ref")
        q = inp.get("query")
        subject = inp.get("subject_ref")
        if subject is not None and not isinstance(subject, str):
            raise EngineError("E_BAD_INPUT", "subject_ref must be a string")
        if q is not None and not isinstance(q, str):
            raise EngineError("E_BAD_INPUT", "query must be a string")
        if subject is None and (q is None or len(q.strip()) < 3):
            raise EngineError("E_BAD_INPUT",
                              "query must be at least 3 characters")
        if subject is not None and q is not None and len(q.strip()) < 3:
            raise EngineError("E_BAD_INPUT",
                              "query must be at least 3 characters")
        kinds = inp.get("kinds")
        if kinds is None:
            # A named reopen defaults to every kind; explicit kinds are
            # always applied (review finding 7).
            kinds = list(RECALL_KINDS if subject is not None
                         else DEFAULT_RECALL_KINDS)
        if not isinstance(kinds, list) or not kinds or any(
                k not in RECALL_KINDS for k in kinds):
            raise EngineError("E_BAD_INPUT",
                              f"kinds must be a non-empty subset of"
                              f" {list(RECALL_KINDS)}")
        max_bytes = inp.get("max_bytes", RECALL_MAX_BYTES_DEFAULT)
        max_hits = inp.get("max_hits", RECALL_MAX_HITS_DEFAULT)
        for name, v, cap in (("max_bytes", max_bytes, RECALL_MAX_BYTES_CAP),
                             ("max_hits", max_hits, RECALL_MAX_HITS_CAP)):
            if isinstance(v, bool) or not isinstance(v, int) or v < 1 \
                    or v > cap:
                raise EngineError("E_BAD_INPUT",
                                  f"{name} must be an integer 1..{cap}")
        cursor = inp.get("cursor")
        if cursor is not None and not isinstance(cursor, str):
            raise EngineError("E_BAD_INPUT", "cursor must be a string")
        as_of = self._as_of(inp)
        env["limits"]["max_bytes"] = max_bytes

        if subject is not None:
            sstore, sid = split_ref(subject)
            if sstore is None:
                raise EngineError("E_BAD_INPUT",
                                  "subject_ref must be '<store>:<id>'")
            critical = (sstore,)
        else:
            critical = self.critical
        # All stores are read so refs embedded in text can be authorized
        # against their own store; a named reopen reports only its store.
        views, resolver, _ = self._snapshot(STORES, as_of, now, session)
        if subject is not None:
            views = {sstore: views[sstore]}
        try:
            self._common(env, views, as_of)
            if subject is not None:
                data = self._recall_subject(session, resolver, views[sstore],
                                            sstore, sid, kinds, as_of)
                if data is not None:
                    trial = dict(data, flags=[])
                    if len(jcs.canonicalize(trial)) + 96 > max_bytes:
                        raise EngineError(
                            "E_LIMIT", "max_bytes too small for the hit")
                status, data = self._finish_status(views, critical, data,
                                                   set(), [], EMPTY_RECALL)
                env["status"], env["data"] = status, data
                if data is not None:
                    refs.extend(h["ref"] for h in data["hits"])
                return
            held = 0 if want_all else self._hold_unapproved(
                session, resolver, views, q, kinds)
            ranked, conflicts = self._recall_rank(session, resolver, views,
                                                  q, kinds, as_of)
            open_list, open_total = self._open_items(
                session, resolver, views, as_of) if want_open else (None, 0)
            latest = self._latest_claims(session, resolver, views, ranked,
                                         as_of) if want_latest else None
        finally:
            resolver.api.close()
        binding = sha256_hex(jcs.canonicalize({
            "q": q, "kinds": sorted(kinds), "as_of": env["as_of"],
            "rev": [s["revision"] for s in env["sources"]],
            "max_hits": max_hits, "max_bytes": max_bytes,
            "open_items": want_open, "latest_claims": want_latest,
            **({"all": True} if want_all else {})}))[:16]
        offset = 0
        if cursor is not None:
            try:
                c = json.loads(base64.urlsafe_b64decode(
                    cursor.encode("ascii") + b"==").decode("utf-8"))
                offset = int(c["o"])
                if c["b"] != binding or offset < 0:
                    raise ValueError
            except Exception:  # noqa: BLE001
                raise EngineError("E_BAD_INPUT",
                                  "cursor does not match this query/snapshot")
        if not ranked and not conflicts and open_list is None \
                and latest is None and not held:
            status, data = self._finish_status(views, critical, None,
                                               set(), [], EMPTY_RECALL)
            env["status"], env["data"] = status, data
            return
        page = []
        base = {"hits": [], "conflicts": [], "total": len(ranked),
                "flags": []}
        if held:        # how many matched, never their text or refs
            base["unapproved"] = held
        if latest is not None:
            keep_l = list(latest)
            while True:
                base["latest_claims"] = keep_l
                if len(jcs.canonicalize(base)) + 96 <= max_bytes // 2 \
                        or not keep_l:
                    break
                keep_l.pop()
            if len(jcs.canonicalize(base)) + 96 > max_bytes:
                raise EngineError("E_LIMIT",
                                  "max_bytes too small for latest_claims")
            for e in keep_l:
                refs.append(e["ref"])
                refs.extend(e["older"])
        if open_list is not None:
            # Newest first; keep what fits (half the budget when there are
            # hits to page too). open_total > len(open_items) shows a cut.
            room = max_bytes // 2 if ranked[offset:] else max_bytes
            keep = list(open_list)
            while True:
                base["open_items"], base["open_total"] = keep, open_total
                if len(jcs.canonicalize(base)) + 96 <= room or not keep:
                    break
                keep.pop()
            if len(jcs.canonicalize(base)) + 96 > max_bytes:
                raise EngineError("E_LIMIT",
                                  "max_bytes too small for open_items")
            refs.extend(o["ref"] for o in keep)

        def page_conflicts(hits):
            # Only conflicts touching a hit on this page: a page must not
            # spend its byte budget on conflicts about items it omits.
            on = {h["ref"] for h in hits}
            return [c for c in conflicts
                    if any(sd["ref"] in on for sd in c["sides"])]
        for hit in ranked[offset:]:
            if len(page) >= max_hits:
                break
            trial = dict(base, hits=page + [hit],
                         conflicts=page_conflicts(page + [hit]))
            # leave room for flags the status step may add
            if len(jcs.canonicalize(trial)) + 96 > max_bytes:
                break
            page.append(hit)
        if not page and ranked[offset:]:
            raise EngineError("E_LIMIT",
                              "max_bytes too small for the next hit")
        nxt = offset + len(page)
        if nxt < len(ranked):
            env["limits"]["next_cursor"] = base64.urlsafe_b64encode(
                jcs.canonicalize({"b": binding, "o": nxt})).decode(
                "ascii").rstrip("=")
            env["limits"]["truncated"] = True
        conflicts = page_conflicts(page)
        data = dict(base, hits=page, conflicts=conflicts)
        cand = {"CONFLICT"} if conflicts and len(env["sources"]) >= 2 \
            else set()
        status, data = self._finish_status(views, critical, data, cand, [])
        env["status"], env["data"] = status, data
        refs.extend(h["ref"] for h in page)
        for c in conflicts:
            refs.extend(s["ref"] for s in c["sides"])

    def _open_items(self, session, resolver, views, as_of):
        """Authoritative open-work list for answer checking: every
        authorized, non-telemetry vm-spine task whose state at as_of is
        not terminal, with its owner. Straight from the spine, not from
        any text. Newest first, capped at OPEN_ITEMS_CAP; returns
        (items, total). Check one ref exactly with a subject_ref reopen
        under kinds ["open_work"], which has no cap."""
        sp = views.get("vm-spine")
        if sp is None or not sp.ok:
            return [], 0
        out = []
        for tid in sorted(sp.data["allowed"]):
            t = sp.data["tasks"].get(tid)
            if t is None or t["telemetry"]:
                continue
            state = self._task_state_at(sp, tid, as_of)
            if not is_open_state(state):
                continue
            closed = t.get("closed_at")
            if closed is not None and _before(closed, as_of):
                continue
            v = authorize(session, {"store": "vm-spine", "id": tid},
                          resolver)
            if v["decision"] != "allow":
                continue
            content = v.get("content")
            owner = content.get("owner_surface") \
                if isinstance(content, dict) else None
            title = content.get("title") \
                if isinstance(content, dict) else None
            out.append({"ref": f"vm-spine:{tid}", "state": str(state),
                        "owner": None if owner is None else
                        redact_refs(session, resolver, str(owner)),
                        "title": None if title is None else
                        redact_refs(session, resolver, str(title)),
                        "_c": t["created_at"]})
        epoch = _dt.datetime(1970, 1, 1, tzinfo=UTC)
        out.sort(key=lambda o: (o["_c"] or epoch, o["ref"]), reverse=True)
        return [{k: v for k, v in o.items() if k != "_c"}
                for o in out[:OPEN_ITEMS_CAP]], len(out)

    def _latest_claims(self, session, resolver, views, ranked, as_of):
        """For the claim hits of this recall, which claim is the CURRENT
        one and which older claims it replaces, straight from the register
        fold (not from text). Per ranked claim hit, in ranked order:
          * a small entity (<= LATEST_GROUP_MAX claims): the newest
            current authorized claim of that entity; older = the entity's
            other claims, newest first;
          * a broad entity: the hit itself; older = the claims whose
            superseded_by chain leads to it.
        One entry per entity / claim, capped at LATEST_ENTITIES_CAP. The
        list is computed from the query's top claim hits and is the same
        on every cursor page (not per page)."""
        cr = views.get("claim-register")
        if cr is None or not cr.ok:
            return []
        allowed = cr.data["allowed"]
        # Only authorized claims exist for grouping, chains and counts, so
        # a denied claim can never change what this caller sees.
        claims = {cid: c for cid, c in cr.data["claims"].items()
                  if cid in allowed}
        admit = cr.data["admit_at"]
        epoch = _dt.datetime(1970, 1, 1, tzinfo=UTC)

        def ent(c):
            # identity-preserving key: accents kept (Hòa != Hoa)
            e = c.get("entity")
            return unicodedata.normalize("NFC", e).strip().casefold() \
                if isinstance(e, str) else ""

        def ok(cid):
            return cid in allowed

        def live(cid):
            # current exactly as ranked recall sees it: not superseded at
            # as_of and content not excluded (forgotten / invalidated now)
            return claims[cid].get("status") != "superseded" and \
                not allowed[cid].get("content_excluded")
        groups, preds = {}, {}
        for cid, c in claims.items():
            groups.setdefault(ent(c), []).append(cid)
            sup = c.get("superseded_by")
            if c.get("status") == "superseded" and isinstance(sup, str):
                preds.setdefault(sup, []).append(cid)

        def chain(cid):
            out, todo, seen = [], list(preds.get(cid, [])), {cid}
            while todo:
                x = todo.pop()
                if x in seen:
                    continue
                seen.add(x)
                out.append(x)
                todo.extend(preds.get(x, []))
            return out

        def newest_first(cids):
            return sorted(cids, key=lambda x: (admit.get(x) or epoch, x),
                          reverse=True)
        out, done = [], set()
        for h in ranked:
            if len(out) >= LATEST_ENTITIES_CAP:
                break
            st, cid = split_ref(h.get("ref", ""))
            if st != "claim-register" or cid not in claims:
                continue
            e = ent(claims[cid])
            group = groups.get(e, []) if e else []
            if e and len(group) <= LATEST_GROUP_MAX:
                key = ("e", e)
                allowed_g = [x for x in newest_first(group) if ok(x)]
                cur = [x for x in allowed_g if live(x)]
                if not cur:
                    continue
                top = cur[0]
                older = [x for x in allowed_g if x != top]
            else:
                key = ("c", cid)
                top = cid
                older = [x for x in newest_first(chain(cid)) if ok(x)]
            if key in done:
                continue
            done.add(key)
            c = claims[top]
            trust = _claim_trust(c)
            out.append({
                **({} if trust is None else {"trust": trust}),
                "entity": redact_refs(session, resolver,
                                      str(c.get("entity") or "")),
                "ref": f"claim-register:{top}",
                "type": None if c.get("type") is None else
                redact_refs(session, resolver, str(c["type"])),
                "valid_from": fmt_ts(admit.get(top)),
                "older": [f"claim-register:{x}" for x in
                          older[:LATEST_OLDER_CAP]]})
        return out

    def _recall_subject(self, session, resolver, view, store, sid, kinds,
                        as_of):
        """Named reopen: exactly that hit at the snapshot revision, under
        the same kinds filter as free recall. Denied, absent and
        filtered-out refs all return None (indistinguishable)."""
        if not view.ok:
            return None
        ref = f"{store}:{sid}"
        kind_ok = {"claim-register": "claim" in kinds,
                   "home-runloop": "member" in kinds}.get(store)
        verdict = authorize(session, {"store": store, "id": sid}, resolver)
        if verdict["decision"] == "tombstone":
            if store == "vm-spine":
                kind_ok = bool({"task", "open_work", "telemetry"} & set(kinds))
            if not kind_ok:
                return None
            return {"hits": [verdict["tombstone"]], "conflicts": [],
                    "total": 1, "flags": []}
        if verdict["decision"] != "allow":
            return None
        if store == "claim-register":
            if sid not in view.data["claims"] or not kind_ok:
                return None
            hit = self._claim_hit(session, resolver, view, sid, verdict, as_of)
        elif store == "vm-spine":
            t = view.data["tasks"].get(sid)
            if t is None or not self._task_in_kinds(t, kinds):
                return None
            hit = self._task_hit(session, resolver, view, sid, verdict, as_of)
        elif store == "home-runloop":
            if sid not in view.data["members"] or not kind_ok:
                return None
            first = view.data["members"][sid][0][1]
            hit = {"kind": "item", "ref": ref, "store": store,
                   "span": "member", "text": None,
                   "revision": view.revision,
                   "valid_from": utc_ts(first.get("at")),
                   "privacy_level": verdict["level"]}
        else:
            return None
        return {"hits": [hit], "conflicts": [], "total": 1, "flags": []}

    @staticmethod
    def _task_in_kinds(t, kinds):
        """Telemetry tasks only when "telemetry" is asked for explicitly;
        "open_work" admits only open non-telemetry tasks."""
        if t["telemetry"]:
            return "telemetry" in kinds
        if "task" in kinds:
            return True
        return "open_work" in kinds and t["open"]

    def _hold_unapproved(self, session, resolver, views, q, kinds):
        """Take the unapproved claims out of this recall (hits, latest,
        conflicts) and count the current ones that matched the query. An
        explicit subject_ref lookup still returns one, with its tier."""
        cr = views.get("claim-register")
        if cr is None or not cr.ok:
            return 0
        allq, keep, held = None, {}, 0
        for cid, v in cr.data["allowed"].items():
            claim = cr.data["claims"].get(cid) or v.get("content")
            if _claim_trust(claim) not in UNAPPROVED:
                keep[cid] = v
                continue
            if "claim" not in kinds or claim.get("status") == "superseded" \
                    or v.get("content_excluded"):
                continue
            if allq is None:
                allq = tokens(q)
                allq = allq | expand_query(q, allq)
            c = v.get("content") or {}
            held += bool(allq & tokens(" ".join(
                redact_refs(session, resolver, str(c.get(k) or ""))
                for k in ("claim", "entity"))))
        cr.data["allowed"] = keep
        return held

    def _recall_rank(self, session, resolver, views, q, kinds, as_of):
        """Matching and scoring run ONLY over items already allowed by
        authorize() (Engine._visibility), on their authorized content —
        never on a denied item (review finding 3: no timing channel)."""
        qt = tokens(q)
        alias = expand_query(q, qt)
        allq = qt | alias
        cands = []
        claims_hits = []
        cr = views.get("claim-register")
        if "claim" in kinds and cr is not None and cr.ok:
            for cid, v in sorted(cr.data["allowed"].items()):
                claim = cr.data["claims"].get(cid)
                if claim is None or claim.get("status") == "superseded" \
                        or v.get("content_excluded"):
                    continue  # absent at as_of / invalidated
                content = v.get("content") or {}
                hit = self._claim_hit(session, resolver, cr, cid, v, as_of)
                if hit["text"] is None:
                    continue
                # match on the REDACTED text the caller would see
                hay = tokens(" ".join([hit["text"]] + [
                    redact_refs(session, resolver, str(content.get(k) or ""))
                    for k in ("entity", "type", "domain", "source")]))
                if not allq & hay:
                    continue
                cands.append((hay, hit))
                claims_hits.append((hit, content))
        sp = views.get("vm-spine")
        if sp is not None and sp.ok:
            for tid, v in sorted(sp.data["allowed"].items()):
                t = sp.data["tasks"].get(tid)
                if t is None or not self._task_in_kinds(t, kinds):
                    continue
                content = v.get("content") or {}
                hit = self._task_hit(session, resolver, sp, tid, v, as_of)
                if hit["text"] is None:
                    continue
                hay = tokens(" ".join([hit["text"]] + [
                    redact_refs(session, resolver, str(content.get(k) or ""))
                    for k in ("program", "owner_surface")]))
                if not allq & hay:
                    continue
                cands.append((hay, hit))
        scored = _idf_rank(qt, cands, alias, length_norm=True)
        scored.sort(key=lambda sh: (-sh[0], sh[1]["store"], sh[1]["ref"],
                                    sh[1]["span"]))
        ranked = [h for _, h in scored]
        # Conflicts: authorized, current, same (entity, type) for a
        # single-valued claim type, overlapping validity at as_of.
        ctypes = set(self.cfg.get("conflict_types", ("STATUS",)))
        groups = {}
        for hit, claim in claims_hits:
            if claim.get("type") not in ctypes:
                continue
            key = (str(claim.get("entity") or "").strip().lower(),
                   claim.get("type"))
            groups.setdefault(key, []).append(hit)
        conflicts = []
        for (entity, ctype), hits in sorted(groups.items()):
            if len({h["text"] for h in hits}) < 2:
                continue
            conflicts.append({
                "subject": f"{entity}|{ctype}",
                "sides": [{"ref": h["ref"], "store": h["store"],
                           "revision": h["revision"],
                           "valid_from": h["valid_from"]}
                          for h in sorted(hits, key=lambda h: h["ref"])]})
        return ranked, conflicts

    # -------------------------------------------------- pai_boot

    def _read_sections(self, path):
        if not path or not os.path.isfile(path):
            raise EngineError("E_SOURCE_DOWN",
                              "boot card source missing (L0 pack / AGENTS)")
        with open(path, "rb") as f:
            raw = f.read()
        text = raw.decode("utf-8").replace("\r\n", "\n")
        out, cur, buf = {}, None, []
        for line in text.split("\n"):
            m = _SECTION_RE.match(line)
            if m:
                if cur:
                    out[cur] = "\n".join(buf).strip()
                cur, buf = m.group(1), []
            elif line.startswith("## ") and cur:
                out[cur] = "\n".join(buf).strip()
                cur, buf = None, []
            elif cur:
                buf.append(line)
        if cur:
            out[cur] = "\n".join(buf).strip()
        return out, sha256_hex(raw)

    def _boot(self, session, inp, now, env, refs, extra):
        self._check_keys(inp, ("domain", "as_of"))
        domain = inp.get("domain")
        if domain is not None and (not isinstance(domain, str)
                                   or not domain.strip()):
            raise EngineError("E_BAD_INPUT", "domain must be a string")
        as_of = self._as_of(inp)
        bcfg = self.cfg.get("boot") or {}
        files = {}
        for key in ("l0_pack", "agents"):
            files[key] = self._read_sections(bcfg.get(key))
        texts = {}
        for blk, (key, name) in CARD_SECTIONS.items():
            t = files[key][0].get(name)
            if not t:
                raise EngineError("E_SOURCE_DOWN",
                                  f"boot card source lacks section"
                                  f" CARD:{name}")
            texts[blk] = t
        views, resolver, _ = self._snapshot(STORES, as_of, now, session)
        try:
            self._common(env, views, as_of)
            ref_time = as_of or now
            decisions = self._boot_decisions(session, resolver, views,
                                             ref_time, domain)
            open_items, open_count = self._boot_open(session, resolver,
                                                     views, domain)
        finally:
            resolver.api.close()
        health = []
        bad = 0
        for s in sorted(views):
            v = views[s]
            if not v.ok:
                bad += 1
                health.append(f"- {s}: DOWN ({v.reason})")
            elif v.fresh is False:
                bad += 1
                health.append(f"- {s}: STALE ({_short_rev(v.revision)})")
            else:
                health.append(f"- {s}: OK ({_short_rev(v.revision)})")
        card, cut, kept_dec, kept_open = self._assemble_card(
            texts, decisions, open_items, open_count, health, bad)
        pointers = []
        for d in kept_dec:
            pointers.append({"domain": d["domain"], "ref": d["ref"],
                             "revision": d["revision"]})
        for o in kept_open:
            pointers.append({"domain": o["domain"], "ref": o["ref"],
                             "revision": o["revision"]})
        pointers.sort(key=lambda p: (p["domain"], p["ref"]))
        card_b = card.encode("utf-8")
        data = {"card": card, "card_sha256": sha256_hex(card_b),
                "card_bytes": len(card_b), "card_version": CARD_VERSION,
                "cut": cut, "pointers": pointers, "open_count": open_count,
                "flags": []}
        if len(jcs.canonicalize(data)) > ENVELOPE_MAX_BYTES:
            raise EngineError("E_LIMIT", "boot data exceeds max_bytes")
        env["limits"]["truncated"] = bool(cut)
        for key in ("l0_pack", "agents"):
            env["sources"].append({
                "store": key.replace("_", "-"),
                "revision": f"{key.replace('_', '-')}:{files[key][1]}",
                "observed_at": None, "fresh": None})
        env["sources"].sort(key=lambda s: s["store"])
        status, data = self._finish_status(views, self.critical, data,
                                           set(), [])
        env["status"], env["data"] = status, data
        refs.extend(p["ref"] for p in pointers)
        extra["card_sha256"] = data["card_sha256"]

    def _boot_decisions(self, session, resolver, views, ref_time, domain):
        cr = views.get("claim-register")
        if cr is None or not cr.ok:
            return []
        dtypes = set(self.cfg.get("decision_types", ("INTENT",)))
        window = _dt.timedelta(days=int(self.cfg.get(
            "decision_window_days", 14)))
        out = []
        for cid in sorted(cr.data["allowed"]):  # authorized first
            claim = cr.data["claims"].get(cid)
            if claim is None or claim.get("type") not in dtypes \
                    or claim.get("status") == "superseded":
                continue
            if _claim_trust(claim) not in (None, "user", "curated"):
                continue    # the card is read as the person's own words
            rule = _is_rule(claim)
            at = cr.data["admit_at"].get(cid)
            if at is None or at > ref_time or (
                    at < ref_time - window and not rule):
                continue    # a standing rule holds until it is retired
            dom = self._claim_domain(claim)
            if domain is not None and dom != domain:
                continue
            v = authorize(session, {"store": "claim-register", "id": cid},
                          resolver)
            if v["decision"] != "allow" or v.get("content_excluded"):
                continue
            text = (v.get("content") or {}).get("claim")
            if not text:
                continue
            out.append({"ref": f"claim-register:{cid}", "id": cid,
                        "at": at, "text": redact_refs(
                            session, resolver, " ".join(text.split())),
                        "domain": dom, "revision": cr.revision,
                        "rule": rule})
        out.sort(key=lambda d: (d["at"], d["id"]), reverse=True)
        return out

    def _boot_open(self, session, resolver, views, domain):
        sp = views.get("vm-spine")
        if sp is None or not sp.ok:
            return [], 0
        out = []
        for tid in sorted(sp.data["allowed"]):  # authorized first
            t = sp.data["tasks"].get(tid)
            if t is None or t["telemetry"] or not t["open"]:
                continue
            dom = self._task_domain(t["row"])
            if domain is not None and dom != domain:
                continue
            v = authorize(session, {"store": "vm-spine", "id": tid},
                          resolver)
            if v["decision"] != "allow":
                continue
            title = (v.get("content") or {}).get("title") or ""
            out.append({"ref": f"vm-spine:{tid}", "id": tid,
                        "created": t["created_at"],
                        "text": redact_refs(session, resolver,
                                            " ".join(title.split())),
                        "domain": dom, "revision": sp.revision})
        epoch = _dt.datetime(1970, 1, 1, tzinfo=UTC)
        out.sort(key=lambda o: (o["created"] or epoch, o["id"]),
                 reverse=True)
        return out, len(out)

    def _assemble_card(self, texts, decisions, open_items, open_count,
                       health, bad):
        n_open = int(self.cfg.get("open_items_max", 5))
        rules = [d for d in decisions if d["rule"]][:BOOT_RULES_MAX]
        state = {"b4_short": False, "rules": rules,
                 "dec": [d for d in decisions if not d["rule"]],
                 "open_n": n_open, "health_short": False}

        def render():
            parts = [texts[1], texts[2], texts[3]]
            b4 = texts[4]
            if state["b4_short"]:
                b4 = next((ln for ln in b4.split("\n") if ln.strip()), "")
            parts.append(b4)
            if state["rules"]:
                parts.append("Quy tắc anh/chị đã duyệt:\n" + "\n".join(
                    f"- {d['id']}: {d['text']}" for d in state["rules"]))
            if state["dec"]:
                parts.append("Quyết định đã chốt (14 ngày, mới nhất trước):\n"
                             + "\n".join(f"- {d['id']} "
                                         f"({fmt_ts(d['at'])[:10]}): "
                                         f"{d['text']}"
                                         for d in state["dec"]))
            shown = open_items[:state["open_n"]]
            if open_count:
                parts.append(f"Việc mở ({open_count}):\n" + "\n".join(
                    f"- {o['id']}: {o['text']}" for o in shown))
            if state["health_short"]:
                parts.append(f"{bad} nguồn STALE/PARTIAL, gọi verify")
            else:
                parts.append("Sức khoẻ nguồn:\n" + "\n".join(health))
            return "\n\n".join(parts), shown

        core = "\n\n".join([texts[1], texts[2], texts[3]])
        if len(core.encode("utf-8")) > CARD_MAX_BYTES:
            raise EngineError("E_LIMIT",
                              "card blocks 1-3 exceed 2048 bytes"
                              " (card authoring error; never cut)")
        cut = []
        card, shown = render()

        def over():
            return len(card.encode("utf-8")) > CARD_MAX_BYTES

        if over():
            state["health_short"] = True
            cut.append(7)
            card, shown = render()
        if over() and len(open_items) > 3 and state["open_n"] > 3:
            state["open_n"] = 3
            cut.append(6)
            card, shown = render()
        if over() and (state["dec"] or state["rules"]):
            cut.append(5)
            while over() and (state["dec"] or state["rules"]):
                # oldest is last (newest first); rules go after decisions
                (state["dec"] or state["rules"]).pop()
                card, shown = render()
        if over():
            state["b4_short"] = True
            cut.append(4)
            card, shown = render()
        if over():
            raise EngineError("E_LIMIT", "card exceeds 2048 bytes after"
                                         " every allowed cut")
        return card, cut, state["rules"] + state["dec"], shown

    # -------------------------------------------------- pai_verify

    def _verify(self, session, inp, now, env, refs, extra):
        if "system" in inp:
            self._check_keys(inp, ("system",))
            if inp["system"] is not True:
                raise EngineError("E_BAD_INPUT", "system must be true")
            if "system:read" not in session.rights:
                raise NoAccess()
            return self._verify_system(session, now, env)
        self._check_keys(inp, ("ref", "as_of"))
        ref = inp.get("ref")
        store, nid = split_ref(ref)
        if store is None:
            raise EngineError("E_BAD_INPUT",
                              "verify needs {ref, as_of?} with ref"
                              " '<store>:<id>' or {system: true}")
        as_of = self._as_of(inp)
        # claim-register and vm-spine are always read too, so refs
        # EMITTED in evidence can be authorized against their own store
        # (review finding 2); coverage/status concern the asked store.
        load = STORES
        views_all, resolver, registry = self._snapshot(load, as_of, now,
                                                       session)
        views = {store: views_all[store]}
        try:
            self._common(env, views, as_of)
            data = self._verify_ref(session, resolver, views[store], store,
                                    nid, as_of)
        finally:
            resolver.api.close()
        found = data is not None
        # A denied or absent ref is never echoed back — not in data, not
        # in the trace (review finding 4).
        status, data = self._finish_status(
            views, (store,), data, set(), [],
            {"ref": None, "lifecycle": "UNVERIFIED", "evidence": [],
             "flags": []})
        env["status"], env["data"] = status, data
        if found:
            refs.append(ref)

    def _authorized_evidence(self, session, resolver, evidence, as_of):
        """Keep an evidence entry only if (a) every ref it would emit —
        the whole `ref` (normalized) and every ref-like token embedded in
        `ref`, `evidence_id` or `owner` — is allowed for this caller
        (review findings 2 / final 3), and (b) with as_of, it was read
        back at or before as_of (no post-as_of evidence, final 5).
        Plain file pointers belong to the already-authorized parent."""
        out = []
        for e in evidence:
            if as_of is not None:
                rb = parse_ts(e.get("readback_at"))
                if rb is None or rb > as_of:
                    continue
            item = item_of_ref(e.get("ref"))
            if item is not None and authorize(
                    session, item, resolver)["decision"] != "allow":
                continue
            toks = []
            for k in ("ref", "evidence_id", "owner"):
                toks += refs_in_text(e.get(k))
            if not all(ref_allowed(session, resolver, t) for t in toks):
                continue
            out.append(e)
        return out

    def _verify_ref(self, session, resolver, view, store, nid, as_of):
        if not view.ok:
            return None
        ref = f"{store}:{nid}"
        verdict = authorize(session, {"store": store, "id": nid}, resolver)
        if verdict["decision"] == "tombstone":
            return {"ref": ref, "lifecycle": "UNVERIFIED", "evidence": [],
                    "tombstone": verdict["tombstone"], "flags": ["FORGOTTEN"]}
        if verdict["decision"] != "allow":
            return None
        if store == "vm-spine":
            if nid not in view.data["tasks"]:
                return None
            return self._lifecycle_task(
                view, nid, as_of,
                lambda ev: self._authorized_evidence(session, resolver, ev,
                                                     as_of))
        if store == "claim-register":
            if nid not in view.data["claims"]:
                return None
            content = verdict.get("content")
            flags = ["NOT_A_WORK_ITEM"]
            ev = []
            if isinstance(content, dict) and content.get("source"):
                ev.append({"evidence_id": ref,
                           "owner": view.data["writer"].get(nid),
                           "kind": "claim_source",
                           "ref": content.get("source"), "sha256": None,
                           "readback_at": fmt_ts(
                               view.data["admit_at"].get(nid))})
            if verdict.get("content_excluded"):
                flags.append("SUPERSEDED")
            return {"ref": ref, "lifecycle": "UNVERIFIED",
                    "evidence": self._authorized_evidence(session, resolver,
                                                          ev, as_of),
                    "flags": flags}
        if store == "home-runloop":
            if nid not in view.data["members"]:
                return None
            ev = []
            for line_no, e in view.data["members"][nid]:
                m = re.match(r"^sha256:([0-9a-f]{64})@(.+)$",
                             str(e.get("evidence") or ""))
                ev.append({"evidence_id": f"registry-line-{line_no}",
                           "owner": e.get("actor"),
                           "kind": f"registry_{str(e.get('type')).lower()}",
                           "ref": e.get("cabinet_id"),
                           "sha256": m.group(1) if m else None,
                           "readback_at": utc_ts(m.group(2)) if m else None})
            return {"ref": ref, "lifecycle": "UNVERIFIED",
                    "evidence": self._authorized_evidence(session, resolver,
                                                          ev, as_of),
                    "flags": ["REGISTRY_ONLY"]}
        return None

    @staticmethod
    def _lifecycle_task(view, tid, as_of=None, evidence_filter=None):
        """Lifecycle AT as_of: attempts, receipts, results and evidence
        recorded after as_of are invisible, and a task closed after as_of
        was still open then (review finding 6)."""
        t = view.data["tasks"][tid]
        row = t["row"]

        def seen(ts):
            if as_of is None:
                return True
            d = parse_ts(ts)
            return d is not None and d <= as_of

        attempts = [a for a in view.data["attempts"].get(tid, [])
                    if seen(a[4])]
        results = [r for r in view.data["results"].get(tid, [])
                   if seen(r[4])]
        # same as-of state the recall text and the revision use
        state = (Engine._task_state_at(view, tid, as_of) or "") \
            .strip().upper()
        started = any(a[4] for a in attempts) or any(
            k in ("START", "CLAIM") and t_ is not None
            and (as_of is None or t_ <= as_of)
            for k, t_ in view.data["task_events"].get(tid, []))
        evidence = []
        for (aid, _t, _n, executor, st, ended, _x, rref, rsha) in attempts:
            if rref and seen(ended or st):
                evidence.append({"evidence_id": aid, "owner": executor,
                                 "kind": "attempt_receipt", "ref": rref,
                                 "sha256": rsha,
                                 "readback_at": utc_ts(ended or st)})
        last_status = None
        for (rid, _t, _a, rstatus, recorded) in results:
            last_status = (rstatus or "").strip().upper()
            for (_r, level, eref, esha) in view.data["evidence"].get(rid, []):
                evidence.append({"evidence_id": f"{rid}:{level}",
                                 "owner": row.get("owner_surface"),
                                 "kind": level, "ref": eref, "sha256": esha,
                                 "readback_at": utc_ts(recorded)})
        # The lifecycle is computed ONLY from evidence the caller may see
        # (final review finding 4): a REVIEWED / OWNER_ACCEPTED claim
        # always comes with its visible evidence.
        if evidence_filter is not None:
            evidence = evidence_filter(evidence)
        levels = {str(e["kind"] or "").strip().lower() for e in evidence
                  if e["kind"] != "attempt_receipt"}
        running_states = ("RUNNING", "CLAIMED", "STARTED")
        if last_status is not None:
            if last_status in ("FAILED", "ERROR"):
                lc = "FAILED"
            elif last_status in ("CANCELLED", "CANCELED"):
                lc = "CANCELLED"
            elif "owner_accepted" in levels:
                lc = "OWNER_ACCEPTED"
            elif "reviewed" in levels:
                lc = "REVIEWED"
            else:
                lc = "RESULT_AVAILABLE"
        elif state in ("CANCELLED", "CANCELED"):
            lc = "CANCELLED"
        elif state == "FAILED":
            lc = "FAILED"
        elif started or (as_of is None and state in running_states):
            lc = "RUNNING_OBSERVED"
        elif state in ("QUEUED", "REGISTERED", "") or (
                as_of is not None and state in running_states):
            lc = "QUEUED"
        else:
            lc = "UNVERIFIED"
        evidence.sort(key=lambda e: (e["evidence_id"], e["kind"]))
        flags = ["TELEMETRY"] if t["telemetry"] else []
        return {"ref": f"vm-spine:{tid}", "lifecycle": lc,
                "evidence": evidence, "flags": flags}

    def _verify_system(self, session, now, env):
        views, resolver, _ = self._snapshot(STORES, None, now, session)
        resolver.api.close()
        self._common(env, views, None)
        writers = dict(DEFAULT_WRITERS)
        writers.update(self.cfg.get("writers") or {})
        stores = []
        for s in sorted(views):
            v = views[s]
            reasons = []
            # Store-level health (system:read scope): the store's own
            # last write, not the caller-scoped view used in sources.
            lw = v.store_last_write if v.ok else None
            fresh = None
            if lw is not None:
                fresh = (now - lw).total_seconds() <= self.stale_s.get(s, 0)
            entry = {"name": s, "fresh": fresh, "last_write": fmt_ts(lw),
                     "writer": writers.get(s), "pin_ok": None}
            if not v.ok:
                reasons.append(f"unavailable: {v.reason}")
            elif lw is None:
                reasons.append("no write timestamp observed")
            if entry["writer"] is None:
                reasons.append("writer not established (P0a ledger)")
            if s == "claim-register" and v.pin_ok is not None:
                entry["pin_ok"] = v.pin_ok
            else:
                reasons.append("no pin defined for this store"
                               if s != "claim-register"
                               else "pin not checked")
            if reasons:
                entry["unknown_reason"] = "; ".join(reasons)
            stores.append(entry)
        data = {"whoami": {"seat": session.seat, "surface": session.surface,
                           "host": session.host,
                           "rights": sorted(session.rights)},
                "clock_skew_ms": {"VM_HOME": None,
                                  "unknown_reason": "no VM clock probe in"
                                                    " P1 (read-only, no"
                                                    " network)"},
                "stores": stores, "flags": []}
        status, data = self._finish_status(views, self.critical, data,
                                           set(), [])
        env["status"], env["data"] = status, data


def call(config, verb, session, inp):
    """Module-level convenience: Engine(config).call(...)."""
    return Engine(config).call(verb, session, inp)
