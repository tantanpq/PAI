#!/usr/bin/env python3
"""State of `pai link`: which remote agents may connect, and how far.

Everything lives in $PAI_HOME/link/ on this computer:

  link.json     on/off, port, the agents and their level, open invites
  journal.db    every request, its state and its result (results are kept
                RESULT_KEEP_S; the line in the log stays LOG_KEEP_S)
  undo/         the previous copy of each file an agent overwrote

The server reads link.json on every request, so `pai link off`, `level`
and `revoke` take effect at once, also for work that is running."""
import contextlib
import json
import os
import re
import secrets
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
_CAPSULE = os.path.join(os.path.dirname(HERE), "capsule")
if _CAPSULE not in sys.path:
    sys.path.insert(0, _CAPSULE)
import trust as T  # noqa: E402

PORT = 18790
LEVELS = ("look", "work", "ask", "full")
INVITE_TTL_S = 15 * 60
FULL_HOURS = 8
FULL_MAX_HOURS = 24 * 7
RESULT_KEEP_S = 600
LOG_KEEP_S = 90 * 86400
NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")


class LinkError(T.C.CapsuleError):
    pass


def link_dir(home):
    d = os.path.join(home, "link")
    os.makedirs(d, exist_ok=True)
    if os.name != "nt":
        os.chmod(d, 0o700)
    return d


def _path(home):
    return os.path.join(link_dir(home), "link.json")


def load(home):
    p = os.path.join(home, "link", "link.json")
    for attempt in range(5):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            break
        except PermissionError:      # Windows: being replaced right now
            if attempt == 4:
                raise
            time.sleep(0.02)
    return {"schema": "pai-link/v1", "enabled": False, "port": PORT,
            "run": "", "agents": {}, "invites": {}}


@contextlib.contextmanager
def edit(home):
    """Read, change, write back; one writer at a time."""
    p = _path(home)
    with T.lock(p):
        st = load(home)
        yield st
        tmp = p + ".new"
        fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(st, f, indent=1, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(20):
            try:
                os.replace(tmp, p)
                break
            except PermissionError:  # Windows: a reader has it open
                if attempt == 19:
                    raise
                time.sleep(0.02)


def agent_name(name):
    n = (name or "").strip().lower()
    if not NAME_RE.fullmatch(n):
        raise LinkError("agent name: a-z, 0-9, - and _ only, up to 32")
    return n


def level_name(level):
    """"3 ask": people pick by number, commands use the word."""
    return f"{LEVELS.index(level) + 1} {level}"


def check_level(level):
    if level in ("1", "2", "3", "4"):
        level = LEVELS[int(level) - 1]
    if level not in LEVELS:
        raise LinkError(f"level must be one of {', '.join(LEVELS)}")
    return level


def _inside(child, parent):
    try:
        return os.path.commonpath([child, parent]) == parent
    except ValueError:               # different drives
        return False


def norm(path):
    return os.path.normcase(os.path.realpath(path))


def check_folder(home, folder):
    """A folder an agent may use. Refuses the ones that would hand over
    more than files: a whole drive, the whole user folder, PAI's own data
    or program, and system or start-up folders."""
    raw = os.path.expanduser(folder)
    if raw[:2] in ("\\\\", "//"):
        raise LinkError("network folders are not supported")
    p = os.path.realpath(raw)
    if not os.path.isdir(p):
        raise LinkError(f"no such folder: {folder}")
    n = norm(p)
    if os.path.dirname(n) == n:
        raise LinkError("choose a folder, not a whole drive")
    user = norm(os.path.expanduser("~"))
    if _inside(user, n):
        raise LinkError("choose a folder inside your user folder, not all "
                        "of it")
    env = os.environ
    banned = [home, os.path.dirname(os.path.dirname(HERE)),
              env.get("PAI_INSTALL_ROOT")]
    banned += [os.path.join(user, x) for x in (
        ".ssh", ".aws", ".gnupg", ".config", ".local", "AppData",
        "Library")]
    if os.name == "nt":
        banned += [env.get(k) for k in (
            "SystemRoot", "ProgramFiles", "ProgramFiles(x86)",
            "ProgramData")]
    else:
        banned += ["/etc", "/usr", "/bin", "/sbin", "/boot", "/dev",
                   "/proc", "/sys", "/lib", "/System", "/Library"]
    for b in banned:
        if b and (_inside(n, norm(b)) or _inside(norm(b), n)):
            raise LinkError(f"that folder holds {b}, which stays closed to "
                            "remote agents. Choose another one")
    return p


def level_now(agent):
    """The level in force. `full` runs out and becomes `ask`."""
    if agent["level"] == "full" and time.time() > agent.get("full_until", 0):
        return "ask"
    return agent["level"]


def set_level(agent, level, hours=None):
    agent["level"] = check_level(level)
    agent.pop("full_until", None)
    if agent["level"] == "full":
        h = FULL_HOURS if hours is None else hours
        if not 0 < h <= FULL_MAX_HOURS:
            raise LinkError(f"--hours must be 1 to {FULL_MAX_HOURS}")
        agent["full_until"] = time.time() + h * 3600


def new_invite(st, name, level, folders, memory, hours):
    """An unused, short-lived code. The agent's shared secret is derived
    from it during pairing and never travels."""
    code = secrets.token_urlsafe(32)
    a = {"folders": folders, "memory": bool(memory)}
    set_level(a, level, hours)
    now = time.time()
    st["invites"] = {k: v for k, v in st["invites"].items()
                     if v["expires"] > now and k != name}
    st["invites"][name] = {"code": code, "expires": now + INVITE_TTL_S,
                           "agent": a}
    return code


# ------------------------------------------------------------ journal

_DDL = """
CREATE TABLE IF NOT EXISTS jobs(
  agent TEXT, id TEXT, sha TEXT, verb TEXT, summary TEXT, state TEXT,
  created REAL, finished REAL, result TEXT, PRIMARY KEY(agent, id));
"""
OPEN = ("waiting", "approved", "running")


class Journal:
    """One row per request. The row is written before anything runs, so a
    repeated request returns the first result and never runs twice."""

    def __init__(self, home):
        self.path = os.path.join(link_dir(home), "journal.db")
        with self._db() as c:
            c.executescript(_DDL)
        if os.name != "nt":
            os.chmod(self.path, 0o600)

    @contextlib.contextmanager
    def _db(self):
        c = sqlite3.connect(self.path, timeout=10)
        c.execute("PRAGMA auto_vacuum=FULL")   # only a new file obeys
        c.execute("PRAGMA secure_delete=ON")   # gone means overwritten
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    def recover(self):
        """At server start: work cut off by a crash is reported as such
        and is not run again."""
        with self._db() as c:
            c.execute(
                "UPDATE jobs SET state='interrupted', finished=? "
                "WHERE state IN ('waiting','approved','running')",
                (time.time(),))
        self.forget()
        self.purge()

    def forget(self, agent=None):
        """Drop what was answered (output, screenshots); the log lines
        stay. Done whenever link goes off, starts, or an agent leaves."""
        with self._db() as c:
            c.execute("UPDATE jobs SET result=NULL WHERE finished NOT NULL "
                      "AND (? IS NULL OR agent=?)", (agent, agent))

    def purge(self):
        now = time.time()
        with self._db() as c:
            c.execute("UPDATE jobs SET result=NULL WHERE finished < ?",
                      (now - RESULT_KEEP_S,))
            c.execute("DELETE FROM jobs WHERE created < ?",
                      (now - LOG_KEEP_S,))

    def start(self, agent, jid, sha, verb, summary, state, limits):
        """(row, is_new). `limits` = {state: most rows open at once}."""
        with self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            old = c.execute("SELECT * FROM jobs WHERE agent=? AND id=?",
                            (agent, jid)).fetchone()
            if old:
                return dict(old), False
            n = c.execute("SELECT count(*) FROM jobs WHERE agent=? AND "
                          "state=?", (agent, state)).fetchone()[0]
            if n >= limits.get(state, 1 << 30):
                raise LinkError(f"too many requests {state}; try later")
            c.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,NULL,NULL)",
                      (agent, jid, sha, verb, summary, state, time.time()))
        return self.get(agent, jid), True

    def note(self, agent, jid, sha, verb, summary, ok):
        """A line in the log for something that was only looked at."""
        now = time.time()
        with self._db() as c:
            c.execute("INSERT OR IGNORE INTO jobs VALUES(?,?,?,?,?,?,?,?,"
                      "NULL)", (agent, jid, sha, verb, summary,
                                "done" if ok else "failed", now, now))

    def get(self, agent, jid):
        with self._db() as c:
            r = c.execute("SELECT * FROM jobs WHERE agent=? AND id=?",
                          (agent, jid)).fetchone()
        return dict(r) if r else None

    def move(self, agent, jid, old, new, result=None):
        """Change state only from `old`; False when it already moved."""
        done = time.time() if new not in OPEN else None
        with self._db() as c:
            return c.execute(
                "UPDATE jobs SET state=?, finished=?, result=? WHERE "
                "agent=? AND id=? AND state=?",
                (new, done, result, agent, jid, old)).rowcount == 1

    def waiting(self):
        with self._db() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM jobs WHERE state='waiting' ORDER BY created")]

    def tail(self, n=30):
        with self._db() as c:
            return [dict(r) for r in c.execute(
                "SELECT agent,id,verb,summary,state,created,finished FROM "
                "jobs ORDER BY created DESC LIMIT ?", (n,))][::-1]
