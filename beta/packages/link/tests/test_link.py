#!/usr/bin/env python3
"""pai link end to end: the real server and the real client over real
HTTP, then what an attacker would try. Plus, where a machine has an ssh
server to spare (Linux with sshd; Windows with PAI_LINK_SSHD=1, as in
CI), the restricted ssh key and the outgoing `dial`."""
import base64
import contextlib
import http.client
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
LINK = os.path.dirname(HERE)
sys.path.insert(0, LINK)
import link as L  # noqa: E402
import link_server as D  # noqa: E402
import link_store as S  # noqa: E402
import link_verbs as V  # noqa: E402
import pai_remote as R  # noqa: E402

WIN = os.name == "nt"
PY = sys.executable
# one command that works in sh and in PowerShell
ECHO = "echo hello"
SLEEP = "Start-Sleep 60" if WIN else "sleep 60"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Base(unittest.TestCase):
    """One server per test, in this process, with short waits."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(
            prefix="pai-link-test-", dir=os.path.expanduser("~")))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "pai")
        self.work = os.path.join(self.tmp, "work")
        for d in (self.home, self.work, os.path.join(self.tmp, "vm")):
            os.makedirs(d)
        self.write("a.txt", "xin chào\n")
        with open(os.path.join(self.tmp, "outside.txt"), "w") as f:
            f.write("private")
        for name, value in (("WAIT_S", 1), ("ASK_S", 30)):
            p = mock.patch.object(D, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(R, "HOME", os.path.join(self.tmp, "vm"))
        p.start()
        self.addCleanup(p.stop)
        with S.edit(self.home) as st:
            st.update(enabled=True, run="r1", port=free_port())
        self.port = st["port"]
        self.answer = None         # what the person says to a question
        self.asked = []
        self.server = threading.Thread(target=D.serve, daemon=True, args=(
            self.home, None, "r1", self.ask))
        self.server.start()
        self.wait(lambda: L.running(S.load(self.home)))
        self.addCleanup(self.stop)

    def stop(self):
        L.off(self.home)
        self.server.join(10)
        self.assertFalse(self.server.is_alive())

    def ask(self, name, verb, text, jid):
        self.asked.append((name, verb, text))
        return self.answer

    def write(self, name, text):
        with open(os.path.join(self.work, name), "w", encoding="utf-8") as f:
            f.write(text)

    def wait(self, what, seconds=10):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            r = what()
            if r:
                return r
            time.sleep(0.05)
        self.fail("did not happen in time")

    def invite(self, name="bot", level="ask", memory=False, hours=None,
               way=None):
        with S.edit(self.home) as st:
            code = S.new_invite(st, name, level, [self.work], memory, hours)
        way = way or {"via": "http", "url": f"http://127.0.0.1:{self.port}"}
        return "PAI1." + base64.urlsafe_b64encode(json.dumps({
            "name": name, "code": code, "pc": name + "-pc",
            "way": way}).encode()).decode().rstrip("=")

    def join(self, name="bot", **kw):
        return R.load(R.join(self.invite(name, **kw)))

    def call(self, link, verb, wait=15, jid=None, **params):
        return R.call(link, verb, params, jid, wait)

    def set(self, name="bot", **kw):
        with S.edit(self.home) as st:
            st["agents"][name].update(kw)

    def post(self, path, body, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request("POST", path, body, headers or {})
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()


class TestWork(Base):
    def test_look_and_write(self):
        k = self.join(level="work")
        r = self.call(k, "info")
        self.assertTrue(r["ok"])
        self.assertNotIn("exec", r["data"]["verbs"])
        self.assertEqual(r["data"]["level"], "2 work")
        r = self.call(k, "files.list")
        self.assertEqual([e["name"] for e in r["data"]["entries"]],
                         ["a.txt"])
        r = self.call(k, "files.read", path="a.txt")
        self.assertEqual(r["data"]["text"].strip(), "xin chào")
        r = self.call(k, "files.search", text="CHÀO")
        self.assertEqual(r["data"]["hits"][0]["line"], 1)
        self.assertTrue(self.call(k, "files.mkdir", path="d")["ok"])
        self.assertTrue(self.call(k, "files.write", path="d/b.txt",
                                  text="1")["ok"])
        r = self.call(k, "files.write", path="a.txt", text="2")
        self.assertIn("overwrite", r["error"])
        self.assertTrue(self.call(k, "files.write", path="a.txt", text="2",
                                  overwrite=True)["ok"])
        kept = [os.path.join(dp, n) for dp, _, ns in os.walk(
            os.path.join(self.home, "link", "undo")) for n in ns]
        self.assertEqual(len(kept), 1)
        with open(kept[0], encoding="utf-8") as f:
            self.assertEqual(f.read(), "xin chào\n")

    def test_client_program(self):
        """The file as an agent runs it: join, put, get, run."""
        env = dict(os.environ, PAI_REMOTE_HOME=os.path.join(
            self.tmp, "vm2"), PYTHONIOENCODING="utf-8")

        def go(*args):
            r = subprocess.run([PY, os.path.join(LINK, "pai_remote.py"),
                                *args], capture_output=True, env=env,
                               cwd=self.tmp, timeout=60)
            return r.returncode, r.stdout.decode("utf-8")
        inv = self.invite(level="full")
        self.assertEqual(go("join", inv)[0], 0)
        big = os.urandom(3 * 1024 * 1024 + 7)
        with open(os.path.join(self.tmp, "big"), "wb") as f:
            f.write(big)
        self.assertEqual(go("put", "big", "big.bin")[0], 0)
        self.assertEqual(go("get", "big.bin", "back")[0], 0)
        with open(os.path.join(self.tmp, "back"), "rb") as f:
            self.assertEqual(f.read(), big)
        code, out = go("run", ECHO)
        self.assertEqual((code, json.loads(out)["data"]["stdout"].strip()),
                         (0, "hello"))
        code, out = go("read", "a.txt")
        self.assertEqual((code, out.strip()), (0, "xin chào"))
        self.assertEqual(go("nonsense")[0], 1)
        self.assertEqual(go("forget")[0], 0)
        self.assertEqual(go("info")[0], 1)

    def test_exit_code_and_unicode(self):
        k = self.join(level="full")
        r = self.call(k, "exec", command="echo 'tiếng Việt'; exit 3")
        self.assertEqual(r["data"]["exit_code"], 3)
        self.assertIn("tiếng Việt", r["data"]["stdout"])

    def test_timeout_kills(self):
        k = self.join(level="full")
        r = self.call(k, "exec", command=SLEEP, timeout=1)
        self.assertIn("stopped after", r["data"]["stopped"])

    def test_pai_cp(self):
        root = os.path.join(self.tmp, "cp")
        d = os.path.join(root, "core", "demo-cp", "proto")
        os.makedirs(d)
        with open(os.path.join(d, "run-action.mjs"), "w") as f:
            f.write("let s='';process.stdin.on('data',d=>s+=d);process."
                    "stdin.on('end',()=>{const r=JSON.parse(s);console.log("
                    "JSON.stringify({ok:true,got:r.action,p:r.params}))})")
        L.set_cp(self.home, root)
        k = self.join(level="full")
        self.assertEqual(self.call(k, "cp.list")["data"]["planes"],
                         ["demo-cp"])
        r = self.call(k, "cp.run", plane="../demo-cp", action="x")
        self.assertFalse(r["ok"])
        if shutil.which("node"):
            r = self.call(k, "cp.run", plane="demo-cp", action="hi",
                          params={"a": 1})
            self.assertEqual(r["data"]["reply"],
                             {"ok": True, "got": "hi", "p": {"a": 1}})


class TestAsk(Base):
    def test_yes_and_no(self):
        k = self.join(level="ask")
        self.answer = True
        r = self.call(k, "exec", command=ECHO)
        self.assertEqual(r["data"]["stdout"].strip(), "hello")
        self.assertEqual(self.asked, [("bot", "exec", ECHO)])
        self.answer = False
        r = self.call(k, "exec", command=ECHO)
        self.assertEqual(r["state"], "denied")

    def test_answer_in_terminal(self):
        k = self.join(level="ask")
        r = self.call(k, "exec", wait=0, jid="job-00000001", command=ECHO)
        self.assertEqual(r["state"], "waiting")
        with contextlib.redirect_stderr(io.StringIO()):
            # an agent running this itself is not at a terminal
            with mock.patch.object(S.T, "interactive", lambda: False):
                self.assertEqual(L.main(["approve", "job-00000001"], None,
                                        self.home), 2)
        out = io.StringIO()
        with mock.patch.object(S.T, "interactive", lambda: True), \
                mock.patch("builtins.input", lambda *a: "y"), \
                contextlib.redirect_stdout(out):
            self.assertEqual(L.main(["approve", "bot/job-00000001"], None,
                                    self.home), 0)
        self.assertIn(ECHO, out.getvalue())
        r = R.call(k, "result", jid="job-00000001", wait=15)
        self.assertEqual(r["data"]["stdout"].strip(), "hello")

    def test_no_answer_is_no(self):
        k = self.join(level="ask")
        with mock.patch.object(D, "ASK_S", 0.5):
            r = self.call(k, "exec", command=ECHO)
        self.assertEqual(r["state"], "denied")

    def test_not_flooded(self):
        k = self.join(level="ask")
        for _ in range(3):
            self.assertEqual(self.call(k, "exec", wait=0, command=ECHO)
                             ["state"], "waiting")
        self.assertEqual(self.call(k, "exec", wait=0, command=ECHO)
                         ["state"], "refused")

    def test_question_shows_everything(self):
        """What will run is in the question, in full, and cannot hide
        behind control characters."""
        cmd = "echo ok\u202e" + "x" * 5000 + "; rm -rf y"
        self.assertEqual(V.summary("exec", {"command": cmd}), cmd)
        self.assertNotIn("\u202e", D.visible(cmd))
        self.assertIn("params", V.summary("cp.run", {
            "plane": "p", "action": "a", "params": {"to": "x"}}))
        self.assertIn("in D", V.summary("exec", {"command": "x",
                                                 "cwd": "D"}))

    def test_yes_after_revoke_runs_nothing(self):
        k = self.join(level="ask")
        flag = os.path.join(self.work, "ran")
        self.call(k, "exec", wait=0, jid="job-00000002",
                  command=f"echo x > '{flag}'")
        with S.edit(self.home) as st:
            del st["agents"]["bot"]
        S.Journal(self.home).move("bot", "job-00000002", "waiting",
                                  "approved")
        time.sleep(1)
        self.assertFalse(os.path.exists(flag))


class TestAttack(Base):
    def refused(self, r):
        self.assertFalse(r["ok"], r)

    def test_levels(self):
        k = self.join(level="look")
        for verb, params in (
                ("files.write", {"path": "x", "text": "x"}),
                ("files.mkdir", {"path": "x"}), ("exec", {"command": ECHO}),
                ("screen", {}), ("cp.list", {}),
                ("cp.run", {"plane": "p", "action": "a"}),
                ("pai.recall", {"query": "x"}), ("nope", {}), ("", {})):
            r = self.call(k, verb, **params)
            self.assertEqual(r["state"], "refused", verb)
        self.set(level="work")
        self.refused(self.call(k, "exec", command=ECHO))
        self.assertEqual(sorted(os.listdir(self.work)), ["a.txt"])

    def test_paths(self):
        k = self.join(level="work")
        self.write(".env", "KEY=1")
        self.write("id_rsa", "k")
        out = os.path.join(self.tmp, "outside.txt")
        bad = [out, "../outside.txt", "d/../../outside.txt",
               self.work + "/../outside.txt", "\\\\host\\share\\x",
               "//host/share/x", "\\\\?\\" + out, "~/x", ".env", "id_rsa",
               self.work + "x/y", os.path.join(self.home, "link",
                                               "link.json")]
        if WIN:
            bad += ["a.txt:s", ".env.", ".env ", ".ENV", "C:outside.txt",
                    "\\\\.\\C:\\x", "/\\host\\share"]
        else:
            os.symlink(self.tmp, os.path.join(self.work, "up"))
            os.symlink(out, os.path.join(self.work, "l"))
            bad += ["up/outside.txt", "l", "/etc/passwd"]
        for p in bad:
            self.refused(self.call(k, "files.read", path=p))
            self.refused(self.call(k, "files.write", path=p, text="x",
                                   overwrite=True))
        r = self.call(k, "files.search", text="private")
        self.assertEqual(r["data"]["hits"], [])
        r = self.call(k, "files.search", text="KEY=1")
        self.assertEqual(r["data"]["hits"], [])
        with open(out) as f:
            self.assertEqual(f.read(), "private")

    def test_folder_choice(self):
        user = os.path.expanduser("~")
        for bad in (user, os.path.dirname(user), os.path.abspath(os.sep),
                    self.home, self.tmp, LINK, "//host/share"):
            with self.assertRaises(S.LinkError, msg=bad):
                S.check_folder(self.home, bad)
        self.assertEqual(S.check_folder(self.home, self.work), self.work)

    def signed(self, k, body, ts=None, secret=None, name=None):
        ts = str(int(time.time())) if ts is None else ts
        name = name or k["name"]
        return self.post("/call", body, {
            "X-PAI-Agent": name, "X-PAI-Time": ts, "X-PAI-Sig": R.mac(
                secret or k["secret"], "call", name, ts,
                D.sha(body))})[0]

    def test_signature(self):
        k, other = self.join(level="full"), self.join("other", level="look")
        body = json.dumps({"id": "x" * 10, "verb": "info"}).encode()
        self.assertEqual(self.signed(k, body), 200)
        now = int(time.time())
        self.assertEqual(self.signed(k, body, secret="no"), 401)
        self.assertEqual(self.signed(k, body, str(now - 400)), 401)
        self.assertEqual(self.signed(k, body, str(now + 400)), 401)
        self.assertEqual(self.signed(k, body, "abc"), 401)
        self.assertEqual(self.signed(k, body, name="nobody"), 401)
        # one agent cannot speak as another
        self.assertEqual(self.signed(other, body, name="bot"), 401)
        # a changed body does not fit the signature
        ts = str(now)
        sig = R.mac(k["secret"], "call", "bot", ts, D.sha(body))
        self.assertEqual(self.post("/call", body.replace(
            b"info", b"exec"), {"X-PAI-Agent": "bot", "X-PAI-Time": ts,
                                "X-PAI-Sig": sig})[0], 401)
        self.assertEqual(self.post("/call", body)[0], 401)
        self.assertEqual(self.post("/call", b"x", {
            "Content-Length": "999999999"})[0], 413)

    def test_garbage(self):
        k = self.join(level="full")
        for body in (b"", b"[]", b"1", b"\xff", b'{"id":"x"}',
                     b'{"id":"12345678","verb":["exec"]}',
                     b'{"id":"12345678","verb":"exec","params":[1]}'):
            self.assertEqual(self.signed(k, body), 200)
        for body in (b"", b"[]", b"{}", b'{"name":1,"nonce":2,"proof":3}'):
            self.assertEqual(self.post("/pair", body)[0], 401)
        for params in ({"command": 1}, {}, {"command": "x", "timeout": -1},
                       {"command": "x", "timeout": True},
                       {"command": "x", "cwd": 5}):
            self.refused(self.call(k, "exec", **params))
        self.assertTrue(self.call(k, "info")["ok"])

    def test_same_id_runs_once(self):
        k = self.join(level="full")
        log = os.path.join(self.work, "log")
        cmd = f"echo x >> '{log}'"
        for _ in range(3):
            self.assertTrue(self.call(k, "exec", jid="once-0001",
                                      command=cmd)["ok"])
        with open(log, "rb") as f:
            self.assertEqual(f.read().count(b"\n"), 1)
        r = self.call(k, "exec", jid="once-0001", command=ECHO)
        self.assertEqual(r["state"], "refused")

    def test_invite_once(self):
        inv = self.invite()
        R.join(inv)
        with self.assertRaises(R.Problem):
            R.join(inv)
        late = self.invite("late")
        with S.edit(self.home) as st:
            st["invites"]["late"]["expires"] = time.time() - 1
        with self.assertRaises(R.Problem):
            R.join(late)
        with S.edit(self.home) as st:
            S.new_invite(st, "mine", "full", [], False, None)
        status, _ = self.post("/pair", json.dumps({
            "name": "mine", "nonce": "n" * 20, "proof": R.mac(
                "guess", "pair", "mine", "n" * 20)}))
        self.assertEqual(status, 401)
        # a wrong guess does not burn the invite, and the code is not kept
        st = S.load(self.home)
        self.assertIn("mine", st["invites"])
        self.assertNotIn("code", st["agents"]["bot"])

    def test_fake_computer(self):
        """The client does not believe an answer that is not signed."""
        k = self.join(level="look")
        k["secret"] = "0" * 64
        with S.edit(self.home) as st:
            real = st["agents"]["bot"]["secret"]
        with mock.patch.object(D.Hub, "check", lambda *a: (
                "bot", {"secret": real, "level": "look", "folders": []})):
            with self.assertRaisesRegex(R.Problem, "not signed"):
                self.call(k, "info")

    def test_off_and_revoke_stop_work(self):
        k = self.join(level="full")
        for stop in ("revoke", "level", "off"):
            jid = "job-" + stop + "-1"
            r = self.call(k, "exec", wait=0, jid=jid, command=SLEEP)
            self.assertEqual(r["state"], "running")
            t = time.monotonic()
            if stop == "revoke":
                L.revoke(self.home, "bot")
            elif stop == "level":
                self.set(level="look")
            else:
                L.off(self.home)
            j = S.Journal(self.home)
            self.wait(lambda: j.get("bot", jid)["state"] == "done")
            self.assertLess(time.monotonic() - t, 8)
            if stop != "off":
                self.assertIn("stopped by the person",
                              j.get("bot", jid)["result"])
            if stop == "revoke":
                with self.assertRaises(R.Problem):
                    self.call(k, "info")
                k = self.join(level="full")
            elif stop == "level":
                self.set(level="full", full_until=time.time() + 99)
        with self.assertRaises(R.Problem), \
                mock.patch.object(R.time, "sleep"):
            self.call(k, "info")

    def test_answers_are_not_left_behind(self):
        """A screenshot or an output must not stay on the disk once link
        is off or the agent is out."""
        k = self.join(level="full")
        word = b"m4rk3r"

        def on_disk():
            with open(os.path.join(self.home, "link", "journal.db"),
                      "rb") as f:
                return word in f.read()
        for stop in (lambda: L.revoke(self.home, "bot"),
                     lambda: L.off(self.home)):
            self.call(k, "exec", command="echo m4rk3r".replace(
                "3r", "3''r"))
            self.assertTrue(on_disk())
            stop()
            self.assertFalse(on_disk())
            if S.load(self.home)["enabled"]:
                k = self.join(level="full")

    def test_full_runs_out(self):
        k = self.join(level="full", hours=1)
        self.set(full_until=time.time() - 1)
        r = self.call(k, "exec", wait=0, command=ECHO)
        self.assertEqual(r["state"], "waiting")

    def test_agent_cannot_raise_itself(self):
        """`pai link level` from a command the agent runs: refused,
        because no person is at a terminal. Taking away still works."""
        self.join(level="look")
        with mock.patch.object(S.T, "interactive", lambda: False), \
                contextlib.redirect_stderr(io.StringIO()), \
                contextlib.redirect_stdout(io.StringIO()):
            for argv in (["level", "bot", "full"], ["memory", "bot", "on"],
                         ["folder", "bot", "add", self.work],
                         ["add", "x"], ["on"], ["setup"], ["cp", self.tmp],
                         ["autostart", "on"]):
                self.assertEqual(L.main(argv, None, self.home), 2, argv)
            st = S.load(self.home)
            self.assertEqual(st["agents"]["bot"]["level"], "look")
            self.assertNotIn("x", st["invites"])
            self.assertEqual(L.main(["revoke", "bot"], None, self.home), 0)
        self.assertEqual(S.load(self.home)["agents"], {})

    def test_crash_is_not_a_rerun(self):
        j = S.Journal(self.home)
        j.start("bot", "cut-00001", "s", "exec", "x", "running", {})
        j.recover()
        self.assertEqual(j.get("bot", "cut-00001")["state"], "interrupted")

    def test_only_this_computer(self):
        ip = socket.gethostbyname(socket.gethostname())
        if not ip.startswith("127."):
            with self.assertRaises(OSError):
                socket.create_connection((ip, self.port), 2).close()

    def test_dial_target(self):
        for bad in ("", "host", "-oProxyCommand=x@h", "a@-oX", "a@b c",
                    "a@b;c", "a@b:22x"):
            with self.assertRaises(S.LinkError, msg=bad):
                D.dial_argv(bad, 1)
        self.assertIn("-p", D.dial_argv("a@b.c:2222", 1))


class TestStart(unittest.TestCase):
    """The background server, as `pai link on` starts it."""

    def test_on_replace_off(self):
        home = tempfile.mkdtemp(prefix="pai-link-on-")
        self.addCleanup(shutil.rmtree, home, True)
        with S.edit(home) as st:
            st["port"] = free_port()
        self.assertFalse(L.running(S.load(home)))
        L.start(home, None, allow_admin=True)
        self.addCleanup(L.off, home)
        first = S.load(home)["run"]
        L.start(home, None, allow_admin=True)
        st = S.load(home)
        self.assertNotEqual(first, st["run"])
        self.assertTrue(L.running(st))
        L.off(home)
        self.assertIsNone(L.health(st["port"]))

    def test_failed_way_leaves_nothing_on(self):
        """Tailscale waits for the person to open a link: they see the
        link, and link is off again."""
        home = tempfile.mkdtemp(prefix="pai-link-ts-")
        self.addCleanup(shutil.rmtree, home, True)
        with S.edit(home) as st:
            st["port"] = free_port()
        self.addCleanup(L.off, home)
        real = L.run

        def waits(argv, timeout=60):
            return real([PY, "-uc", "import time; print('visit https://x'); "
                         "time.sleep(30)"], 2)
        with mock.patch.object(L, "tailnet_ip", lambda: "192.0.2.1"), \
                mock.patch.object(L, "tailscale", lambda: "tailscale"), \
                mock.patch.object(L, "run", waits), \
                self.assertRaisesRegex(S.LinkError, "visit https://x"):
            L.add(home, None, "bot", "look", [], False, None, "tailscale",
                  None, None, allow_admin=True)
        st = S.load(home)
        self.assertEqual((st["enabled"], st["invites"]), (False, {}))
        self.assertIsNone(L.health(st["port"]))

    def test_not_as_administrator(self):
        home = tempfile.mkdtemp(prefix="pai-link-adm-")
        self.addCleanup(shutil.rmtree, home, True)
        with mock.patch.object(L, "elevated", lambda: True), \
                self.assertRaisesRegex(S.LinkError, "administrator"):
            L.start(home, None)
        self.assertFalse(S.load(home)["enabled"])


class TestSetup(unittest.TestCase):
    """The questions a person answers, up to "Connected"."""

    def test_questions(self):
        home = tempfile.mkdtemp(prefix="pai-link-ask-")
        work = os.path.realpath(tempfile.mkdtemp(
            prefix="pai-link-test-", dir=os.path.expanduser("~")))
        vm = tempfile.mkdtemp(prefix="pai-link-vm-")
        for d in (home, work, vm):
            self.addCleanup(shutil.rmtree, d, True)
        with S.edit(home) as st:
            st["port"] = free_port()
        self.addCleanup(L.off, home)
        said, told = iter(["mybot", "2", work, "1"]), io.StringIO()

        def agent():
            """Runs the two lines it is given, once they are there."""
            end = time.monotonic() + 30
            while "Waiting for it" not in told.getvalue() and \
                    time.monotonic() < end:
                time.sleep(0.1)
            line = next(x for x in told.getvalue().splitlines()
                        if "join" in x)
            R.join(line.split()[-1])
        opened, real = [], subprocess.Popen

        def popen(argv, **kw):
            if argv[0] != "notepad.exe":
                return real(argv, **kw)
            with open(argv[1], encoding="ascii") as f:
                opened.append(f.read())
        t = threading.Thread(target=agent)
        with mock.patch.object(S.T, "interactive", lambda: True), \
                mock.patch("builtins.input", lambda *a: next(said)), \
                mock.patch.object(L, "tailnet_ip", lambda: "127.0.0.1"), \
                mock.patch.object(L, "tailscale_on",
                                  lambda h: "127.0.0.1"), \
                mock.patch.object(L.subprocess, "run") as clip, \
                mock.patch.object(L.subprocess, "Popen", popen), \
                mock.patch.object(R, "HOME", vm), \
                contextlib.redirect_stdout(told):
            t.start()
            self.assertEqual(L.main(["--allow-admin"], None, home), 0)
            t.join()
        self.assertEqual(clip.called, WIN)
        self.assertEqual(len(opened), int(WIN))
        for text in opened:
            self.assertIn("join PAI1.", text)
        self.assertIn("--proxy", told.getvalue())
        self.assertEqual([n for n in os.listdir(os.path.join(home, "link"))
                          if n.startswith("invite-")], [])
        self.assertIn("Connected: mybot", told.getvalue())
        a = S.load(home)["agents"]["mybot"]
        self.assertEqual((a["level"], a["folders"], a["memory"]),
                         ("work", [work], False))


def sshd():
    if WIN:
        return os.environ.get("PAI_LINK_SSHD") == "1"
    return next((p for p in ("/usr/sbin/sshd", "/usr/bin/sshd")
                 if os.path.isfile(p)), None) and shutil.which("ssh-keygen")


@unittest.skipUnless(sshd(), "no ssh server to spare here")
class TestSsh(Base):
    def setUp(self):
        super().setUp()
        self.ssh_port = 22
        self.keys = None
        if not WIN:
            self.spare_sshd()

    def spare_sshd(self):
        """An ssh server of our own, with its own keys and port."""
        self.ssh_port = free_port()
        d = os.path.join(self.tmp, "sshd")
        os.makedirs(d, 0o700)
        for n in ("host", "me"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "",
                            "-f", os.path.join(d, n)], check=True)
        self.keys = os.path.join(d, "authorized_keys")
        cfg = os.path.join(d, "config")
        with open(cfg, "w") as f:
            f.write(f"Port {self.ssh_port}\nListenAddress 127.0.0.1\n"
                    f"HostKey {d}/host\nAuthorizedKeysFile {self.keys}\n"
                    f"PidFile {d}/pid\nStrictModes no\nUsePAM no\n"
                    "PasswordAuthentication no\n")
        if os.geteuid() == 0:
            os.makedirs("/run/sshd", exist_ok=True)
        exe = shutil.which("sshd") or "/usr/sbin/sshd"
        p = subprocess.Popen([exe, "-D", "-e", "-f", cfg],
                             stderr=subprocess.DEVNULL)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.sshdir = d

        def up():
            with contextlib.suppress(OSError):
                socket.create_connection(("127.0.0.1", self.ssh_port),
                                         1).close()
                return True
        self.wait(up)

    def test_door(self):
        patch = contextlib.nullcontext() if WIN else mock.patch.object(
            L, "keys_file", lambda: self.keys)
        with patch:
            way = L.ssh_open(self.home, "bot", f"127.0.0.1:{self.ssh_port}")
            link = R.load(R.join(self.invite(level="full", way=way)))
            self.assertTrue(self.call(link, "info")["ok"])
            r = self.call(link, "exec", command=ECHO)
            self.assertEqual(r["data"]["stdout"].strip(), "hello")
            # the key itself: no shell, no command, no forwarding
            w = link["way"]
            base = ["ssh", "-i", w["key_file"], "-o", "BatchMode=yes", "-o",
                    "IdentitiesOnly=yes", "-o", "UserKnownHostsFile="
                    + w["hosts_file"], "-p", str(w["port"]),
                    f"{w['user']}@{w['host']}"]
            r = subprocess.run(base + ["echo", "GOT-A-SHELL"],
                               capture_output=True, timeout=30, input=b"\n")
            self.assertNotIn(b"GOT-A-SHELL", r.stdout)
            self.assertIn(b"bad request", r.stdout)
            r = subprocess.run(base[:1] + ["-W", f"127.0.0.1:{self.port}"]
                               + base[1:], capture_output=True, timeout=30,
                               input=b"GET /health HTTP/1.0\r\n\r\n")
            self.assertNotIn(b"pai_link", r.stdout)
            self.assertIsNone(L.revoke(self.home, "bot"))
            r = subprocess.run(base + ["x"], capture_output=True,
                               timeout=30, input=b"\n")
            self.assertEqual(r.stdout, b"")
            self.assertEqual(r.returncode, 255)

    @unittest.skipIf(WIN, "the outgoing side is the same everywhere")
    def test_dial(self):
        """This computer calls the agent's machine; the agent then finds
        PAI on its own 127.0.0.1. Both are this machine here, so the far
        end gets another port."""
        shutil.copyfile(os.path.join(self.sshdir, "me.pub"), self.keys)
        import getpass
        target = f"{getpass.getuser()}@127.0.0.1:{self.ssh_port}"
        far, real = free_port(), D.dial_argv

        def argv(t, port):
            a = real(t, port)
            i = a.index("-R") + 1
            a[i] = f"127.0.0.1:{far}:127.0.0.1:{port}"
            return a[:1] + ["-i", os.path.join(self.sshdir, "me"), "-o",
                            "StrictHostKeyChecking=no", "-o",
                            "UserKnownHostsFile=/dev/null"] + a[1:]
        with mock.patch.object(D, "dial_argv", argv):
            inv = self.invite(way={"via": "http",
                                   "url": f"http://127.0.0.1:{far}"})
            with S.edit(self.home) as st:
                st["invites"]["bot"]["agent"]["dial"] = target
            self.wait(lambda: L.health(far), 20)
            k = R.load(R.join(inv))
            self.assertTrue(self.call(k, "info")["ok"])
            self.assertEqual(S.load(self.home)["agents"]["bot"]["dial"],
                             target)
            L.revoke(self.home, "bot")
            self.wait(lambda: not L.health(far), 10)


if __name__ == "__main__":
    unittest.main()
