#!/usr/bin/env python3
"""oc_lexicon.py — words and ranking: accent folding, tokens, the VI/EN
aliases and gloss, IDF scoring. Pure functions over text; reads only
gloss_vi_en.tsv. "Recall does not find X" usually starts here."""
import math
import os
import re
import unicodedata

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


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
