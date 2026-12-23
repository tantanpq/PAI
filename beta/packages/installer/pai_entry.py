#!/usr/bin/env python3
"""`pai` launcher inside an installed PAI (app/pai.py): points the engine
at the bundled claim module (its pin is checked on every load) and at
app/lib (optional tzdata), then runs the onecore CLI."""
import os
import sys

APP = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("PAI_INSTALL_ROOT", os.path.dirname(APP))
os.environ.setdefault("CABINET_CLAIMREG_PATH",
                      os.path.join(APP, "vendor", "claimreg.py"))
for p in (os.path.join(APP, "lib"), os.path.join(APP, "packages", "onecore")):
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
import cli  # noqa: E402

sys.exit(cli.main())
