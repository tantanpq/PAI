#!/usr/bin/env python3
"""What a connected agent can do on this computer, and at which level.

  look   see system facts; list, search and read files in the folders the
         person chose
  work   look + write files in those folders (old copies are kept)
  ask    work + commands, screenshots and pai-cp actions, each one only
         after the person says yes on this computer
  full   everything above without asking, until the time runs out

The level is checked here, on the person's computer, whatever the agent
or its client says. `ask` and `full` run commands as the person: at that
point the folder list no longer limits a command that is allowed to run."""
import base64
import contextlib
import fnmatch
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import link_store as S

MAX_FILE = 4 * 1024 * 1024
MAX_OUT = 200_000
MAX_CMD = 32_000
MAX_LIST = 1000
SCAN_FILES = 20_000
SCAN_BYTES = 2 * 1024 * 1024
SCAN_S = 40
WIN = os.name == "nt"

# verb: (lowest level, a person must say yes at level `ask`)
VERBS = {
    "info": ("look", False),
    "files.list": ("look", False),
    "files.read": ("look", False),
    "files.search": ("look", False),
    "pai.boot": ("look", False),
    "pai.recall": ("look", False),
    "pai.verify": ("look", False),
    "files.write": ("work", False),
    "files.mkdir": ("work", False),
    "exec": ("ask", True),
    "screen": ("ask", True),
    "cp.list": ("ask", False),
    "cp.run": ("ask", True),
}

# names that hold secrets; closed below `full` even in a chosen folder
SECRET_NAMES = (".env", ".env.*", "*.pem", "*.ppk", "*.pfx", "*.p12",
                "*.kdbx", "id_rsa*", "id_ed25519*", "id_ecdsa*",
                "authorized_keys", ".netrc", ".git-credentials",
                "credentials.json", "secrets.json")
SECRET_DIRS = {".ssh", ".aws", ".gnupg"}


class Denied(S.LinkError):
    pass


class Ctx:
    """One request: the agent, where PAI lives, and `alive()`, which turns
    False when the person switches the link off or revokes the agent."""

    def __init__(self, home, config, agent, level, job, alive):
        self.home, self.config, self.agent = home, config, agent
        self.level, self.job, self.alive = level, job, alive


def allowed(agent, level, verb):
    """None, or why not."""
    if verb not in VERBS:
        return f"unknown verb {verb!r}"
    need = VERBS[verb][0]
    if S.LEVELS.index(level) < S.LEVELS.index(need):
        return (f"{verb} needs level {S.level_name(need)}; this agent has "
                f"{S.level_name(level)}. The "
                "person can change it with: pai link level NAME " + need)
    if verb.startswith("pai.") and not agent.get("memory"):
        return ("this agent may not read PAI memory. The person can allow "
                "it with: pai link memory NAME on")
    return None


def _text(params, key, limit, default=None):
    v = params.get(key, default)
    if not isinstance(v, str) or not v or len(v) > limit or "\0" in v:
        raise S.LinkError(f"{key}: text of 1 to {limit} characters")
    return v


def _int(params, key, default, low, high):
    v = params.get(key, default)
    if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
        raise S.LinkError(f"{key}: a number from {low} to {high}")
    return v


# ------------------------------------------------------------ paths

def _is_secret(path):
    parts = [x.lower() for x in re.split(r"[\\/]", path) if x]
    return bool(SECRET_DIRS & set(parts)) or any(
        fnmatch.fnmatchcase(parts[-1], g) for g in SECRET_NAMES)


def resolve(ctx, raw):
    """The real path behind `raw`, after links, checked against the
    folders. Network paths are refused before anything touches them: on
    Windows, opening one already sends the person's login to that host."""
    if raw[:2] in ("\\\\", "//", "\\/", "/\\"):
        raise Denied("network and device paths are not allowed")
    if WIN:
        drive, tail = os.path.splitdrive(raw)
        if drive and tail[:1] not in ("\\", "/"):
            raise Denied("write a full path: C:\\folder\\file")
        if ":" in tail:
            raise Denied("':' inside a path is not allowed")
        if any(x != x.rstrip(". ") and x not in (".", "..")
               for x in re.split(r"[\\/]", tail)):
            raise Denied("a path part may not end with a dot or a space")
    folders = ctx.agent.get("folders") or []
    p = os.path.expanduser(raw) if ctx.level == "full" else raw
    if not os.path.isabs(p):
        if not folders:
            raise Denied("no folder is open to this agent; the person can "
                         "add one with: pai link folder NAME add FOLDER")
        p = os.path.join(folders[0], p)
    real = os.path.realpath(p)
    if real[:2] in ("\\\\", "//"):
        raise Denied("that path leads to a network folder")
    if ctx.level != "full":
        n = os.path.normcase(real)
        if not any(S._inside(n, S.norm(f)) for f in folders):
            raise Denied("outside the folders open to this agent")
        if _is_secret(real):
            raise Denied("that name usually holds a password or a key; "
                         "it stays closed below level full")
    return real


# ------------------------------------------------------------ look

def info(ctx, params):
    return {"computer": platform.node(), "system": platform.system(),
            "release": platform.release(),
            "level": S.level_name(ctx.level),
            "folders": ctx.agent.get("folders") or [],
            "memory": bool(ctx.agent.get("memory")),
            "full_until": ctx.agent.get("full_until"),
            "shell": "powershell" if WIN else "sh",
            "verbs": [v for v in VERBS
                      if not allowed(ctx.agent, ctx.level, v)],
            "asks_person": [v for v, (_, ask) in VERBS.items()
                            if ask and ctx.level == "ask"]}


def files_list(ctx, params):
    d = resolve(ctx, _text(params, "path", 4000, "."))
    out = []
    with os.scandir(d) as it:
        for e in it:
            with contextlib.suppress(OSError):
                st = e.stat(follow_symlinks=False)
                out.append({"name": e.name, "dir": e.is_dir(
                    follow_symlinks=False), "bytes": st.st_size,
                    "modified": int(st.st_mtime)})
            if len(out) > MAX_LIST:
                break
    out.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    return {"path": d, "entries": out[:MAX_LIST],
            "more": len(out) > MAX_LIST}


def files_read(ctx, params):
    p = resolve(ctx, _text(params, "path", 4000))
    if not os.path.isfile(p):
        raise S.LinkError("no such file")
    off = _int(params, "offset", 0, 0, 1 << 50)
    n = _int(params, "length", MAX_FILE, 1, MAX_FILE)
    with open(p, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        f.seek(off)
        data = f.read(n)
    r = {"path": p, "size": size, "offset": off, "bytes": len(data),
         "more": off + len(data) < size}
    if params.get("binary") is True:
        r["base64"] = base64.b64encode(data).decode()
    else:
        r["text"] = data.decode("utf-8-sig" if off == 0 else "utf-8",
                                "replace")
    return r


def files_search(ctx, params):
    """Plain text, in names and in small text files. Links are not
    followed, so the walk cannot leave the folder."""
    root = resolve(ctx, _text(params, "path", 4000, "."))
    want = _text(params, "text", 200).casefold()
    hits, seen, end = [], 0, time.monotonic() + SCAN_S
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d.lower() not in
                        SECRET_DIRS | {".git", "node_modules"})
        for name in sorted(fns):
            seen += 1
            p = os.path.join(dp, name)
            if seen > SCAN_FILES or len(hits) >= 100 or \
                    time.monotonic() > end:
                return {"hits": hits, "complete": False}
            if os.path.islink(p) or _is_secret(p):
                continue
            if want in name.casefold():
                hits.append({"path": p, "line": 0, "text": name})
                continue
            try:
                if os.path.getsize(p) > SCAN_BYTES:
                    continue
                with open(p, "rb") as f:
                    raw = f.read()
            except OSError:
                continue
            if b"\0" in raw[:4096]:
                continue
            for i, line in enumerate(
                    raw.decode("utf-8", "replace").splitlines(), 1):
                if want in line.casefold():
                    hits.append({"path": p, "line": i,
                                 "text": line.strip()[:300]})
                    break
    return {"hits": hits, "complete": True}


def pai_verb(verb):
    def run(ctx, params):
        sys.path.insert(0, os.path.join(os.path.dirname(S.HERE), "onecore"))
        import engine
        if not ctx.config:
            raise S.LinkError("PAI is not set up here yet (pai init)")
        cfg = engine.load_config(ctx.config)
        # same door as MCP: identity comes from the config file only
        ses = engine.session_from_config(cfg.get("session"), "mcp",
                                         session_id="link-" + ctx.job[:16])
        return engine.Engine(cfg).call(verb, ses, params)
    return run


# ------------------------------------------------------------ work

def files_write(ctx, params):
    p = resolve(ctx, _text(params, "path", 4000))
    if ("text" in params) == ("base64" in params):
        raise S.LinkError("give either text or base64")
    if "text" in params:
        if not isinstance(params["text"], str):
            raise S.LinkError("text must be text")
        data = params["text"].encode("utf-8")
    else:
        try:
            data = base64.b64decode(params["base64"], validate=True)
        except (ValueError, TypeError):
            raise S.LinkError("base64 is not valid") from None
    if len(data) > MAX_FILE:
        raise S.LinkError(f"at most {MAX_FILE} bytes per write")
    if os.path.isdir(p):
        raise S.LinkError("that is a folder")
    if not os.path.isdir(os.path.dirname(p)):
        raise S.LinkError("the folder does not exist yet (files.mkdir)")
    kept = None
    if os.path.exists(p):
        if params.get("overwrite") is not True:
            raise S.LinkError("the file exists; pass overwrite: true")
        d = os.path.join(S.link_dir(ctx.home), "undo",
                         time.strftime("%Y%m%d-%H%M%S-") + ctx.job[:12])
        os.makedirs(d, exist_ok=True)
        kept = os.path.join(d, os.path.basename(p))
        shutil.copy2(p, kept)
    fd, tmp = tempfile.mkstemp(prefix=".pai-link-", dir=os.path.dirname(p))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if kept:
            shutil.copymode(p, tmp)
        elif not WIN:
            os.chmod(tmp, 0o644)
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return {"path": p, "bytes": len(data), "replaced": bool(kept)}


def files_mkdir(ctx, params):
    p = resolve(ctx, _text(params, "path", 4000))
    os.makedirs(p, exist_ok=True)
    return {"path": p}


# ------------------------------------------------------------ ask / full

def _kill(proc):
    """The whole tree, not only the shell."""
    if WIN:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       capture_output=True, timeout=15)
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(Exception):
        proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(10)


def run_process(ctx, argv, timeout, cwd=None, stdin=None):
    """Run until it ends, the time is up, the output is too big, or the
    person switches the link off."""
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if WIN else \
        {"start_new_session": True}
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err, \
            tempfile.TemporaryFile() as inp:
        inp.write(stdin or b"")
        inp.seek(0)
        proc = subprocess.Popen(argv, stdin=inp, stdout=out, stderr=err,
                                cwd=cwd, **kw)
        end, stopped = time.monotonic() + timeout, None
        while True:
            try:
                proc.wait(0.25)
                break
            except subprocess.TimeoutExpired:
                pass
            if not ctx.alive():
                stopped = "stopped by the person"
            elif time.monotonic() > end:
                stopped = f"stopped after {timeout} s"
            elif os.fstat(out.fileno()).st_size + \
                    os.fstat(err.fileno()).st_size > 32 * 1024 * 1024:
                stopped = "stopped: too much output"
            if stopped:
                _kill(proc)
                break

        def text(f):
            size = os.fstat(f.fileno()).st_size
            f.seek(0)
            if size <= MAX_OUT:
                return f.read().decode("utf-8", "replace")
            head = f.read(MAX_OUT // 4)
            f.seek(size - MAX_OUT * 3 // 4)
            return (head.decode("utf-8", "replace")
                    + f"\n...[{size - MAX_OUT} bytes left out]...\n"
                    + f.read().decode("utf-8", "replace"))
        return {"exit_code": proc.returncode, "stdout": text(out),
                "stderr": text(err), "stopped": stopped}


def _powershell(ctx, script, timeout, cwd=None):
    exe = os.path.join(os.environ["SystemRoot"], "System32",
                       "WindowsPowerShell", "v1.0", "powershell.exe")
    fd, p = tempfile.mkstemp(suffix=".ps1", prefix="pai-link-")
    try:
        with os.fdopen(fd, "wb") as f:   # BOM: PowerShell 5.1 needs it
            f.write(("\ufeff[Console]::OutputEncoding=[Text.Encoding]::UTF8"
                     "\r\n" + script).encode("utf-8"))
        return run_process(ctx, [exe, "-NoProfile", "-NonInteractive",
                                 "-ExecutionPolicy", "Bypass", "-File", p],
                           timeout, cwd)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(p)


def do_exec(ctx, params):
    cmd = _text(params, "command", MAX_CMD)
    timeout = _int(params, "timeout", 120, 1, 3600)
    folders = ctx.agent.get("folders") or []
    cwd = resolve(ctx, params["cwd"]) if params.get("cwd") else \
        (folders[0] if folders else os.path.expanduser("~"))
    if WIN:
        return _powershell(ctx, cmd, timeout, cwd)
    return run_process(ctx, ["/bin/sh", "-c", cmd], timeout, cwd)


_SHOT = """Add-Type -AssemblyName System.Windows.Forms,System.Drawing
$b=[Windows.Forms.SystemInformation]::VirtualScreen
$i=New-Object Drawing.Bitmap $b.Width,$b.Height
$g=[Drawing.Graphics]::FromImage($i)
$g.CopyFromScreen($b.Location,[Drawing.Point]::Empty,$b.Size)
$i.Save('%s',[Drawing.Imaging.ImageFormat]::Jpeg)
$g.Dispose();$i.Dispose()
"""


def screen(ctx, params):
    d = tempfile.mkdtemp(prefix="pai-shot-")
    p = os.path.join(d, "s.jpg")
    try:
        if WIN:
            r = _powershell(ctx, _SHOT % p.replace("'", "''"), 30)
        elif sys.platform == "darwin":
            r = run_process(ctx, ["screencapture", "-x", "-t", "jpg", p], 30)
        else:
            raise S.LinkError("screenshots work on Windows and macOS only")
        if not os.path.isfile(p):
            raise S.LinkError("no screenshot: " + r["stderr"][:300])
        with open(p, "rb") as f:
            raw = f.read()
        return {"type": "image/jpeg", "bytes": len(raw),
                "base64": base64.b64encode(raw).decode()}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def cp_root(home):
    root = S.load(home).get("pai_cp") or os.environ.get("PAI_CP_ROOT")
    if not root or not os.path.isdir(os.path.join(root, "core")):
        raise S.LinkError("pai-cp is not connected here; the person can "
                          "run: pai link cp FOLDER")
    return root


def cp_planes(home):
    core = os.path.join(cp_root(home), "core")
    return [d for d in sorted(os.listdir(core)) if os.path.isfile(
        os.path.join(core, d, "proto", "run-action.mjs"))]


def cp_run(ctx, params):
    """One pai-cp action through its own JSON contract; pai-cp keeps its
    session gate, idempotency and evidence."""
    plane = _text(params, "plane", 60)
    if plane not in cp_planes(ctx.home):
        raise S.LinkError(f"unknown plane {plane!r}")
    req = {"action": _text(params, "action", 100),
           "params": params.get("params") or {}}
    if params.get("idempotency_key"):
        req["idempotency_key"] = _text(params, "idempotency_key", 200)
    node = shutil.which("node")
    if not node:
        raise S.LinkError("pai-cp needs Node.js 22.5 or newer")
    d = os.path.join(cp_root(ctx.home), "core", plane)
    r = run_process(ctx, [node, os.path.join(d, "proto", "run-action.mjs")],
                    _int(params, "timeout", 300, 1, 3600), d,
                    json.dumps(req).encode("utf-8"))
    try:
        r["reply"] = json.loads(r["stdout"].strip().splitlines()[-1])
        del r["stdout"]
    except (ValueError, IndexError):
        pass
    return r


RUN = {"info": info, "files.list": files_list, "files.read": files_read,
       "files.search": files_search, "files.write": files_write,
       "files.mkdir": files_mkdir, "exec": do_exec, "screen": screen,
       "cp.list": lambda ctx, params: {"planes": cp_planes(ctx.home)},
       "cp.run": cp_run, "pai.boot": pai_verb("pai_boot"),
       "pai.recall": pai_verb("pai_recall"),
       "pai.verify": pai_verb("pai_verify")}


def summary(verb, params):
    """What the person reads in the question and in the log. Everything
    that will run is in it, in full; file contents are not."""
    if verb == "exec":
        t = str(params.get("command", ""))
        if params.get("cwd"):
            t += f"\n(in {params['cwd']})"
        return t
    if verb == "cp.run":
        return json.dumps({k: params.get(k) for k in
                           ("plane", "action", "params")},
                          ensure_ascii=False)
    keys = {k: v for k, v in params.items() if k not in ("text", "base64")
            or verb == "files.search"}
    return json.dumps(keys, ensure_ascii=False)[:2000] if keys else ""
