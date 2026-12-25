# PAI — your own memory for any AI

**Public beta.** PAI keeps what you want your AI to remember on your own computer, with a source and a date for every fact, and hands it to whichever AI you use (ChatGPT, Claude, a CLI agent). Change AI and PAI stays with you.

What it does today:
- `pai add` / `pai replace`: write down a fact or a decision; a newer one replaces an older one and the history stays.
- `pai recall` / `pai boot`: what your AI reads before it answers, with sources it can check (`pai verify`).
- `pai lite export --lang en`: files for a ChatGPT or Claude Project, no install needed on their side. It writes four: two to upload (`START.md`, `PAI_CONTEXT.md`), one to paste into the Project instructions (`PROJECT_INSTRUCTIONS.txt`), and one to keep for yourself (`SELF_CHECK.md`, the answers to check the assistant).
- Notes an AI writes through `pai add` wait for you: they are not recalled until you approve them (`pai pending notes`, then `pai pending approve` with the note's id). This holds unapproved text back by default; it is not a guarantee against prompt injection.
- `pai feedback`, `pai lesson`: PAI learns from your corrections and feedback, on your machine only.
- `pai update`: install a new version; if it breaks `pai doctor`, PAI goes back to the old one by itself.
- `pai link` (**experimental, off until you switch it on**): lets an AI agent on another machine work on this computer, with or without MCP. You choose how far, per agent: look at files in one folder, write there too, run commands that each wait for your yes, or full access that ends after 8 hours. `pai link off` ends all of it. Details in section 5 of the [install guide](packages/installer/README.en.md).

PAI can also notice a wish you repeat and suggest it as a rule. Treat that as a hint only: in our test it caught 22 of 60 labelled cases.

PAI does not use the network unless you switch `pai link` on. Your data lives in `~/.pai` (or `$PAI_HOME`).

## Try it (2 minutes, Python 3.10+)
```sh
git clone https://github.com/tantanpq/pai.git && cd pai/beta
python pai.py init
python pai.py add "Garden" "Water the plants on Wednesday." --decision
python pai.py recall "water"
python pai.py doctor
```
In a terminal the answers are short lines (`[C-0001] 2026-12-24  Water the plants on Wednesday.`); add `--json` for the full record.

If an AI agent runs these commands for you (no terminal attached), what it adds waits for you: a plain note gets a `C-` id marked `"trust": "model"` and `pai recall` leaves it out (it says that one matching note waits; `unapproved: 1` with `--json`); a `--decision` gets a waiting `Q-` id instead. Approve either one yourself in a terminal: `python pai.py pending notes`, then `python pai.py pending approve C-0001` (or `Q-0001`).

Windows installer (no admin): download `PAI-0.3.1.zip` from [Releases](https://github.com/tantanpq/PAI/releases), then see [packages/installer/README.en.md](packages/installer/README.en.md) · Tiếng Việt: [README.vi.md](packages/installer/README.vi.md).

## Before you switch `pai link` on
- A command you say yes to runs with all of your rights on the computer. Read it first. At level 4 (`full`) nothing asks you.
- It uses your own Tailscale network or ssh; PAI itself listens only on this computer (127.0.0.1).
- It is new. The tests cover Linux and Windows; a real agent has used it over Tailscale on one Windows 10 PC. Double-clicking **Install PAI** and installing on a PC without Python have not been tried by a person yet.
- It does not include a computer-control package (pai-cp). It can connect one you already have.
- Found a security problem in it? Do not write the details in a public issue; see [SECURITY.md](../SECURITY.md).

## Help make it better
This is a beta. We want to hear what breaks and what you wish it did.
- Used it for a week? Fill in the [Trial report](https://github.com/tantanpq/PAI/issues/new?template=trial-report.yml) (about 3 minutes, never asks for anything you wrote into PAI).
- Something wrong: open an [issue](https://github.com/tantanpq/pai/issues/new/choose), or run `pai feedback "..."` then `pai feedback export feedback.json --all` and attach the file. It holds only the feedback you chose and doctor's OK/FAIL lines, never what you wrote into PAI.
- Ideas and questions: [Discussions](https://github.com/tantanpq/pai/discussions).
- See [CONTRIBUTING.md](../CONTRIBUTING.md).

## Tests
```sh
CABINET_CLAIMREG_PATH="$PWD/vendor/claimreg.py" python -I -m unittest discover -s packages/capsule/tests
python packages/link/tests/test_link.py
```

This folder is MIT licensed (see [LICENSE](LICENSE)); the rest of the repository follows [LICENSE.md](../LICENSE.md).
