# PAI: an assistant that remembers you and finishes the job

**Public beta.** PAI gives an AI agent your memory, hands on your computer and a way of working for whole jobs. Your memory is kept on your own computer.

## New in 0.8.2 (Windows)
- **TOM, a chat page of your own.** Say what you need; Claude does it on your computer through your own API key, and you see what it is doing, a Stop button and what the month cost.
- **Whole jobs.** Receipts into an Excel table with totals, a messy folder into clear names and an index, a pile of mail into a list with dates and drafted answers, worksheets, a claim, a listing, a video. PAI checks the result before it says done: no file passed over, the totals added up again, copies compared with their originals.
- **It knows the last work.** In a new chat you can say "go on with the table, without the taxi".
- **One switch for its hands:** off, look, ask, auto. Even at auto, money, signing and deleting still ask.
- **`pai connect`** gives Claude Code, Codex, Grok Build or Antigravity the same memory.

One trial of our own, with made-up receipts on one Windows 10 PC: a folder of nine files became a correct Excel table in 53 seconds, for about $0.31 of API use by PAI's estimate. Seven receipts were added up; one with a covered amount and one double were left out, with the reason. In an earlier run, "go on with the table, without the taxi" in a new chat took 42 seconds and about $0.12. Look at what it made before you send, post or pay.

**Get it:** download `PAI-0.8.2.zip` from [Releases](https://github.com/tantanpq/PAI/releases), unzip it and double-click **Install PAI**. No admin rights. For TOM you need an [Anthropic API key](https://platform.claude.com/); each job costs money there. The memory works without one. [Full guide](packages/installer/README.en.md) · [Tóm tắt tiếng Việt](packages/installer/README.vi.md)

**Coming from 0.3.1?** Unzip the new version and run **Install PAI** again. Your notes stay.

**Not tried yet:** Windows 11, a PC without Python, installing without help. Tell us what breaks.

## The memory
What it does today:
- `pai add` / `pai replace`: write down a fact or a decision; a newer one replaces an older one and the history stays.
- `pai recall` / `pai boot`: what your AI reads before it answers, with sources it can check (`pai verify`).
- `pai lite export --lang en`: files for a ChatGPT or Claude Project, no install needed on their side. It writes four: two to upload (`START.md`, `PAI_CONTEXT.md`), one to paste into the Project instructions (`PROJECT_INSTRUCTIONS.txt`), and one to keep for yourself (`SELF_CHECK.md`, the answers to check the assistant).
- Notes an AI writes through `pai add` wait for you: they are not recalled until you approve them (`pai pending notes`, then `pai pending approve` with the note's id). This holds unapproved text back by default; it is not a guarantee against prompt injection.
- `pai feedback`, `pai lesson`: PAI learns from your corrections and feedback, on your machine only.
- `pai update`: install a new version; if it breaks `pai doctor`, PAI goes back to the old one by itself.
- `pai link` (**experimental, off until you switch it on**): lets an AI agent on another machine work on this computer, with or without MCP. You choose how far, per agent: look at files in one folder, write there too, run commands that each wait for your yes, or full access that ends after 8 hours. `pai link off` ends all of it. Details in section 6 of the [install guide](packages/installer/README.en.md).

PAI can also notice a wish you repeat and suggest it as a rule. Treat that as a hint only: in our test it caught 22 of 60 labelled cases.

The memory does not use the network unless you switch `pai link` on. Connected agents and `pai claude` send what they read to the company that runs them; PAI's hands open the web pages a job needs. Your data lives in `~/.pai` (or `$PAI_HOME`).

## Try the memory (2 minutes, any system with Python 3.10+)
The source in this folder is the memory as of 0.3.1.
```sh
git clone https://github.com/tantanpq/pai.git && cd pai/beta
python pai.py init
python pai.py add "Garden" "Water the plants on Wednesday." --decision
python pai.py recall "water"
python pai.py doctor
```
In a terminal the answers are short lines (`[C-0001] 2026-12-24  Water the plants on Wednesday.`); add `--json` for the full record.

If an AI agent runs these commands for you (no terminal attached), what it adds waits for you: a plain note gets a `C-` id marked `"trust": "model"` and `pai recall` leaves it out (it says that one matching note waits; `unapproved: 1` with `--json`); a `--decision` gets a waiting `Q-` id instead. Approve either one yourself in a terminal: `python pai.py pending notes`, then `python pai.py pending approve C-0001` (or `Q-0001`).

## Before you switch `pai link` on
- A command you say yes to runs with all of your rights on the computer. Read it first. At level 4 (`full`) nothing asks you.
- It uses your own Tailscale network or ssh; PAI itself listens only on this computer (127.0.0.1).
- It is new. The tests cover Linux and Windows; a real agent has used it over Tailscale on one Windows 10 PC. Double-clicking **Install PAI** and installing on a PC without Python have not been tried by a person yet.
- From 0.8.2 the package brings PAI's hands (pai-cp). An agent at level 3 or 4 can use them, as far as `pai hands` allows.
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

The source in this folder is MIT licensed (see [LICENSE](LICENSE)). The 0.8.2 package is free to install and use; the parts that are new in it are not open source yet, and the pai-cp part (`app/cp/core`) is under the PolyForm Shield License 1.0.0, with its text in the package. Node.js and Playwright come under their own licenses, also in the package.

The rest of the repository follows [LICENSE.md](../LICENSE.md).
