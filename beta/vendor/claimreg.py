#!/usr/bin/env python3
"""Claim Register v1 — Slice 1 of the PAI intent-excavation mechanism.

Design (per INTENT_EXCAVATION_STUDY_2026-11-01.md §6.1):
- A claim enters the register ONLY with a verifiable source pointer
  (file path relative to ~/workspace or ~, optionally with :line, or a
  Drive:<id> pointer). No pointer, no admission — Spine DONE-gate discipline.
- Claims carry a validity window: a superseded claim is invalidated
  (superseded_by + invalid_at event), NEVER deleted. State questions are
  answered from current claims only.
- Storage: append-only JSONL event log (claims.jsonl) in this directory.
  State is folded from events on load. Single writer = this tool.

Usage:
  claimreg.py init
  claimreg.py admit --batch claims.json     (JSON array of claim objects)
  claimreg.py admit-one '<json>'
  claimreg.py invalidate --id C-0007 --by C-0042 --note "..."
             [--forget]                     (forget invalidation, spec §5.1/§6:
                                              refuses while Cabinet links are
                                              still active — purge them first)
  claimreg.py query "SimLab Core"
  claimreg.py render                        (writes claims.md view)
  claimreg.py eval [--gold gold.json]       (retrieval eval, register arm)
  claimreg.py stats
  claimreg.py digest                        (canonical claim-fold hash —
                                              linkage-blind by construction)
  claimreg.py links [--id C-0007]           (Cabinet LINK/UNLINK fold readback)

Qualification extension (PAI Repo Phase 3, spec CABINET_ID_SPEC_V1 §5.1):
the ledger additionally accepts LINK/UNLINK projection events targeting
already-admitted claims. A LINK/UNLINK item is routed by its "type" field
BEFORE ordinary claim validation; it is never wrapped as an ADMIT and never
mints a C-ID. See DESIGN_NOTES.md in the qualification directory for the
representation choices and the ruling points they answer.
"""
import argparse, json, os, re, sys, datetime

STORE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(STORE, "claims.jsonl")
TYPES = {"INTENT", "ASSET", "STATUS", "LOCATION", "CORRECTION", "DOMAIN"}
STATUSES = {"current", "planned", "off", "closed"}

# --- Cabinet LINK/UNLINK projection events (spec §5.1) ---
# "type" on an inbox/batch item routes it: LINK/UNLINK items are ledger
# projection events, NOT claim types — they never enter TYPES, are never
# wrapped in an ADMIT, and never consume a C-ID sequence number.
LINK_TYPES = {"LINK", "UNLINK"}
RELATIONS = {"primary", "secondary"}
# Reason-code vocabularies, spec §4 (a code may carry an "@<sha256>"
# suffix pointing at a fuller rationale held in the owning namespace).
LINK_REASONS = {"shared-artifact", "dispatch-record", "admitted-claim-describes",
                "title-citation", "owner-decision", "merge-movement",
                "secondary-relation"}
UNLINK_REASONS = {"evidence-refuted", "merge-movement", "wrong-member",
                  "forget-consequence", "owner-decision"}
CLAIM_ID_RE = re.compile(r"^C-\d{4,}$")
CABINET_ID_RE = re.compile(r"^cab-\d{4,}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
EVIDENCE_RE = re.compile(r"^sha256:([0-9a-f]{64})@(.+)$")

def _tz_qualified_iso(s):
    """True for an ISO-8601 timestamp string carrying a timezone."""
    if not isinstance(s, str):
        return False
    try:
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        return False
    return dt.tzinfo is not None

def _reason_code_ok(reason, vocab):
    """Reason is a controlled code, optionally suffixed '@<sha256>'."""
    if not isinstance(reason, str):
        return False
    code, at, suffix = reason.partition("@")
    if code not in vocab:
        return False
    return not at or bool(SHA256_RE.match(suffix))

def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")

def _locate_source(path):
    """The one place that knows where a source pointer may live:
    ~/workspace/<path>, ~/<path>, or the path as given (CWD-relative or
    absolute). Admission and span verification share it so they can never
    disagree about what a pointer means (Codex review round 4)."""
    candidates = [os.path.expanduser(os.path.join("~/workspace", path)),
                  os.path.expanduser(os.path.join("~", path)),
                  os.path.expanduser(path),
                  path]
    # The expanduser(path) candidate (added 2026-11-18) honors the
    # documented "~" pointer contract: a pointer spelled "~/..." (the
    # house's own path convention) previously never resolved, because
    # the as-given candidate was passed to isfile unexpanded.
    return next((c for c in candidates if os.path.isfile(c)), None)

def resolve_pointer(src):
    """Return (ok, detail). Pointer forms: 'relpath', 'relpath:NNN'.
    'Drive:<id>' pointers are REJECTED in Slice 1 (fail-closed): this tool
    cannot verify a Drive ID offline, and an unverifiable pointer defeats
    the admission gate. Revisit in Slice 2 with a fixed-ID registry check."""
    if not src or not isinstance(src, str):
        return False, "empty source"
    if "\n" in src or "\r" in src:
        return False, "source contains a newline"
    if src.startswith("Drive:"):
        return False, "Drive pointers are not verifiable by this tool in Slice 1"
    m = re.match(r"^(.*?)(?::(\d+))?$", src)
    if m is None:
        return False, "unparseable source pointer"
    path, line = m.group(1), m.group(2)
    real = _locate_source(path)
    if real is None:
        return False, f"file not found: {path}"
    if line is not None:
        with open(real, "rb") as f:
            n = sum(1 for _ in f)
        if int(line) < 1 or int(line) > n:
            return False, f"line {line} out of range 1..{n} in {path}"
    return True, real

def _read_log_lines():
    """Read the log as a list of (byte_offset, text) per physical line.
    Splits on b'\\n' ONLY: str.splitlines() also splits inside JSON strings
    on U+2028/U+2029/U+0085, and a torn final line may end mid-UTF-8-char —
    both must survive reading (Codex review round 2)."""
    if not os.path.exists(LOG):
        return []
    data = open(LOG, "rb").read()
    parts = data.split(b"\n")
    lines, off = [], 0
    for i, part in enumerate(parts):
        is_last = i == len(parts) - 1
        try:
            text = part.decode("utf-8")
            lines.append((off, text, True))
        except UnicodeDecodeError:
            if is_last:
                lines.append((off, "", False))  # torn multibyte tail
            else:
                raise SystemExit(f"claims.jsonl line {i+1}: invalid UTF-8 "
                                 "in a non-final line")
        off += len(part) + 1
    return lines

def _load_events_indexed():
    """load_events() with coordinates. Returns (indexed, total_lines):
    indexed is a list of (ledger_line, event) where ledger_line is the
    event's physical 1-based line number in claims.jsonl — the coordinate
    an UNLINK's "corrects" names (DESIGN_NOTES A1.2). total_lines is the
    physical line count of the file, so the next appended event lands on
    line total_lines + 1. Torn-tail handling is identical to
    load_events() (this is its single implementation)."""
    indexed = []
    lines = _read_log_lines()
    total = len(lines)
    if lines and lines[-1][2] and lines[-1][1] == "":
        total -= 1  # final split artifact of the trailing LF, not a line
    last_nonempty = max((i for i, (_, t, ok) in enumerate(lines)
                         if t.strip() or not ok), default=-1)
    for i, (_, line, decodable) in enumerate(lines):
        ln = i + 1
        if decodable and not line.strip():
            continue
        if not decodable:
            if i == last_nonempty:
                print(f"WARNING: ignoring torn final line {ln} in claims.jsonl",
                      file=sys.stderr)
                break
            raise SystemExit(f"claims.jsonl line {ln}: undecodable")
        try:
            indexed.append((ln, json.loads(line)))
        except json.JSONDecodeError as e:
            if i == last_nonempty:
                # Torn tail: a crash interrupted the final append. The event
                # was never fully written, so dropping it loses nothing that
                # was ever acknowledged. Warn loudly, keep the register usable.
                print(f"WARNING: ignoring torn final line {ln} in claims.jsonl",
                      file=sys.stderr)
                break
            raise SystemExit(f"claims.jsonl line {ln}: corrupt JSON: {e}")
    return indexed, total

def load_events():
    indexed, _total = _load_events_indexed()
    return [ev for _, ev in indexed]

def repair_tail():
    """Truncate a torn final line so appends never strand it as a corrupt
    interior line (Codex review round 2, HIGH). Caller must hold the lock.
    A final line counts as torn if it is non-empty and does not parse.
    Returns True when the (possibly repaired) log does NOT end at a line
    boundary, i.e. the next append must be prefixed with a newline. The
    append path takes this state from here instead of re-guessing from
    raw bytes (Codex review round 3, MEDIUM)."""
    if not os.path.exists(LOG) or os.path.getsize(LOG) == 0:
        return False
    data = open(LOG, "rb").read()
    lines = _read_log_lines()
    for off, text, decodable in reversed(lines):
        if decodable and not text.strip():
            continue
        if decodable:
            try:
                json.loads(text)
                return not data.endswith(b"\n")
            except json.JSONDecodeError:
                pass
        with open(LOG, "r+b") as f:
            f.truncate(off)
        print(f"WARNING: truncated torn tail at byte {off} in claims.jsonl",
              file=sys.stderr)
        return False  # truncated to a line start: appends begin a new line
    # The file holds only whitespace (e.g. a stray \f, \v or U+2028 left by
    # a crashed external writer): no event line exists, so the verdict is
    # purely whether the bytes end at a line boundary. Returning False
    # unconditionally made the next append glue JSON onto that character,
    # and the glued line was later discarded as torn (round 4).
    return not data.endswith(b"\n")

def fold(events):
    # List-based fold: a duplicate claim id can never silently overwrite
    # another claim (defense in depth behind the admission lock).
    claims = []
    by_id = {}
    for ev in events:
        if ev.get("event") == "ADMIT":
            c = ev["claim"]
            if c["id"] in by_id:
                c = dict(c)
                c["id"] = c["id"] + "#dup" + str(len(claims))
                print(f"WARNING: duplicate claim id in log, kept as {c['id']}",
                      file=sys.stderr)
            claims.append(c)
            by_id[c["id"]] = c
        elif ev.get("event") == "INVALIDATE":
            c = by_id.get(ev["id"])
            if c is not None:
                c["status"] = "superseded"
                c["superseded_by"] = ev.get("by")
                c["invalid_at"] = ev.get("at")
    return claims

def forget_tombstones(events):
    """Map of claim id -> tombstone for claims forgotten under contract
    rule 6 (an INVALIDATE event carrying reason "forget"). Derived from
    the event log alone; fold() output is deliberately NOT extended —
    the canonical fold serialization, and therefore the digest and the
    byte-identical regression, must not change. A tombstone carries
    exactly what rule 6(b) permits to remain on operative surfaces:
    (system, ID), the forget timestamp, and the actor. The actor comes
    from the INVALIDATE event when recorded there, else from the
    member's forget-consequence UNLINK mirror events."""
    tombs = {}
    unlink_actor = {}
    for ev in events:
        if ev.get("event") == "UNLINK" and isinstance(ev.get("reason"), str) \
                and ev["reason"].partition("@")[0] == "forget-consequence":
            unlink_actor[ev.get("entity")] = ev.get("actor")
    for ev in events:
        if ev.get("event") == "INVALIDATE" and ev.get("reason") == "forget":
            cid = ev.get("id")
            tombs[cid] = {"system": "claim-register", "id": cid,
                          "forget_at": ev.get("at"),
                          "actor": ev.get("actor") or ev.get("writer")
                          or unlink_actor.get(cid)}
    return tombs


def fold_links(events, claims=None, event_lines=None, forgotten=None):
    """Fold LINK/UNLINK ledger events into Cabinet membership state.

    The registry fold (in pai-repo) is authoritative; this is its
    claim-ledger mirror (spec §5.1). Two coordinates are kept strictly
    separate (fix round 1, review finding A1):

    - DEDUP is by ORIGINATING REGISTRY EVENT IDENTITY
      (registry_line + registry_hash): a LINK/UNLINK whose identity was
      already folded is a no-op, so a retried projection can never
      double-apply.
    - An UNLINK's "corrects" names the LEDGER LINE of the LINK event it
      reverses — the physical 1-based line number of that event in
      claims.jsonl (DESIGN_NOTES A1.2) — never a registry line. Link
      records are therefore keyed by ledger line and carry BOTH
      coordinates ("ledger_line", "registry_line").

    `event_lines`, when supplied, is the physical ledger line of each
    event in `events` (from _load_events_indexed); when omitted, events
    are assumed to occupy consecutive lines 1..N in order (the synthetic
    in-memory case). Linkage is a separate axis from lifecycle: when
    `claims` (the fold() output) is supplied, each active membership is
    annotated with the target claim's current lifecycle state
    ("target_status", "target_superseded_by") so consumers can keep an
    invalidated claim out of default results, links notwithstanding
    (spec §5.1). Returns a JSON-serializable dict.

    `forgotten`, when supplied (the forget_tombstones() map), is the
    OPERATIVE-surface rule of spec §6 / contract rule 6: a forgotten
    member's link records — association, evidence, reason, provenance —
    are removed from every readback view this function returns
    (memberships, by_claim, links_by_line, links_by_registry_line) and
    replaced by its tombstone, carried under "tombstones". The
    internal fold (dedup identities, UNLINK targeting, collision and
    orphan computation) still sees the full history: tombstoning is a
    readback posture, not a history edit. Callers that validate or
    guard (admission, the forget refusal) call WITHOUT `forgotten` and
    keep the complete state."""
    by_id = {c["id"]: c for c in claims} if claims is not None else {}
    if event_lines is None:
        event_lines = list(range(1, len(events) + 1))
    links = {}          # ledger_line (int) -> link record
    seen = []           # [registry_line, registry_hash] already folded
    seen_set = set()
    duplicates, orphans = [], []
    for idx, ev in enumerate(events):
        t = ev.get("event")
        if t not in LINK_TYPES:
            continue
        ledger_line = event_lines[idx]
        ident = (ev.get("registry_line"), ev.get("registry_hash"))
        if ident in seen_set:
            duplicates.append({"registry_line": ident[0],
                               "registry_hash": ident[1], "event": t,
                               "ledger_line": ledger_line})
            continue
        seen_set.add(ident)
        seen.append([ident[0], ident[1]])
        if t == "LINK":
            links[ledger_line] = {
                "entity": ev.get("entity"), "cabinet_id": ev.get("cabinet_id"),
                "relation": ev.get("relation"), "evidence": ev.get("evidence"),
                "reason": ev.get("reason"), "actor": ev.get("actor"),
                "at": ev.get("at"), "registry_line": ident[0],
                "registry_hash": ident[1], "ledger_line": ledger_line,
                "active": True, "unlinked_by": None,
                "unlinked_by_ledger_line": None}
        else:  # UNLINK: "corrects" is a LEDGER line (A1.2), never a
            # registry line — the two namespaces are not interchangeable.
            tgt = links.get(ev.get("corrects"))
            if (tgt is not None and tgt["active"]
                    and tgt["entity"] == ev.get("entity")
                    and tgt["cabinet_id"] == ev.get("cabinet_id")
                    and tgt["relation"] == ev.get("relation")):
                tgt["active"] = False
                tgt["unlinked_by"] = ident[0]
                tgt["unlinked_by_ledger_line"] = ledger_line
            else:
                orphans.append({"registry_line": ident[0],
                                "registry_hash": ident[1],
                                "ledger_line": ledger_line,
                                "corrects": ev.get("corrects"),
                                "entity": ev.get("entity")})
    memberships, by_claim, collisions = [], {}, []
    for ln in sorted(links):
        rec = links[ln]
        if not rec["active"]:
            continue
        m = dict(rec)
        tgt = by_id.get(rec["entity"])
        if tgt is not None:
            m["target_status"] = ("superseded"
                                  if (tgt.get("superseded_by")
                                      or tgt.get("status") == "superseded")
                                  else tgt.get("status"))
            m["target_superseded_by"] = tgt.get("superseded_by")
        memberships.append(m)
        slot = by_claim.setdefault(rec["entity"],
                                   {"primary": None, "secondary": [], "links": []})
        slot["links"].append(ln)
        if rec["relation"] == "primary":
            if slot["primary"] is not None:
                collisions.append(rec["entity"])
            else:
                slot["primary"] = rec["cabinet_id"]
        else:
            slot["secondary"].append(rec["cabinet_id"])
    tombstones = []
    if forgotten:
        linked_entities = {r["entity"] for r in links.values()}
        tombstones = [forgotten[e] for e in sorted(forgotten)
                      if e in linked_entities]
        memberships = [m for m in memberships
                       if m["entity"] not in forgotten]
        by_claim = {k: v for k, v in by_claim.items()
                    if k not in forgotten}
        links = {ln: r for ln, r in links.items()
                 if r["entity"] not in forgotten}
    return {"memberships": memberships, "by_claim": by_claim,
            "collisions": collisions, "duplicates_ignored": duplicates,
            "orphan_unlinks": orphans,
            "links_by_line": {str(k): v for k, v in links.items()},
            "links_by_registry_line": {str(v["registry_line"]): v
                                       for v in links.values()},
            "seen_registry_identities": seen,
            "tombstones": tombstones}

class RegisterLock:
    """Single-writer lock (house law: the register has exactly one writer).
    O_EXCL lockfile next to the log; stale locks older than 120 s are broken."""
    def __init__(self, path):
        self.path = path + ".lock"
        self.fd = None
    def __enter__(self):
        import time
        deadline = time.time() + 30
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, str(os.getpid()).encode())
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.path) > 120:
                        os.unlink(self.path)
                        continue
                except FileNotFoundError:
                    continue
                if time.time() > deadline:
                    raise SystemExit("register is locked by another writer")
                time.sleep(0.25)
    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass
        return False

def next_id(events):
    n = sum(1 for e in events if e.get("event") == "ADMIT")
    return f"C-{n+1:04d}"

def validate_claim(c):
    errs = []
    if not isinstance(c, dict):
        return ["claim is not a JSON object"]
    for k in ("entity", "type", "claim", "status", "source"):
        if not c.get(k):
            errs.append(f"missing field: {k}")
        elif not isinstance(c[k], str):
            errs.append(f"field must be a string: {k}")
    if not errs and not c["claim"].strip():
        errs.append("claim text is blank")
    t, s = c.get("type"), c.get("status")
    if not isinstance(t, str) or t not in TYPES:
        errs.append(f"bad type: {t!r}")
    if not isinstance(s, str) or s not in STATUSES:
        errs.append(f"bad status: {s!r}")
    if not errs:
        ok, detail = resolve_pointer(c["source"])
        if not ok:
            errs.append(f"source pointer rejected: {detail}")
    return errs

def validate_link_event(item, claims_by_id, link_state):
    """Validate a LINK/UNLINK projection item (spec §5.1 envelope) against
    the register's current folded state. `claims_by_id` is the fold() of
    the ADMIT/INVALIDATE log; `link_state` is fold_links() of the same
    log. Validation runs under the admission lock against that fresh
    fold, so a LINK can never be admitted against a stale head."""
    errs = []
    if not isinstance(item, dict):
        return ["link event is not a JSON object"]
    t = item.get("type")
    if t not in LINK_TYPES:
        return [f"bad link type: {t!r}"]
    for k in ("entity", "cabinet_id", "relation", "evidence", "reason",
              "actor", "at", "registry_line", "registry_hash"):
        if k not in item or item[k] is None:
            errs.append(f"missing field: {k}")
    if errs:
        return errs
    ent = item["entity"]
    if not isinstance(ent, str) or not CLAIM_ID_RE.match(ent):
        errs.append(f"bad entity (want an admitted C-ID): {ent!r}")
    elif ent not in claims_by_id:
        errs.append(f"target claim not in register: {ent}")
    cab = item["cabinet_id"]
    if not isinstance(cab, str) or not CABINET_ID_RE.match(cab):
        errs.append(f"bad cabinet_id: {cab!r}")
    if item["relation"] not in RELATIONS:
        errs.append(f"bad relation: {item['relation']!r}")
    ev_m = EVIDENCE_RE.match(item["evidence"]) if isinstance(item["evidence"], str) else None
    if ev_m is None or not _tz_qualified_iso(ev_m.group(2)):
        errs.append("evidence must be digest-bound: "
                    "sha256:<64 lowercase hex>@<tz-qualified ISO-8601 capture>")
    vocab = LINK_REASONS if t == "LINK" else UNLINK_REASONS
    if not _reason_code_ok(item["reason"], vocab):
        errs.append(f"bad reason code for {t}: {item['reason']!r}")
    if not isinstance(item["actor"], str) or not item["actor"].strip():
        errs.append("actor must be a non-empty string")
    if not _tz_qualified_iso(item["at"]):
        errs.append(f"at must be a tz-qualified ISO-8601 timestamp: {item['at']!r}")
    rl, rh = item["registry_line"], item["registry_hash"]
    if not isinstance(rl, int) or isinstance(rl, bool) or rl < 1:
        errs.append(f"registry_line must be a positive integer: {rl!r}")
    if not isinstance(rh, str) or not SHA256_RE.match(rh):
        errs.append("registry_hash must be a lowercase sha256 hex digest")
    if errs:
        return errs
    # Dedup by originating registry event identity: an identity already
    # folded is a retry, reported by admit_batch as a duplicate (no-op),
    # not re-validated further here.
    if [rl, rh] in link_state["seen_registry_identities"]:
        return errs
    if t == "LINK":
        tgt = claims_by_id[ent]
        if tgt.get("superseded_by") is not None or tgt.get("status") == "superseded":
            errs.append(f"target claim is superseded (invalidated): {ent}")
        slot = link_state["by_claim"].get(ent)
        if slot is not None:
            active = [link_state["links_by_line"][str(n)]
                      for n in slot["links"]]
            for rec in active:
                if (rec["cabinet_id"] == cab
                        and rec["relation"] == item["relation"]):
                    errs.append(
                        f"membership already active via registry line "
                        f"{rec['registry_line']}: {ent} in {cab} "
                        f"({item['relation']})")
            if item["relation"] == "primary" and slot["primary"] is not None:
                errs.append(f"target claim already has an active primary "
                            f"Cabinet: {slot['primary']}")
    else:  # UNLINK: "corrects" names a LEDGER line (A1.2) — the physical
        # line of the LINK event in claims.jsonl, NOT its registry line.
        corr = item.get("corrects")
        if corr is None:
            errs.append("missing field: corrects")
            return errs
        if isinstance(corr, str) and corr.isdigit():
            corr = int(corr)
        if not isinstance(corr, int) or isinstance(corr, bool) or corr < 1:
            errs.append(f"corrects must name a ledger line number: "
                        f"{item['corrects']!r}")
            return errs
        tgt = link_state["links_by_line"].get(str(corr))
        if tgt is None:
            errs.append(f"corrects names no admitted LINK: ledger line {corr}")
        elif not tgt["active"]:
            errs.append(f"target LINK is not active (already unlinked): "
                        f"ledger line {corr}")
        else:
            for k, want in (("entity", ent), ("cabinet_id", cab),
                            ("relation", item["relation"])):
                if tgt[k] != want:
                    errs.append(f"UNLINK {k} mismatch with target LINK: "
                                f"{want!r} != {tgt[k]!r}")
    return errs

def _append_events(new_events, need_prefix=False):
    """Append events. `need_prefix` comes from repair_tail's structural
    verdict, never from a raw last-byte guess. Log lines are written with
    ensure_ascii=True so no raw U+2028/U+2029/U+0085 (or any non-ASCII)
    ever appears in the file: one event is always exactly one physical
    line for ANY line-based reader, ours or external (round 3, HIGH)."""
    with open(LOG, "a", encoding="utf-8") as f:
        if need_prefix:
            f.write("\n")
        for ev in new_events:
            f.write(json.dumps(ev, ensure_ascii=True) + "\n")

def admit_batch(items, writer="compile-lane"):
    """Admit a batch of inbox/batch items. Ordinary claim objects follow
    the original path unchanged (validate_claim -> ADMIT wrap -> fresh
    C-ID). Items whose "type" is LINK or UNLINK are Cabinet projection
    events: they are validated by validate_link_event against the fold
    taken under this lock and appended as bare LINK/UNLINK ledger events
    — never ADMIT-wrapped, never assigned a C-ID (next_id counts ADMIT
    events only, so projections cannot perturb the claim sequence).
    A LINK/UNLINK whose registry identity is already folded is reported
    as a duplicate and appends nothing (retry-safe projection, §5.1).
    Returns (admitted_ids, rejected, link_results)."""
    admitted, rejected, link_results = [], [], []
    with RegisterLock(LOG):
        need_prefix = repair_tail()
        indexed, total_lines = _load_events_indexed()
        events = [ev for _, ev in indexed]
        event_lines = [ln for ln, _ in indexed]
        next_line = total_lines + 1
        pending = []
        for c in items:
            if isinstance(c, dict) and c.get("type") in LINK_TYPES:
                claims_by_id = {x["id"]: x for x in fold(events)}
                link_state = fold_links(events, event_lines=event_lines)
                ident = [c.get("registry_line"), c.get("registry_hash")]
                if ident in link_state["seen_registry_identities"]:
                    link_results.append({"item": c, "outcome": "duplicate",
                                         "errors": []})
                    continue
                errs = validate_link_event(c, claims_by_id, link_state)
                if errs:
                    rejected.append({"claim": c, "errors": errs})
                    link_results.append({"item": c, "outcome": "rejected",
                                         "errors": errs})
                    continue
                ev = {"event": c["type"], "at": c["at"], "admitted_at": now(),
                      "writer": writer, "actor": c["actor"],
                      "entity": c["entity"], "cabinet_id": c["cabinet_id"],
                      "relation": c["relation"], "evidence": c["evidence"],
                      "reason": c["reason"],
                      "registry_line": c["registry_line"],
                      "registry_hash": c["registry_hash"]}
                if c["type"] == "UNLINK":
                    ev["corrects"] = int(c["corrects"])
                pending.append(ev)
                events.append(ev)
                event_lines.append(next_line)
                next_line += 1
                link_results.append({"item": c, "outcome": "admitted",
                                     "errors": []})
                continue
            errs = validate_claim(c)
            if errs:
                rejected.append({"claim": c, "errors": errs})
                continue
            c = dict(c)
            c["id"] = next_id(events)
            c.setdefault("valid_from", now()[:10])
            c.setdefault("as_of", c["valid_from"])
            c["superseded_by"] = None
            ev = {"event": "ADMIT", "at": now(), "writer": writer, "claim": c}
            pending.append(ev)
            events.append(ev)
            event_lines.append(next_line)
            next_line += 1
            admitted.append(c["id"])
        if pending:
            _append_events(pending, need_prefix)
    return admitted, rejected, link_results

def cmd_admit(args):
    with open(args.batch, encoding="utf-8") as f:
        items = json.load(f)
    admitted, rejected, links = admit_batch(items, writer=args.writer)
    print(json.dumps({"admitted": admitted, "rejected": rejected,
                      "links": links}, ensure_ascii=False, indent=1))
    return 0 if not rejected else 2

def cmd_admit_one(args):
    admitted, rejected, links = admit_batch([json.loads(args.json)], writer=args.writer)
    print(json.dumps({"admitted": admitted, "rejected": rejected,
                      "links": links}, ensure_ascii=False, indent=1))
    return 0 if not rejected else 2

def cmd_links(args):
    """Readback: the folded Cabinet membership mirror (spec §5.1).
    Every membership record carries BOTH coordinates: "ledger_line"
    (the physical line of its LINK event in claims.jsonl — the value an
    UNLINK's "corrects" must name) and "registry_line" (its originating
    registry event, the dedup identity). Exit 2 when the fold reports
    collisions or orphan UNLINKs."""
    indexed, _ = _load_events_indexed()
    events = [ev for _, ev in indexed]
    event_lines = [ln for ln, _ in indexed]
    claims = fold(events)
    state = fold_links(events, claims, event_lines=event_lines,
                       forgotten=forget_tombstones(events))
    out = {"memberships": state["memberships"], "by_claim": state["by_claim"],
           "links_by_line": state["links_by_line"],
           "collisions": state["collisions"],
           "orphan_unlinks": state["orphan_unlinks"],
           "duplicates_ignored": state["duplicates_ignored"],
           "tombstones": state["tombstones"]}
    if args.id:
        out = {"memberships": [m for m in state["memberships"]
                               if m["entity"] == args.id],
               "by_claim": {args.id: state["by_claim"].get(args.id)},
               "links_by_line": {k: v for k, v in state["links_by_line"].items()
                                 if v["entity"] == args.id},
               "collisions": state["collisions"],
               "orphan_unlinks": state["orphan_unlinks"],
               "duplicates_ignored": state["duplicates_ignored"],
               "tombstones": [t for t in state["tombstones"]
                              if t["id"] == args.id]}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 2 if (state["collisions"] or state["orphan_unlinks"]) else 0

def cmd_invalidate(args):
    forget = bool(getattr(args, "forget", False))
    with RegisterLock(LOG):
        need_prefix = repair_tail()
        indexed, _ = _load_events_indexed()
        events = [ev for _, ev in indexed]
        event_lines = [ln for ln, _ in indexed]
        claims = {c["id"]: c for c in fold(events)}
        if args.id not in claims:
            print(f"no such claim: {args.id}"); return 2
        if args.by and args.by not in claims:
            print(f"superseding claim not in register: {args.by}"); return 2
        if forget:
            # Forget is NOT an ordinary INVALIDATE (spec §5.1): the §6
            # same-operation purge of the claim's derived linkage must
            # already have landed (registry forget UNLINKs mirrored into
            # this ledger). Refuse — appending nothing — while any
            # Cabinet link is still active, so a forget can never be
            # recorded complete with live derived entries behind it.
            state = fold_links(events, event_lines=event_lines)
            active = [m for m in state["memberships"]
                      if m["entity"] == args.id]
            if active:
                print(f"forget refused: {args.id} still has "
                      f"{len(active)} active Cabinet link(s) "
                      f"(ledger lines "
                      f"{[m['ledger_line'] for m in active]}); purge the "
                      f"derived linkage in the same operation first")
                return 2
        ev = {"event": "INVALIDATE", "at": now(), "id": args.id, "by": args.by,
              "note": args.note or ""}
        if forget:
            ev["reason"] = "forget"
        if getattr(args, "actor", None):
            # Recorded only when the caller supplies it: the rule 6(b)
            # tombstone carries the actor, and an INVALIDATE written
            # without --actor stays byte-identical to the original
            # event shape (fold/digest unaffected either way — fold()
            # never reads this field).
            ev["actor"] = args.actor
        _append_events([ev], need_prefix)
    print(f"invalidated {args.id} (superseded_by={args.by})"
          + (" [forget]" if forget else ""))
    return 0

def cmd_digest(args):
    """Canonical claim-fold digest: sha256 of the canonical serialization
    of fold() output (json.dumps of the claims list, sort_keys=True,
    ensure_ascii=False — the exact serialization the regression proof
    uses), plus counts. LINK/UNLINK events never enter fold(), so this
    digest is linkage-blind by construction: it changes only when the
    ADMIT/INVALIDATE state changes. DEPLOY_PLAN's fold check is THIS
    command (fix round 1 — the command now exists)."""
    import hashlib
    events = load_events()
    claims = fold(events)
    canon = json.dumps(claims, sort_keys=True, ensure_ascii=False)
    inventory = {}
    for e in events:
        inventory[e.get("event")] = inventory.get(e.get("event"), 0) + 1
    print(json.dumps({"events": len(events), "inventory": inventory,
                      "claims": len(claims), "next_id": next_id(events),
                      "fold_sha256": hashlib.sha256(
                          canon.encode("utf-8")).hexdigest()},
                     ensure_ascii=False, indent=1))
    return 0

def norm(s):
    return re.sub(r"\s+", " ", s.lower()).strip()

def entity_match(claim_entity, terms):
    e = norm(claim_entity)
    # Boundary matching (Codex review round 3, HIGH): plain substring
    # let one nonsense entity ("SimLab Core twflow analysis") satisfy two
    # questions at once, because "twflow" contains "wflow". Guarded
    # matching kills concatenation tricks; "pai_simlab" still matches as
    # a whole term and "SimLab Core" still matches the term "simlab".
    # Edge guards are (?<!\w)/(?!\w), not \b: a term that STARTS with a
    # non-word char (".prg") has no word boundary before it in
    # "PC-DMIS .PRG", so \b silently excluded valid answers (round 4).
    # Lookarounds still block the concatenation trick ("twflow").
    # There is deliberately NO reverse (entity-in-term) rule: it was the
    # last substring-shaped path in matching, nothing in the gold set or
    # the compiled register relies on it (verified 2026-11-01: identical
    # hit counts with it removed), and a short generic entity ("flow")
    # must never satisfy a longer term ("workflow") — round 5.
    for t in terms:
        nt = norm(t)
        if re.search(r"(?<!\w)" + re.escape(nt) + r"(?!\w)", e):
            return True
    return False

def span_verified(claim, must_contain):
    """Span-level evidence check: open the claim's own pointed source and
    require the evidence window (pointed line ±3 lines, or the whole file
    when no line is given) to contain at least one of the question's
    required fact patterns. A keyword-salad claim pointing at an
    unrelated line fails here even if its text parrots every marker
    (Codex review round 3, HIGH). This verifies the pointer, not the
    prose — full semantic verification stays a Slice-2 ticket."""
    src = claim.get("source", "")
    m = re.match(r"^(.*?)(?::(\d+))?$", src)
    if not m:
        return False
    path, line_no = m.group(1), m.group(2)
    full = _locate_source(path)
    if full is None:
        return False
    try:
        lines = open(full, encoding="utf-8", errors="replace").read().split("\n")
    except OSError:
        return False
    if line_no:
        n = int(line_no)
        window = "\n".join(lines[max(0, n - 4):n + 3])
    else:
        window = "\n".join(lines)
    return any(re.search(p, window, re.IGNORECASE) for p in must_contain)

def current_claims_for(claims, terms):
    return [c for c in claims if c["status"] != "superseded"
            and entity_match(c["entity"], terms)]

def cmd_query(args):
    events = load_events()
    claims = fold(events)
    hits = current_claims_for(claims, [args.entity])
    for c in hits:
        print(f"[{c['id']}] {c['entity']} | {c['type']} | {c['status']} | {c['claim']}  <{c['source']}>")
    # Contract rule 6(d): post-forget verification — a default query
    # for a forgotten record returns its TOMBSTONE ((system, ID),
    # forget timestamp, actor), never the content, and never a bare
    # "0 current" that hides that the record existed and was forgotten.
    tombs = forget_tombstones(events)
    thits = [c for c in claims if c["id"] in tombs
             and (args.entity.strip() == c["id"]
                  or entity_match(c["entity"], [args.entity]))]
    for c in thits:
        t = tombs[c["id"]]
        print(f"[tombstone] {t['system']}:{c['id']} | forgotten | "
              f"at {t['forget_at']} | actor {t['actor']}")
    trailer = f"-- {len(hits)} current claim(s)"
    if thits:
        trailer += f"; {len(thits)} tombstone(s)"
    print(trailer)
    return 0

def cmd_stats(args):
    claims = fold(load_events())
    by_status, by_type = {}, {}
    for c in claims:
        by_status[c["status"]] = by_status.get(c["status"], 0) + 1
        by_type[c["type"]] = by_type.get(c["type"], 0) + 1
    print(json.dumps({"total": len(claims), "by_status": by_status,
                      "by_type": by_type}, ensure_ascii=False, indent=1))
    return 0

def cmd_render(args):
    claims = fold(load_events())
    lines = ["# CLAIM REGISTER — rendered view (source of truth: claims.jsonl)",
             f"_Rendered {now()} · {len(claims)} claims_", ""]
    ents = {}
    for c in claims:
        ents.setdefault(c["entity"], []).append(c)
    for ent in sorted(ents):
        lines.append(f"## {ent}")
        for c in ents[ent]:
            sup = f" → superseded_by {c['superseded_by']}" if c.get("superseded_by") else ""
            lines.append(f"- `[{c['id']}]` **{c['type']}** · {c['status']}{sup} · as_of {c.get('as_of','?')} — {c['claim']}  \n  src: `{c['source']}`")
        lines.append("")
    with open(os.path.join(STORE, "claims.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("rendered claims.md")
    return 0

def answer_from_register(claims, item):
    hits = current_claims_for(claims, item["entity_terms"])
    return "\n".join(c["claim"] for c in hits), hits

# A stale phrase appearing inside a refutation ("X is false",
# "the claim that X was superseded", "not X") is the correction doing its
# job, not a stale assertion. Slice-1 heuristic with tight windows, tuned
# against adversarial probes (Codex review 2026-11-01 + denial set):
# - BEFORE window (20 chars): any refutation marker counts — this is the
#   "not X" / "claim that X" position. Kept short so a "not" negating an
#   earlier clause ("not interactive, ... and is dead") cannot excuse a
#   stale phrase 25+ chars later.
# - AFTER window (40 chars): only verdict markers count (false / wrong /
#   superseded / ...) — this is the "X ... was wrong" position, which can
#   sit a clause away ("ARTIFACT_NOT_BUILT verdict for Chief-Gov was
#   wrong"). A bare "not" after the match starts a new clause, not a
#   refutation, so it is excluded from this side's marker set.
# Known limit: span-level semantic verification (TOM-RAG style) is the
# Slice-2 hardening; this heuristic is documented, not silent.
REFUTATION_BEFORE = (r"\bnot\b", r"\bno longer\b", r"\bnever\b", r"\bfalse\b",
                     r"\bwrong\b", r"\bincorrect\b", r"\bsuperseded\b",
                     r"\binvalid\b", r"\brefuted\b",
                     r"không", r"\bsai\b")
REFUTATION_AFTER = (r"\bfalse\b", r"\bwrong\b", r"\bincorrect\b",
                    r"\bsuperseded\b", r"\binvalid\b", r"\brefuted\b",
                    r"\bnot true\b", r"\bsai\b")

def stale_assertions(claim_text, stale_patterns):
    """Return the stale patterns that claim_text ASSERTS (matches not
    covered by a refutation marker in the tight surrounding windows).
    Windows are cut at sentence boundaries: a verdict word in the NEXT
    sentence refutes that sentence's proposition, not this match
    ("Grok is dead. It is false that Grok is interactive..." still asserts
    the stale phrase) — Codex review round 2. "claim that" is NOT a
    refutation marker: "I confirm the claim that X" asserts X."""
    asserted = []
    for p in stale_patterns:
        for m in re.finditer(p, claim_text, re.IGNORECASE):
            lo = claim_text[max(0, m.start() - 20):m.start()]
            lo = re.split(r"[.!?\n]", lo)[-1]
            hi = claim_text[m.end():m.end() + 40]
            hi = re.split(r"[.!?\n]", hi)[0]
            if any(re.search(rx, lo, re.IGNORECASE) for rx in REFUTATION_BEFORE):
                continue
            if any(re.search(rx, hi, re.IGNORECASE) for rx in REFUTATION_AFTER):
                continue
            asserted.append(p)
            break
    return asserted

def cmd_eval(args):
    gold_path = args.gold or os.path.join(STORE, "gold.json")
    with open(gold_path, encoding="utf-8") as f:
        gold = json.load(f)
    claims = fold(load_events())
    results, tickets = [], []
    for item in gold["questions"]:
        ans, hits = answer_from_register(claims, item)
        missing = [p for p in item["must_contain"]
                   if not re.search(p, ans, re.IGNORECASE)]
        # Denial guard: an answer that contains the keywords while DENYING
        # the gold fact is not clean (Codex review 2026-11-01, HIGH).
        # Deny patterns are scanned on every live claim in the answer.
        deny_hits = []
        for c in hits:
            for p in item.get("deny_patterns", []):
                if stale_assertions(c["claim"], [p]):
                    deny_hits.append({"claim": c["id"], "pattern": p})
        span_ok = any(span_verified(c, item["must_contain"]) for c in hits)
        clean = not missing and not deny_hits and len(hits) > 0 and span_ok
        results.append({"id": item["id"], "clean": clean,
                        "claims_used": [c["id"] for c in hits],
                        "missing_patterns": missing,
                        "deny_hits": deny_hits,
                        "span_verified": span_ok})
        if not clean:
            tickets.append({"question": item["id"],
                            "kind": "deep-extraction",
                            "detail": f"missing={missing} deny_hits={deny_hits} span_verified={span_ok}; "
                                      f"re-extract depth-2 from {item.get('source_hint','?')}"})
    trap_results = []
    for trap in gold.get("traps", []):
        hits = current_claims_for(claims, trap["entity_terms"])
        # A trap error = ANY live claim (CORRECTIONs included) asserting the
        # stale framing, or the correction marker absent from the live answer.
        stale_live = [c["id"] for c in hits
                      if stale_assertions(c["claim"], trap["stale_patterns"])]
        ans = "\n".join(c["claim"] for c in hits)
        correction_ok = all(re.search(p, ans, re.IGNORECASE)
                            for p in trap["must_contain"])
        error = bool(stale_live) or not correction_ok
        trap_results.append({"id": trap["id"], "trap_error": error,
                             "stale_live_claims": stale_live,
                             "correction_present": correction_ok})
        if error:
            tickets.append({"question": trap["id"], "kind": "trap-fix",
                            "detail": f"stale live claims {stale_live}; "
                                      f"correction_present={correction_ok}"})
    n_clean = sum(1 for r in results if r["clean"])
    n_trap_err = sum(1 for r in trap_results if r["trap_error"])
    gate = {"clean": f"{n_clean}/{len(results)}",
            "need_clean": gold.get("gate_clean", 7),
            "trap_errors": n_trap_err,
            "gate_pass": n_clean >= gold.get("gate_clean", 7) and n_trap_err == 0}
    out = {"ran_at": now(), "results": results, "traps": trap_results,
           "gate": gate, "tickets": tickets}
    with open(os.path.join(STORE, "eval-results.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    if tickets:
        with open(os.path.join(STORE, "tickets.md"), "a", encoding="utf-8") as f:
            for t in tickets:
                f.write(f"- [ ] {t['question']} · {t['kind']} · {t['detail']} · opened {now()}\n")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if gate["gate_pass"] else 1

def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    p = sub.add_parser("admit"); p.add_argument("--batch", required=True)
    p.add_argument("--writer", default="compile-lane"); p.set_defaults(fn=cmd_admit)
    p = sub.add_parser("admit-one"); p.add_argument("json")
    p.add_argument("--writer", default="compile-lane"); p.set_defaults(fn=cmd_admit_one)
    p = sub.add_parser("invalidate"); p.add_argument("--id", required=True)
    p.add_argument("--by"); p.add_argument("--note")
    p.add_argument("--forget", action="store_true")
    p.add_argument("--actor"); p.set_defaults(fn=cmd_invalidate)
    p = sub.add_parser("query"); p.add_argument("entity"); p.set_defaults(fn=cmd_query)
    p = sub.add_parser("links"); p.add_argument("--id"); p.set_defaults(fn=cmd_links)
    p = sub.add_parser("digest"); p.set_defaults(fn=cmd_digest)
    p = sub.add_parser("render"); p.set_defaults(fn=cmd_render)
    p = sub.add_parser("stats"); p.set_defaults(fn=cmd_stats)
    p = sub.add_parser("eval"); p.add_argument("--gold"); p.set_defaults(fn=cmd_eval)
    args = ap.parse_args()
    if args.cmd == "init":
        open(LOG, "a").close()
        print(f"store ready: {LOG}")
        return 0
    return args.fn(args)

if __name__ == "__main__":
    sys.exit(main())
