#!/usr/bin/env python3
"""Build the Windows install zip of the PAI product (G2).

  python packages/installer/build.py OUT.zip [--claimreg PATH]

The zip holds only product code (PRODUCT_SCOPE.md): onecore (no tests,
hooks or HOME tools), capsule, cabinet, link; the claim fold module copied
into app/vendor/ after its sha256 is checked against the pin in
cabinet/deps.json (the repo itself still keeps one canonical source; the
copy exists only inside the zip, and the engine re-checks the pin every
time it loads it); the installer scripts and the READMEs. No house data,
no secrets, no network."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGES = os.path.dirname(HERE)
with open(os.path.join(PACKAGES, "modules.json"), encoding="utf-8") as _f:
    _REGISTRY = json.load(_f)
# the release version is bumped with: python mod.py bump product ...
VERSION = _REGISTRY["product"]["version"]
MODULES = {m: d["version"] for m, d in _REGISTRY["modules"].items()
           if d["scope"] == "product"}

PRODUCT = {
    # harness/ (HOME seat prompts), skills (HOME catalog), act.py (HOME
    # allowlist) and the HOME-facing READMEs are not part of a tester's PAI
    "onecore": {"skip_dirs": {"tests", "hooks", "tools", "skills", "harness",
                              "__pycache__"},
                "skip_files": {"act.py", "skills.py", "README.md"}},
    "capsule": {"skip_dirs": {"tests", "__pycache__"}, "skip_files": set()},
    "cabinet": {"skip_dirs": {"tests", "__pycache__"},
                "skip_files": {"README.md", "READ_API.md"}},
    "link": {"skip_dirs": {"tests", "__pycache__"}, "skip_files": set()},
}
TOP = ["Install PAI.cmd", "install.ps1", "uninstall.ps1", "README.vi.md", "README.en.md"]


def product_files():
    for pkg, rule in PRODUCT.items():
        root = os.path.join(PACKAGES, pkg)
        for dp, dns, fns in os.walk(root):
            dns[:] = sorted(d for d in dns if d not in rule["skip_dirs"])
            for n in sorted(fns):
                if n in rule["skip_files"] or n.endswith((".pyc", ".bak")):
                    continue
                full = os.path.join(dp, n)
                yield full, "app/packages/" + os.path.relpath(
                    full, PACKAGES).replace(os.sep, "/")


def claim_module(explicit=None):
    sys.path.insert(0, os.path.join(PACKAGES, "cabinet"))
    import read_api
    path = read_api._resolve_claimreg_path(explicit)
    with open(path, "rb") as f:
        raw = f.read()
    pin = read_api._claimreg_pin()
    got = hashlib.sha256(raw).hexdigest()
    if pin is None or got != pin:
        raise SystemExit(f"claim module {path}: sha256 {got} != pin {pin}")
    return raw, got


def _capsule_schema():
    sys.path.insert(0, os.path.join(PACKAGES, "capsule"))
    import capsule
    return capsule.SCHEMA_VERSION


def _sign(data, key):
    """ssh-keygen -Y sign over MANIFEST.json (namespace pai-release); the
    installed app/release_signers decides who may sign an update."""
    tool = shutil.which("ssh-keygen")
    if not tool:
        raise SystemExit("--sign-key needs ssh-keygen")
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "MANIFEST.json")
        with open(p, "wb") as f:
            f.write(data)
        subprocess.run([tool, "-Y", "sign", "-f", key, "-n", "pai-release",
                        p], check=True, capture_output=True)
        with open(p + ".sig", "rb") as f:
            return f.read()


def build(out, claimreg=None, channel="stable", sign_key=None):
    raw, sha = claim_module(claimreg)
    files = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        def put(arc, data):
            info = zipfile.ZipInfo("PAI/" + arc, (2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
            files.append({"path": arc, "bytes": len(data),
                          "sha256": hashlib.sha256(data).hexdigest()})
        for full, arc in product_files():
            with open(full, "rb") as f:
                put(arc, f.read())
        with open(os.path.join(HERE, "pai_entry.py"), "rb") as f:
            put("app/pai.py", f.read())
        put("app/vendor/claimreg.py", raw)
        signers = os.path.join(HERE, "release_signers")
        if os.path.isfile(signers):
            with open(signers, "rb") as f:
                put("app/release_signers", f.read())
        for n in TOP:
            with open(os.path.join(HERE, n), "rb") as f:
                put(n, f.read())
        put("VERSION", (VERSION + "\n").encode())
        man = {"product": "pai", "version": VERSION, "channel": channel,
               "capsule_schema": _capsule_schema(),
               "claim_module_sha256": sha, "modules": MODULES,
               "files": files}
        mbytes = json.dumps(man, indent=1).encode("utf-8")
        put("MANIFEST.json", mbytes)
        if sign_key:
            sig = _sign(mbytes, sign_key)
            info = zipfile.ZipInfo("PAI/MANIFEST.json.sig",
                                   (2026, 1, 1, 0, 0, 0))
            z.writestr(info, sig)
    return {"zip": out, "files": len(files), "bytes": os.path.getsize(out),
            "claim_module_sha256": sha, "channel": channel,
            "signed": bool(sign_key)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out")
    ap.add_argument("--claimreg")
    ap.add_argument("--channel", default="stable", choices=["stable", "beta"])
    ap.add_argument("--sign-key", help="ssh private key that signs the "
                    "release (public half goes in release_signers)")
    a = ap.parse_args(argv)
    print(json.dumps(build(a.out, a.claimreg, a.channel, a.sign_key)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
