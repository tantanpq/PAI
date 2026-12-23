#!/usr/bin/env python3
"""cli.py — thin CLI wrapper over engine.Engine (spec §2.1).

  python -m packages.onecore.cli [--config PATH] boot [--domain D] [--as-of T]
  python -m packages.onecore.cli recall "query" [--subject-ref R]
        [--kinds claim,task] [--max-bytes N] [--max-hits N] [--cursor C]
        [--as-of T]
  python -m packages.onecore.cli verify --ref STORE:ID [--as-of T]
  python -m packages.onecore.cli verify --system
  python -m packages.onecore.cli call VERB --input-json '{...}'
  python -m packages.onecore.cli skills find "<query>" [-k 3]
        (also: skills build | skills check — see skills.py)
  python -m packages.onecore.cli init [DIR]   (an empty capsule + config;
        DIR defaults to $PAI_HOME, else ~/.pai)
  python -m packages.onecore.cli capsule validate|export|import ...
  python -m packages.onecore.cli lite export --config C --out DIR
        (PAI Lite: START.md + PAI_CONTEXT.md for a chat-app Project)
  python -m packages.onecore.cli add|replace|pending|forget|chats|doctor|
        nightly ...  (everyday commands, see packages/capsule/userops.py)
  python -m packages.onecore.cli feedback|lesson|learn|rule|capture|lint ...
        (learning and upkeep: packages/capsule/learn.py, rules.py,
        capture.py, lint.py)

One config: --config, else $PAI_ONECORE_CONFIG, else $PAI_HOME/config.json
(PAI_HOME defaults to ~/.pai) when that file exists — what `init` writes.

Session identity (seat / host / rights) comes from the operator's
config file (--config or $PAI_ONECORE_CONFIG, "session" block); the
surface is always "cli". $PAI_SESSION_ID and $PAI_TURN_ID set the trace
session/turn. No identity is ever read from the command arguments; an
identity key smuggled through --input-json is rejected by the engine
(E_BAD_INPUT). Prints the envelope as RFC 8785 canonical JSON.
Exit code: 0 for any served status, 2 for ERROR, 3 for NO_ACCESS.
"""
import argparse
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import engine  # noqa: E402
import jcs  # noqa: E402

SURFACE = "cli"
ENV_CONFIG = "PAI_ONECORE_CONFIG"
ENV_HOME = "PAI_HOME"
USER_CMDS = ("add", "replace", "pending", "forget", "chats", "doctor",
             "nightly")
LEARN_CMDS = ("feedback", "lesson", "learn", "rule", "capture", "lint")


def pai_home():
    """The product's one home dir: $PAI_HOME, else ~/.pai."""
    return os.path.abspath(os.path.expanduser(
        os.environ.get(ENV_HOME) or os.path.join("~", ".pai")))


def default_config():
    """$PAI_ONECORE_CONFIG, else $PAI_HOME/config.json if it exists,
    else None (no session: every verb answers E_AUTH, as before)."""
    if os.environ.get(ENV_CONFIG):
        return os.environ[ENV_CONFIG]
    p = os.path.join(pai_home(), "config.json")
    return p if os.path.isfile(p) else None


def _capsule():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "capsule"))
    import capsule
    return capsule


def build_input(args):
    if args.cmd == "call":
        try:
            inp = json.loads(args.input_json)
        except ValueError:
            inp = {"__unparsable__": args.input_json}
        return args.verb, inp
    if args.cmd == "boot":
        inp = {}
        if args.domain is not None:
            inp["domain"] = args.domain
        if args.as_of is not None:
            inp["as_of"] = args.as_of
        return "pai_boot", inp
    if args.cmd == "recall":
        inp = {}
        if args.query is not None:
            inp["query"] = args.query
        for key in ("subject_ref", "max_bytes", "max_hits", "cursor",
                    "as_of"):
            v = getattr(args, key)
            if v is not None:
                inp[key] = v
        if args.open_items:
            inp["open_items"] = True
        if args.latest_claims:
            inp["latest_claims"] = True
        if args.include_unapproved:
            inp["include_unapproved"] = True
        if args.kinds is not None:
            inp["kinds"] = [k for k in args.kinds.split(",") if k]
        return "pai_recall", inp
    # Every flag given is passed through and the ENGINE decides (e.g.
    # --system with --as-of is E_BAD_INPUT, exactly as over MCP).
    inp = {"system": True} if args.system else {"ref": args.ref}
    if args.as_of is not None:
        inp["as_of"] = args.as_of
    return "pai_verify", inp


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["skills"]:
        try:
            import skills
        except ImportError:
            print("skills search is not part of this install", file=sys.stderr)
            return 2
        return skills.main(argv[1:])
    if argv[:1] == ["capsule"]:
        return _capsule().main(argv[1:])
    cfg_arg = None
    if argv[:1] == ["--config"] and len(argv) > 2 and \
            argv[2] in USER_CMDS + LEARN_CMDS:
        cfg_arg, argv = argv[1], argv[2:]
    if argv[:1] and argv[0] in USER_CMDS:
        _capsule()
        import userops
        return userops.main(argv[0], argv[1:], cfg_arg or default_config(),
                            pai_home())
    if argv[:1] and argv[0] in LEARN_CMDS:
        _capsule()
        if argv[0] in ("rule", "capture", "lint"):
            mod = __import__({"rule": "rules"}.get(argv[0], argv[0]))
            return mod.main(argv[1:], cfg_arg or default_config(),
                            pai_home())
        import learn
        return learn.main(argv[0], argv[1:], cfg_arg or default_config(),
                          pai_home())
    if argv[:1] == ["update"]:
        _capsule()
        import update
        return update.main(argv[1:])
    if argv[:1] == ["lite"]:
        _capsule()
        import lite
        rest = argv[1:]
        if "--config" not in rest and default_config():
            rest = rest + ["--config", default_config()]
        return lite.main(rest)
    if argv[:1] == ["init"]:
        return _capsule().main(argv)
    ap = argparse.ArgumentParser(prog="onecore",
                                 description="PAI One Core read verbs")
    ap.add_argument("--config", default=default_config())
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("boot")
    p.add_argument("--domain")
    p.add_argument("--as-of", dest="as_of")
    p = sub.add_parser("recall")
    p.add_argument("query", nargs="?")
    p.add_argument("--subject-ref", dest="subject_ref")
    p.add_argument("--kinds")
    p.add_argument("--max-bytes", dest="max_bytes", type=int)
    p.add_argument("--max-hits", dest="max_hits", type=int)
    p.add_argument("--cursor")
    p.add_argument("--open-items", dest="open_items", action="store_true")
    p.add_argument("--include-unapproved", action="store_true",
                   help="also show notes the person has not approved")
    p.add_argument("--latest-claims", dest="latest_claims",
                   action="store_true")
    p.add_argument("--as-of", dest="as_of")
    p = sub.add_parser("verify")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--ref")
    g.add_argument("--system", action="store_true")
    p.add_argument("--as-of", dest="as_of")
    p = sub.add_parser("call")
    p.add_argument("verb", choices=engine.VERBS)
    p.add_argument("--input-json", dest="input_json", required=True)
    args = ap.parse_args(argv)

    verb, inp = build_input(args)
    cfg, session = {}, None
    if args.config:
        try:
            cfg = engine.load_config(args.config)
        except (OSError, ValueError):
            cfg = {}
    turn = os.environ.get("PAI_TURN_ID", "1")
    session = engine.session_from_config(
        cfg.get("session"), SURFACE,
        session_id=os.environ.get("PAI_SESSION_ID"),
        turn_id=int(turn) if turn.isdigit() else 1)
    env = engine.Engine(cfg).call(verb, session, inp)
    out = jcs.canonicalize(env) + b"\n"
    sys.stdout.buffer.write(out)
    sys.stdout.buffer.flush()
    return {"ERROR": 2, "NO_ACCESS": 3}.get(env["status"], 0)


if __name__ == "__main__":
    sys.exit(main())
