#!/usr/bin/env python3
"""How PAI learns from the person using it (L0). Local only, no network.

  pai feedback "TEXT" [--kind bad|good|bug|idea] [--about REF]
  pai feedback list
  pai feedback export OUT.json [--ids F-0001,F-0002 | --all]
  pai lesson add --observation T --change T --evidence F-0001[,S-0002]
                 [--verbatim "what the person said"] [--plan T]
                 [--review-days 90] [--source-work T]
  pai lesson list [--due] [--status S]
  pai lesson set L-0001 VALIDATED --probe REF
  pai lesson set L-0001 SUPERSEDED --by L-0004
  pai learn status

Three stores, three meanings, kept apart on purpose:
  feedback  what the person said about PAI (their words, verbatim)
  signals   what happened: a correction (`pai replace`), a failed doctor
  lessons   a behaviour change, in the LEARNING_LEDGER schema
            (OBSERVATION / EVIDENCE / BEHAVIOR_CHANGE / VALIDATION_PLAN /
            STATUS CANDIDATE|VALIDATED|QUALIFIED|SUPERSEDED / OWNER)

Rules the code enforces:
  * A lesson needs evidence that points at the person's own feedback or a
    recorded signal (F-/S- ids), or their verbatim words. An agent's own
    inference is not evidence, so a lesson with neither is refused.
  * A lesson becomes VALIDATED only with a probe reference (a test or a
    before/after replay), and every lesson carries a review date: past it,
    `pai lesson list --due` shows it again.
  * Nothing leaves the machine. `feedback export` writes a file holding
    only the rows named (or --all), the PAI version and doctor's verdicts:
    never claims, notes or chat text. Sending that file is the person's
    choice; sharing lessons with others is off unless the config sets
    learn.share_lessons = true (and even then this command only marks
    them, it does not upload).

Everything lives under $PAI_HOME/learn/, which is not part of a capsule
export or PAI Lite."""
import argparse
import datetime as _dt
import json
import os
import re
import sys

KINDS = ("bad", "good", "bug", "idea")
STATUSES = ("CANDIDATE", "VALIDATED", "QUALIFIED", "SUPERSEDED")
EVIDENCE_RE = re.compile(r"^[FS]-\d{4,}$")
DEFAULT_REVIEW_DAYS = 90


class LearnError(ValueError):
    pass


def _now():
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dir(home):
    d = os.path.join(home, "learn")
    os.makedirs(d, exist_ok=True)
    return d


def _path(home, name):
    return os.path.join(_dir(home), name + ".jsonl")


def _rows(home, name):
    p = _path(home, name)
    if not os.path.isfile(p):
        return []
    with open(p, encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def _append(home, name, row):
    with open(_path(home, name), "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    return row


def _rewrite(home, name, rows):
    p = _path(home, name)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    os.replace(tmp, p)


def _next(rows, prefix):
    n = max((int(r["id"].split("-")[1]) for r in rows), default=0)
    return f"{prefix}-{n + 1:04d}"


def version(app_root=None):
    root = app_root or os.environ.get("PAI_INSTALL_ROOT")
    if root:
        p = os.path.join(root, "VERSION")
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return f.read().strip()
    return "dev"


# ------------------------------------------------------------ feedback

def feedback(home, text, kind="bad", about=None, at=None, trust=None):
    text = (text or "").strip()
    if not text:
        raise LearnError("feedback text is empty")
    if kind not in KINDS:
        raise LearnError(f"kind must be one of {', '.join(KINDS)}")
    rows = _rows(home, "feedback")
    row = {"id": _next(rows, "F"), "at": at or _now(), "kind": kind,
           "text": text, "about": about, "version": version()}
    if trust:       # who typed it; only the person's own can back a rule
        row["trust"] = trust
    return _append(home, "feedback", row)


def feedback_export(home, out, ids=None, doctor_rows=None):
    rows = _rows(home, "feedback")
    if ids is not None:
        want = set(ids)
        missing = want - {r["id"] for r in rows}
        if missing:
            raise LearnError(f"unknown feedback ids: {sorted(missing)}")
        rows = [r for r in rows if r["id"] in want]
    bundle = {"schema": "pai.feedback", "schema_version": "1",
              "made_at": _now(), "version": version(),
              "feedback": rows,
              # verdicts only: doctor details can hold local paths
              "doctor": [{"status": s, "check": c}
                         for s, c, _d in (doctor_rows or [])]}
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(bundle, f, ensure_ascii=False, indent=1)
    return {"file": out, "feedback": len(rows)}


# ------------------------------------------------------------ signals

def signal(home, kind, detail, at=None):
    """Something that happened (not an opinion): correction, doctor_fail."""
    rows = _rows(home, "signals")
    return _append(home, "signals", {
        "id": _next(rows, "S"), "at": at or _now(), "kind": kind,
        "detail": detail})


# ------------------------------------------------------------ lessons

def _check_evidence(home, evidence, verbatim):
    evidence = [e for e in (evidence or []) if e]
    bad = [e for e in evidence if not EVIDENCE_RE.match(e)]
    if bad:
        raise LearnError(f"evidence must be F-/S- ids, got {bad}")
    known = {r["id"] for r in _rows(home, "feedback")} | \
        {r["id"] for r in _rows(home, "signals")}
    unknown = [e for e in evidence if e not in known]
    if unknown:
        raise LearnError(f"evidence ids not recorded: {unknown}")
    if not evidence and not (verbatim or "").strip():
        raise LearnError("a lesson needs the person's feedback, a recorded "
                         "signal or their verbatim words as evidence; an "
                         "inference is not evidence")
    return evidence


def lesson_add(home, observation, change, evidence=None, verbatim=None,
               plan=None, review_days=DEFAULT_REVIEW_DAYS, source_work=None,
               owner="user", at=None):
    if not (observation or "").strip() or not (change or "").strip():
        raise LearnError("observation and behaviour change are required")
    ev = _check_evidence(home, evidence, verbatim)
    at = at or _now()
    day = _dt.datetime.strptime(at[:10], "%Y-%m-%d").date()
    rows = _rows(home, "lessons")
    row = {"id": _next(rows, "L"), "date": at[:10], "at": at,
           "source_work": source_work, "observation": observation.strip(),
           "evidence": ev, "verbatim": (verbatim or "").strip() or None,
           "behavior_change": change.strip(),
           "validation_plan": (plan or "").strip() or None,
           "status": "CANDIDATE", "owner": owner, "probe": None,
           "superseded_by": None, "shared": False,
           "review_by": (day + _dt.timedelta(days=int(review_days)))
           .isoformat()}
    return _append(home, "lessons", row)


def lesson_set(home, lid, status, probe=None, by=None, at=None):
    if status not in STATUSES:
        raise LearnError(f"status must be one of {', '.join(STATUSES)}")
    rows = _rows(home, "lessons")
    hit = [r for r in rows if r["id"] == lid]
    if not hit:
        raise LearnError(f"no lesson {lid}")
    r = hit[0]
    if status in ("VALIDATED", "QUALIFIED") and not (probe or r.get("probe")):
        raise LearnError(f"{status} needs --probe (a test or replay that "
                         "showed the change helps)")
    if status == "SUPERSEDED":
        if not by or by not in {x["id"] for x in rows} or by == lid:
            raise LearnError("SUPERSEDED needs --by an existing other lesson")
        r["superseded_by"] = by
    r["status"] = status
    if probe:
        r["probe"] = probe
    r["updated_at"] = at or _now()
    _rewrite(home, "lessons", rows)
    return r


def lessons(home, status=None, due=False, today=None):
    today = today or _dt.date.today().isoformat()
    out = []
    for r in _rows(home, "lessons"):
        if status and r["status"] != status:
            continue
        if due and (r["status"] == "SUPERSEDED" or r["review_by"] > today):
            continue
        out.append(r)
    return out


def ledger_markdown(home):
    """The lessons as a LEARNING_LEDGER.md, same field names as the
    house ledger, so a person (or another PAI) can read them as one page."""
    lines = ["# Learning Ledger", "",
             "Lessons that change future behaviour. Generated by "
             "`pai learn status --markdown`; edit with `pai lesson`.", ""]
    for r in _rows(home, "lessons"):
        ev = ", ".join(r["evidence"]) or "-"
        if r.get("verbatim"):
            ev += f' · verbatim: "{r["verbatim"]}"'
        lines += [f"## {r['id']}", f"DATE: {r['date']}",
                  f"SOURCE_WORK: {r.get('source_work') or '-'}",
                  f"OBSERVATION: {r['observation']}", f"EVIDENCE: {ev}",
                  f"BEHAVIOR_CHANGE: {r['behavior_change']}",
                  f"VALIDATION_PLAN: {r.get('validation_plan') or '-'}",
                  f"STATUS: {r['status']}"
                  + (f" (by {r['superseded_by']})"
                     if r.get("superseded_by") else ""),
                  f"OWNER: {r['owner']}",
                  f"PROBE: {r.get('probe') or '-'}",
                  f"REVIEW_BY: {r['review_by']}", ""]
    return "\n".join(lines)


def status(home, today=None):
    fb, sig, les = (_rows(home, n) for n in ("feedback", "signals",
                                              "lessons"))
    by = {s: 0 for s in STATUSES}
    for r in les:
        by[r["status"]] += 1
    used = {e for r in les for e in r["evidence"]}
    return {"feedback": len(fb),
            "feedback_by_kind": {k: sum(1 for r in fb if r["kind"] == k)
                                 for k in KINDS},
            "signals": len(sig),
            "corrections": sum(1 for r in sig if r["kind"] == "correction"),
            "lessons": by,
            "due_for_review": len(lessons(home, due=True, today=today)),
            # feedback/signals no lesson has used yet: the learning backlog
            "unreviewed": len([r for r in fb + sig if r["id"] not in used])}


def share_enabled(config):
    if not config or not os.path.isfile(config):
        return False
    with open(config, encoding="utf-8") as f:
        cfg = json.load(f)
    return bool((cfg.get("learn") or {}).get("share_lessons", False))


# ------------------------------------------------------------ CLI

def main(cmd, argv, config, home):
    import capsule
    try:
        return _main(cmd, argv, config, home)
    except (LearnError, capsule.CapsuleError, OSError) as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False),
              file=sys.stderr)
        return 2


def _print(x):
    print(json.dumps(x, ensure_ascii=False))


def _main(cmd, argv, config, home):
    if cmd == "feedback":
        if argv[:1] == ["list"]:
            for r in _rows(home, "feedback"):
                _print(r)
            return 0
        if argv[:1] == ["export"]:
            ap = argparse.ArgumentParser(prog="pai feedback export")
            ap.add_argument("out")
            g = ap.add_mutually_exclusive_group(required=True)
            g.add_argument("--ids")
            g.add_argument("--all", action="store_true")
            a = ap.parse_args(argv[1:])
            ids = None if a.all else [i for i in a.ids.split(",") if i]
            import userops
            _print(feedback_export(home, a.out, ids, userops.doctor(config)))
            return 0
        ap = argparse.ArgumentParser(prog="pai feedback")
        ap.add_argument("text")
        ap.add_argument("--kind", default="bad", choices=KINDS)
        ap.add_argument("--about")
        a = ap.parse_args(argv)
        import trust
        _print(feedback(home, a.text, a.kind, a.about,
                        trust=trust.ceiling(config)))
        return 0
    if cmd == "lesson":
        ap = argparse.ArgumentParser(prog="pai lesson")
        sub = ap.add_subparsers(dest="act", required=True)
        p = sub.add_parser("add")
        p.add_argument("--observation", required=True)
        p.add_argument("--change", required=True)
        p.add_argument("--evidence", default="")
        p.add_argument("--verbatim")
        p.add_argument("--plan")
        p.add_argument("--review-days", type=int,
                       default=DEFAULT_REVIEW_DAYS)
        p.add_argument("--source-work")
        p = sub.add_parser("list")
        p.add_argument("--due", action="store_true")
        p.add_argument("--status", choices=STATUSES)
        p = sub.add_parser("set")
        p.add_argument("id")
        p.add_argument("status", choices=STATUSES)
        p.add_argument("--probe")
        p.add_argument("--by")
        p = sub.add_parser("share")
        p.add_argument("id")
        a = ap.parse_args(argv)
        if a.act == "add":
            _print(lesson_add(home, a.observation, a.change,
                              [e for e in a.evidence.split(",") if e],
                              a.verbatim, a.plan, a.review_days,
                              a.source_work))
        elif a.act == "list":
            for r in lessons(home, a.status, a.due):
                _print(r)
        elif a.act == "set":
            _print(lesson_set(home, a.id, a.status, a.probe, a.by))
        else:
            if not share_enabled(config):
                raise LearnError("sharing lessons is off; set "
                                 "learn.share_lessons=true in config.json "
                                 "to allow it")
            rows = _rows(home, "lessons")
            hit = [r for r in rows if r["id"] == a.id]
            if not hit or hit[0]["status"] not in ("VALIDATED",
                                                   "QUALIFIED"):
                raise LearnError("only a VALIDATED or QUALIFIED lesson can "
                                 "be marked for sharing")
            hit[0]["shared"] = True
            _rewrite(home, "lessons", rows)
            _print(hit[0])
        return 0
    if cmd == "learn":
        ap = argparse.ArgumentParser(prog="pai learn")
        ap.add_argument("act", choices=["status"])
        ap.add_argument("--markdown", action="store_true")
        a = ap.parse_args(argv)
        if a.markdown:
            print(ledger_markdown(home))
        else:
            _print(status(home))
        return 0
    raise SystemExit(f"unknown command {cmd}")
