#!/usr/bin/env python3
"""Retention PROPOSAL for a folder of capsule snapshots: keep the last N
(default 7) snapshot times, list the older ones as candidates to move
into a dated quarantine folder beside it. Dry run only: this script
reads names and sizes and prints a plan; it never moves, deletes or
writes anything. A snapshot is a dir named <UTC stamp> or a file
pai-capsule-<UTC stamp>.tar.gz (stamp = YYYYMMDDTHHMMSSZ).

  python retention_plan.py DIR [--keep 7] [--today YYYYMMDD]
"""
import argparse
import datetime as _dt
import json
import os
import re
import sys

STAMP = re.compile(r"^(?:pai-capsule-)?(\d{8}T\d{6}Z)(?:\.tar\.gz)?$")


def _size(path):
    if os.path.isfile(path):
        return os.path.getsize(path)
    total = 0
    for d, _, files in os.walk(path):
        for n in files:
            try:
                total += os.path.getsize(os.path.join(d, n))
            except OSError:
                pass
    return total


def plan(root, keep=7, today=None):
    snaps = {}
    other = []
    for name in sorted(os.listdir(root)):
        m = STAMP.match(name)
        if not m:
            other.append(name)
            continue
        snaps.setdefault(m.group(1), []).append(name)
    stamps = sorted(snaps)
    cut = max(len(stamps) - max(keep, 0), 0)
    old, kept = stamps[:cut], stamps[cut:]
    today = today or _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%d")
    dest = os.path.join(os.path.dirname(os.path.abspath(root)),
                        f"_quarantine_{today}",
                        os.path.basename(os.path.abspath(root)))
    moves = [{"stamp": s, "name": n, "bytes": _size(os.path.join(root, n)),
              "to": os.path.join(dest, n)}
             for s in old for n in snaps[s]]
    return {"root": os.path.abspath(root), "keep": keep,
            "snapshots": len(stamps), "kept": kept,
            "kept_bytes": sum(_size(os.path.join(root, n))
                              for s in kept for n in snaps[s]),
            "propose_move": moves,
            "propose_move_bytes": sum(m["bytes"] for m in moves),
            "not_snapshots": other, "dry_run": True,
            "note": "proposal only: nothing was moved or deleted"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("root")
    ap.add_argument("--keep", type=int, default=7)
    ap.add_argument("--today")
    a = ap.parse_args(argv)
    if not os.path.isdir(a.root):
        print(json.dumps({"error": f"not a dir: {a.root}"}), file=sys.stderr)
        return 2
    print(json.dumps(plan(a.root, a.keep, a.today), ensure_ascii=False,
                     indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
