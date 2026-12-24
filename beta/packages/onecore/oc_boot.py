#!/usr/bin/env python3
"""oc_boot.py — the pai_boot verb: the boot card and its byte budget."""
import datetime as _dt
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import jcs  # noqa: E402
from oc_base import (  # noqa: E402
    ENVELOPE_MAX_BYTES, EngineError, STORES, UTC, fmt_ts, sha256_hex)
from oc_stores import BOOT_RULES_MAX, _claim_trust, _is_rule  # noqa: E402
from oc_rights import authorize, redact_refs  # noqa: E402

CARD_VERSION = "card.v1"
CARD_MAX_BYTES = 2048

CARD_SECTIONS = {  # block -> (file key, section name)
    1: ("l0_pack", "IDENTITY"),
    2: ("l0_pack", "FORBIDDEN"),
    3: ("l0_pack", "STATUS_RULE"),
    4: ("agents", "CLI"),
}
_SECTION_RE = re.compile(r"^##\s*CARD:([A-Z_]+)\s*$")


def _short_rev(rev):
    """Card-friendly revision: sha256 revisions shortened to 12 hex."""
    store, _, val = (rev or "").partition(":")
    return f"{store}:{val[:12]}" if len(val) == 64 else rev


class BootMixin:
    # -------------------------------------------------- pai_boot

    def _read_sections(self, path):
        if not path or not os.path.isfile(path):
            raise EngineError("E_SOURCE_DOWN",
                              "boot card source missing (L0 pack / AGENTS)")
        with open(path, "rb") as f:
            raw = f.read()
        text = raw.decode("utf-8").replace("\r\n", "\n")
        out, cur, buf = {}, None, []
        for line in text.split("\n"):
            m = _SECTION_RE.match(line)
            if m:
                if cur:
                    out[cur] = "\n".join(buf).strip()
                cur, buf = m.group(1), []
            elif line.startswith("## ") and cur:
                out[cur] = "\n".join(buf).strip()
                cur, buf = None, []
            elif cur:
                buf.append(line)
        if cur:
            out[cur] = "\n".join(buf).strip()
        return out, sha256_hex(raw)

    def _boot(self, session, inp, now, env, refs, extra):
        self._check_keys(inp, ("domain", "as_of"))
        domain = inp.get("domain")
        if domain is not None and (not isinstance(domain, str)
                                   or not domain.strip()):
            raise EngineError("E_BAD_INPUT", "domain must be a string")
        as_of = self._as_of(inp)
        bcfg = self.cfg.get("boot") or {}
        files = {}
        for key in ("l0_pack", "agents"):
            files[key] = self._read_sections(bcfg.get(key))
        texts = {}
        for blk, (key, name) in CARD_SECTIONS.items():
            t = files[key][0].get(name)
            if not t:
                raise EngineError("E_SOURCE_DOWN",
                                  f"boot card source lacks section"
                                  f" CARD:{name}")
            texts[blk] = t
        views, resolver, _ = self._snapshot(STORES, as_of, now, session)
        try:
            self._common(env, views, as_of)
            ref_time = as_of or now
            decisions = self._boot_decisions(session, resolver, views,
                                             ref_time, domain)
            open_items, open_count = self._boot_open(session, resolver,
                                                     views, domain)
        finally:
            resolver.api.close()
        health = []
        bad = 0
        for s in sorted(views):
            v = views[s]
            if not v.ok:
                bad += 1
                health.append(f"- {s}: DOWN ({v.reason})")
            elif v.fresh is False:
                bad += 1
                health.append(f"- {s}: STALE ({_short_rev(v.revision)})")
            else:
                health.append(f"- {s}: OK ({_short_rev(v.revision)})")
        card, cut, kept_dec, kept_open = self._assemble_card(
            texts, decisions, open_items, open_count, health, bad)
        pointers = []
        for d in kept_dec:
            pointers.append({"domain": d["domain"], "ref": d["ref"],
                             "revision": d["revision"]})
        for o in kept_open:
            pointers.append({"domain": o["domain"], "ref": o["ref"],
                             "revision": o["revision"]})
        pointers.sort(key=lambda p: (p["domain"], p["ref"]))
        card_b = card.encode("utf-8")
        data = {"card": card, "card_sha256": sha256_hex(card_b),
                "card_bytes": len(card_b), "card_version": CARD_VERSION,
                "cut": cut, "pointers": pointers, "open_count": open_count,
                "flags": []}
        if len(jcs.canonicalize(data)) > ENVELOPE_MAX_BYTES:
            raise EngineError("E_LIMIT", "boot data exceeds max_bytes")
        env["limits"]["truncated"] = bool(cut)
        for key in ("l0_pack", "agents"):
            env["sources"].append({
                "store": key.replace("_", "-"),
                "revision": f"{key.replace('_', '-')}:{files[key][1]}",
                "observed_at": None, "fresh": None})
        env["sources"].sort(key=lambda s: s["store"])
        status, data = self._finish_status(views, self.critical, data,
                                           set(), [])
        env["status"], env["data"] = status, data
        refs.extend(p["ref"] for p in pointers)
        extra["card_sha256"] = data["card_sha256"]

    def _boot_decisions(self, session, resolver, views, ref_time, domain):
        cr = views.get("claim-register")
        if cr is None or not cr.ok:
            return []
        dtypes = set(self.cfg.get("decision_types", ("INTENT",)))
        window = _dt.timedelta(days=int(self.cfg.get(
            "decision_window_days", 14)))
        out = []
        for cid in sorted(cr.data["allowed"]):  # authorized first
            claim = cr.data["claims"].get(cid)
            if claim is None or claim.get("type") not in dtypes \
                    or claim.get("status") == "superseded":
                continue
            if _claim_trust(claim) not in (None, "user", "curated"):
                continue    # the card is read as the person's own words
            rule = _is_rule(claim)
            at = cr.data["admit_at"].get(cid)
            if at is None or at > ref_time or (
                    at < ref_time - window and not rule):
                continue    # a standing rule holds until it is retired
            dom = self._claim_domain(claim)
            if domain is not None and dom != domain:
                continue
            v = authorize(session, {"store": "claim-register", "id": cid},
                          resolver)
            if v["decision"] != "allow" or v.get("content_excluded"):
                continue
            text = (v.get("content") or {}).get("claim")
            if not text:
                continue
            out.append({"ref": f"claim-register:{cid}", "id": cid,
                        "at": at, "text": redact_refs(
                            session, resolver, " ".join(text.split())),
                        "domain": dom, "revision": cr.revision,
                        "rule": rule})
        out.sort(key=lambda d: (d["at"], d["id"]), reverse=True)
        return out

    def _boot_open(self, session, resolver, views, domain):
        sp = views.get("vm-spine")
        if sp is None or not sp.ok:
            return [], 0
        out = []
        for tid in sorted(sp.data["allowed"]):  # authorized first
            t = sp.data["tasks"].get(tid)
            if t is None or t["telemetry"] or not t["open"]:
                continue
            dom = self._task_domain(t["row"])
            if domain is not None and dom != domain:
                continue
            v = authorize(session, {"store": "vm-spine", "id": tid},
                          resolver)
            if v["decision"] != "allow":
                continue
            title = (v.get("content") or {}).get("title") or ""
            out.append({"ref": f"vm-spine:{tid}", "id": tid,
                        "created": t["created_at"],
                        "text": redact_refs(session, resolver,
                                            " ".join(title.split())),
                        "domain": dom, "revision": sp.revision})
        epoch = _dt.datetime(1970, 1, 1, tzinfo=UTC)
        out.sort(key=lambda o: (o["created"] or epoch, o["id"]),
                 reverse=True)
        return out, len(out)

    def _assemble_card(self, texts, decisions, open_items, open_count,
                       health, bad):
        n_open = int(self.cfg.get("open_items_max", 5))
        rules = [d for d in decisions if d["rule"]][:BOOT_RULES_MAX]
        state = {"b4_short": False, "rules": rules,
                 "dec": [d for d in decisions if not d["rule"]],
                 "open_n": n_open, "health_short": False}

        def render():
            parts = [texts[1], texts[2], texts[3]]
            b4 = texts[4]
            if state["b4_short"]:
                b4 = next((ln for ln in b4.split("\n") if ln.strip()), "")
            parts.append(b4)
            if state["rules"]:
                parts.append("Quy tắc anh/chị đã duyệt:\n" + "\n".join(
                    f"- {d['id']}: {d['text']}" for d in state["rules"]))
            if state["dec"]:
                parts.append("Quyết định đã chốt (14 ngày, mới nhất trước):\n"
                             + "\n".join(f"- {d['id']} "
                                         f"({fmt_ts(d['at'])[:10]}): "
                                         f"{d['text']}"
                                         for d in state["dec"]))
            shown = open_items[:state["open_n"]]
            if open_count:
                parts.append(f"Việc mở ({open_count}):\n" + "\n".join(
                    f"- {o['id']}: {o['text']}" for o in shown))
            if state["health_short"]:
                parts.append(f"{bad} nguồn STALE/PARTIAL, gọi verify")
            else:
                parts.append("Sức khoẻ nguồn:\n" + "\n".join(health))
            return "\n\n".join(parts), shown

        core = "\n\n".join([texts[1], texts[2], texts[3]])
        if len(core.encode("utf-8")) > CARD_MAX_BYTES:
            raise EngineError("E_LIMIT",
                              "card blocks 1-3 exceed 2048 bytes"
                              " (card authoring error; never cut)")
        cut = []
        card, shown = render()

        def over():
            return len(card.encode("utf-8")) > CARD_MAX_BYTES

        if over():
            state["health_short"] = True
            cut.append(7)
            card, shown = render()
        if over() and len(open_items) > 3 and state["open_n"] > 3:
            state["open_n"] = 3
            cut.append(6)
            card, shown = render()
        if over() and (state["dec"] or state["rules"]):
            cut.append(5)
            while over() and (state["dec"] or state["rules"]):
                # oldest is last (newest first); rules go after decisions
                (state["dec"] or state["rules"]).pop()
                card, shown = render()
        if over():
            state["b4_short"] = True
            cut.append(4)
            card, shown = render()
        if over():
            raise EngineError("E_LIMIT", "card exceeds 2048 bytes after"
                                         " every allowed cut")
        return card, cut, state["rules"] + state["dec"], shown
