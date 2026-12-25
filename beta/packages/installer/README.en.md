# PAI: a private memory for your AI assistant

PAI keeps what you want your AI assistant to remember: facts, decisions and open work. Everything stays **on your computer**. There is no cloud server, no account and no sync. Only the files you upload to ChatGPT or Claude yourself leave your machine, and what you let an AI agent read if you switch on `pai link` (section 5, off until you do).

## 1. Install (about 5 minutes, no admin rights)
**The quick way:** unzip `PAI-x.y.z.zip`, open the `PAI` folder and double-click **Install PAI**. It offers to install Python if you have none, sets everything up and checks it. If Windows warns about the file, choose **More info**, then **Run anyway**, only when you got the zip from someone you trust.

**By hand:**
1. Install Python 3.10 or newer from https://www.python.org/downloads/. During setup, tick **"Add python.exe to PATH"**.
2. Download the newest `PAI-x.y.z.zip` from [Releases](https://github.com/tantanpq/PAI/releases) and unzip it, for example onto your Desktop.
3. Open the unzipped `PAI` folder, right-click an empty spot, choose **Open in Terminal**, and type:
   ```
   powershell -ExecutionPolicy Bypass -File install.ps1
   ```
4. Close the terminal, open a new one, and type:
   ```
   pai init
   pai doctor
   ```
   You are done when every line of `pai doctor` says `[OK]`. A `[WARN] time zones` line is fine.

If you want PAI to refresh your PAI Lite files every night, install with `install.ps1 -NightlyTask`. The task runs hidden, as you, and only touches your own PAI folder. Without that switch, PAI creates no task.

## 2. Write down what to remember
```
pai add "Home" "Home wifi password changed on 1 Dec."
pai add "Trip" "Decided: Da Lat, first week of March." --decision
pai replace C-0002 "Decided: moved to the second week of March."
```
**When your AI writes instead of you.** Lines you type in the terminal are yours. Lines an AI app writes through `pai add` are kept apart: the assistant does not read them back until you approve them. See them with `pai pending notes` and approve with `pai pending approve C-0005`. An AI cannot replace what you said, make a decision or set a rule, and text from a web page or email always waits:

```
pai pending                    # what is waiting for you
pai pending approve Q-0001     # or: reject
```

**Upkeep.** `pai lint` lists contradictions, old facts and dead references; it changes nothing. `pai forget C-0001 --purge --yes` removes the words for good and tells you if any file still holds them (backups and files you uploaded to a chat app are not covered).

**Rules.** `pai rule add "Keep reports short"` makes a standing rule. If you turn on `pai capture on`, PAI keeps the prompts you type (on this machine only, 90 days, secrets removed) and proposes a rule once you have asked for the same thing in 3 sessions. You sign it with `pai rule confirm R-0001`. Capture is off until you turn it on.

Each line gets an ID such as `C-0001`. When you `replace` a line, the old one is kept and marked as replaced, so the assistant can tell what is current and what is history.

Never put passwords, one-time codes or card numbers into PAI.

## 3. Bring in old chats (optional, on your machine)
1. Download your data export. In ChatGPT: Settings → Data controls → Export. In Claude: Settings → Privacy → Export data. You get a .zip file.
2. Type:
   ```
   pai chats import $env:USERPROFILE\Downloads\export.zip
   ```
3. Open `%USERPROFILE%\.pai\inbox\chats.md`. It lists your chats with the first question of each. For anything worth keeping, use `pai add` yourself. PAI never turns chats into data on its own, and this list is never sent anywhere.

## 4. Use it with ChatGPT or Claude (PAI Lite)
```
pai lite export --lang en --out $env:USERPROFILE\Desktop\PAI-Lite
```
This writes four files into the `PAI-Lite` folder:
- `PROJECT_INSTRUCTIONS.txt`: paste it into the Project instructions;
- `START.md` and `PAI_CONTEXT.md`: upload both to the Project;
- `SELF_CHECK.md`: **keep it on your computer**. It holds 5 questions with the expected answers, so you can check the assistant.

Then:
1. Create a private Project in ChatGPT or Claude. Do not share it.
2. Paste `PROJECT_INSTRUCTIONS.txt` into the instructions.
3. Upload `START.md` and `PAI_CONTEXT.md`.
4. Ask the 5 questions from `SELF_CHECK.md`, one at a time. It passes when all 5 answers are right and carry their [ID].

When you add new things, run the export again. The nightly task does this for you if you turned it on; its files are in `%USERPROFILE%\.pai\lite\latest`. Then replace the old `PAI_CONTEXT.md` in the Project with the new one. Never keep two at once.

## 5. Let an AI agent work on this computer (optional, experimental)
This part is new and has been tried on few computers so far. Start at level 1 or 3, and tell us what breaks.

For an agent that runs somewhere else, with or without MCP. Nothing is open until you do this:
```
pai link
```
It asks a few questions, then gives you a short text. Paste it into the agent's chat; the agent runs the two lines on its own machine and is connected.

| Level | What the agent can do |
|---|---|
| 1 look | list, search and read files in the folder you choose |
| 2 work | 1 + write files there (PAI keeps the old copy) |
| 3 ask | 2 + commands, screenshots and pai-cp actions. **Each one waits for your yes** in a window on your screen |
| 4 full | all of it without asking. Ends by itself after 8 hours |

```
pai link                      who is connected, and how far
pai link level mybot look      change the level, at once
pai link revoke mybot          that agent is out, and what it was running stops
pai link off                  everyone is out. pai link on: back on
pai link log                  what was asked and done
```
**How the agent gets here:** through your own Tailscale network (easiest), over an ssh connection your computer opens to the agent's machine, or through your computer's ssh server with a key that can do nothing but this. PAI itself never listens on a network.

**Good to know**
- At level 3, once you say yes to a command, it runs as you and can reach everything you can. Read it first. The same goes for everything at level 4: choose it only for an agent you trust that far.
- At level 2 the agent can change scripts in that folder. Do not choose a folder whose programs you run without looking.
- Files that usually hold passwords or keys (`.env`, `id_rsa` ...) stay closed below level 4. The agent reads your PAI memory only if you allow it: `pai link memory mybot on`.
- After a restart, type `pai link on`, or let it start with Windows: `pai link autostart on`. After `pai update`, type `pai link on` once.
- Have pai-cp? `pai link cp FOLDER` lets agents at level 3 and 4 use it.

## Feedback and updates
- PAI got something wrong or missed it: `pai feedback "what you want to say"`. Add `--kind good|bug|idea` if it fits. Feedback stays on your machine.
- When you fix something PAI remembered with `pai replace`, PAI records it as a correction to learn from.
- To send feedback to whoever gave you PAI: `pai feedback export feedback.json --all` (or `--ids F-0001,F-0002`). The file holds only the feedback you chose and doctor's OK/FAIL verdicts, nothing you wrote into PAI. Sending it is your choice.
- A new version: `pai update check PAI-x.y.z.zip`, then `pai update apply PAI-x.y.z.zip`. If the new version makes `pai doctor` show a new failure, PAI goes back to the old one by itself. To go back yourself: `pai update rollback`. Your data is never touched.

## 6. Uninstall
```
powershell -ExecutionPolicy Bypass -File $env:LOCALAPPDATA\PAI\uninstall.ps1
```
This disconnects every agent and removes the program, the nightly task and the PATH entry. **Your data** in `%USERPROFILE%\.pai` is kept. Delete that folder yourself if you want it gone.

## If something is wrong
Run `pai doctor` and send the `[FAIL]` lines to whoever gave you PAI. Those lines never include anything you wrote into PAI.
