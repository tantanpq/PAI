#!/usr/bin/env python3
"""pai link: let an AI agent on another machine work on this computer, as
far as you allow. Off until you switch it on.

  pai link                      first time: a few questions; later: status
  pai link add NAME [options]   connect an agent; prints what to give it
      --level look|work|ask|full   (default ask)
      --folder DIR ...             folders it may use
      --memory                     it may read PAI memory
      --hours N                    how long full lasts (default 8)
      --via tailscale|dial|ssh     how it gets here (default tailscale)
      --to USER@HOST               dial: the agent's machine
      --host ADDRESS               ssh: this computer, as the agent sees it
  pai link level NAME look|work|ask|full [--hours N]
  pai link folder NAME add|remove DIR
  pai link memory NAME on|off
  pai link revoke NAME          that agent is out, at once
  pai link off | on             everything stops, at once | starts
  pai link pending              what waits for your yes
  pai link approve ID | deny ID
  pai link log [N]              what was asked and done
  pai link cp DIR               use the pai-cp in this folder
  pai link autostart on|off     start with Windows (off by default)
  pai link client FILE          save the agent's half, one file
  pai link clean                off, and take away everything link set up

Levels:  1 look  see and read files in the folders you choose
         2 work  look + write files there
         3 ask   work + commands, screenshots, pai-cp: each one asks you
         4 full  all of it without asking; ends by itself

Giving more needs you at a terminal; an agent cannot do it for itself.
Taking away never does."""
import argparse
import base64
import contextlib
import http.client
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import link_server as D  # noqa: E402
import link_store as S  # noqa: E402

WIN = os.name == "nt"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "PAI-Link"
MARK = "pai-link:"
VIAS = ("tailscale", "dial", "ssh")


def need_person(what):
    if not S.T.interactive():
        raise S.LinkError(f"{what} needs the person: run it yourself in a "
                          "terminal")


def elevated():
    if WIN:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    return os.geteuid() == 0


def quiet():
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if WIN else {}


def run(argv, timeout=60):
    """(exit code, output); a missing program is just a failure."""
    try:
        r = subprocess.run(argv, capture_output=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, **quiet())
    except subprocess.TimeoutExpired as e:
        # what it said while waiting is often the way out (a link to open)
        said = (e.stdout or b"") + (e.stderr or b"")
        return 1, said.decode("utf-8", "replace") or str(e)
    except OSError as e:
        return 1, str(e)
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")


# ------------------------------------------------------------ server

def health(port):
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            c.request("GET", "/health")
            return json.loads(c.getresponse().read())
        finally:
            c.close()
    except (OSError, ValueError, http.client.HTTPException):
        return None


def running(st):
    h = health(st["port"])
    return bool(h and st["run"] and h.get("run") == st["run"])


def serve_argv(home, config):
    exe = sys.executable
    if WIN:                        # no window
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        exe = w if os.path.isfile(w) else exe
    return [exe, os.path.join(HERE, "link.py"), "serve", "--home", home] + (
        ["--config", config] if config else [])


def start(home, config, allow_admin=False):
    """Switch on, in the background. Replaces a server that is running,
    so it is also the way to move to a new version."""
    if elevated() and not allow_admin:
        raise S.LinkError("this terminal has administrator rights, and the "
                          "agent would get them too. Use a normal terminal "
                          "(or --allow-admin if you mean it)")
    with S.edit(home) as st:
        st["enabled"], st["run"] = True, secrets.token_hex(8)
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW
          | subprocess.CREATE_NEW_PROCESS_GROUP} if WIN else \
        {"start_new_session": True}
    with open(os.path.join(S.link_dir(home), "server.log"), "w") as log:
        subprocess.Popen(serve_argv(home, config), cwd=home, stdout=log,
                         stderr=log, stdin=subprocess.DEVNULL, **kw)
    for _ in range(100):
        if running(st):
            return
        time.sleep(0.15)
    with S.edit(home) as st:
        st["enabled"] = False
    raise S.LinkError(f"PAI link did not start. Is port {st['port']} in "
                      "use? See " + log.name)


def ensure_on(home, config, allow_admin):
    st = S.load(home)
    if not (st["enabled"] and running(st)):
        start(home, config, allow_admin)


# ------------------------------------------------------------ tailscale

def tailscale():
    exe = shutil.which("tailscale")
    for d in (os.environ.get("ProgramFiles"),) if WIN else (
            "/Applications/Tailscale.app/Contents/MacOS",):
        p = os.path.join(d or "", "Tailscale", "tailscale.exe") if WIN \
            else os.path.join(d, "Tailscale")
        if not exe and os.path.isfile(p):
            exe = p
    return exe


def tailnet_ip():
    exe = tailscale()
    code, out = run([exe, "ip", "-4"], 10) if exe else (1, "")
    ip = out.strip().splitlines()[0].strip() if code == 0 and out.strip() \
        else ""
    return ip if ip.startswith("100.") else None


def tailscale_on(home):
    """Tailscale passes the port on to 127.0.0.1, inside the person's own
    private network only (never `funnel`), so PAI itself never listens on
    a network and Windows Firewall needs no change."""
    ip, port = tailnet_ip(), S.load(home)["port"]
    if not ip:
        raise S.LinkError("Tailscale is not running here. Install it from "
                          "https://tailscale.com/download on this computer "
                          "and on the agent's, or use --via dial")
    code, out = run([tailscale(), "serve", "--bg", f"--tcp={port}",
                     f"tcp://127.0.0.1:{port}"], 30)
    if code:
        raise S.LinkError("tailscale serve: " + out.strip()[-400:])
    with S.edit(home) as st:
        st["tailscale"] = True
    return ip


def tailscale_off(home):
    st = S.load(home)
    if st.get("tailscale"):
        code, out = run([tailscale() or "tailscale", "serve",
                         f"--tcp={st['port']}", "off"], 30)
        if code:
            return "tailscale serve is still set: " + out.strip()[-200:]
        with S.edit(home) as st:
            st.pop("tailscale", None)
    return None


# ------------------------------------------------------------ dial

def dial_check(target):
    """Can this computer log in there by itself?"""
    argv = [a for a in D.dial_argv(target, 1)]
    del argv[argv.index("-N"):argv.index("-N") + 3]
    code, out = run(argv + ["exit"], 30)
    if code:
        host, _, p = target.partition(":")
        raise S.LinkError(
            "this computer cannot log in to that machine by itself yet:\n  "
            + out.strip()[-300:] + "\nIn a terminal here, once:\n"
            "  1. ssh-keygen -t ed25519      (only if you have no key)\n"
            "  2. add the .pub line it made to ~/.ssh/authorized_keys on "
            "that machine\n"
            f"  3. ssh {('-p ' + p + ' ') if p else ''}{host}      and "
            "accept its fingerprint")


# ------------------------------------------------------------ ssh

def short(path):
    """The 8.3 name on Windows, so a user name with spaces or accents
    survives sshd and cmd."""
    if not WIN:
        return path
    import ctypes
    b = ctypes.create_unicode_buffer(1024)
    n = ctypes.windll.kernel32.GetShortPathNameW(path, b, 1024)
    return b.value if 0 < n < 1024 else path


def door_line(name, public, port):
    """A key that can start the relay and nothing else."""
    cmd = " ".join(f'\\"{p}\\"' if " " in p else p for p in (
        short(sys.executable), short(os.path.join(HERE, "link.py"))))
    kind, blob = public.split()[:2]
    return f'restrict,command="{cmd} door {port}" {kind} {blob} {MARK}{name}'


def is_admin_account():
    """Windows keeps the keys of administrators in another file, also
    when this terminal has no administrator rights."""
    return WIN and "S-1-5-32-544" in run(["whoami", "/groups"])[1]


def keys_file():
    if is_admin_account():
        return os.path.join(os.environ["ProgramData"], "ssh",
                            "administrators_authorized_keys")
    return os.path.join(os.path.expanduser("~"), ".ssh", "authorized_keys")


def edit_keys(path, name, line=None):
    """Drop this agent's line, add the new one, leave the rest alone."""
    old = ""
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            old = f.read()
    keep = [x for x in old.splitlines()
            if not x.rstrip().endswith(" " + MARK + name)]
    new = "\n".join(keep + ([line] if line else []))
    new += "\n" if new else ""
    if new == old:
        return False
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o700, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)
    if not WIN:
        os.chmod(path, 0o600)
    return True


def windows_door(args):
    """The one step that needs administrator rights: Windows shows its
    own question. Returns what the script reported."""
    d = tempfile.mkdtemp(prefix="pai-door-")
    out = os.path.join(d, "out.txt")
    try:
        ps = os.path.join(os.environ["SystemRoot"], "System32",
                          "WindowsPowerShell", "v1.0", "powershell.exe")
        argv = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                os.path.join(HERE, "ssh_door.ps1"), "-Out", out] + args
        if elevated():
            run([ps] + argv, 900)
        else:
            q = " ".join('"' + a + '"' for a in argv).replace("'", "''")
            run([ps, "-NoProfile", "-Command", "Start-Process -Verb RunAs "
                 f"-Wait -WindowStyle Hidden '{ps}' -ArgumentList '{q}'"],
                900)
        if not os.path.isfile(out):
            raise S.LinkError("not done: Windows did not get your yes")
        with open(out, encoding="utf-8-sig") as f:
            text = f.read().strip()
        if not text.startswith("ok"):
            raise S.LinkError(text)
        return text
    finally:
        shutil.rmtree(d, ignore_errors=True)


def ssh_open(home, name, host):
    """A new key for this agent; its private half goes into the invite.
    Alone it opens nothing: the relay still wants the signature."""
    port, ssh_port = S.load(home)["port"], 22
    if ":" in host:
        host, _, p = host.partition(":")
        ssh_port = int(p) if p.isdigit() else 0
    if not D.TARGET_RE.fullmatch(f"x@{host}:{ssh_port}") or not ssh_port:
        raise S.LinkError("--host must look like 192.168.1.20 or name:22")
    d = tempfile.mkdtemp(prefix="pai-key-")
    try:
        k = os.path.join(d, "key")
        code, out = run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "",
                         "-C", MARK + name, "-f", k])
        if code:
            raise S.LinkError("ssh-keygen: " + out.strip()[-300:])
        with open(k, encoding="utf-8") as f:
            key = f.read()
        with open(k + ".pub", encoding="utf-8") as f:
            line = door_line(name, f.read(), port)
        if WIN:
            windows_door(["-Add", name, "-Keys", keys_file(), "-Line64",
                          base64.b64encode(line.encode()).decode()])
        else:
            edit_keys(keys_file(), name, line)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    with S.edit(home) as st:
        st["ssh"] = sorted(set(st.get("ssh", [])) | {name})
    code, out = run(["ssh-keyscan", "-t", "ed25519", "-p", str(ssh_port),
                     "127.0.0.1"], 20)
    host_key = [x.split(None, 1)[1] for x in out.splitlines()
                if x.startswith(("127.0.0.1 ", "[127.0.0.1]"))
                and " ssh-ed25519 " in x]
    if not host_key:
        ssh_close(home, name)
        raise S.LinkError("this computer's ssh server does not answer" + (
            "" if WIN else ". Switch it on first (macOS: Settings, General, "
            "Sharing, Remote Login)"))
    seen = host if ssh_port == 22 else f"[{host}]:{ssh_port}"
    user = os.environ.get("USERNAME") if WIN else None
    if not user:
        import getpass
        user = getpass.getuser()
    return {"via": "ssh", "user": user, "host": host, "port": ssh_port,
            "key": key, "host_key": f"{seen} {host_key[0].strip()}"}


def ssh_close(home, name):
    """None, or what is left to do. The key alone is harmless by now."""
    if name not in S.load(home).get("ssh", []):
        return None
    try:
        if is_admin_account():
            windows_door(["-Remove", name, "-Keys", keys_file()])
        else:
            edit_keys(keys_file(), name)
    except (S.LinkError, OSError) as e:
        return f"its ssh key line is still in {keys_file()}: {e}"
    with S.edit(home) as st:
        st["ssh"] = [x for x in st.get("ssh", []) if x != name]
    return None


# ------------------------------------------------------------ add

def add(home, config, name, level, folders, memory, hours, via, to, host,
        allow_admin=False):
    """An invite and the text to hand to the agent."""
    name, level = S.agent_name(name), S.check_level(level)
    folders = [S.check_folder(home, f) for f in folders]
    if name in S.load(home)["agents"]:
        raise S.LinkError(f"{name} is connected already; pai link revoke "
                          f"{name} first, or pick another name")
    if via == "dial":
        dial_check(to)
    was_on = S.load(home)["enabled"]
    ensure_on(home, config, allow_admin)
    port = S.load(home)["port"]
    try:
        if via == "tailscale":
            way = {"via": "http",
                   "url": f"http://{tailscale_on(home)}:{port}"}
        elif via == "dial":
            way = {"via": "http", "url": f"http://127.0.0.1:{port}"}
        else:
            way = ssh_open(home, name, host or tailnet_ip() or "")
    except S.LinkError:
        if not was_on:             # nothing came of it: as it was before
            off(home)
        raise
    with S.edit(home) as st:
        code = S.new_invite(st, name, level, folders, memory, hours)
        if via == "dial":
            st["invites"][name]["agent"]["dial"] = to
    pc = "".join(c for c in platform.node() if c.isalnum() or c in "-_")
    inv = "PAI1." + base64.urlsafe_b64encode(json.dumps(
        {"name": name, "code": code, "pc": pc or "pc", "way": way},
        separators=(",", ":")).encode()).decode().rstrip("=")
    client = os.path.join(S.link_dir(home), "pai_remote.py")
    shutil.copyfile(os.path.join(HERE, "pai_remote.py"), client)
    if way["via"] == "http":
        get = f"curl -fsS {way['url']}/pai_remote.py -o pai_remote.py"
    else:
        get = "# save the attached file as pai_remote.py"
    proxy = "" if via != "tailscale" else (
        "\nNo answer, and your Tailscale runs without root? Add "
        "-x http://localhost:1055\nto curl and --proxy "
        "http://localhost:1055 to join. Later commands remember it.\n")
    text = (
        "You can now work on my computer through PAI link. On your own "
        "machine, run:\n\n"
        f"{get}\npython3 pai_remote.py join {inv}\n{proxy}\n"
        "The invite works once, within 15 minutes. Then:\n"
        "python3 pai_remote.py info      what you may do\n"
        "python3 pai_remote.py --help    all commands\n"
        "If a command says it waits for me, do not send it again.\n")
    return {"name": name, "invite": inv, "text": text,
            "attach": None if way["via"] == "http" else client}


def note_path(home, name):
    return os.path.join(home, "link", f"invite-{name}.txt")


def drop_note(home, name):
    with contextlib.suppress(OSError):
        os.unlink(note_path(home, name))


def handover(home, r):
    note = note_path(home, r["name"])
    try:
        return _handover(home, r, note)
    finally:
        drop_note(home, r["name"])     # it holds the one-time key


def _handover(home, r, note):
    print("\n----- give this to the agent -----\n")
    print(r["text"], end="")
    print("----------------------------------")
    if WIN:
        try:
            ok = subprocess.run(["clip"], input=r["text"].encode("ascii"),
                                **quiet()).returncode == 0
        except OSError:
            ok = False
        with contextlib.suppress(OSError):
            with open(note, "w", encoding="ascii") as f:
                f.write(r["text"])
            subprocess.Popen(["notepad.exe", note])
        print("Copy all of it (it is also open in Notepad) into the "
              "agent's chat." + (" It is on your clipboard already."
                                 if ok else ""))
    if r["attach"]:
        print(f"Attach this file too: {r['attach']}")
    print("The text holds a one-time key. Send it to that agent only.\n"
          "Waiting for it to connect (Ctrl+C: stop waiting, the invite "
          "stays valid) ...")
    try:
        while True:
            st = S.load(home)
            if r["name"] in st["agents"]:
                print(f"Connected: {r['name']}")
                return 0
            i = st["invites"].get(r["name"])
            if not i or i["expires"] < time.time():
                print("The invite ran out. Make a new one: pai link add "
                      + r["name"])
                return 1
            time.sleep(0.5)
    except KeyboardInterrupt:
        print()
        return 0


# ------------------------------------------------------------ questions

def vietnamese():
    if WIN:
        import ctypes
        return ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3ff \
            == 0x2a
    return (os.environ.get("LC_ALL") or os.environ.get("LANG")
            or "").startswith("vi")


def setup(home, config, allow_admin, vi=None):
    vi = vietnamese() if vi is None else vi

    def say(v, e):
        print(v if vi else e)

    def ask(v, e, default=""):
        a = input((v if vi else e) + (f" [{default}]" if default else "")
                  + ": ").strip()
        return a or default
    say("Nối một AI agent vào máy này. Bạn chọn nó được làm tới đâu.",
        "Connect an AI agent to this computer. You choose how far it goes.")
    name = S.agent_name(ask("Tên agent (chữ thường, không dấu)",
                            "Agent's name (a-z, 0-9)", "agent"))
    say("  1  look (chỉ xem): đọc tệp trong thư mục bạn chọn\n"
        "  2  work (làm): như 1, thêm ghi tệp trong đó\n"
        "  3  ask (hỏi): như 2, thêm chạy lệnh, chụp màn hình, pai-cp; "
        "mỗi lần đều hỏi bạn\n"
        "  4  full (toàn quyền): không hỏi, tự hết sau 8 giờ",
        "  1  look: read files in the folder you choose\n"
        "  2  work: 1 + write files there\n"
        "  3  ask:  2 + commands, screenshots, pai-cp; each one asks you\n"
        "  4  full: no questions; ends by itself after 8 hours")
    level = S.check_level(ask("Mức", "Level", "3"))
    folder = os.path.expanduser(ask(
        "Thư mục cho agent", "Folder for the agent",
        os.path.join(os.path.expanduser("~"), "PAI-Shared")))
    os.makedirs(folder, exist_ok=True)
    if level in ("ask", "full") and not S.load(home).get("pai_cp"):
        cp = ask("Thư mục pai-cp nếu có (Enter để bỏ qua)",
                 "Folder of pai-cp, if you have it (Enter to skip)")
        if cp:
            set_cp(home, cp)
    ts = tailnet_ip()
    say("Agent tới máy này bằng đường nào?\n"
        "  1  Tailscale (cả hai máy cùng mạng Tailscale)"
        + ("" if ts else "  - máy này chưa bật")
        + "\n  2  máy này tự gọi SSH sang máy của agent\n"
        "  3  agent vào SSH của máy này (Windows hỏi quyền quản trị 1 lần)",
        "How does the agent get here?\n"
        "  1  Tailscale (both machines in your Tailscale network)"
        + ("" if ts else "  - not running here")
        + "\n  2  this computer calls the agent's machine over ssh\n"
        "  3  the agent uses this computer's ssh server (Windows asks for "
        "administrator rights once)")
    n = ask("Đường", "Way", "1" if ts else "2")
    if n not in ("1", "2", "3"):
        raise S.LinkError("1, 2 or 3")
    via, to, host = VIAS[int(n) - 1], None, None
    if via == "dial":
        to = ask("Máy của agent (user@host)", "The agent's machine "
                 "(user@host)")
    elif via == "ssh":
        host = ask("Địa chỉ máy này mà agent thấy được",
                   "This computer's address, as the agent sees it", ts or "")
    return handover(home, add(home, config, name, level, [folder], False,
                              None, via, to, host, allow_admin))


# ------------------------------------------------------------ the rest

def set_cp(home, folder):
    p = os.path.realpath(os.path.expanduser(folder))
    if not os.path.isdir(os.path.join(p, "core")):
        raise S.LinkError(f"no pai-cp in {p} (it has a folder named core)")
    with S.edit(home) as st:
        st["pai_cp"] = p
    return p


def autostart(home, config, on):
    if not WIN:
        raise S.LinkError("autostart is for Windows. Elsewhere add this to "
                          "your login items: " + " ".join(
                              serve_argv(home, config)))
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ,
                              subprocess.list2cmdline(
                                  serve_argv(home, config)))
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


def off(home):
    with S.edit(home) as st:
        st["enabled"], st["invites"] = False, {}
    for _ in range(40):
        h = health(st["port"])
        if not h or h.get("run") != st["run"]:
            break
        time.sleep(0.15)
    S.Journal(home).forget()
    for n in os.listdir(S.link_dir(home)):
        if n.startswith("invite-") and n.endswith(".txt"):
            drop_note(home, n[7:-4])


def revoke(home, name):
    with S.edit(home) as st:
        found = [st[k].pop(name, None) for k in ("agents", "invites")]
    S.Journal(home).forget(name)
    left = ssh_close(home, name)
    if not any(found) and not left:
        raise S.LinkError(f"no agent named {name}")
    return left


def clean(home, config):
    """For uninstall: nothing of link stays outside $PAI_HOME."""
    off(home)
    left = [tailscale_off(home)]
    if WIN:
        autostart(home, config, False)
    for name in S.load(home).get("ssh", []):
        left.append(ssh_close(home, name))
    with S.edit(home) as st:
        st["agents"] = {}
    return [x for x in left if x]


def status(home):
    st = S.load(home)
    up = st["enabled"] and running(st)
    print("PAI link: " + ("on" if st["enabled"] and up else
                          "on, but not running (pai link on)"
                          if st["enabled"] else "off"))
    for n, a in sorted(st["agents"].items()):
        level = S.level_now(a)
        until = time.strftime(" until %d %b %H:%M", time.localtime(
            a["full_until"])) if level == "full" else ""
        print(f"  {n}: level {S.level_name(level)}{until}; memory "
              f"{'yes' if a.get('memory') else 'no'}; folders: "
              + (", ".join(a["folders"]) or "none"))
    for n, i in sorted(st["invites"].items()):
        left = int(i["expires"] - time.time()) // 60
        if left >= 0:
            print(f"  {n}: invited, {left + 1} min left")
    if st.get("pai_cp"):
        print("  pai-cp: " + st["pai_cp"])
    n = len(S.Journal(home).waiting()) if up else 0
    if n:
        print(f"  {n} waiting for your yes: pai link pending")
    return 0


def find_waiting(home, ref):
    agent, _, jid = ref.rpartition("/")
    rows = [r for r in S.Journal(home).waiting()
            if r["id"] == jid and agent in ("", r["agent"])]
    if len(rows) != 1:
        raise S.LinkError("nothing waits under that ID" if not rows else
                          "several agents use that ID; write NAME/ID")
    return rows[0]


def show(row):
    print(f"{row['agent']}/{row['id']}  {row['verb']}")
    print("  " + D.visible(row["summary"]).replace("\n", "\n  "))


def parser():
    ap = argparse.ArgumentParser(
        prog="pai link", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--allow-admin", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    for n in ("setup", "status", "on", "off", "pending", "clean"):
        sub.add_parser(n).add_argument("--allow-admin", action="store_true",
                                       default=argparse.SUPPRESS)
    p = sub.add_parser("add")
    p.add_argument("--allow-admin", action="store_true",
                   default=argparse.SUPPRESS)
    p.add_argument("name")
    p.add_argument("--level", default="ask")
    p.add_argument("--folder", nargs="+", default=[], action="extend")
    p.add_argument("--memory", action="store_true")
    p.add_argument("--hours", type=float)
    p.add_argument("--via", choices=VIAS, default="tailscale")
    p.add_argument("--to")
    p.add_argument("--host")
    p = sub.add_parser("level")
    p.add_argument("name")
    p.add_argument("level")
    p.add_argument("--hours", type=float)
    p = sub.add_parser("folder")
    p.add_argument("name")
    p.add_argument("do", choices=("add", "remove"))
    p.add_argument("folder")
    p = sub.add_parser("memory")
    p.add_argument("name")
    p.add_argument("do", choices=("on", "off"))
    for n in ("revoke", "approve", "deny", "cp", "client"):
        sub.add_parser(n).add_argument("what")
    sub.add_parser("log").add_argument("n", type=int, nargs="?", default=30)
    sub.add_parser("autostart").add_argument("do", choices=("on", "off"))
    p = sub.add_parser("serve")
    p.add_argument("--home", required=True)
    p.add_argument("--config")
    sub.add_parser("door").add_argument("port", type=int)
    return ap


def main(argv, config=None, home=None):
    a = parser().parse_args(argv)
    if a.cmd == "door":
        return D.door(a.port)
    if a.cmd == "serve":
        D.serve(a.home, a.config, S.load(a.home)["run"])
        return 0
    try:
        return act(a, config, home)
    except (S.LinkError, OSError) as e:
        print(f"pai link: {e}", file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        print()
        return 1


def agent_edit(home, name, change):
    with S.edit(home) as st:
        if name not in st["agents"]:
            raise S.LinkError(f"no agent named {name}")
        change(st["agents"][name])


def act(a, config, home):
    cmd = a.cmd or ("status" if S.load(home)["agents"]
                    or not S.T.interactive() else "setup")
    if cmd == "status":
        return status(home)
    if cmd == "setup":
        need_person("connecting an agent")
        return setup(home, config, a.allow_admin)
    if cmd == "add":
        need_person("connecting an agent")
        if a.via == "dial" and not a.to:
            raise S.LinkError("--via dial needs --to USER@HOST")
        return handover(home, add(
            home, config, a.name, a.level, a.folder, a.memory, a.hours,
            a.via, a.to, a.host, a.allow_admin))
    if cmd == "on":
        need_person("switching on")
        start(home, config, a.allow_admin)
        return status(home)
    if cmd == "off":
        off(home)
        print("PAI link is off. Nobody can reach this computer through it.")
        return 0
    if cmd == "clean":
        left = clean(home, config)
        print("\n".join(left) or "PAI link is off and removed.")
        return 1 if left else 0
    if cmd == "level":
        level = S.check_level(a.level)
        old = S.load(home)["agents"].get(a.name)
        if old and S.LEVELS.index(level) >= S.LEVELS.index(S.level_now(old)):
            need_person("giving an agent more")
        agent_edit(home, a.name, lambda x: S.set_level(x, level, a.hours))
        return status(home)
    if cmd == "folder":
        if a.do == "add":
            need_person("opening a folder")
            p = S.check_folder(home, a.folder)
            agent_edit(home, a.name, lambda x: x.update(
                folders=sorted(set(x["folders"]) | {p})))
        else:
            n = S.norm(os.path.expanduser(a.folder))
            agent_edit(home, a.name, lambda x: x.update(
                folders=[f for f in x["folders"] if S.norm(f) != n]))
        return status(home)
    if cmd == "memory":
        if a.do == "on":
            need_person("opening PAI memory")
        agent_edit(home, a.name, lambda x: x.update(memory=a.do == "on"))
        return status(home)
    if cmd == "revoke":
        left = revoke(home, a.what)
        print(f"{a.what} is out." + (f" Left over: {left}" if left else ""))
        return 0
    if cmd == "pending":
        rows = S.Journal(home).waiting()
        for r in rows:
            show(r)
        print(f"{len(rows)} waiting. pai link approve ID | deny ID")
        return 0
    if cmd in ("approve", "deny"):
        row = find_waiting(home, a.what)
        if cmd == "approve":
            need_person("saying yes")
            show(row)
            if input("Allow this once? [y/N]: ").strip().lower() not in (
                    "y", "yes", "c", "co", "có"):
                return 1
        ok = S.Journal(home).move(row["agent"], row["id"], "waiting",
                                  "approved" if cmd == "approve"
                                  else "denied")
        print("done" if ok else "too late: it is no longer waiting")
        return 0 if ok else 1
    if cmd == "log":
        rows = S.Journal(home).tail(a.n)
        if not rows:
            print("nothing yet")
        for r in rows:
            text = D.visible(r["summary"]).replace("\n", " | ")
            print(time.strftime("%d %b %H:%M:%S", time.localtime(
                r["created"])), r["agent"], r["state"], r["verb"],
                text[:160])
        return 0
    if cmd == "cp":
        need_person("connecting pai-cp")
        print("pai-cp: " + set_cp(home, a.what))
        return 0
    if cmd == "autostart":
        if a.do == "on":
            need_person("autostart")
        autostart(home, config, a.do == "on")
        print("autostart " + a.do)
        return 0
    if cmd == "client":
        shutil.copyfile(os.path.join(HERE, "pai_remote.py"), a.what)
        print("saved " + a.what)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
