#!/usr/bin/env python3
"""The door of `pai link` on the person's computer.

It listens on 127.0.0.1 only, never on a network. A remote agent gets
here by

  tailscale  Tailscale passes one port of the person's own private
             network on to it (`tailscale serve`),
  dial       an ssh connection this computer opens to the agent's machine
  ssh        this computer's ssh server, with a key that can only start
             `pai link door` (a relay to this server, not a shell).

Every request is signed with a secret only that agent holds, carries an
id that runs at most once, and is checked against link.json at that
moment. Answers are signed too. It runs as the person, in their own
login session, so apps and sign-ins work the way they do for them."""
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import link_store as S
import link_verbs as V

MAX_BODY = 8 * 1024 * 1024
SKEW_S = 300
WAIT_S = 20            # how long one call waits before "still running"
ASK_S = 600            # an unanswered question becomes "no"
LIMITS = {"waiting": 3, "running": 4}
MAX_CONN = 64
ID_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")


def mac(key, *parts):
    return hmac.new(key.encode(), "\n".join(parts).encode(),
                    hashlib.sha256).hexdigest()


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Hub:
    def __init__(self, home, config=None, ask=None, run=""):
        self.run = run             # which start this is, for `pai link on`
        self.home, self.config = home, config
        self.journal = S.Journal(home)
        self.journal.recover()
        self.ask = ask             # shows the question to the person
        self.threads = threading.BoundedSemaphore(MAX_CONN)
        self.stop = threading.Event()

    # ---------------------------------------------------- pairing

    def pair(self, req):
        """The invite code proves the agent. It is used once; the secret
        is derived on both sides and never sent."""
        try:
            name, nonce = S.agent_name(req["name"]), req["nonce"]
            proof = req["proof"]
            if not (isinstance(nonce, str) and 16 <= len(nonce) <= 128
                    and isinstance(proof, str)):
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            return None
        with S.edit(self.home) as st:
            inv = st["invites"].get(name)
            if not st["enabled"] or not inv or time.time() > inv["expires"] \
                    or not hmac.compare_digest(
                        mac(inv["code"], "pair", name, nonce).encode(),
                        proof.encode()):
                return None
            mine = secrets.token_urlsafe(24)
            a = dict(inv["agent"], since=time.time(),
                     secret=mac(inv["code"], "secret", name, nonce, mine))
            st["agents"][name] = a
            del st["invites"][name]
            return {"name": name, "nonce": mine,
                    "proof": mac(inv["code"], "paired", name, nonce, mine)}

    # ---------------------------------------------------- calls

    def agent(self, name):
        st = S.load(self.home)
        return st["agents"].get(name) if st["enabled"] else None

    def check(self, headers, body):
        """(name, agent) of a correctly signed request, else None."""
        name = headers.get("X-PAI-Agent", "")
        ts, sig = headers.get("X-PAI-Time", ""), headers.get("X-PAI-Sig", "")
        a = self.agent(name)
        good = mac(a["secret"] if a else "none", "call", name, ts, sha(body))
        if not hmac.compare_digest(good.encode(),
                                   sig.encode("utf-8", "replace")) or not a:
            return None
        if not re.fullmatch(r"\d{1,12}", ts) or \
                abs(time.time() - int(ts)) > SKEW_S:
            return None
        return name, a

    def call(self, name, agent, body):
        try:
            req = json.loads(body)
            jid, verb = req["id"], req["verb"]
            params = req.get("params") or {}
            if not (isinstance(jid, str) and ID_RE.fullmatch(jid)
                    and isinstance(verb, str) and isinstance(params, dict)):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return {"ok": False, "state": "refused", "error": "bad request"}
        if verb == "result":
            row = self.journal.get(name, jid)
            if not row:
                return {"ok": False, "state": "unknown", "id": jid,
                        "error": "no such request"}
            return self.wait(name, jid)
        level = S.level_now(agent)
        why = V.allowed(agent, level, verb)
        if why:
            return {"ok": False, "id": jid, "state": "refused", "error": why}
        if V.VERBS[verb][0] == "look":
            return self.look(name, agent, level, jid, verb, params, body)
        ask = V.VERBS[verb][1] and level == "ask"
        state = "waiting" if ask else "running"
        try:
            row, new = self.journal.start(
                name, jid, sha(body), verb, V.summary(verb, params), state,
                LIMITS)
        except S.LinkError as e:
            return {"ok": False, "id": jid, "state": "refused",
                    "error": str(e)}
        if not new and row["sha"] != sha(body):
            return {"ok": False, "id": jid, "state": "refused",
                    "error": "this id was used for another request"}
        if new:
            threading.Thread(target=self.work, daemon=True,
                             args=(name, jid, verb, params, ask)).start()
        return self.wait(name, jid)

    def look(self, name, agent, level, jid, verb, params, body):
        """Reading changes nothing: done at once, logged, not kept. The
        same id reads again."""
        try:
            data = V.RUN[verb](V.Ctx(self.home, self.config, agent, level,
                                     jid, lambda: True), params)
            out = {"ok": True, "id": jid, "state": "done", "data": data}
        except S.LinkError as e:
            out = {"ok": False, "id": jid, "state": "failed",
                   "error": str(e)}
        except Exception as e:  # noqa: BLE001
            out = {"ok": False, "id": jid, "state": "failed",
                   "error": f"{type(e).__name__}: {e}"[:500]}
        self.journal.note(name, jid, sha(body), verb,
                          V.summary(verb, params), out["ok"])
        return out

    def wait(self, name, jid):
        end = time.monotonic() + WAIT_S
        while True:
            row = self.journal.get(name, jid)
            if row["state"] not in S.OPEN or time.monotonic() > end:
                break
            time.sleep(0.05)
        out = {"ok": row["state"] == "done", "id": jid, "state": row["state"]}
        if row["result"]:
            out.update(json.loads(row["result"]))
        elif row["state"] == "waiting":
            out["error"] = "the person has not answered yet"
        elif row["state"] == "running":
            out["error"] = "still running"
        elif row["state"] in ("denied", "interrupted"):
            out["error"] = {"denied": "the person said no",
                            "interrupted": "cut off; it may have run in "
                            "part. Check before asking again"}[row["state"]]
        elif row["state"] == "done":
            out.update(ok=False, error="the result is no longer kept")
        return out

    def work(self, name, jid, verb, params, ask):
        if ask and not self.approved(name, jid, verb, params):
            return
        a = self.agent(name)       # the answer may have taken minutes
        level = S.level_now(a) if a else None
        why = "stopped by the person" if not a else \
            V.allowed(a, level, verb)
        if why:
            self.finish(name, jid, "failed", {"error": why})
            return
        since = a["since"]

        def alive():
            now = self.agent(name)
            return bool(now) and now["since"] == since and \
                not self.stop.is_set() and \
                not V.allowed(now, S.level_now(now), verb)
        try:
            data = V.RUN[verb](
                V.Ctx(self.home, self.config, a, level, jid, alive), params)
            self.finish(name, jid, "done", {"data": data})
        except S.LinkError as e:
            self.finish(name, jid, "failed", {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            self.finish(name, jid, "failed",
                        {"error": f"{type(e).__name__}: {e}"[:500]})

    def finish(self, name, jid, state, result):
        self.journal.move(name, jid, "running", state,
                          json.dumps(result, ensure_ascii=False))

    def approved(self, name, jid, verb, params):
        """Wait for the person: the question on the screen, or
        `pai link approve ID` in a terminal, whichever comes first."""
        row = self.journal.get(name, jid)
        if self.ask:
            def show():
                # one question at a time; skip it if already settled
                with _popup:
                    if self.journal.get(name, jid)["state"] != "waiting":
                        return
                    yes = self.ask(name, verb, V.summary(verb, params), jid)
                    if yes is not None:
                        self.journal.move(name, jid, "waiting",
                                          "approved" if yes else "denied")
            threading.Thread(target=show, daemon=True).start()
        while True:
            st = self.journal.get(name, jid)["state"]
            if st == "approved":
                return self.journal.move(name, jid, "approved", "running")
            if st != "waiting":
                return False
            if time.time() - row["created"] > ASK_S or \
                    not self.agent(name) or self.stop.is_set():
                self.journal.move(name, jid, "waiting", "denied")
                return False
            time.sleep(0.2)


# ------------------------------------------------------------ the question

LONG = 700
_popup = threading.Lock()


def visible(text):
    """Control and text-direction characters are shown, not obeyed, so a
    command cannot look like another one."""
    return "".join(c if c == "\n" or c.isprintable() else
                   f"\\u{ord(c):04x}" for c in text)


def popup(name, verb, text, jid):
    """True / False from the person, or None when they did not answer
    here (then `pai link approve` still can). Windows and macOS."""
    text = visible(text)
    short = len(text) <= LONG and text.count("\n") <= 15
    if not short:
        body = (f"'{name}' asks to run something long ({verb}, "
                f"{len(text)} characters).\n\nRead all of it first, in a "
                f"terminal:\n   pai link pending\n   pai link approve {jid}")
    else:
        body = f"'{name}' asks: {verb}\n\n{text}\n\nAllow this once?"
    title = "PAI link"
    if os.name == "nt":
        import ctypes
        # yes/no + warning + "no" is the default + on top
        flags = (0x4 | 0x30 | 0x100 if short else 0x40) | 0x40000
        r = ctypes.windll.user32.MessageBoxTimeoutW(
            None, body, title, flags, 0, ASK_S * 1000)
        return {6: True, 7: False}.get(r) if short else None
    if sys.platform == "darwin":
        script = ("on run a\ndisplay dialog (item 1 of a) with title "
                  "(item 2 of a) buttons {\"No\", \"Yes\"} default "
                  "button \"No\" with icon caution giving up after "
                  f"{ASK_S}\nend run") if short else (
            "on run a\ndisplay dialog (item 1 of a) with title (item 2 "
            "of a) buttons {\"OK\"} giving up after 60\nend run")
        r = subprocess.run(["osascript", "-e", script, body, title],
                           capture_output=True, text=True)
        if not short or "gave up:true" in r.stdout:
            return None
        if r.returncode:
            return None        # no screen to ask on
        return "button returned:Yes" in r.stdout
    return None


# ------------------------------------------------------------ http

def handler(hub):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version, sys_version = "pai-link", ""
        timeout = 60

        def log_message(self, *args):
            pass

        def reply(self, code, value, sign=None):
            data = value if isinstance(value, bytes) else \
                json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/x-python; charset=utf-8"
                             if isinstance(value, bytes) else
                             "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            if sign:
                self.send_header("X-PAI-Sig", sign(data))
            self.end_headers()
            self.wfile.write(data)
            self.close_connection = True

        def do_GET(self):
            if self.path == "/health":
                self.reply(200, {"pai_link": 1, "run": hub.run})
            elif self.path == "/pai_remote.py":
                with open(os.path.join(S.HERE, "pai_remote.py"), "rb") as f:
                    self.reply(200, f.read())
            else:
                self.reply(404, {"error": "not found"})

        def do_POST(self):
            n = self.headers.get("Content-Length", "")
            if not n.isdigit() or int(n) > MAX_BODY:
                self.reply(413, {"error": "size"})
                return
            body = self.rfile.read(int(n))
            if self.path == "/pair":
                with contextlib.suppress(ValueError):
                    r = hub.pair(json.loads(body))
                    if r:
                        self.reply(200, r)
                        return
                self.refuse()
            elif self.path == "/call":
                who = hub.check(self.headers, body)
                if not who:
                    self.refuse()
                    return
                sig = self.headers["X-PAI-Sig"]
                self.reply(200, hub.call(*who, body), lambda d: mac(
                    who[1]["secret"], "answer", sig, sha(d)))
            else:
                self.reply(404, {"error": "not found"})

        def refuse(self):
            """One answer for every reason. The clock lets a client whose
            own clock is off try again."""
            self.reply(401, {"error": "not accepted: unknown agent, used or "
                             "expired invite, link switched off, or clock "
                             "off", "time": int(time.time())})
    return H


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"   # Windows: would share the port

    def __init__(self, addr, hub):
        super().__init__(addr, None)
        if hub:
            self.use(hub)

    def use(self, hub):
        self.hub = hub
        self.RequestHandlerClass = handler(hub)

    def process_request(self, request, client):
        if not self.hub.threads.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client)

    def process_request_thread(self, request, client):
        try:
            super().process_request_thread(request, client)
        finally:
            self.hub.threads.release()

    def handle_error(self, request, client):
        pass


# ------------------------------------------------------------ dial

TARGET_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*@"
                       r"[A-Za-z0-9][A-Za-z0-9.-]*(:\d{1,5})?")


def dial_argv(target, port):
    """ssh from here to the agent's machine, which then reaches this
    server on ITS 127.0.0.1. Nothing is opened on this computer."""
    if not TARGET_RE.fullmatch(target or ""):
        raise S.LinkError("--to must look like user@host or user@host:22")
    host, _, p = target.partition(":")
    argv = ["ssh", "-T", "-o", "ServerAliveInterval=30",
            "-o", "ServerAliveCountMax=3", "-o", "ConnectTimeout=15",
            "-o", "ExitOnForwardFailure=yes",
            "-o", "ForwardAgent=no", "-o", "ForwardX11=no"]
    argv += ["-o", "BatchMode=yes", "-N",
             "-R", f"127.0.0.1:{port}:127.0.0.1:{port}"]
    if p:
        argv += ["-p", p]
    return argv + [host]


def keep_dialing(hub, port):
    """One ssh per agent that has `dial`; reconnects with growing pauses
    and hangs up as soon as the agent is revoked or the link is off."""
    procs = {}
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} \
        if os.name == "nt" else {}
    while not hub.stop.is_set():
        st = S.load(hub.home)
        want = {}
        if st["enabled"]:
            for src in (st["invites"], st["agents"]):
                for v in src.values():
                    t = v.get("agent", v).get("dial")
                    if t and v.get("expires", time.time() + 1) > time.time():
                        want[t] = True
        for t in list(procs):
            if t not in want:
                p = procs.pop(t)["proc"]
                if p and p.poll() is None:
                    p.kill()
        for t in want:
            d = procs.setdefault(t, {"proc": None, "pause": 2, "next": 0,
                                     "since": 0})
            now = time.monotonic()
            if d["proc"] and d["proc"].poll() is None:
                if now - d["since"] > 60:
                    d["pause"] = 2
                continue
            if d["proc"]:
                d.update(proc=None, next=now + d["pause"],
                         pause=min(300, d["pause"] * 2))
            if now >= d["next"]:
                with contextlib.suppress(OSError, S.LinkError):
                    d.update(proc=subprocess.Popen(
                        dial_argv(t, port), stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, **kw), since=now)
        hub.stop.wait(1)
    for d in procs.values():
        if d["proc"] and d["proc"].poll() is None:
            d["proc"].kill()


# ------------------------------------------------------------ run

def serve(home, config, run="", ask=popup):
    """Until `pai link off`, or until `pai link on` starts a newer one."""
    st = S.load(home)
    end = time.monotonic() + 10    # an older one may still be closing
    while True:                    # the port first: only its owner may
        try:                       # touch the journal
            srv = Server(("127.0.0.1", st["port"]), None)
            break
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(0.3)
    hub = Hub(home, config, ask, run)
    srv.use(hub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    dial = threading.Thread(target=keep_dialing, args=(hub, st["port"]),
                            daemon=True)
    dial.start()
    n = 0
    try:
        while True:
            now = S.load(home)
            if not now["enabled"] or now["run"] != run:
                break
            time.sleep(0.5)
            n += 1
            if n % 120 == 0:
                hub.journal.purge()
    finally:
        hub.stop.set()
        dial.join(3)
        time.sleep(0.6)            # running commands are stopped
        srv.shutdown()
        srv.server_close()
        hub.journal.forget()


def door(port):
    """What the restricted ssh key starts: one JSON request on stdin, one
    answer on stdout. It holds no secret and decides nothing; the server
    checks the signature. So it is safe that Windows runs it elevated
    when the account is an administrator."""
    import http.client
    raw = sys.stdin.buffer.readline(MAX_BODY * 2)
    try:
        req = json.loads(raw)
        path = {"pair": "/pair", "call": "/call"}[req["to"]]
        head = {k: str(v) for k, v in (req.get("headers") or {}).items()
                if k in ("X-PAI-Agent", "X-PAI-Time", "X-PAI-Sig")}
        c = http.client.HTTPConnection("127.0.0.1", port,
                                       timeout=WAIT_S + 30)
        c.request("POST", path, req["body"].encode("utf-8"), head)
        r = c.getresponse()
        out = {"status": r.status, "sig": r.getheader("X-PAI-Sig"),
               "body": r.read().decode("utf-8")}
    except (ValueError, KeyError, TypeError, AttributeError):
        out = {"status": 400, "body": '{"error": "bad request"}'}
    except OSError:
        out = {"status": 503, "body": '{"error": "PAI link is off on that '
               'computer"}'}
    sys.stdout.buffer.write(json.dumps(out).encode("ascii") + b"\n")
    sys.stdout.buffer.flush()
    return 0
