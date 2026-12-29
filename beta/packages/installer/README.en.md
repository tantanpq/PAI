# PAI: an assistant that remembers you and finishes the job

A chatbot answers. PAI gives the AI agent you already use what it takes to do the work:

- **One memory for all your agents.** Facts, decisions with their reasons, your habits and standards. One agent can go on where another stopped, from the proof it left, not from its word.
- **Hands on your computer.** Your Windows apps, web pages, files, video and sound tools and your printer. PAI reads an app or page as text, does several steps at once and checks each one. One switch says how far it may go, and your passwords stay with you.
- **Whole jobs.** You name a theme: it designs the worksheets, checks every answer, shows you the set, prints it and compares the printer's page count. Or it makes the morning's news video, cuts a reel from music you own, lists a camera for sale, or prepares a claim before its deadline.
- **On its own, on time.** Jobs can start by themselves. When there is nothing good to post, it stops instead of filling the slot.
- **You keep the say.** Money, your name and your taste always wait for you, and "done" needs proof that PAI looked at.

## Start here: three steps, no admin rights
**What you need:** a Windows 10 or 11 PC, and one AI account to do the thinking. One is enough:
- **ChatGPT Plus or higher.** PAI works through Codex, and OpenAI lists that program for Plus and up. On Free or Go it may not work.
- **A Grok account.** PAI works through Grok Build; xAI decides how much each plan gets.
- **A Claude API key.** This one costs money for each task. A Claude Pro or Max plan does not work here.

**The short way:** open the Start menu, type `PowerShell`, press Enter, paste this line and press Enter. It does steps 1 and 2 below, and Windows has no downloaded file to stop:
```
irm https://raw.githubusercontent.com/tantanpq/PAI/main/get.ps1 | iex
```
It takes the zip from our Releases page, checks that it arrived unchanged, and needs no admin rights. You can [read it first](https://github.com/tantanpq/PAI/blob/main/get.ps1). By hand it goes like this:

1. **Download** the newest `PAI-x.y.z.zip` from [Releases](https://github.com/tantanpq/PAI/releases), right-click it, choose **Extract all**, and open the `PAI` folder.
2. **Double-click `Install PAI`.** If Windows warns about the file, see below. If Python is missing, PAI offers to install it. Then it asks two things:
   - **Who does the thinking?** Codex on your ChatGPT plan or Grok on your Grok plan (no cost per task), or Claude with your own API key (each task costs money). PAI looks which one is here, and after your yes it gets the one you choose and opens the sign-in page.
   - **How far may PAI act?** Press Enter for `ask`: PAI works, and asks before anything is sent, paid or deleted.
3. **TOM opens in your browser.** Say what you need done, or tap one of the examples. Next time: the TOM icon on your Desktop.

**If Windows stops the file.** PAI is a small beta and not signed yet, so Windows does not know it. Go on only when the zip came from the [Releases](https://github.com/tantanpq/PAI/releases) page.
- *"Windows protected your PC"*: choose **More info**, then **Run anyway**. *"The publisher could not be verified"*: choose **Run**.
- *"Smart App Control blocked ..."* (some Windows 11 PCs) has no such button. Delete the extracted folder, right-click the zip, choose **Properties**, tick **Unblock**, press **OK**, and extract it again. Leave Smart App Control on. Or use the one line above. With Claude as the brain, this protection may also stop a part of Claude's kit; Codex works. We tried this on test machines with Windows' own sample of these rules, not on a PC with Smart App Control itself: if something is still stopped, please [tell us](https://github.com/tantanpq/PAI/issues/new?template=bug.yml).
- *Windows on ARM* (Snapdragon PCs): choose Codex. Claude's kit is not made for it yet.

**Your first job.** Put a few receipts, photos or PDFs, in your Downloads folder and tap the first example in TOM. Nothing at hand? The example about the late invoice needs no files.

If something is not right, `pai doctor` says what, `pai report` makes a text you can send us with nothing private in it, and `pai help` lists all commands. Both work in any new terminal window.

The rest of this page is for later. A good second step is `pai start`: it takes your first note and gives Claude Code, Codex or Grok, if you use them yourself, the same memory (section 5). The light package has no TOM and no hands on your apps; there you work with `pai claude`.

## Where your data stays
PAI keeps what you want your AI assistant to remember: facts, decisions and open work. Everything stays **on your computer**. There is no cloud server of PAI's, no account and no sync. What leaves it: what the AI you chose has to read for your task goes to the company that runs it, like anything you type to it. The same goes for agents you connect (section 5), files you upload to ChatGPT or Claude yourself, and what you open with `pai link` (section 6).

## 1. Install by hand, and other ways
1. Install Python 3.10 or newer from https://www.python.org/downloads/. During setup, tick **"Add python.exe to PATH"**.
2. Open the unzipped `PAI` folder, right-click an empty spot, choose **Open in Terminal**, and type:
   ```
   powershell -ExecutionPolicy Bypass -File install.ps1
   ```
3. Open a new terminal and type `pai claude`. It asks who does the thinking and takes your first task.

You can also type these yourself:
```
pai demo       # two minutes on made-up notes: how the shared memory works
pai start      # your first note, and your other AI agents
pai review     # what agents proposed: yes or no, one at a time
pai doctor     # every line should say [OK]; a [WARN] time zones line is fine
```

If you want PAI to refresh your PAI Lite files every night, install with `install.ps1 -NightlyTask`. The task runs hidden, as you, and only touches your own PAI folder. Without that switch, PAI creates no task.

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

**Tell one, all of them know.** `pai live on` goes further: say "from now on, answer me in short" to Claude Code, and Codex and Grok follow it from their next message on. They also hear who is changing which file. `pai live` shows what is shared, `pai live off` stops it. What is shared with an agent is sent to the company that runs it.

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
It knows thirteen kinds of work: receipts and bills into a table with totals, a messy folder into clear names and an index, a pile of mail into a list with dates and drafted answers, a daily news video, a music reel, posting to several channels, answering comments, hunting for a home or a used thing to buy, printed worksheets, selling a thing, forms and claims, making a song, and scanning a book printed on both sides with a one-sided feeder: you load the paper and turn the stack, it puts every page in its place. With `pai connect` (section 5) you can also just ask your agent for one.

- **Proof, not words.** PAI plays the video, opens the public page and compares the printer's page count, also with the print log Windows keeps, if it is on. "Done" means that every step was proven; `pai job status J-0001` shows with what.
- **Your yes.** Anything public, paid or in your name waits for you in `pai job inbox`. `pai job allow news-video` lets one kind of job publish without asking, and with PAI's hands on `auto` (section 8) all of them do; `pai job disallow news-video` keeps the question for one. Money and your name always wait.
- **Nobody marks their own work.** A separate agent, which sees only the finished video, worksheets or letter and what it was made from, scores it. `pai job judge-agent codex` picks another one for that. Nobody has listened to the sound until you do.
- **Better every week, in numbers.** `pai job week` shows for each kind of work how many jobs were right the first time, how often something missed, how long they took and how long PAI itself kept the agent waiting, and whether this week is better than the weeks before or there are too few jobs to tell. `pai job told J-0001 --minutes 3 --worst "asked twice"` adds what PAI cost, `--wrong "old price"` a fault found after the job was done; the next job of that kind reads it.
- **Never twice.** Before posting, the agent has to say so. If it dies in the middle, the next one must look before it does anything.
- **Every day on its own:** `pai job agent claude`, then `pai job every news-video --at 05:45 --by 07:00 topic="AI" channels=youtube`, then `pai job auto on`. The computer has to be on and you signed in. The agent may then run commands in your account while nobody watches, and uses your plan with its company.
- **Your own way of working:** copy a folder from `app/packages/job/packs` to `%USERPROFILE%\.pai\jobs\packs` and change it.

When PAI's hands are on (section 8), the agent acts through them and PAI keeps the answers as proof.

Video and sound need [ffmpeg](https://ffmpeg.org). PAI brings no accounts and no passwords: the agent uses what you are signed in to, and tells you when a login is needed.

## Feedback and updates
- PAI got something wrong or missed it: `pai feedback "what you want to say"`. Add `--kind good|bug|idea` if it fits. Feedback stays on your machine.
- When you fix something PAI remembered with `pai replace`, PAI records it as a correction to learn from.
- To send feedback to whoever gave you PAI: `pai feedback export feedback.json --all` (or `--ids F-0001,F-0002`). The file holds only the feedback you chose, without keys, paths or your account's name, and doctor's OK/FAIL verdicts; none of your notes. Sending it is your choice.
- A new version: finish what PAI is doing, extract the new zip and double-click **Install PAI**, as the first time. Your notes, chats, key and choices stay, and it asks nothing you have answered before. If it is cut off, run it again. To go back to the version before: `pai update rollback`, and the same once more to return.

- A new computer, or just to be safe: `pai backup` puts everything PAI knows into one file: notes, talks, jobs, lessons, what you asked for in general. On the other computer, `pai restore FILE.zip`. Keys, sign-ins and switches stay behind. Add `--lock` to put a password on it (AES-256): it then opens only with that password, which PAI does not keep. Without it anyone who has the file can read it. `pai backup daily D:\PAI-backups` does it by itself every day and keeps the newest 7.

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

On `ask`, PAI makes new documents and tables without a question. It asks before it runs a command or changes a file that was there. The question is a small window on your screen; when nobody answers within two minutes, PAI does what it can without it and tells you what waits.

It is off until you choose. Questions appear in a small window with what PAI is about to do and what it wrote; you press Yes or No. An agent cannot answer for you or turn the switch.

- **Web pages** open in a browser window of PAI's own (Chrome or Edge). Your everyday browser and its tabs are not touched. Sign in there once to the accounts PAI should use; you type the password, PAI never does.
- **Windows apps** are used as they are, one agent at a time. Press Escape twice to stop everything.
- **Who uses it:** your connected agents (section 5) get it as `pai_hands`, jobs (section 7) use it by themselves. `pai hands log` shows what was done and what you were asked.
- **App packs**, when your package has them, know one service well. At 2 each action of a pack asks you.
- Buttons are told apart by their words, in English and Vietnamese. In an app in another language, or one that hides its buttons, stay at 1 or watch it work. This stops mistakes; it cannot stop a bad program that already runs as you.

What the browser and apps showed stays in `%USERPROFILE%\.pai\hands` on your computer, with PAI's own browser sign-ins. Do not share that folder.

## 9. Who does the thinking, and what it costs
`pai claude brain choose` shows the list from the install again; in TOM it is the list beside Send.

**Claude with your own API key**
```
pai claude           a chat window, also in the Start menu as "PAI Claude"
pai claude spent     what it cost this month
pai claude limit 100 5     at most $100 a month, and $5 for one message
```
No Claude app is needed. The first time, PAI downloads Anthropic's Agent SDK (about 160 MB, and two small tools for Excel files) and asks for your key: create one in the Claude Console, copy it, paste it into the window and press Enter. The key is encrypted for your Windows account and only goes to Anthropic.

Claude gets your notes (section 5), jobs (section 7) and hands (section 8), and follows the same switch. At 3 it works without asking, and still asks before a command that deletes or a change to a file outside its own folder. Its folder is `%USERPROFILE%\.pai\claude\work`. To let it do the jobs of section 7: `pai job agent claude-api`.

**Codex instead of Claude, on your ChatGPT plan.** If Codex is installed on this computer and signed in with ChatGPT, it can do the thinking: no key, no cost per message, only your plan's own limits. `pai claude brain codex` changes it for the window and for jobs, `pai claude brain claude` changes it back; in TOM it is the list beside Send. The book, your wishes, the memory and `pai hands` stay the same, and a talk that one began the other goes on with. Codex only thinks here: PAI reads, writes and runs for it, and asks you before something is deleted. Grok works the same way on your Grok plan: `pai claude brain grok`, once Grok Build is installed and you ran `grok login`. When a plan or Claude's month is used up in the middle of the work, Codex or Grok goes on from there and says so, if you have used that one before. Claude never takes over by itself, because it costs money. `pai claude brain switch off` turns this off.

A new chat knows what Claude did for you lately and which files came out of it, so you can say "the table from yesterday, without the taxi". `pai claude recent` shows that list, `pai claude recent off` empties it.

**A talk has no length limit.** Other programs shorten a long talk to a summary, and the details are gone. PAI writes every message, step and result word for word into a book on your computer. When Claude's page gets full, it gets a clean one from the book: the end of the talk in full, a list of what you asked before, and whatever the book has about your new message. The rest it looks up itself, in this talk and in all others. When something was changed later, the newer words come along. And before Claude asks you a question, PAI looks whether the book already answers it.
```
pai book                    how much is in it
pai book find WORDS         look something up, with or without accents
pai book open NUMBER        one entry in full
pai book wishes             what you asked for in general: "always ..."
pai book check              is every entry still as it was written
pai book forget "TEXT"      take every entry with this text out, for good
```
Claude still reads only so much at once, so a question about everything at the same time ("how often did I ever ...") takes it several look-ups. The book is `%USERPROFILE%\.pai\book`; keys PAI recognizes are blanked, everything else is there as it was said, so do not share that folder. Deleting a chat in TOM does not take it out of the book.

**TOM, the chat page.** The full package puts a TOM icon on your Desktop. It opens a page in your browser, served from your own computer only, with your chats in a list, what Claude is doing right now, a Stop button and what this month cost. It uses what you chose at the install, with the same limits and switch, and never sees a key. Windows only, and not from an administrator window. Its chats are in `%LOCALAPPDATA%\PAI\tom-home`.

Have another chat screen of your own? It can use this Claude without a window: `pai claude help`, under CHAT.

What it cost is an estimate made on this computer. The bill is in the Claude Console; set a limit there too if the money must never pass it.

## 10. Uninstall
```
powershell -ExecutionPolicy Bypass -File $env:LOCALAPPDATA\PAI\uninstall.ps1
```
This disconnects every agent (also the ones from `pai connect` and `pai live on`) and removes the program, TOM (its chats stay), its tasks and the PATH entry. If you install PAI again, it finds your data. If the install said it used another folder, take `uninstall.ps1` from there. **Your data** in `%USERPROFILE%\.pai` (or `PAI-Data`, if the install said so) is kept. Delete that folder yourself if you want it gone.

## License
Free to install and use. The memory part is open source under the MIT License at https://github.com/tantanpq/PAI/tree/main/beta; the other parts of PAI are not open source yet. PAI's hands (`app/cp/core`) are under the PolyForm Shield License 1.0.0, see `app/cp/LICENSE`. Node.js and Playwright come under their own licenses, beside them in `app/cp`.

## If something is wrong
Type `pai report` in a new terminal window, or open **Something went wrong?** at the bottom of TOM. You see the whole text first; after your yes it is copied and the page to send it opens. PAI sends nothing by itself.

The report holds versions, settings, which checks passed and where in PAI's own program something broke. Your notes, chats, file and folder names, error messages and account names are not in it. In what you type yourself, PAI takes out keys, paths, mail addresses, long numbers and your account's name; look it over anyway, because everyone can read that page. It needs a free GitHub account.
