#!/usr/bin/env python3
"""Keep the person's own prompts, so repeated wishes can become rules.
OFF until the person turns it on.

  pai capture on [--days 90] [--deny WORD ...] [--exclude DIR ...]
  pai capture off | status | purge [--id P-0001 | --all]
  pai capture hook        read one Claude Code UserPromptSubmit event (JSON
                          on stdin); prints nothing and always exits 0

What is stored: the words the person typed, the session id, the time.
Never the assistant's answer, never tool output. Before a prompt is
stored:
  * a prompt containing a deny word, or typed in an excluded directory,
    is dropped whole;
  * a prompt holding something that looks like a secret has it replaced;
  * a prompt over MAX_CHARS is dropped (it is mostly pasted material).
The same text in the same session is stored once. Prompts older than
--days are deleted on the next write. `on` prints the hook line to add to
the AI app's settings; this command never edits those settings.

$PAI_HOME/learn/raw.jsonl is never part of a capsule export or PAI Lite."""
import argparse
import datetime as _dt
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import trust as T  # noqa: E402

MAX_CHARS = 4000
DEFAULT_DAYS = 90
SECRETS = [re.compile(p, re.I | re.S) for p in (
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE "
    r"KEY-----|$)",
    r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{16,}", r"\bgh[pousr]_[A-Za-z0-9]{20,}",
    r"\bgithub_pat_\w{20,}", r"\bxox[abprs]-[\w-]{10,}",
    r"\bAKIA[0-9A-Z]{16}\b", r"\bAIza[\w-]{30,}",
    r"\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]*",
    r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)",
    r"(?:password|passwd|passcode|api[ _-]?key|secret|token|mật khẩu|"
    r"mat khau|mã otp|otp|pin)\s*(?:is|là|la|=|:)\s*\S+",
    r"\b(?:\d[ -]?){13,19}\b")]


def _p(home, name):
    return os.path.join(home, "learn", name)


def settings(home):
    try:
        with open(_p(home, "capture.json"), encoding="utf-8") as f:
            s = json.load(f)
    except FileNotFoundError:
        s = {}
    return {"enabled": s.get("enabled") is True,
            "days": int(s.get("days", DEFAULT_DAYS)),
            "deny": list(s.get("deny", [])),
            "exclude": list(s.get("exclude", []))}


def _save(home, s):
    os.makedirs(os.path.join(home, "learn"), exist_ok=True)
    tmp = _p(home, "capture.json.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _p(home, "capture.json"))


def turn_on(config, home, days=None, deny=(), exclude=(), tty=None):
    T.require_user(config, "turning capture on", tty)
    s = settings(home)
    s.update(enabled=True, days=days or s["days"],
             deny=sorted(set(s["deny"]) | {d for d in deny if d.strip()}),
             exclude=sorted(set(s["exclude"])
                            | {os.path.abspath(x) for x in exclude}))
    _save(home, s)
    return s


def turn_off(home):
    s = settings(home)
    s["enabled"] = False
    _save(home, s)
    return s


def redact(text):
    n = 0
    for p in SECRETS:
        text, k = p.subn("[secret removed]", text)
        n += k
    return text, n


def _inside(path, roots):
    path = os.path.normcase(os.path.abspath(path))
    for r in roots:
        r = os.path.normcase(os.path.abspath(r))
        if path == r or path.startswith(r.rstrip(os.sep) + os.sep):
            return True
    return False


def store(home, text, session, cwd="", at=None):
    """The stored row, or None when the prompt is not kept."""
    s = settings(home)
    text = (text or "").strip()
    if not s["enabled"] or not text or len(text) > MAX_CHARS or not session:
        return None
    low = T.plain(text)
    if any(T.plain(d) in low for d in s["deny"]) or (
            s["exclude"] and (not cwd or _inside(cwd, s["exclude"]))):
        return None         # an unknown directory may be an excluded one
    text, _n = redact(text)
    at = at or T.now()
    path = _p(home, "raw.jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with T.lock(path):
        rows = T.read_rows(path)
        if any(r["session"] == session and r["text"] == text for r in rows):
            return None
        row = {"id": T.next_id(rows, "P"), "at": at, "session": session,
               "text": text}
        keep = [r for r in rows if r["at"][:10] >= _cutoff(at, s["days"])]
        T.write_rows(path, keep + [row])
    return row


def _cutoff(at, days):
    d = _dt.date.fromisoformat(at[:10]) - _dt.timedelta(days=days)
    return d.isoformat()


def purge(home, pid=None):
    """Delete stored prompts, and the observations quoted from them."""
    path, obs = _p(home, "raw.jsonl"), _p(home, "observations.jsonl")
    if not os.path.isfile(path) and not os.path.isfile(obs):
        return {"prompts": 0, "observations": 0}
    out = {}
    for name, p, hit in (("prompts", path, lambda r: r["id"]),
                         ("observations", obs, lambda r: r["ref"])):
        with T.lock(p):
            rows = T.read_rows(p)
            keep = [r for r in rows if not (
                hit(r) == pid if pid else hit(r).startswith("P-"))]
            T.write_rows(p, keep)
        out[name] = len(rows) - len(keep)
    return out


def hook(home, stream):
    """Never raises, never prints: a broken hook must not stop a chat."""
    try:
        s = settings(home)
        if not s["enabled"]:
            return 0
        ev = json.loads(stream.read())
        if ev.get("hook_event_name", "UserPromptSubmit") \
                == "UserPromptSubmit":
            store(home, ev.get("prompt"), ev.get("session_id"),
                  ev.get("cwd") or "")
    except Exception:  # noqa: BLE001
        pass
    return 0


def hook_line(home):
    cli = os.path.join(os.path.dirname(HERE), "onecore", "cli.py")
    return {"hooks": {"UserPromptSubmit": [{"hooks": [{
        "type": "command", "timeout": 5,
        "command": f'"{sys.executable}" "{cli}" capture hook'}]}]},
        "env": {"PAI_HOME": home}}


def main(argv, config, home):
    if argv[:1] == ["hook"]:
        # Windows consoles default to a legacy code page; the event is UTF-8
        try:
            sys.stdin.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
        return hook(home, sys.stdin)
    ap = argparse.ArgumentParser(prog="pai capture")
    sub = ap.add_subparsers(dest="act", required=True)
    p = sub.add_parser("on")
    p.add_argument("--days", type=int)
    p.add_argument("--deny", nargs="*", default=[])
    p.add_argument("--exclude", nargs="*", default=[])
    sub.add_parser("off")
    sub.add_parser("status")
    p = sub.add_parser("purge")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--id")
    g.add_argument("--all", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.act == "on":
            r = {"capture": turn_on(config, home, a.days, a.deny, a.exclude),
                 "add_to_your_ai_app_settings": hook_line(home)}
        elif a.act == "off":
            r = {"capture": turn_off(home)}
        elif a.act == "purge":
            T.require_user(config, "deleting stored prompts")
            r = {"purged": purge(home, a.id)}
        else:
            r = {"capture": settings(home), "stored": len(
                T.read_rows(_p(home, "raw.jsonl")))}
    except (T.C.CapsuleError, OSError, ValueError) as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False),
              file=sys.stderr)
        return 2
    print(json.dumps(r, ensure_ascii=False))
    return 0
