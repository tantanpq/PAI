#!/usr/bin/env python3
"""Update an installed PAI from a release zip, with rollback (L1).

  pai update check PAI-x.y.z.zip           verify only, change nothing
  pai update apply PAI-x.y.z.zip [--allow-unsigned] [--allow-same]
  pai update rollback                      go back to the previous app

A release zip is what `installer/build.py` makes: PAI/app/..., VERSION,
MANIFEST.json (sha256 of every file) and, for a signed release,
MANIFEST.json.sig. `apply` does, in order:

  1. refuse a zip with unsafe paths, a file whose sha256 differs from
     MANIFEST.json, or a capsule schema whose major version differs from
     the one installed (your data would not be readable);
  2. check the signature with `ssh-keygen -Y verify` (ships with Windows
     10+) against the release_signers file of the version ALREADY
     installed, never the one inside the new zip. Unsigned or unverifiable
     zips are refused unless --allow-unsigned;
  3. run `pai doctor` on the current app, swap in the new app (the current
     one is kept as app.prev), run `pai doctor` again;
  4. if the new app has a FAIL the old one did not have, put the old app
     back by itself and keep the new one as app.failed-<time>.

Your data ($PAI_HOME) is never touched. Nothing here downloads: you give
it a zip you got (for now from the tester kit folder)."""
import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
NAMESPACE = "pai-release"
IDENTITY = "pai-release"
SIGNERS = "release_signers"


class UpdateError(ValueError):
    pass


def _ts():
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%d%H%M%S")


def install_root(explicit=None):
    root = explicit or os.environ.get("PAI_INSTALL_ROOT")
    if not root:
        # running from <root>/app/packages/capsule ?
        cand = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
        if os.path.isfile(os.path.join(cand, "app", "pai.py")):
            root = cand
    if not root or not os.path.isdir(os.path.join(root, "app")):
        raise UpdateError("no installed PAI found (set PAI_INSTALL_ROOT)")
    return os.path.abspath(root)


def _vtuple(v):
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", v or "")
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def _installed(root):
    out = {"version": "0.0.0", "capsule_schema": None, "modules": {}}
    p = os.path.join(root, "VERSION")
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as f:
            out["version"] = f.read().strip()
    p = os.path.join(root, "MANIFEST.json")
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as f:
            man = json.load(f)
        out["capsule_schema"] = man.get("capsule_schema")
        out["modules"] = man.get("modules") or {}
    if not out["capsule_schema"]:
        sys.path.insert(0, HERE)
        import capsule
        out["capsule_schema"] = capsule.SCHEMA_VERSION
    return out


def _read_zip(path):
    """{arcname without the PAI/ prefix: bytes}, refusing unsafe names."""
    files = {}
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            n = info.filename
            if info.is_dir():
                continue
            if n.startswith("/") or "\\" in n or ".." in n.split("/") or \
                    not n.startswith("PAI/"):
                raise UpdateError(f"unsafe path in zip: {n!r}")
            files[n[4:]] = z.read(info)
    if "MANIFEST.json" not in files or "VERSION" not in files:
        raise UpdateError("not a PAI release zip (no MANIFEST.json/VERSION)")
    return files


def verify_signature(manifest_bytes, sig_bytes, signers_path):
    """'VERIFIED' | 'UNSIGNED' | 'NO_SIGNERS' | 'NO_TOOL' | 'INVALID'"""
    if sig_bytes is None:
        return "UNSIGNED"
    if not signers_path or not os.path.isfile(signers_path):
        return "NO_SIGNERS"
    tool = shutil.which("ssh-keygen")
    if not tool:
        return "NO_TOOL"
    with tempfile.TemporaryDirectory() as d:
        sig = os.path.join(d, "MANIFEST.json.sig")
        with open(sig, "wb") as f:
            f.write(sig_bytes)
        r = subprocess.run([tool, "-Y", "verify", "-f", signers_path,
                            "-I", IDENTITY, "-n", NAMESPACE, "-s", sig],
                           input=manifest_bytes, capture_output=True)
    return "VERIFIED" if r.returncode == 0 else "INVALID"


def check(zip_path, root=None):
    files = _read_zip(zip_path)
    man = json.loads(files["MANIFEST.json"].decode("utf-8"))
    bad, listed = [], set()
    for f in man.get("files", []):
        listed.add(f["path"])
        data = files.get(f["path"])
        if data is None or hashlib.sha256(data).hexdigest() != f["sha256"]:
            bad.append(f["path"])
    extra = sorted(set(files) - listed - {"MANIFEST.json",
                                          "MANIFEST.json.sig"})
    new_v = files["VERSION"].decode("utf-8").strip()
    res = {"zip": zip_path, "version": new_v,
           "channel": man.get("channel", "stable"),
           "capsule_schema": man.get("capsule_schema"),
           "hash_mismatch": bad, "unlisted": extra}
    res["installed"] = None
    signers = None
    if root:
        inst = _installed(root)
        res["installed"] = inst["version"]
        new_m = man.get("modules") or {}     # absent in releases before it
        res["modules_changed"] = {
            m: f"{inst['modules'].get(m, 'new')} -> {new_m.get(m, 'removed')}"
            for m in sorted(set(new_m) | set(inst["modules"]))
            if new_m.get(m) != inst["modules"].get(m)}
        signers = os.path.join(root, "app", SIGNERS)
        new_major = (res["capsule_schema"] or "1").split(".")[0]
        old_major = str(inst["capsule_schema"]).split(".")[0]
        res["capsule_compatible"] = new_major == old_major
        res["newer"] = _vtuple(new_v) > _vtuple(inst["version"])
    res["signature"] = verify_signature(files["MANIFEST.json"],
                                        files.get("MANIFEST.json.sig"),
                                        signers)
    res["ok"] = not bad and not extra and res.get("capsule_compatible",
                                                  True)
    return res, files


def _doctor_fails(app_dir):
    """Names of FAIL checks from `pai doctor` run with that app."""
    env = dict(os.environ)
    env["PAI_INSTALL_ROOT"] = os.path.dirname(app_dir)
    r = subprocess.run([sys.executable, os.path.join(app_dir, "pai.py"),
                        "doctor"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env,
                       timeout=300)
    fails = set(re.findall(r"^\[FAIL\] ([^:]+):", r.stdout, re.M))
    if r.returncode not in (0, 1):
        fails.add(f"exit {r.returncode}")
    return fails


def apply(zip_path, root=None, allow_unsigned=False, allow_same=False,
          doctor=_doctor_fails):
    root = install_root(root)
    res, files = check(zip_path, root)
    if not res["ok"]:
        raise UpdateError("release check failed: " + json.dumps(
            {k: res[k] for k in ("hash_mismatch", "unlisted",
                                 "capsule_compatible") if k in res}))
    if not res["newer"] and not allow_same:
        raise UpdateError(f"{res['version']} is not newer than installed "
                          f"{res['installed']} (use --allow-same)")
    if res["signature"] != "VERIFIED" and not allow_unsigned:
        raise UpdateError(f"signature {res['signature']}: refusing an "
                          "unverified release (use --allow-unsigned only "
                          "for a zip you built or got by hand)")
    app = os.path.join(root, "app")
    prev = os.path.join(root, "app.prev")
    stage = os.path.join(root, f"app.new-{_ts()}")
    before = doctor(app)
    for rel, data in files.items():
        if not rel.startswith("app/"):
            continue
        dest = os.path.join(stage, *rel[4:].split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(data)
    # keep the signers we trust: the installed ones, unless the release
    # (verified by them) brings a rotation
    old_signers = os.path.join(app, SIGNERS)
    if os.path.isfile(old_signers) and not os.path.isfile(
            os.path.join(stage, SIGNERS)):
        shutil.copy2(old_signers, os.path.join(stage, SIGNERS))
    _stamp(app, {n: _top(root, n) for n in ("VERSION", "MANIFEST.json")})
    _stamp(stage, {n: files[n] for n in ("VERSION", "MANIFEST.json")})
    if os.path.isdir(prev):
        shutil.rmtree(prev)
    os.replace(app, prev)
    os.replace(stage, app)
    _restore_top(root, app)
    after = doctor(app)
    new_fails = sorted(after - before)
    out = {"from": res["installed"], "to": res["version"],
           "signature": res["signature"], "doctor_before": sorted(before),
           "doctor_after": sorted(after)}
    if new_fails:
        failed = os.path.join(root, f"app.failed-{_ts()}")
        os.replace(app, failed)
        os.replace(prev, app)
        _restore_top(root, app)
        out.update(ok=False, rolled_back=True, new_fails=new_fails,
                   kept_failed=failed)
    else:
        out.update(ok=True, rolled_back=False, previous=prev)
    _log(root, out)
    return out


def rollback(root=None):
    root = install_root(root)
    app, prev = os.path.join(root, "app"), os.path.join(root, "app.prev")
    if not os.path.isdir(prev):
        raise UpdateError("no previous app to go back to")
    tmp = os.path.join(root, f"app.rolledback-{_ts()}")
    os.replace(app, tmp)
    os.replace(prev, app)
    os.replace(tmp, prev)          # rollback twice = back where you were
    _restore_top(root, app)
    out = {"ok": True, "now": os.path.join(root, "app"), "other": prev}
    _log(root, dict(out, action="rollback"))
    return out


def _top(root, name):
    p = os.path.join(root, name)
    if os.path.isfile(p):
        with open(p, "rb") as f:
            return f.read()
    return None


def _stamp(app_dir, tops):
    """Each app dir carries the root VERSION/MANIFEST.json it came with
    (app/.release/), so a swap of app dirs can restore them."""
    d = os.path.join(app_dir, ".release")
    if os.path.isdir(d) and any(os.scandir(d)):
        return
    os.makedirs(d, exist_ok=True)
    for n, data in tops.items():
        if data is not None:
            with open(os.path.join(d, n), "wb") as f:
                f.write(data)


def _restore_top(root, app_dir):
    d = os.path.join(app_dir, ".release")
    for n in ("VERSION", "MANIFEST.json"):
        src, dst = os.path.join(d, n), os.path.join(root, n)
        if os.path.isfile(src):
            shutil.copy2(src, dst)
        elif os.path.isfile(dst):
            os.remove(dst)


def _log(root, row):
    row = dict(row, at=_dt.datetime.now(_dt.timezone.utc).isoformat())
    with open(os.path.join(root, "update.log"), "a", encoding="utf-8",
              newline="\n") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pai update")
    ap.add_argument("--install-root")
    sub = ap.add_subparsers(dest="act", required=True)
    p = sub.add_parser("check")
    p.add_argument("zip")
    p = sub.add_parser("apply")
    p.add_argument("zip")
    p.add_argument("--allow-unsigned", action="store_true")
    p.add_argument("--allow-same", action="store_true")
    sub.add_parser("rollback")
    a = ap.parse_args(argv)
    try:
        if a.act == "check":
            try:
                root = install_root(a.install_root)
            except UpdateError:
                root = None
            out = check(a.zip, root)[0]
        elif a.act == "apply":
            out = apply(a.zip, a.install_root, a.allow_unsigned,
                        a.allow_same)
        else:
            out = rollback(a.install_root)
    except (UpdateError, OSError, zipfile.BadZipFile) as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False),
              file=sys.stderr)
        return 2
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
