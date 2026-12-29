# PAI: an assistant that remembers you and finishes the job

**Public beta.** PAI gives an AI agent your memory, hands on your computer and a way of working for whole jobs. Your memory is kept on your own computer.

## New in 0.38.0 (Windows)
- **Install with one line.** Paste it into PowerShell and answer two questions. Nothing has to be unblocked, and it is also how you update.
- **Tell us what broke, in two clicks.** `pai report`, or **Something went wrong?** at the bottom of TOM, makes a short text about the fault. None of your notes, chats, file names or folder names are in it, you see all of it first, and PAI sends nothing by itself.
- **Two new kinds of work, fifteen in all.** A podcast episode counts as out only when a player that opens the feed plays it to the end. A price forecast is written down before the window opens, and scored afterwards.
- **Fewer false alarms.** When Facebook or a shop shows a program less than it shows you, PAI no longer calls that a mistake; it asks for other proof. A scheduled post is looked at when its time has come.
- **Looking and selling, closer to how people do it.** A limit for each thing you look for, offers a little over it shown with the difference, and prices from your own list.
- **Work moves with you.** A job from a backup first looks whether a step already went out before it does it again, and the files it needs come along.
- **Is it getting better?** `pai job week` shows for each kind of work how often it was right the first time, how long PAI kept the agent waiting, and whether this week beats the ones before or there are too few jobs to tell.
- **Kinder to new and slow computers.** TOM waits for a computer that is still busy starting up, and starts from a PowerShell 7 window. If Windows stops a part of Claude's kit, PAI says so in plain words and names the other AIs.
- **Going back is safer.** `pai update rollback` brings the version before back, and jobs it cannot read wait for the newer one instead of stopping the others.

Our own trials so far, on one Windows 10 PC with made-up notes and jobs: an update from 0.20.1 was cut off half way, refused while PAI was at work, finished, taken back to 0.20.1 and done again, and then uninstalled and installed. Notes, talks, key, limits and begun jobs were there after every step. A fresh install took 24 seconds on a PC that had Python and a signed-in Codex, and 41 seconds after the first message there was an Excel table with the right total from four made-up files. Look at what it made before you send, post or pay.

## What came with 0.20.1
- **Use the plan you already pay for.** PAI can think with Codex on your ChatGPT plan or Grok on your Grok plan: no key and no cost per task, only the plan's own limits. Claude with your own API key still works. When one is used up in the middle of the work, another one you have used before goes on.
- **Ready in minutes.** The install asks two things, who does the thinking and how far PAI may act, and opens TOM, the chat page, with example jobs to tap. It gets Codex or Grok for you, after your yes, and opens their sign-in.
- **A talk has no length limit.** Every message, step and result stays word for word in a book on your computer. PAI looks things up there instead of shortening a long talk to a summary.
- **Jobs with proof.** Many kinds of work, from receipts and mail to posting on several channels and answering comments. PAI checks the result before it says done, and never repeats a step that already went out.
- **Your memory moves with you.** `pai backup` puts everything PAI knows into one file, with a password if you want; `pai restore` opens it on the next computer. Keys and sign-ins stay behind.
- **One board for all your agents.** With `pai live on`, Claude Code, Codex and Grok follow the same wishes and hear who is working on which file.
- **Plain words when something goes wrong.** No internet, a used-up plan, an expired sign-in, a file that is open in Excel: PAI says what happened and the one thing to do. Then say `go on`, and the work continues where it stopped.
- **It says when it does not know.** When its book only has something similar, about another person, date or number, PAI is told so before it answers.
- **Song reels and lessons.** `pai job reel` makes a short video in which each sung line gets its own frame, on your computer and for free. What went wrong in one job is noted and shown when the next one of that kind begins.

**What you need:** a Windows 10 or 11 PC, and one AI account to do the thinking. One is enough:
- **ChatGPT Plus or higher.** PAI works through Codex, and OpenAI lists that program for Plus and up. On Free or Go it may not work.
- **A Grok account.** PAI works through Grok Build; xAI decides how much each plan gets.
- **A Claude API key.** This one costs money for each task. A Claude Pro or Max plan does not work here.

**Get it, the short way:** open the Start menu, type `PowerShell`, press Enter, paste this line and press Enter. Windows then has no downloaded file to stop.
```
irm https://raw.githubusercontent.com/tantanpq/PAI/main/get.ps1 | iex
```
[What this line does](../get.ps1)

**Or by hand:** download `PAI-0.38.0.zip` from [Releases](https://github.com/tantanpq/PAI/releases), extract it and double-click **Install PAI**. No admin rights. [Full guide](packages/installer/README.en.md) · [Tóm tắt tiếng Việt](packages/installer/README.vi.md)

**Your first job.** Put a few receipts, photos or PDFs, in your Downloads folder and tap the first example in TOM. Nothing at hand? The example about the late invoice needs no files.

### If Windows stops the file
PAI is a small beta and not signed yet, so Windows does not know it. Go on only when the zip came from the [Releases](https://github.com/tantanpq/PAI/releases) page.
- *"Windows protected your PC"*: choose **More info**, then **Run anyway**. *"The publisher could not be verified"*: choose **Run**.
- *"Smart App Control blocked ..."* (some Windows 11 PCs) has no such button. Delete the extracted folder, right-click the zip, choose **Properties**, tick **Unblock**, press **OK**, and extract it again. Leave Smart App Control on. Or use the one-line install. With Claude as the brain, this protection may also stop a part of Claude's kit; Codex works. We tried this on test machines with Windows' own sample of these rules, not on a PC with Smart App Control itself: if something is still stopped, please [tell us](https://github.com/tantanpq/PAI/issues/new?template=bug.yml).
- *Windows on ARM* (Snapdragon PCs): choose Codex. Claude's kit is not made for it yet. If the install says TOM was not installed, run it once more.

**Coming from an older version?** Do the same. Your notes, chats, key and settings stay, and `pai update rollback` brings the old version back.

**Good to know:** a backup holds what PAI knew at that moment. If a job was still running, look at what already went out after the backup before you let PAI go on with it on the next computer.

**Not tried yet:** a Windows 11 PC in daily use (on GitHub's Windows 11 test machine the install works; we could not open TOM's page there), and a person who has never seen PAI installing it alone. Tell us what breaks.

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

The memory does not use the network unless you switch `pai link` on. Connected agents and the AI that thinks for PAI send what they read to the company that runs them; PAI's hands open the web pages a job needs. Your data lives in `~/.pai` (or `$PAI_HOME`).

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
- It is new. The tests cover Linux and Windows; a real agent has used it over Tailscale on one Windows 10 PC.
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

The source in this folder is MIT licensed (see [LICENSE](LICENSE)). The 0.38.0 package is free to install and use; the parts that are new in it are not open source yet, and the pai-cp part (`app/cp/core`) is under the PolyForm Shield License 1.0.0, with its text in the package. Node.js and Playwright come under their own licenses, also in the package.

The rest of the repository follows [LICENSE.md](../LICENSE.md).
