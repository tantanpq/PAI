# PAI: an assistant that remembers you and finishes the job

A chatbot answers. PAI gives the AI agent you already use what it takes to do the work:

- **One memory for all your agents.** Facts, decisions with their reasons, your habits and standards. One agent can go on where another stopped, from the proof it left, not from its word.
- **Hands on your computer.** Your Windows apps, web pages, files, video and sound tools and your printer. PAI reads an app or page as text, does several steps at once and checks each one. One switch says how far it may go, and your passwords stay with you.
- **Whole jobs.** You name a theme: it designs the worksheets, checks every answer, shows you the set, prints it and compares the printer's page count. Or it makes the morning's news video, cuts a reel from music you own, lists a camera for sale, or prepares a claim before its deadline.
- **On its own, on time.** Jobs can start by themselves. When there is nothing good to post, it stops instead of filling the slot.
- **You keep the say.** Money, your name and your taste always wait for you, and "done" needs proof that PAI looked at.

Start with the memory (sections 1 to 5) and hand over a whole job when you like (section 7). The full package brings PAI's hands along (section 8); the light one is the same PAI without them, and says so in `pai hands`.

## Where your data stays
PAI keeps what you want your AI assistant to remember: facts, decisions and open work. Everything stays **on your computer**. There is no cloud server, no account and no sync. Only the files you upload to ChatGPT or Claude yourself leave your machine, and what you let an AI agent read if you use `pai connect` (section 5) or `pai link` (section 6); both are off until you turn them on.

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
   pai start
   pai doctor
   ```
   You are done when every line of `pai doctor` says `[OK]`. A `[WARN] time zones` line is fine.

If you want PAI to refresh your PAI Lite files every night, install with `install.ps1 -NightlyTask`. The task runs hidden, as you, and only touches your own PAI folder. Without that switch, PAI creates no task.

### Your first five minutes
The quick install starts these for you; you can also type them yourself:
```
pai demo       # two minutes on made-up notes: see what PAI does
pai start      # your first note, your AI agent, and what to try next
pai review     # what agents proposed: yes or no, one at a time
```
`pai demo` never opens your own notes. `pai start` connects an agent only after you say yes, and you can run it again whenever you are not sure what comes next.

## 2. Write down what to remember
```
pai add "Home" "Home wifi password changed on 1 Dec."
pai add "Trip" "Decided: Da Lat, first week of March." --decision
pai replace C-0002 "Decided: moved to the second week of March."
```
**When your AI writes instead of you.** Lines you type in the terminal are yours. Lines an AI app writes through `pai add` are kept apart: the assistant does not read them back until you approve them. Say yes or no to each with `pai review`. An AI cannot replace what you said, make a decision or set a rule, and text from a web page or email always waits:

```
pai review                     # one at a time: y or n
pai pending                    # the plain list; pai pending approve Q-0001 signs one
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
pai lite export --out $env:USERPROFILE\Desktop\PAI-Lite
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

## 5. Connect an AI agent on this computer (new)
So that Claude Code, Codex, Grok Build or Antigravity looks things up in PAI by itself, and you stop repeating to one what you told another:
```
pai connect claude        # or: codex, grok, agy
pai connect check         # is it connected, and has it been used?
```
PAI shows what it will change and asks first. It registers a small local server with the agent and adds a short set of rules to the agent's own instructions. Open a new session in the agent and ask about something you saved.

- **The agent proposes, you decide.** When you make a decision in the chat, the agent hands it in as a note. It counts after your yes in `pai review`; the next agent then gets the new version.
- **Small helpings.** The agent asks PAI with its task and gets only the notes that task needs, not your whole history. See one yourself: `pai context "What is the party budget?"`. `pai context report` shows how much was handed out this month.
- **Reading only:** `pai connect claude --read-only`.
- **Undo:** `pai connect off claude`. Do this before you uninstall PAI. Your notes stay.
- **Another agent:** `pai connect other` prints the settings and rules to paste.

What an agent reads from PAI is sent to the company that runs it, like anything you type to it. An agent can still skip the rules now and then: if it answers without an [ID], ask it to look in PAI.

## 6. Let an AI agent work on this computer (optional, experimental)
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
- Agents at level 3 and 4 can also use PAI's hands, as far as `pai hands` allows (section 8). Have a pai-cp of your own? `pai link cp FOLDER` uses that one instead.

## 7. Hand over a whole job (new)
Each job comes with a way of working taken from jobs that were really finished. `pai job show NAME` also says which hands it uses: your computer, your printer, or your accounts through pai-cp.
```
pai job packs                                  what it knows
pai job show news-video                        what it needs from you
pai job start news-video topic="AI" channels=youtube
pai job inbox                                  what waits for your yes
```
It knows eleven kinds of work: receipts and bills into a table with totals, a messy folder into clear names and an index, a pile of mail into a list with dates and drafted answers, a daily news video, a music reel, posting to several channels, printed worksheets, selling a thing, forms and claims, making a song, and scanning a book printed on both sides with a one-sided feeder: you load the paper and turn the stack, it puts every page in its place. With `pai connect` (section 5) you can also just ask your agent for one.

- **Proof, not words.** PAI plays the video, opens the public page and compares the printer's page count, also with the print log Windows keeps, if it is on. "Done" means that every step was proven; `pai job status J-0001` shows with what.
- **Your yes.** Anything public, paid or in your name waits for you in `pai job inbox`. `pai job allow news-video` lets one kind of job publish without asking; money and your name always wait.
- **Nobody marks their own work.** A separate agent, which sees only the finished video, worksheets or letter and what it was made from, scores it. `pai job judge-agent codex` picks another one for that. Nobody has listened to the sound until you do.
- **Never twice.** Before posting, the agent has to say so. If it dies in the middle, the next one must look before it does anything.
- **Every day on its own:** `pai job agent claude`, then `pai job every news-video --at 05:45 --by 07:00 topic="AI" channels=youtube`, then `pai job auto on`. The computer has to be on and you signed in. The agent may then run commands in your account while nobody watches, and uses your plan with its company.
- **Your own way of working:** copy a folder from `app/packages/job/packs` to `%USERPROFILE%\.pai\jobs\packs` and change it.

When PAI's hands are on (section 8), the agent acts through them and PAI keeps the answers as proof.

Video and sound need [ffmpeg](https://ffmpeg.org). PAI brings no accounts and no passwords: the agent uses what you are signed in to, and tells you when a login is needed.

## Feedback and updates
- PAI got something wrong or missed it: `pai feedback "what you want to say"`. Add `--kind good|bug|idea` if it fits. Feedback stays on your machine.
- When you fix something PAI remembered with `pai replace`, PAI records it as a correction to learn from.
- To send feedback to whoever gave you PAI: `pai feedback export feedback.json --all` (or `--ids F-0001,F-0002`). The file holds only the feedback you chose and doctor's OK/FAIL verdicts, nothing you wrote into PAI. Sending it is your choice.
- A new version: `pai update check PAI-x.y.z.zip`, then `pai update apply PAI-x.y.z.zip`. If the new version makes `pai doctor` show a new failure, PAI goes back to the old one by itself. To go back yourself: `pai update rollback`. Your data is never touched.

## 8. PAI's hands: one switch
```
pai hands            the switch, also in the Start menu as "PAI hands"
```
| Switch | What PAI may do |
|---|---|
| 0 off | nothing; what is running stops |
| 1 look | open and read pages and windows, change nothing |
| 2 ask | work, and ask you before anything is sent, posted, uploaded, paid, signed or deleted |
| 3 auto | send and post without asking; money, signing and deleting still ask |

It is off until you choose. Questions appear in a small window with what PAI is about to do and what it wrote; you press Yes or No. An agent cannot answer for you or turn the switch.

- **Web pages** open in a browser window of PAI's own (Chrome or Edge). Your everyday browser and its tabs are not touched. Sign in there once to the accounts PAI should use; you type the password, PAI never does.
- **Windows apps** are used as they are, one agent at a time. Press Escape twice to stop everything.
- **Who uses it:** your connected agents (section 5) get it as `pai_hands`, jobs (section 7) use it by themselves. `pai hands log` shows what was done and what you were asked.
- **App packs**, when your package has them, know one service well. At 2 each action of a pack asks you.
- Buttons are told apart by their words, in English and Vietnamese. In an app in another language, or one that hides its buttons, stay at 1 or watch it work. This stops mistakes; it cannot stop a bad program that already runs as you.

What the browser and apps showed stays in `%USERPROFILE%\.pai\hands` on your computer, with PAI's own browser sign-ins. Do not share that folder.

## 9. Claude with your own API key
```
pai claude           a chat window, also in the Start menu as "PAI Claude"
pai claude spent     what it cost this month
pai claude limit 100 5     at most $100 a month, and $5 for one message
```
No Claude app is needed. The first time, PAI downloads Anthropic's Agent SDK (about 160 MB, and two small tools for Excel files) and asks for your key: create one in the Claude Console, copy it, paste it into the window and press Enter. The key is encrypted for your Windows account and only goes to Anthropic.

Claude gets your notes (section 5), jobs (section 7) and hands (section 8), and follows the same switch. At 3 it works without asking, and still asks before a command that deletes or a change to a file outside its own folder. Its folder is `%USERPROFILE%\.pai\claude\work`. To let it do the jobs of section 7: `pai job agent claude-api`.

A new chat knows what Claude did for you lately and which files came out of it, so you can say "the table from yesterday, without the taxi". `pai claude recent` shows that list, `pai claude recent off` empties it.

**TOM, the chat page.** The full package puts a TOM icon on your Desktop. It opens a page in your browser, served from your own computer only, with your chats in a list, what Claude is doing right now, a Stop button and what this month cost. Paste the key into PAI Claude once; TOM uses the same Claude, limits and switch, and never sees the key. Windows only, and not from an administrator window. Its chats are in `%LOCALAPPDATA%\PAI\tom-home`.

Have another chat screen of your own? It can use this Claude without a window: `pai claude help`, under CHAT.

What it cost is an estimate made on this computer. The bill is in the Claude Console; set a limit there too if the money must never pass it.

## 10. Uninstall
```
powershell -ExecutionPolicy Bypass -File $env:LOCALAPPDATA\PAI\uninstall.ps1
```
This disconnects every agent and removes the program, TOM (its chats stay), the nightly task and the PATH entry. If the install said it used another folder, take `uninstall.ps1` from there. **Your data** in `%USERPROFILE%\.pai` (or `PAI-Data`, if the install said so) is kept. Delete that folder yourself if you want it gone.

## License
Free to install and use. The memory part is open source under the MIT License at https://github.com/tantanpq/PAI/tree/main/beta; the other parts of PAI are not open source yet. PAI's hands (`app/cp/core`) are under the PolyForm Shield License 1.0.0, see `app/cp/LICENSE`. Node.js and Playwright come under their own licenses, beside them in `app/cp`.

## If something is wrong
Run `pai doctor` and send the `[FAIL]` lines to whoever gave you PAI. Those lines never include anything you wrote into PAI.
