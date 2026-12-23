#!/usr/bin/env python3
"""Run PAI straight from a clone of this repository:

    python pai.py init
    python pai.py add "Garden" "Water on Wednesday." --decision
    python pai.py recall "water"

Points the engine at vendor/claimreg.py (its sha256 pin is checked on every
load) and runs the same CLI the Windows installer installs as `pai`."""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if not os.environ.get("CABINET_CLAIMREG_PATH"):
    os.environ["CABINET_CLAIMREG_PATH"] = os.path.join(ROOT, "vendor",
                                                       "claimreg.py")
sys.path.insert(0, os.path.join(ROOT, "packages", "onecore"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
import cli  # noqa: E402

sys.exit(cli.main())
