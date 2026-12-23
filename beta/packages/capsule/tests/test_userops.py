#!/usr/bin/env python3
"""Everyday commands (add / replace / chats import / doctor / nightly)
on a fresh `pai init` capsule, and the install zip build (product files
only, claim module pinned)."""
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
PACKAGES = os.path.dirname(PKG)
sys.path.insert(0, PKG)
sys.path.insert(0, os.path.join(PACKAGES, "cabinet"))
sys.path.insert(0, os.path.join(PACKAGES, "installer"))

import capsule as C  # noqa: E402
import read_api  # noqa: E402
import userops as U  # noqa: E402

HAVE_CLAIM_MODULE = os.path.isfile(read_api._resolve_claimreg_path())

GPT = [{"title": "Kế hoạch vườn", "create_time": 1765000000, "mapping": {
    "a": {"message": {"author": {"role": "user"}, "create_time": 1765000000,
                      "content": {"parts": ["Nên tưới ngày nào?"]}}},
    "b": {"message": {"author": {"role": "assistant"},
                      "create_time": 1765000010,
                      "content": {"parts": ["Thứ Tư."]}}},
    "c": {"message": None}}}]
CLAUDE = [{"uuid": "x", "name": "Trip", "created_at": "2026-11-02T10:00:00Z",
           "chat_messages": [{"sender": "human", "text": "Đi Đà Lạt khi nào?",
                              "created_at": "2026-11-02T10:00:00Z"},
                             {"sender": "assistant", "text": "Tháng 3.",
                              "created_at": "2026-11-02T10:00:05Z"}]}]


class TestUserOps(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pai-userops-")
        self.home = os.path.join(self.tmp, "home")
        self.cfg = C.init(self.home)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def views(self):
        return {v["id"]: v for v in C.fold(U._events(U._log(self.cfg)))}

    def test_add_and_replace(self):
        a = U.add(self.cfg, "Vườn", "Tưới thứ Hai.", decision=True)
        b = U.add(self.cfg, "Vườn", "12 chậu trống.")
        self.assertEqual((a, b), ("C-0001", "C-0002"))
        c = U.replace(self.cfg, a, "Tưới thứ Tư.")
        v = self.views()
        self.assertEqual(v[a]["superseded_by"], f"claim-register:{c}")
        self.assertTrue(v[c]["is_decision"])
        self.assertEqual(v[b]["type"], "STATUS")
        with self.assertRaises(C.CapsuleError):
            U.replace(self.cfg, a, "again")        # no longer current
        with self.assertRaises(C.CapsuleError):
            U.replace(self.cfg, "C-0999", "x")

    def test_bad_append_is_rolled_back(self):
        U.add(self.cfg, "A", "one")
        log = U._log(self.cfg)
        size = os.path.getsize(log)
        with self.assertRaises(C.CapsuleError):
            U._append(log, [{"event": "INVALIDATE", "at": "2026-12-20T00:00:00Z",
                             "id": "C-0042", "by": None}])
        self.assertEqual(os.path.getsize(log), size)

    def test_chats_import_both_formats_with_bom(self):
        z = os.path.join(self.tmp, "export.zip")
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("export/conversations.json",
                       "﻿" + json.dumps(GPT, ensure_ascii=False))
        r = U.chats_import(z, self.home)
        self.assertEqual(r["chats"], 1)
        p = os.path.join(self.tmp, "conversations.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(CLAUDE, f, ensure_ascii=False)
        r = U.chats_import(p, self.home)
        with open(r["inbox"], encoding="utf-8") as f:
            text = f.read()
        self.assertIn("2026-11-02 · Trip · 2 msgs", text)
        self.assertIn("Đi Đà Lạt khi nào?", text)
        chats = U.parse_chats(GPT)
        self.assertEqual((chats[0]["messages"], chats[0]["first"]),
                         (2, "Nên tưới ngày nào?"))
        self.assertEqual(self.views(), {})     # nothing became a claim

    @unittest.skipUnless(HAVE_CLAIM_MODULE, "claim module not on this host")
    def test_doctor_and_nightly(self):
        rows = U.doctor(self.cfg)
        self.assertEqual([r for r in rows if r[0] == "FAIL"], [], rows)
        U.add(self.cfg, "Vườn", "Tưới thứ Tư.", decision=True)
        r1 = U.nightly(self.cfg, self.home)
        self.assertTrue(r1["ok"], r1)
        r2 = U.nightly(self.cfg, self.home)
        self.assertTrue(r2["ok"], r2)
        lite = os.path.join(self.home, "lite")
        self.assertEqual(sorted(os.listdir(lite)), ["latest", "previous"])
        with open(os.path.join(self.home, "logs", "nightly.log"),
                  encoding="utf-8") as f:
            self.assertEqual(len(f.readlines()), 2)

    def test_replace_keeps_privacy(self):
        log = U._log(self.cfg)
        U._append(log, [{"event": "ADMIT", "at": "2026-12-20T00:00:00Z",
                         "writer": "t", "claim": {
                             "id": "C-0001", "type": "STATUS",
                             "entity": "A", "claim": "old private",
                             "status": "current", "source": "t",
                             "privacy": "private"}}])
        new = U.replace(self.cfg, "C-0001", "new private")
        self.assertEqual(self.views()[new]["level"], "private")

    @unittest.skipUnless(HAVE_CLAIM_MODULE, "claim module not on this host")
    def test_nightly_keeps_last_good_lite_when_invalid(self):
        U.add(self.cfg, "A", "one")
        self.assertTrue(U.nightly(self.cfg, self.home)["ok"])
        latest = os.path.join(self.home, "lite", "latest")
        before = sorted(os.listdir(latest))
        real = C.validate
        C.validate = lambda b: {"ok": False, "errors": ["broken"]}
        try:
            r = U.nightly(self.cfg, self.home)
        finally:
            C.validate = real
        self.assertFalse(r["ok"])
        self.assertEqual(sorted(os.listdir(latest)), before)
        self.assertFalse(os.path.isdir(os.path.join(self.home, "lite",
                                                    "previous")))

    def test_commands_before_init_fail_cleanly(self):
        code = U.main("add", ["A", "x"], os.path.join(self.tmp, "no.json"),
                      self.home)
        self.assertEqual(code, 2)

    def test_doctor_without_config(self):
        rows = U.doctor(os.path.join(self.tmp, "none.json"))
        self.assertIn("FAIL", [r[0] for r in rows if r[1] == "config"])


@unittest.skipUnless(HAVE_CLAIM_MODULE, "claim module not on this host")
class TestBuild(unittest.TestCase):
    def test_zip_has_product_only_and_pinned_claim_module(self):
        import build
        tmp = tempfile.mkdtemp(prefix="pai-build-")
        try:
            out = os.path.join(tmp, "PAI.zip")
            r = build.build(out)
            self.assertEqual(r["claim_module_sha256"],
                             read_api._claimreg_pin())
            with zipfile.ZipFile(out) as z:
                names = z.namelist()
                man = json.loads(z.read("PAI/MANIFEST.json"))
            for bad in ("/tests/", "/hooks/", "/tools/", "/skills/",
                        "/harness/", "skills.py",
                        "act.py", "__pycache__", "simbed", "context/",
                        "retrieval/"):
                self.assertFalse([n for n in names if bad in n], bad)
            for need in ("PAI/install.ps1", "PAI/uninstall.ps1",
                         "PAI/README.vi.md", "PAI/README.en.md",
                         "PAI/app/pai.py", "PAI/app/vendor/claimreg.py",
                         "PAI/app/packages/capsule/userops.py",
                         "PAI/app/packages/onecore/engine.py"):
                self.assertIn(need, names)
            self.assertEqual(len(man["files"]), len(names) - 1)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
