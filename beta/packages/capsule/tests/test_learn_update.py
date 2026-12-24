#!/usr/bin/env python3
"""L0 learning (feedback / signals / lessons) and L1 update (check, apply
with doctor-gated rollback, manual rollback, signature refusal)."""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
sys.path.insert(0, PKG)
sys.path.insert(0, os.path.join(os.path.dirname(PKG), "cabinet"))

import capsule as C  # noqa: E402
import learn as L  # noqa: E402
import update as U  # noqa: E402


class TestLearn(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="pai-learn-")

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def test_feedback_ids_and_kinds(self):
        a = L.feedback(self.home, "Trả lời dài quá", "bad")
        b = L.feedback(self.home, "Nhớ đúng lịch", "good", about="C-0003")
        self.assertEqual((a["id"], b["id"]), ("F-0001", "F-0002"))
        self.assertEqual(b["about"], "C-0003")
        with self.assertRaises(L.LearnError):
            L.feedback(self.home, "  ")
        with self.assertRaises(L.LearnError):
            L.feedback(self.home, "x", kind="angry")

    def test_lesson_needs_real_evidence(self):
        with self.assertRaises(L.LearnError):      # inference only
            L.lesson_add(self.home, "User likes short", "Answer short")
        with self.assertRaises(L.LearnError):      # id never recorded
            L.lesson_add(self.home, "o", "c", evidence=["F-0009"])
        with self.assertRaises(L.LearnError):      # not an F-/S- id
            L.lesson_add(self.home, "o", "c", evidence=["C-0001"])
        fb = L.feedback(self.home, "Trả lời dài quá")
        les = L.lesson_add(self.home, "Answers too long", "Lead with "
                           "the answer, max 5 lines", evidence=[fb["id"]],
                           at="2026-12-20T10:00:00Z", review_days=30)
        self.assertEqual(les["status"], "CANDIDATE")
        self.assertEqual(les["review_by"], "2027-01-19")
        v = L.lesson_add(self.home, "o", "c", verbatim="ngắn gọn thôi em")
        self.assertEqual(v["id"], "L-0002")

    def test_validate_needs_probe_and_supersede_needs_target(self):
        s = L.signal(self.home, "correction", {"replaced": "C-0001"})
        les = L.lesson_add(self.home, "o", "c", evidence=[s["id"]])
        with self.assertRaises(L.LearnError):
            L.lesson_set(self.home, les["id"], "VALIDATED")
        r = L.lesson_set(self.home, les["id"], "VALIDATED",
                         probe="replay-2026-12-20")
        self.assertEqual(r["status"], "VALIDATED")
        with self.assertRaises(L.LearnError):
            L.lesson_set(self.home, les["id"], "SUPERSEDED", by="L-0099")
        new = L.lesson_add(self.home, "o2", "c2", evidence=[s["id"]])
        r = L.lesson_set(self.home, les["id"], "SUPERSEDED", by=new["id"])
        self.assertEqual(r["superseded_by"], new["id"])

    def test_due_and_status(self):
        fb = L.feedback(self.home, "sai tên")
        L.feedback(self.home, "ý tưởng", "idea")
        L.lesson_add(self.home, "o", "c", evidence=[fb["id"]],
                     at="2026-01-01T00:00:00Z", review_days=10)
        self.assertEqual(len(L.lessons(self.home, due=True,
                                       today="2026-01-05")), 0)
        self.assertEqual(len(L.lessons(self.home, due=True,
                                       today="2026-02-01")), 1)
        st = L.status(self.home, today="2026-02-01")
        self.assertEqual(st["feedback"], 2)
        self.assertEqual(st["lessons"]["CANDIDATE"], 1)
        self.assertEqual(st["due_for_review"], 1)
        self.assertEqual(st["unreviewed"], 1)     # the idea, not used yet
        md = L.ledger_markdown(self.home)
        for key in ("OBSERVATION:", "EVIDENCE: F-0001", "BEHAVIOR_CHANGE:",
                    "STATUS: CANDIDATE", "REVIEW_BY: 2026-01-11"):
            self.assertIn(key, md)

    def test_export_holds_only_named_rows_and_verdicts(self):
        L.feedback(self.home, "riêng tư: số nhà 12")
        b = L.feedback(self.home, "lỗi boot")
        out = os.path.join(self.home, "fb.json")
        r = L.feedback_export(self.home, out, ids=[b["id"]],
                              doctor_rows=[("FAIL", "spine", "C:/x/y.db")])
        self.assertEqual(r["feedback"], 1)
        raw = open(out, encoding="utf-8").read()
        self.assertNotIn("số nhà", raw)
        self.assertNotIn("C:/x/y.db", raw)          # doctor detail dropped
        self.assertIn("lỗi boot", raw)
        with self.assertRaises(L.LearnError):
            L.feedback_export(self.home, out, ids=["F-0042"])

    def test_share_is_off_by_default(self):
        cfg = os.path.join(self.home, "config.json")
        with open(cfg, "w") as f:
            json.dump({}, f)
        self.assertFalse(L.share_enabled(cfg))
        with open(cfg, "w") as f:
            json.dump({"learn": {"share_lessons": True}}, f)
        self.assertTrue(L.share_enabled(cfg))
        self.assertFalse(L.share_enabled(None))

    def test_learn_files_stay_out_of_capsule_export(self):
        home = os.path.join(self.home, "pai")
        cfg = C.init(home)
        L.feedback(home, "BÍ-MẬT-PHẢN-HỒI")
        bundle = os.path.join(self.home, "bundle")
        C.export(cfg, bundle)
        for dp, _dn, fns in os.walk(bundle):
            for n in fns:
                with open(os.path.join(dp, n), "rb") as f:
                    self.assertNotIn("BÍ-MẬT-PHẢN-HỒI".encode(), f.read(),
                                     n)


def make_release(path, version, app_files, capsule_schema="1.0.0",
                 tamper=None, extra=None, sig=None, modules=None):
    files = []
    with zipfile.ZipFile(path, "w") as z:
        for rel, data in app_files.items():
            arc = "app/" + rel
            z.writestr("PAI/" + arc, data)
            files.append({"path": arc, "bytes": len(data),
                          "sha256": hashlib.sha256(data).hexdigest()})
        v = (version + "\n").encode()
        z.writestr("PAI/VERSION", v)
        files.append({"path": "VERSION", "bytes": len(v),
                      "sha256": hashlib.sha256(v).hexdigest()})
        if tamper:
            files[0]["sha256"] = "0" * 64
        man = {"product": "pai", "version": version, "channel": "stable",
               "capsule_schema": capsule_schema, "files": files}
        if modules is not None:
            man["modules"] = modules
        z.writestr("PAI/MANIFEST.json", json.dumps(man))
        if sig is not None:
            z.writestr("PAI/MANIFEST.json.sig", sig)
        for n, data in (extra or {}).items():
            z.writestr(n, data)
    return path


class TestUpdate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pai-update-")
        self.root = os.path.join(self.tmp, "PAI")
        os.makedirs(os.path.join(self.root, "app"))
        with open(os.path.join(self.root, "app", "pai.py"), "w") as f:
            f.write("OLD")
        with open(os.path.join(self.root, "VERSION"), "w") as f:
            f.write("0.1.0\n")
        with open(os.path.join(self.root, "MANIFEST.json"), "w") as f:
            json.dump({"version": "0.1.0", "capsule_schema": "1.0.0"}, f)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def zip(self, version="0.2.0", **kw):
        return make_release(os.path.join(self.tmp, f"PAI-{version}.zip"),
                            version, {"pai.py": b"NEW"}, **kw)

    def app(self):
        with open(os.path.join(self.root, "app", "pai.py")) as f:
            return f.read()

    def version(self):
        with open(os.path.join(self.root, "VERSION")) as f:
            return f.read().strip()

    def test_check_ok_and_newer(self):
        r, _ = U.check(self.zip(), self.root)
        self.assertTrue(r["ok"])
        self.assertTrue(r["newer"])
        self.assertEqual(r["signature"], "UNSIGNED")

    def test_check_lists_changed_modules(self):
        # a release made before module versions says nothing wrong
        self.assertEqual(U.check(self.zip(), self.root)[0]
                         ["modules_changed"], {})
        with open(os.path.join(self.root, "MANIFEST.json"), "w") as f:
            json.dump({"version": "0.1.0", "capsule_schema": "1.0.0",
                       "modules": {"a": "1.0.0", "b": "1.0.0",
                                   "old": "1.0.0"}}, f)
        z = self.zip("0.3.0", modules={"a": "1.0.1", "b": "1.0.0",
                                       "c": "1.0.0"})
        self.assertEqual(U.check(z, self.root)[0]["modules_changed"],
                         {"a": "1.0.0 -> 1.0.1", "c": "new -> 1.0.0",
                          "old": "1.0.0 -> removed"})

    def test_check_refuses_tamper_unsafe_and_schema(self):
        self.assertFalse(U.check(self.zip(tamper=True), self.root)[0]["ok"])
        self.assertFalse(U.check(self.zip("0.2.1", capsule_schema="2.0.0"),
                                 self.root)[0]["ok"])
        bad = self.zip("0.2.2", extra={"PAI/../evil.py": "x"})
        with self.assertRaises(U.UpdateError):
            U.check(bad, self.root)
        r = U.check(self.zip("0.2.3", extra={"PAI/app/sneak.py": "x"}),
                    self.root)[0]
        self.assertEqual(r["unlisted"], ["app/sneak.py"])
        self.assertFalse(r["ok"])

    def test_apply_refuses_unsigned_and_old(self):
        with self.assertRaises(U.UpdateError):
            U.apply(self.zip(), self.root, doctor=lambda a: set())
        with self.assertRaises(U.UpdateError):
            U.apply(self.zip("0.1.0"), self.root, allow_unsigned=True,
                    doctor=lambda a: set())
        self.assertEqual(self.app(), "OLD")

    def test_signature_without_signers_is_not_verified(self):
        r, _ = U.check(self.zip(sig="junk"), self.root)
        self.assertIn(r["signature"], ("NO_SIGNERS", "NO_TOOL"))
        with self.assertRaises(U.UpdateError):
            U.apply(self.zip("0.2.4", sig="junk"), self.root,
                    doctor=lambda a: set())

    def test_apply_then_manual_rollback(self):
        out = U.apply(self.zip(), self.root, allow_unsigned=True,
                      doctor=lambda a: set())
        self.assertTrue(out["ok"])
        self.assertEqual((self.app(), self.version()), ("NEW", "0.2.0"))
        U.rollback(self.root)
        self.assertEqual((self.app(), self.version()), ("OLD", "0.1.0"))
        U.rollback(self.root)                       # and forward again
        self.assertEqual((self.app(), self.version()), ("NEW", "0.2.0"))

    def test_apply_rolls_back_on_new_doctor_fail(self):
        def doctor(app_dir):
            with open(os.path.join(app_dir, "pai.py")) as f:
                return {"boot"} if f.read() == "NEW" else {"config"}
        out = U.apply(self.zip(), self.root, allow_unsigned=True,
                      doctor=doctor)
        self.assertFalse(out["ok"])
        self.assertEqual(out["new_fails"], ["boot"])
        self.assertEqual((self.app(), self.version()), ("OLD", "0.1.0"))
        self.assertTrue(os.path.isdir(out["kept_failed"]))

    def test_preexisting_fail_does_not_block(self):
        out = U.apply(self.zip(), self.root, allow_unsigned=True,
                      doctor=lambda a: {"config"})
        self.assertTrue(out["ok"])
        self.assertEqual(self.app(), "NEW")


@unittest.skipUnless(shutil.which("ssh-keygen"), "ssh-keygen not here")
class TestSignature(unittest.TestCase):
    def test_signed_release_verifies_against_installed_signers(self):
        import subprocess
        tmp = tempfile.mkdtemp(prefix="pai-sig-")
        try:
            key = os.path.join(tmp, "k")
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "",
                            "-f", key], check=True)
            pub = open(key + ".pub").read().strip()
            signers = os.path.join(tmp, "signers")
            with open(signers, "w") as f:
                f.write(f"{U.IDENTITY} {pub}\n")
            man = b'{"files": []}'
            mp = os.path.join(tmp, "MANIFEST.json")
            with open(mp, "wb") as f:
                f.write(man)
            subprocess.run(["ssh-keygen", "-Y", "sign", "-f", key, "-n",
                            U.NAMESPACE, mp], check=True,
                           capture_output=True)
            sig = open(mp + ".sig", "rb").read()
            self.assertEqual(U.verify_signature(man, sig, signers),
                             "VERIFIED")
            self.assertEqual(U.verify_signature(man + b" ", sig, signers),
                             "INVALID")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
