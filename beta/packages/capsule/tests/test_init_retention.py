#!/usr/bin/env python3
"""`pai init` (an empty capsule + its one config), the config lookup
order ($PAI_ONECORE_CONFIG, then $PAI_HOME/config.json), and the
retention proposal (dry run: it never changes the folder)."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
REPO = os.path.abspath(os.path.join(PKG, "..", ".."))
sys.path.insert(0, PKG)
sys.path.insert(0, os.path.join(REPO, "packages", "onecore"))

import capsule as C  # noqa: E402
import cli  # noqa: E402
import retention_plan as RP  # noqa: E402


def run_cli(argv, env):
    old = {k: os.environ.get(k) for k in env}
    os.environ.update({k: v for k, v in env.items() if v is not None})
    for k, v in env.items():
        if v is None:
            os.environ.pop(k, None)
    buf = io.BytesIO()
    out = io.TextIOWrapper(buf, encoding="utf-8")
    try:
        with contextlib.redirect_stdout(out):
            code = cli.main(argv)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    out.flush()
    return code, buf.getvalue().decode("utf-8")


class TestInit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pai-init-")
        self.home = os.path.join(self.tmp, "pai-home")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_init_layout_and_config(self):
        cfg = C.init(self.home, "mine", claimreg_path="claimreg.py")
        with open(cfg, encoding="utf-8") as f:
            c = json.load(f)
        self.assertEqual(c["session"]["rights"], list(C.DEFAULT_RIGHTS))
        self.assertEqual(c["capsule"], "mine")
        for rel in ("claim-register/claims.jsonl", "registry/REGISTRY.jsonl",
                    "spine/spine.db", "boot/L0_PACK_CURRENT.md",
                    "boot/AGENTS.md"):
            self.assertTrue(os.path.isfile(os.path.join(self.home, rel)), rel)
        # every store path is relative: the dir can move
        self.assertFalse(os.path.isabs(c["registry_path"]))
        self.assertFalse(os.path.isabs(c["vm_spine"]["db"]))
        with self.assertRaises(C.CapsuleError):
            C.init(self.home)

    def test_cli_init_then_boot_reads_pai_home(self):
        env = {"PAI_HOME": self.home, "PAI_ONECORE_CONFIG": None}
        code, out = run_cli(["init", "--id", "mine"], env)   # flag, no dir
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out)["config"],
                         os.path.join(self.home, "config.json"))
        code, out = run_cli(["boot"], env)
        env_ = json.loads(out)
        # the claim register needs its fold module; a machine without
        # the canonical copy still boots, with that store reported DOWN
        self.assertNotEqual(env_["status"], "ERROR", env_.get("error"))
        self.assertIn("Read live status first", env_["data"]["card"])

    def test_config_lookup_order(self):
        with unittest.mock.patch.dict(os.environ, {"PAI_HOME": self.home}):
            os.environ.pop("PAI_ONECORE_CONFIG", None)
            self.assertIsNone(cli.default_config())     # nothing yet
            C.init(self.home, claimreg_path="claimreg.py")
            self.assertEqual(cli.default_config(),
                             os.path.join(self.home, "config.json"))
            os.environ["PAI_ONECORE_CONFIG"] = "elsewhere.json"
            self.assertEqual(cli.default_config(), "elsewhere.json")


class TestRetention(unittest.TestCase):
    def test_keeps_last_seven_and_changes_nothing(self):
        tmp = tempfile.mkdtemp(prefix="pai-ret-")
        try:
            root = os.path.join(tmp, "export")
            os.makedirs(root)
            for d in range(1, 11):
                st = f"202612{d:02d}T130600Z"
                os.makedirs(os.path.join(root, st))
                with open(os.path.join(root, st, "f"), "w") as f:
                    f.write("x" * d)
                open(os.path.join(root, f"pai-capsule-{st}.tar.gz"),
                     "w").close()
            open(os.path.join(root, "README.md"), "w").close()
            before = sorted(os.walk(tmp))
            p = RP.plan(root, keep=7, today="20261220")
            self.assertEqual(sorted(os.walk(tmp)), before)   # dry run
            self.assertEqual(p["snapshots"], 10)
            self.assertEqual(p["kept"][0], "20261204T130600Z")
            self.assertEqual(len(p["propose_move"]), 6)      # 3 dirs + 3 tars
            self.assertEqual(p["not_snapshots"], ["README.md"])
            self.assertTrue(all("_quarantine_20261220" in m["to"]
                                for m in p["propose_move"]))
            self.assertEqual(RP.plan(root, keep=20)["propose_move"], [])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
