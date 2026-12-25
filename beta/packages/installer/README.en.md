# PAI: a private memory for your AI assistant

PAI keeps what you want your AI assistant to remember: facts, decisions and open work. Everything stays **on your computer**. There is no server, no account and no sync. Only the files you upload to ChatGPT or Claude yourself ever leave your machine.

## 1. Install (about 5 minutes, no admin rights)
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

## Feedback and updates
- PAI got something wrong or missed it: `pai feedback "what you want to say"`. Add `--kind good|bug|idea` if it fits. Feedback stays on your machine.
- When you fix something PAI remembered with `pai replace`, PAI records it as a correction to learn from.
- To send feedback to whoever gave you PAI: `pai feedback export feedback.json --all` (or `--ids F-0001,F-0002`). The file holds only the feedback you chose and doctor's OK/FAIL verdicts, nothing you wrote into PAI. Sending it is your choice.
- A new version: `pai update check PAI-x.y.z.zip`, then `pai update apply PAI-x.y.z.zip`. If the new version makes `pai doctor` show a new failure, PAI goes back to the old one by itself. To go back yourself: `pai update rollback`. Your data is never touched.

## 5. Uninstall
```
powershell -ExecutionPolicy Bypass -File $env:LOCALAPPDATA\PAI\uninstall.ps1
```
This removes the program, the nightly task and the PATH entry. **Your data** in `%USERPROFILE%\.pai` is kept. Delete that folder yourself if you want it gone.

## If something is wrong
Run `pai doctor` and send the `[FAIL]` lines to whoever gave you PAI. Those lines never include anything you wrote into PAI.
