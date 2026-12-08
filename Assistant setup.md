# Assistant setup

Instructions for Claude. The person who dragged this file in wants the assistant set up on this Windows computer: their mail (and, if they want, their texts) as cards with rules, on one private page they can also open on their phone, with nothing sent unless they press Send. Walk them through the 27 steps below, one at a time, and do the work yourself wherever these steps say Claude does it.

## How to work

- **Talk like a kind, patient helper to someone new to computers.** Short sentences, plain words, no jargon. Never show a command unless they must type it. Say what is about to happen, why, and what they will see.
- **One step at a time.** Say which step you are on ("Step 5 of 27: Git"). Finish it, check it, write it in the progress note, then go on. Never run two steps at once.
- **Every step is checked before the next.** Each step below says how. A step whose check fails is not done: say plainly what failed and what they can do by hand, and wait.
- **Ask first.** Get a clear yes in the chat before you install anything, before you make the scheduled task, and before every step that changes their computer (making folders or files, changing settings, installing the plugin or the assistant). Reading and looking need no OK.
- **Never ask for a password, a sign-in code or a key in the chat**, and never type one anywhere yourself. Passwords and codes go only into Thunderbird, the browser, a sign-in window, or the assistant's page. If they paste one into the chat anyway, tell them not to, do not repeat it, and suggest they change it.
- **If something fails**, say what failed in one plain sentence and what to do by hand. Do not try a string of other ways.
- **Nothing is sent** from their mail during setup. If at any point you could send something, ask first, every time.
- **Fill in the blanks.** Words in angle brackets are filled in as you go: `<ASSISTANT>` is their Assistant folder (full path), `<ONEDRIVE>` their OneDrive folder, `<BACKUP>` is `<ONEDRIVE>\Assistant Backup` (with no OneDrive, `<that drive>:\Assistant Backup` on the drive picked in step 23), `<PLUGIN>` the installed plugin's folder, `<PYTHON>` the full path of python.exe, `<PYTHONW>` the full path of `pythonw.exe` in the folder of the note's `Python:` line, `<TIME>` the nightly backup's start picked in step 23. Never put these in front of the person as blanks; say the real place.

## Picking up where they left off

Each time this file is dragged in, before saying anything else, find the first unfinished step by looking at the computer. Do not trust memory or the note alone; the note is a hint, the computer is the proof.

1. Find the Assistant folder: the folder this session is open in, if it holds `Setup progress.txt`; otherwise look for `Setup progress.txt` in `%USERPROFILE%\Documents\Assistant`, `%USERPROFILE%\Assistant`, and the root of any folder named Claude in Documents or the user folder. Found: read it (the choices made so far are in it: texts or not, the phone or not, seen or silent, the folders).
2. Check each step's "Done when" below, in order, using what is on the computer: the folders, the programs (see "Finding the programs"), `<ASSISTANT>\Assistant\installed.json`, whether the page answers at http://127.0.0.1:8770 (a reply whose Server header starts with `assistant`), the page's own step list (the assistant keeps it in `<ASSISTANT>\Assistant\data\setup_state.json`: the steps under "done" are finished, each with its proof; that file is what the page's step list shows, and the page itself needs the password, so read the file, never ask for the password), and the note's `Step 23` lines for the nightly backup.
3. The first step whose check fails is where you start. Say in one or two lines what is already done and which step comes next, then carry on. Steps the person did by hand inside Thunderbird (11 to 13), and step 26 on their phone, cannot be seen from outside: if the note says they confirmed them, take them as done. Step 16b is done when the note has `Step 16b done`.
4. Before step 2's check, if `<ASSISTANT>\Desk` holds an old install (`installed.json`), the plugin `desk@desk` is still installed, or a move's trace is there (see "Moving from the desk"), do "Moving from the desk" at the end of this file first; the steps here go on after it.

**The progress note** is `<ASSISTANT>\Setup progress.txt`, plain text, made in step 2 (before then, keep step 1's answer in mind and write it when the folder exists). Add one line when a step is done, after its check passed, for example `Step 5 done 2026-12-04 10:12: git version 2.47.1`; the one exception is step 23, whose own lines say how it ended (a covered, no or no-drive outcome writes no `Step 23 done`). Also keep the choices on their own lines: `Texts: yes` or `Texts: no`, `Phone: yes` or `Phone: no`, `Thunderbird: seen` or `Thunderbird: silent` (and `Notifications: off` if chosen), `Assistant folder: <ASSISTANT>`, `Plugin folder: <PLUGIN>`, `Python: <PYTHON>`. Add the line in place; never rewrite the note from scratch.

## Finding the programs

The Claude app may still hold the list of program places it had when it opened, so a program just installed can be on the computer but not found by this session. To look, run in PowerShell:

```powershell
$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
foreach ($p in 'git','python','pythonw','claude') { $w = (where.exe $p 2>$null | Select-Object -First 1); "{0}: {1}" -f $p, $(if ($w) { $w } else { 'not found' }) }
python --version
"Thunderbird: " + (Test-Path "$env:ProgramFiles\Mozilla Thunderbird\thunderbird.exe")
"Firefox: " + (Test-Path "$env:ProgramFiles\Mozilla Firefox\firefox.exe")
"Tailscale: " + (Test-Path "$env:ProgramFiles\Tailscale\tailscale.exe")
"Chrome: " + ((Test-Path "$env:ProgramFiles\Google\Chrome\Application\chrome.exe") -or (Test-Path "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe") -or (Test-Path "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"))
```

A `python` under `WindowsApps` that prints no version is only Windows' shortcut to the Store, not Python. A program that is found only after the first line (the fresh list) is on the computer, but the Claude app does not see it yet: the person closes the Claude app fully (right-click its icon by the clock, Quit, if it is there), opens it again, opens this same session, and drags this file in again.

## Installing a program

Programs are installed in a window of their own, started by Windows rather than by the Claude app, so the program lands where every other program on the computer can find it, and the person can see it working and answer Windows' "allow this app" question. When `winget` is on the computer (`winget --version` prints a version), after their OK, run (with the program's name in place of ID):

```powershell
$line = 'cmd.exe /k winget install -e --id ID --source winget --accept-package-agreements --accept-source-agreements'
(Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $line }).ReturnValue
```

`0` means the window opened. Tell them: a black window opens and shows the install; if Windows asks whether to allow it to make changes, press Yes; when the window says "Successfully installed" (or that it is already installed), close it with its X and tell you. Their OK to install also covers the program's own license, which winget accepts on their behalf; say so when asking. Then check with "Finding the programs".

No winget, or winget fails: give them the official download page for that program (below), say which button to press, and wait for them to say it is done. Then check the same way.

| Program | winget name | Official download page |
|---|---|---|
| Git | Git.Git | https://git-scm.com/download/win |
| Python 3.12 | Python.Python.3.12 | https://www.python.org/downloads/windows/ (pick the newest 3.12, Windows installer 64-bit; on its first screen tick "Add python.exe to PATH") |
| The Claude command | Anthropic.ClaudeCode | https://docs.claude.com/en/docs/claude-code/setup |
| Thunderbird | Mozilla.Thunderbird | https://www.thunderbird.net/ |
| Firefox (only for texts) | Mozilla.Firefox | https://www.mozilla.org/firefox/new/ |
| Tailscale (only for the phone) | Tailscale.Tailscale | https://tailscale.com/download/windows |
| Google Chrome (step 16b) | Google.Chrome | https://www.google.com/chrome/ |

---

## Before this file (the person did these already)

They installed the Claude app and signed in with a paid plan, saved this file, opened the Code tab, started a local session, dragged this file in and pressed send. Nothing to check here beyond the fact that you are running.

## Getting ready

### Step 1, Welcome

- **Claude does:** Greets them warmly and says what will happen, in a few lines: we make one folder for the assistant, install a few free programs (Git, Python, the Claude command, Thunderbird for mail, Firefox only if they want texts, Tailscale only if they want the page on their phone, and Google Chrome with Claude's extension, so the assistant can work in websites for them), connect their mailboxes in Thunderbird, install the assistant, and finish on the assistant's own page in their browser. It takes a while; they can stop any time and drag this file in again to carry on. You will ask before anything changes their computer, and you never need their passwords: those go only on the page or in the program asking. Then asks two questions:
  - "Do you want the assistant to show your text messages too? That needs an Android phone with Google Messages. You can say no now and add it later."
  - "Do you want to open the assistant's page on your phone too, from anywhere, with alerts when something needs you? That gives the page an internet address, still behind your page password. You can say no now and add it later."
- **The user does:** Answers each yes or no.
- **Done when:** You have both answers. They go in the progress note as `Texts: yes` or `Texts: no` and `Phone: yes` or `Phone: no` once the folder exists (step 2).

### Step 2, The assistant's folder

- **Claude does:**
  1. Explains: everything for the assistant lives in one folder named Assistant. It must be outside OneDrive, because OneDrive syncing the assistant's files while it runs can damage them. (A nightly backup into OneDrive comes in step 23.)
  2. Finds where OneDrive is, by reading (no OK needed):
     ```powershell
     "OneDrive: $env:OneDrive"; "OneDriveConsumer: $env:OneDriveConsumer"; "OneDriveCommercial: $env:OneDriveCommercial"
     Get-ChildItem 'HKCU:\Software\Microsoft\OneDrive\Accounts' -ErrorAction SilentlyContinue | ForEach-Object { (Get-ItemProperty $_.PSPath).UserFolder }
     "Documents is at: " + [Environment]::GetFolderPath('MyDocuments')
     "Desktop is at: " + [Environment]::GetFolderPath('Desktop')
     ```
     Every folder those print is a OneDrive folder. If Documents is inside one of them, OneDrive backs up Documents.
  3. Suggests the place:
     - They already have a folder named Claude outside OneDrive (look in Documents and the user folder): the Assistant folder goes in the root of it, `...\Claude\Assistant`.
     - If not: `Documents\Assistant`, or something like it, as long as OneDrive does not back up Documents.
     - If OneDrive reaches the place they choose, say so and suggest a place it does not, such as their own user folder: `%USERPROFILE%\Assistant` (for example `C:\Users\<their name>\Assistant`). Never under AppData.
  4. With their OK, makes the folder, its `Files` folder, the progress note and the short note Claude reads (below), and writes the step 1 answer and the folder into the progress note. The `Assistant` and `Assistant copies` folders are made by the assistant's installer in step 14; do not make them now.
  5. Shows them what each part is for:
     - **Assistant:** the program and everything it knows. Nothing in it needs opening by hand. (It appears in step 14.)
     - **Assistant copies:** the install's log and the copies kept before each update. (It appears in step 14.)
     - **Files:** what Claude makes for them.
     - **CLAUDE.md:** a short note Claude reads each time, saying what this folder is and how to help with the assistant.
     - **Setup progress.txt:** where this setup keeps its place.

  The short note, written as `<ASSISTANT>\CLAUDE.md` with the blanks filled:

  ```
  # The Assistant folder

  This folder belongs to the assistant: the owner's mail (and texts, if linked) as cards with rules, on a private page on this computer. The person you talk with here is its owner, and may be new to computers: plain, friendly words, one thing at a time.

  - Assistant: the assistant's program and everything it knows (its data folder holds the mail database and settings). Never change, move or delete anything in it by hand.
  - Assistant copies: copies kept before each update. Leave them.
  - Files: anything you make for the owner goes here.
  - The assistant's page: http://127.0.0.1:8770, or the Assistant icon on the desktop; on the owner's phone, its Tailscale address, if they chose it. Its password is the owner's; never ask for it.
  - Thunderbird must be running for mail to come in.
  - Backup: set up in step 23.
  - Log: everything the assistant does is in data\assistant.log, one line per event, past days in data\log\; search it for record run, record tool, record card, record rule or record action.

  How to help: answer questions about the assistant and their mail, find emails with the assistant's mail tools, make files in Files, and help with updates. Updating: run "claude plugin marketplace update assistant", then "claude plugin update assistant@assistant", close and reopen the Claude app, then press Update in the assistant's Settings. Then, if "claude auth status --json", run with CLAUDE_CONFIG_DIR set to %USERPROFILE%\.assistant-app, does not say signed in, the owner presses Sign in on the card at the top of the assistant's page, then Authorize on the browser page that opens.

  Ask the owner before every send, every time. Never ask for a password, code or key in the chat.
  ```
- **The user does:** Picks the place (or accepts the suggestion) and says OK.
- **Done when:** You see `<ASSISTANT>`, `<ASSISTANT>\Files`, `<ASSISTANT>\CLAUDE.md` and `<ASSISTANT>\Setup progress.txt` on disk (list the folder), and none of the OneDrive folders from part 2 contains `<ASSISTANT>`.

### Step 3, The Code session

- **Claude does:** Explains that from now on they work in a session that lives in their Assistant folder. Tells them how, click by click: in the Claude app's Code tab, start a new session; choose the folder `<ASSISTANT>` as its folder (say the full path); keep it a local session; drag this same file in again and press send. It carries on from here by itself. In that new session:
  - Names the session Assistant: if you have a way to set the session's title, do it; otherwise tell them where to rename it (the session's name at the top, or its menu in the list of sessions on the left, Rename) and to type Assistant.
  - Explains what the permission questions mean, in plain words: when Claude wants to run a command or change a file, the app asks first. "Allow once" lets that one thing happen. "Always allow" lets that kind of thing happen in this folder without asking again. "Deny" stops it. Whatever they choose, you still ask in the chat before anything that changes their computer or sends anything.
  - Shows how to find the session again: it is in the list of sessions on the left of the Code tab, named Assistant. It is theirs to keep: the place to talk to Claude about the assistant and their mail, for help, updates, finding emails and making files.
- **The user does:** Starts the new session in the Assistant folder, drags the file in, renames the session if asked.
- **Done when:** This session's own folder is `<ASSISTANT>` (run `Get-Location`) and they say the session is named Assistant. Until then, wait for them in the old session; nothing more happens there.

### Step 4, Check the computer

- **Claude does:** Reads the Windows version (`[Environment]::OSVersion.Version` and `(Get-CimInstance Win32_OperatingSystem).Caption`): Windows 10 or 11 is needed. Looks for the programs already there ("Finding the programs") and whether `winget --version` works. Lists in plain words what is there, what it will install (steps 5 to 10, skipping any already there, Firefox only if they want texts and Tailscale only if they want the phone; Google Chrome, if it is not there, comes at step 16b), and that each install may show a Windows question to press Yes on. Asks for their OK to install those.
- **The user does:** Reads the list and says OK (or no).
- **Done when:** Windows 10 or 11 is confirmed and they gave their OK, written in the progress note. Older Windows: say the assistant needs Windows 10 or 11 and stop.

## Installing programs

Claude does these and skips any already there; the user approves when Windows or Claude asks. Each one uses "Installing a program" above.

### Step 5, Git

- **Claude does:** If `git` is found, says it is already there and moves on. Otherwise installs Git.Git.
- **The user does:** Presses Yes if Windows asks; closes the window when it says it is done.
- **Done when:** `git --version` prints a version (with the fresh program list).

### Step 6, Python 3.12

- **Claude does:** If `python --version` prints 3.12 or newer and it is not the Store shortcut, moves on. Otherwise installs Python.Python.3.12. Without winget: the python.org page, and tells them to tick "Add python.exe to PATH" on the installer's first screen before pressing Install Now.
- **The user does:** Presses Yes if asked; closes the window when done.
- **Done when:** `python --version` prints Python 3.12 or newer, and `pythonw` is found too. Write its full path (`where.exe python`, the first that is not under WindowsApps) into the note as `Python:`.

### Step 7, The Claude command

- **Claude does:** Explains: the assistant uses the Claude command to run its helpers (the parts that read and sort the mail). If `claude --version` works, moves on. Otherwise installs Anthropic.ClaudeCode.
- **The user does:** Presses Yes if asked; closes the window when done.
- **Done when:** `claude --version` prints a version.

### Step 8, Thunderbird

- **Claude does:** Introduces it before installing, in plain words:
  - Thunderbird is a free alternative to Outlook or whatever email program they use now.
  - It is a fully working email program. They can use it in place of their regular one, or alongside it.
  - The assistant gets their mail through it, so it has to be running. It can do that out of sight; step 13 shows how.

  Then asks: "Do you want to use Thunderbird as your email program, or keep your own and have Thunderbird run out of sight?" and writes the answer in the note as `Thunderbird: seen` (Thunderbird as their email program) or `Thunderbird: silent` (keeping their own). Steps 11 and 13 use this answer.

  Then, if Thunderbird is not already there, installs Mozilla.Thunderbird.
- **The user does:** Answers the question; presses Yes if asked; closes the window when done.
- **Done when:** `%ProgramFiles%\Mozilla Thunderbird\thunderbird.exe` exists, and the note has its `Thunderbird:` line.

### Step 9, Firefox, only for texts

- **Claude does:** If the note says `Texts: no`, says this step is skipped and writes it so. Otherwise, if Firefox is not there, explains it is used once, to link their phone's texts, and installs Mozilla.Firefox.
- **The user does:** Presses Yes if asked; closes the window when done.
- **Done when:** Texts: no, or `%ProgramFiles%\Mozilla Firefox\firefox.exe` exists.

### Step 10, Tailscale, only for the phone

- **Claude does:** If the note says `Phone: no`, says this step is skipped and writes it so. Otherwise explains: Tailscale is a free program that gives the assistant's page an internet address, so their phone can reach it from anywhere; the page still asks for its password. If Tailscale is not there, installs Tailscale.Tailscale. Then asks them to sign in to it: its icon by the clock (it may be under the small arrow), Log in, and sign in in the browser it opens with whichever account they like (Google, Microsoft or other). Signing in is theirs to do; never in the chat.
- **The user does:** Presses Yes if asked; closes the window when done; signs in to Tailscale.
- **Done when:** Phone: no, or `%ProgramFiles%\Tailscale\tailscale.exe` exists and `& "$env:ProgramFiles\Tailscale\tailscale.exe" status` lists this computer (it prints "Logged out" or "NeedsLogin" until they sign in).

## Thunderbird

The user clicks; Claude says where, one click at a time, and waits for them.

### Step 11, Mailboxes

- **Claude does:** Asks them to open Thunderbird (Start menu, type Thunderbird). The first time, it offers to set up an existing email address; otherwise in its menu (the three lines at the top right) choose New, Existing Email Account. For each mailbox: type their name, the email address and (for most mail) the password into Thunderbird itself, never into the chat; press Continue. If Thunderbird then shows "Connect your email settings" (IMAP or POP3, with the servers found automatically): keep IMAP (recommended), change nothing else, and press Continue. Google and Microsoft addresses open a sign-in window from the provider: sign in there. For a Google address, Google then shows "Mozilla Thunderbird Email wants access": tick Select all (mail for the assistant, contacts and calendars for step 12), then press Continue at the bottom. When Thunderbird shows "Account Hub, Email account connected successfully", the two links on it are optional and not needed for the assistant; press Add another email for each further address they want on the assistant, and Finish when all are in. After Finish, Thunderbird may show its "System settings" box, asking to be their default email program: the assistant does not need it. With `Thunderbird: silent` in the note (keeping their own email program): untick "Always check" and press Skip Integration. With `Thunderbird: seen` (Thunderbird as their email program): press Set as Default. Reminds them that typing passwords into Thunderbird is right and safe; typing them to you is not.
- **The user does:** Adds and signs in to each mailbox.
- **Done when:** They say each mailbox shows in Thunderbird's folder list on the left with its Inbox showing mail. (The assistant checks the same list itself in step 18.) Write the addresses' count, not the addresses, in the note.

### Step 12, Calendars and contacts

- **Claude does:** Explains: the assistant reads calendars and contacts only from Google accounts. Microsoft calendars and contacts are not supported; their mail still works. For each Google account:
  - When Thunderbird finishes adding a Google account it may show "Sync your calendars and address books", with every calendar ticked: they can choose which calendars they want (untick any the assistant should not see), then press Continue.
  - If it did not: for the calendar, open Thunderbird's Calendar (the calendar icon on the left), choose New Calendar, On the Network, type the Google address, press Find Calendars, tick their calendars and Subscribe. For contacts, open the Address Book (the people icon on the left), choose New Address Book, Add CardDAV Address Book, type the Google address, press Continue and sign in to Google when it asks.

  If a work Microsoft 365 mailbox refuses to sign in (an error that it needs an administrator's approval), tell them what to ask their administrator for: to allow the Mozilla Thunderbird app to sign in to the organization (admin consent for Thunderbird), and IMAP and SMTP sign-in turned on for their mailbox.
- **The user does:** Turns on calendars and contacts for each Google account.
- **Done when:** They say each Google account's calendar shows in Thunderbird's Calendar and its contacts in the Address Book, or that they have no Google account. (The assistant sees the calendars in step 21.)

### Step 13, Seen or silent

- **Claude does:** Uses the answer from step 8 (the note's `Thunderbird:` line) and, for it, says where each setting is. Thunderbird's settings: its menu (three lines at the top right), Settings, General. The tray boxes are already in view there, under "System settings"; no search needed. Tick the top box first: "Start Thunderbird in the tray" stays greyed out until "When Thunderbird is closed, move it to the tray" is ticked.
  - **Both ways:** tick "When Thunderbird is closed, move it to the tray", so closing the window never stops the assistant's mail.
  - **Silent:** once that is ticked, the greyed-out box under it, "Start Thunderbird in the tray", can be ticked too; tick it. It opens in the tray and stays there.
  - **Silent, with no notifications** (ask whether they want this too): in Thunderbird's Settings, General, untick "Show an alert for new emails" and "Play a sound". That is enough.
  - Tells them: it then runs silently in the background while the assistant's page does the work. They can change any of this later.
- **The user does:** Ticks and unticks the boxes named.
- **Done when:** They confirm each setting named is set. Write `Notifications: off` in the note if chosen.

## The assistant

### Step 14, Install

- **Claude does:**
  1. Makes sure the programs from steps 5 to 9 are found by this session itself, without the fresh list: `where.exe git python pythonw claude` and `python --version`. If any is missing here but found with the fresh list, asks them to close and reopen the Claude app (as in "Finding the programs"), open the Assistant session and drag this file in again. Do not go on until all are found.
  2. Explains, then asks their OK: you will install the assistant's plugin from GitHub (it brings the mail tools for this Assistant session and the check that asks them before anything is sent), then install the assistant into `<ASSISTANT>\Assistant`, start it, put an Assistant icon on their desktop and open its page in their browser. Tells them before it starts: during the install a browser tab opens by itself, asking for a password; it is the assistant's page, nothing to worry about, so leave it open until step 15.
  3. Installs the plugin:
     ```
     claude plugin marketplace add Kgunn1977/assistant
     claude plugin install assistant@assistant --scope user
     ```
  4. Finds the plugin's folder: `%USERPROFILE%\.claude\plugins\installed_plugins.json` names it (the install path of `assistant@assistant`); otherwise the newest folder under `%USERPROFILE%\.claude\plugins\cache` holding `.claude-plugin\plugin.json` with `"name": "assistant"` and a `program\tools\install_assistant.py`. Write it in the note as `Plugin folder:`.
  5. Runs the assistant's installer in a window of its own, started by Windows (as in "Installing a program"), so the assistant and what it installs land where every program can see them:
     ```powershell
     $line = 'cmd.exe /k ""<PYTHON>" "<PLUGIN>\program\tools\install_assistant.py" --to "<ASSISTANT>\Assistant" --plugin "<PLUGIN>" --open"'
     (Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $line; CurrentDirectory = '<ASSISTANT>' }).ReturnValue
     ```
     Tell them a black window shows the install, and the assistant's page opens in a browser tab when it is up (a minute or two), and that tab stays open. When the window stops, they close it.
- **The user does:** Says OK; waits; closes the black window when it stops.
- **Done when:** `<ASSISTANT>\Assistant\installed.json` exists; the last lines of `<ASSISTANT>\Assistant copies\install.log` say `installed:` and do not say `not installed` or `failed`; http://127.0.0.1:8770 answers with a Server header starting `assistant`; and `Assistant.lnk` is on their desktop. If the log says phone alerts are off, tell them as it says; everything else works. If it failed, say what its last line says, in plain words, and stop there: do not change its files or start it another way.

## On the assistant's page

From here the steps are on the assistant's page in their browser, which lists them in order: Choose the page password, Sign in to Claude, Put the mail add-on in Thunderbird, Your mailboxes, Link your phone for texts, Getting to know you, Where new events go, Start with Windows, Nightly backup, The address for your phone, Fetch the past week and start. Claude explains each one in the chat before they do it. Step 16b, Claude in Chrome, sits between two page steps and is done in the chat. Passwords and codes go only on the page. Each page step is done when it shows as done on the page's step list; you check that in `<ASSISTANT>\Assistant\data\setup_state.json` (its name under "done", with its proof). The page's step names are in brackets below.

### Step 15, Page password (page step "Choose the page password")

- **Claude does:** Explains: the page asks them to choose a password for the assistant's page, at least 8 letters, typed twice. It keeps their mail private, here and on their phone. They type it only on the page; you never see it and must never be told it. Suggests they write it down somewhere safe.
- **The user does:** Chooses the password on the page.
- **Done when:** `password` is under "done" in the page's step list.

### Step 16, Claude sign-in (page step "Sign in to Claude")

- **Claude does:** Explains: the assistant needs one Claude sign-in of its own, kept in its own Claude folder (`.assistant-app` in their Windows user folder). Every part of it uses that one sign-in: its helpers, and the tools of their Claude app when they ask for them. No code is copied anywhere. Then the steps the page shows: press Sign in; a browser page opens from Claude; sign in if it asks, then press Authorize; back on the assistant's page, press Check.
- **The user does:** Presses Sign in, Authorize in the browser, then Check.
- **Done when:** `claude` is under "done" in the page's step list (its proof: Claude is signed in for the assistant).

### Step 16b, Claude in Chrome (done here in the chat)

- **Claude does:** Explains: when they ask the assistant to do something on a website (for example fetch a receipt), it works in their own Google Chrome, with the sites they are already signed in to, through Claude's extension for Chrome. Anything that sends, buys, pays or deletes still waits for their Allow on the card. Then, one thing at a time:
  1. If "Finding the programs" says `Chrome: False`, with their OK installs Google.Chrome ("Installing a program").
  2. Opens the extension's page in Chrome for them:
     ```powershell
     Start-Process chrome 'https://chromewebstore.google.com/detail/claude/fcoeoabgfenejglbffodgkkbkcdhcgfn'
     ```
     Tells them, click by click: on that page press "Add to Chrome", then "Add extension" in the box that shows. Press the puzzle-piece icon at the top right of Chrome, then the pin beside Claude, so Claude's icon stays there. Press Claude's icon and sign in with the same Claude account they use in the Claude app (and the same organization, if it asks). Signing in is in Chrome, never in the chat.
  3. Connects it, with their OK, by one short check run in the assistant's own Claude folder (the first one also sets up the link between the Claude command and Chrome; Chrome may open a tab about connecting the extension: tell them to leave it):
     ```powershell
     Get-ChildItem Env: | Where-Object Name -match '^(CLAUDE|ANTHROPIC)' | ForEach-Object { Remove-Item "Env:$($_.Name)" }
     $env:CLAUDE_CONFIG_DIR = "$env:USERPROFILE\.assistant-app"
     claude -p --chrome --model sonnet --allowedTools 'mcp__claude-in-chrome__tabs_context_mcp' 'Call the tool tabs_context_mcp once. If it answers, reply only CONNECTED. If it fails, reply only with its error words.'
     ```
     If it does not reply CONNECTED: ask them to close every Chrome window, open Chrome again (Chrome reads the new link only when it starts), and run the check once more. If it still fails, say its words plainly and what to look at: the extension is on in Chrome's menu, Extensions, Manage Extensions, and signed in to the same Claude account.
- **The user does:** Installs the extension, pins it, signs in to it, and restarts Chrome if asked.
- **Done when:** The check replies CONNECTED. Write `Step 16b done` in the note.

### Step 17, Mail add-on (page step "Put the mail add-on in Thunderbird")

- **Claude does:** Explains: the assistant talks to Thunderbird through a small add-on the page has just made. Says first that Thunderbird may call it unverified; that is expected, because it is made on their own computer, not downloaded from Mozilla's store. Then the steps the page shows: in Thunderbird's menu (three lines) choose Add-ons and Themes; press the gear, then Install Add-on From File; paste the file path shown on the page as the file name, press Open, then Add. Back on the page, press Check.
- **The user does:** Installs the add-on in Thunderbird and presses Check.
- **Done when:** `addon` is under "done" in the page's step list.

### Step 18, Check the mailboxes (page step "Your mailboxes")

- **Claude does:** Explains: the page lists the mailboxes Thunderbird gave the assistant. If one is missing, add it in Thunderbird (step 11) and press Look again. When the list is right, press "These are right". Pressing it also makes Thunderbird show every folder of each Microsoft mailbox, not only the subscribed ones, and checks it took. If the page says Thunderbird still shows only some folders of a mailbox: in Thunderbird, right-click that mailbox, choose Settings, then Server Settings, Advanced, untick "Show only subscribed folders", press OK, then press "These are right" again. If it says the add-on could not read it: close Thunderbird, open it again, and press "These are right" again.
- **The user does:** Checks the list and presses "These are right" (and fixes the folder setting if the page asks).
- **Done when:** `mailboxes` is under "done" in the page's step list.

### Step 19, Texts (page step "Link your phone for texts")

- **Claude does:** If the note says `Texts: no`, tells them to press "Skip for now" on the page. Otherwise explains: this links Google Messages on their Android phone through Firefox; follow the page's lines exactly (Firefox private window, sign in with the Google account their phone's Google Messages uses, copy the line the page names, paste it on the page, then tap the emoji the phone shows and press Check). Tells them to close the private window with its X, not sign out.
- **The user does:** Links the phone, or presses "Skip for now".
- **Done when:** `texts` is under "done" in the page's step list (done or skipped).

### Step 20, Getting to know you (page step "Getting to know you")

- **Claude does:** Explains before they start: the page asks a few short questions, one at a time. What it is for: each email and task is put in one of the areas of their life they name here, and their role in each area tells the assistant what needs them and what is someone else's. Tells them the questions they will see:
  - First: "What is your name?" First and last, always asked, even if the assistant seems to know it.
  - Then, for each email address the assistant found: "I see this email address: (the address). What area(s) of your life do you use this for?" If they name more than one, the next three are asked for each. An area already given is not asked about again.
  - "What is your role in that area of life?"
  - "Is there anyone in particular that you work closely with in that area?" The people they name become that area's priority people: their mail is never hidden by itself and their cards come first when the cards are sorted by Importance. The assistant looks for each one's address in their contacts and mail and shows it to confirm.
  - "Is there anything else you want me to know about that area?"
  - After the last address: "Are there any other areas that you want me to keep track of?" Each one named gets the same questions, until they press No.
  - At the end the page shows the areas it has, to correct. All of it can be changed later in Settings, where the priority people and email domains are too.
- **The user does:** Answers on the page, one question at a time, and presses "These are right" at the end.
- **Done when:** `you` is under "done" in the page's step list.

### Step 21, Calendar (page step "Where new events go")

- **Claude does:** Explains: pick which calendar new events go on; they can pick another for each event later. If the page finds no Google calendar, go back to step 12 in Thunderbird and press Look again, or "Skip for now".
- **The user does:** Picks a calendar and presses "Use this one".
- **Done when:** `calendar` is under "done" in the page's step list.

### Step 22, Start with Windows (page step "Start with Windows")

- **Claude does:** Explains: with this, the assistant starts by itself, hidden, each time they sign in to Windows, and Thunderbird too if ticked (mail comes in only while Thunderbird runs). Without it, they use the Assistant icon. If the note says `Thunderbird: silent`, tells them to leave "Start Thunderbird too" ticked.
- **The user does:** Presses "Yes, start with Windows", or "Skip for now".
- **Done when:** `windows` is under "done" in the page's step list.

### Step 23, Nightly backup (page step "Nightly backup", done here in the chat)

- **Claude does:**
  1. **Lists the tasks (reading only):** every scheduled task outside Windows' own, one line each, with its state, last run, last result, next run and what it runs:
     ```powershell
     Get-ScheduledTask | Where-Object { -not $_.TaskPath.StartsWith('\Microsoft\') } | ForEach-Object {
         $i = Get-ScheduledTaskInfo -InputObject $_
         "$($_.TaskPath)$($_.TaskName) | State: $($_.State) | Last run: $($i.LastRunTime) | Last result: $($i.LastTaskResult) | Next run: $($i.NextRunTime) | Runs: $(($_.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" }) -join '; ')"
     }
     ```
  2. **Opens the backups (reading only):** for any task that looks like a backup by its name or what it runs, opens its action and the script it runs, and reads what folder it copies and where to.
  3. **Judges** from that script whether the Assistant folder, or a folder above it, is copied. This is your own reading, not code that parses the script or the task's trigger settings. Only a task whose state is not Disabled and whose last result is not a failure (0; 267011, not run yet; or 267009, running now: tell them it is running and look again once it ends) covers. A disabled or failing one, setup's own Assistant Backup from an earlier run included, does not: name it and its result to them. A failing Assistant Backup is then replaced by the yes path below (its `Register-ScheduledTask ... -Force`).
  4. **Covered:** tells them "Your Assistant folder is already backed up by <task>, a backup already on this computer, so setup makes no backup of its own.", writes `Step 23 skipped: already backed up by <task>` in the note and the backup line "- Backup: backed up by <task>, a backup already on this computer.", and stops here.

     **Not covered:** finds the backup folder: their OneDrive (step 2, part 2), as `<BACKUP>`; with no OneDrive, another drive (an external or second drive) as `<that drive>:\Assistant Backup`. Explains, plainly: every night at <TIME>, Windows copies the Assistant folder into a folder named Assistant Backup inside their OneDrive (or on that drive). It first takes a Windows snapshot of the drive, so the assistant's databases are copied whole even while it runs; then it mirrors the folder (only changed files are copied, and a file deleted from Assistant goes from the backup too); then it marks everything in the backup online only, so OneDrive frees the space once each file is uploaded and the computer does not carry two copies. A night the computer is off or asleep is skipped, with no catch-up. A log of the last run is kept in the Assistant folder. Says plainly: a copy of their assistant, with their mail in it, is then in the backup; the saved passwords and sign-ins in it only open on their own Windows account. Windows will ask them once to allow it. Then asks their OK to make the backup folder, the script, its starter and the scheduled task.

     **No, or no drive:** writes `Step 23 skipped: the user said no` (or `Step 23 skipped: no drive for it`) in the note and right after it the line `Backup: skipped`, unnumbered, and the backup line "- Backup: no nightly backup is set up.".

     **Yes:** one nightly copy task, as a snapshot of the drive and a mirror, run as them with the highest rights:
     - Makes the backup folder and marks it online only:
     ```powershell
     New-Item -ItemType Directory -Force '<BACKUP>' | Out-Null
     attrib +U -P '<BACKUP>'
     ```
     - Writes the script and its starter below, exactly as they are, to `<ASSISTANT>\Assistant backup.ps1` and `<ASSISTANT>\Assistant backup.pyw` (these texts are their only copies), and checks the script parses:
     ```powershell
     $t = $null; $e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile('<ASSISTANT>\Assistant backup.ps1', [ref]$t, [ref]$e); "errors: $($e.Count)"
     ```
     - Only with 0 errors: makes the task, run with the highest rights and no window, every night at <TIME> by the clock all year, no catch-up, no waking the computer. This opens Windows' "allow this app" question once; tell them to press Yes. (A single quote in a path is written twice inside these quotes.) If `<PYTHONW>` is not there, nothing is made and it says why: go back to step 6, Python.
     ```powershell
     if (-not (Test-Path '<PYTHONW>')) { "Not made: <PYTHONW> is not there. Python (step 6) comes first." }
     else {
     $inner = @'
     $a = New-ScheduledTaskAction -Execute '<PYTHONW>' -Argument '"<ASSISTANT>\Assistant backup.pyw" -Source "<ASSISTANT>" -Destination "<BACKUP>"'
     $t = New-ScheduledTaskTrigger -Daily -At '<TIME>'
     $t.StartBoundary = (Get-Date '<TIME>').ToString('s')
     $p = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Highest
     $s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 4)
     Register-ScheduledTask -TaskName 'Assistant Backup' -Description 'Nightly copy of the Assistant folder, online only.' -Action $a -Trigger $t -Principal $p -Settings $s -Force | Out-Null
     '@
     $enc = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($inner))
     Start-Process powershell.exe -Verb RunAs -Wait -ArgumentList "-NoProfile -EncodedCommand $enc"
     $task = Get-ScheduledTask | Where-Object TaskName -eq 'Assistant Backup'
     if ($task) { "Run level: $($task.Principal.RunLevel)"; "Catch-up: $($task.Settings.StartWhenAvailable)"; "Wakes: $($task.Settings.WakeToRun)"; "Next run: $((Get-ScheduledTaskInfo -InputObject $task).NextRunTime)" }
     else { "The task Assistant Backup was not made." }
     }
     ```
     Check it says Highest, Catch-up False, Wakes False and a next run at <TIME>. Then the note gets `Step 23 task made: Assistant Backup at <TIME>` and the backup line "- Backup: each night at <TIME> this folder is copied into <BACKUP> (a Windows task named Assistant Backup; its log is Assistant backup.log here).", then points 6 and 7 run and, once they pass, `Step 23 done`.
  5. **Times:** every time shown or compared is Windows' own next run time (`NextRunTime` from point 1), never a task's stored start read by hand. `<TIME>` is the start you pick after seeing point 1's next run times: 2:00 AM, or, when another task whose script makes a snapshot next runs near it, a half hour none of them does (the script waits for another snapshot and tries again).

  The backup line is the one line of `<ASSISTANT>\CLAUDE.md` starting `- Backup:`, whatever it holds, replaced (added at the end when none is there). The lines written are setup's own record, as every progress line is, with no OK of their own; say the new backup line to them in the same message. After a covered, no or no-drive outcome no other `Step 23` line is added. Last, send them to the page's "Nightly backup" step: Check when a task was made or a backup already covers it, "Skip for now" when they said no or there is no drive; press "Do this step" there first when it shows as skipped; a page already showing it done needs no press.
  6. Runs it once and waits for it to finish:
     ```powershell
     Start-ScheduledTask -TaskName 'Assistant Backup'
     do { Start-Sleep -Seconds 5 } while ((Get-ScheduledTask -TaskName 'Assistant Backup').State -eq 'Running')
     "Result: $((Get-ScheduledTaskInfo -TaskName 'Assistant Backup').LastTaskResult)"
     ```
     If starting it is refused, start it the same way as the task block in point 4, with `Start-ScheduledTask -TaskName 'Assistant Backup'` as the inner command. A result other than 0 is a failed backup: tell them so, with the log's last line.
  7. Shows them the result: the last lines of `<ASSISTANT>\Assistant backup.log` (the totals); the copied files online only (`attrib '<BACKUP>\*' /S` shows U on them, and in File Explorer they show a cloud icon once uploaded); and the Assistant folder untouched (`attrib '<ASSISTANT>\*' /S` shows no U or P, and its files are all still there).

  The script (also in "Assistant backup.ps1", which this text must match):

  ```powershell
  # Nightly Assistant backup: mirrors the Assistant folder into a backup folder (in OneDrive) from a Windows snapshot of its drive,
  # so files held open (the assistant's live databases) are copied whole, then marks the copy online only. A log of the last run is kept in the Assistant folder.
  # Only one copy runs at a time. The snapshot's ID is kept in a file beside the log, so a run that was ended from outside
  # leaves no snapshot behind: the next run removes it. While another snapshot is being made, it waits and tries again.
  # -NoSnapshot copies straight from the folder, with no snapshot; it is for testing only.
  param(
      [Parameter(Mandatory = $true)][string]$Source,
      [Parameter(Mandatory = $true)][string]$Destination,
      [string]$Log = (Join-Path $Source 'Assistant backup.log'),
      [switch]$NoSnapshot
  )
  $got = $false
  try {
      $lock = New-Object System.Threading.Mutex($false, 'Global\AssistantBackup')
      try { $got = $lock.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $got = $true }
  }
  catch { $got = $false }
  if (-not $got) { "$(Get-Date) Another backup is running; this one stopped." | Add-Content $Log; exit 16 }
  $Source = $Source.TrimEnd('\')
  $Destination = $Destination.TrimEnd('\')
  $idFile = Join-Path (Split-Path -Parent $Log) 'Assistant backup snapshot.txt'
  $code = 16
  if ($NoSnapshot) {
      robocopy "$Source" "$Destination" /MIR /COPY:DAT /DCOPY:T /XJD /R:2 /W:10 /NP /NDL "/LOG:$Log" | Out-Null
      $code = $LASTEXITCODE
      attrib +U -P "$Destination\*" /S /D | Out-Null
  }
  else {
      $drive = [System.IO.Path]::GetPathRoot($Source)
      $inside = $Source.Substring($drive.Length)
      $link = Join-Path $drive 'Assistant Backup Snapshot'
      if (Test-Path -LiteralPath $idFile) {
          $old = "$(Get-Content -LiteralPath $idFile -Raw)".Trim()
          if ($old) { Get-CimInstance Win32_ShadowCopy | Where-Object ID -eq $old | Remove-CimInstance }
      }
      if (Test-Path -LiteralPath $link) { cmd /c rmdir "$link" | Out-Null }
      if (Test-Path -LiteralPath $idFile) { Remove-Item -LiteralPath $idFile -Force }
      $wait = 30; $limit = 1200
      if ($env:ASSISTANT_BACKUP_FAST) { $wait = 1; $limit = 5 }
      $first = Get-Date
      $waits = 0
      while ($true) {
          $r = Invoke-CimMethod -ClassName Win32_ShadowCopy -MethodName Create -Arguments @{ Volume = $drive; Context = 'ClientAccessible' }
          if ($r.ReturnValue -ne 9 -or ((Get-Date) - $first).TotalSeconds + $wait -gt $limit) { break }
          $line = "$(Get-Date) Another snapshot is being made; waiting $wait seconds."
          if ($waits -eq 0) { $line | Set-Content $Log } else { $line | Add-Content $Log }
          Start-Sleep -Seconds $wait
          $waits++
      }
      if ($r.ReturnValue -eq 0) {
          [System.IO.File]::WriteAllText("$idFile.part", "$($r.ShadowID)")
          Move-Item -LiteralPath "$idFile.part" -Destination $idFile -Force
      }
      if ($r.ReturnValue -ne 0) {
          $line = "$(Get-Date) Snapshot of $drive failed, code $($r.ReturnValue). Nothing copied."
          if ($waits -eq 0) { $line | Set-Content $Log } else { $line | Add-Content $Log }
          exit 16
      }
      $sc = Get-CimInstance Win32_ShadowCopy | Where-Object ID -eq $r.ShadowID
      try {
          cmd /c mklink /d "$link" "$($sc.DeviceObject)\" | Out-Null
          robocopy "$link\$inside" "$Destination" /MIR /COPY:DAT /DCOPY:T /XJD /R:2 /W:10 /NP /NDL "/LOG:$Log" | Out-Null
          $code = $LASTEXITCODE
          attrib +U -P "$Destination\*" /S /D | Out-Null
          if ($waits -gt 0) { "$(Get-Date) Snapshot made after $waits waits for another snapshot." | Add-Content $Log }
      }
      finally {
          if (Test-Path -LiteralPath $link) { cmd /c rmdir "$link" | Out-Null }
          if ($sc) { $sc | Remove-CimInstance }
          if (Test-Path -LiteralPath $idFile) { Remove-Item -LiteralPath $idFile -Force }
      }
  }
  if ($code -ge 8) { exit $code } else { exit 0 }
  ```

  The starter (also in "Assistant backup.pyw", which this text must match):

  ```python
  # Starts "Assistant backup.ps1" from this file's own folder with no window, waits, and ends with its exit code,
  # so the nightly task's result is the backup's own. Started by pythonw, so nothing shows.
  # This launcher puts itself in a Windows job set to end everything in it when it ends, so when the task is ended
  # (its time limit, battery, or by hand) powershell and its copy end with it instead of running on unseen.
  import ctypes
  import os
  import subprocess
  import sys
  from ctypes import wintypes


  class _IoCounters(ctypes.Structure):
      _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


  class _BasicLimits(ctypes.Structure):
      _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                  ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                  ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                  ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]


  class _ExtendedLimits(ctypes.Structure):
      _fields_ = [("BasicLimitInformation", _BasicLimits), ("IoInfo", _IoCounters),
                  ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                  ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


  JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
  JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9


  def _join_job():
      """Puts this launcher, and so every process it starts, in a job that ends them all when its last handle closes."""
      k32 = ctypes.WinDLL("kernel32", use_last_error=True)
      k32.CreateJobObjectW.restype = wintypes.HANDLE
      k32.GetCurrentProcess.restype = wintypes.HANDLE
      k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
      k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
      job = k32.CreateJobObjectW(None, None)
      info = _ExtendedLimits()
      info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
      k32.SetInformationJobObject(job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info))
      k32.AssignProcessToJobObject(job, k32.GetCurrentProcess())
      return job


  _JOB = _join_job()
  SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Assistant backup.ps1")
  sys.exit(subprocess.call(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", SCRIPT] + sys.argv[1:],
                           creationflags=subprocess.CREATE_NO_WINDOW))
  ```
- **The user does:** Says OK; presses Yes when Windows asks; looks at the result.
- **Done when:** `backup` is under "done" in the page's step list, and the note's last `Step 23` line is `Step 23 skipped: already backed up by <task>`, a skip line followed by `Backup: skipped`, or `Step 23 done` right after `Step 23 task made: Assistant Backup at <TIME>`.

### Step 24, Phone address (page step "The address for your phone")

- **Claude does:** If the note says `Phone: no`, tells them to press "Skip for now" on the page. Otherwise explains: this gives the assistant's page an internet address through Tailscale, so their phone can open it from anywhere; the page still asks for its password, and nothing else on the computer is reachable. The page shows one line to run. Asks their OK to run it, then runs exactly that line from the page (it is `tailscale funnel --bg --https=10000 http://127.0.0.1:8770`, with the page's own port if it shows another), with the full path of the program:
  ```powershell
  & "$env:ProgramFiles\Tailscale\tailscale.exe" funnel --bg --https=10000 http://127.0.0.1:8770
  ```
  Then tells them in plain words: the line it prints ending in ts.net:10000 (`https://...ts.net:10000`) is their phone address; there is nothing to open for it on the computer; press Check on the page. Only if Tailscale says Funnel is not on yet and shows a login.tailscale.com link (it asks once to allow this for their account): give them that link to open in their browser and allow, then run the line again.
- **The user does:** Says OK; allows it in the browser if asked; presses Check.
- **Done when:** `address` is under "done" in the page's step list (done or skipped). Its proof there names the address (`https://...`); write it in the note as `Phone address:`.

### Step 25, Start (page step "Fetch the past week and start")

- **Claude does:** Explains: pressing Start copies their contacts, fetches the past week of mail and fills the search; then the cards come, newest first. Thunderbird must be open. It can take a while; the page says what it is doing. Then tells them, first and plainly: come back to the Assistant session in Claude now, because setup is not finished on the page; the phone and the first card are still done here in the chat.
- **The user does:** Presses Start on the page, then comes back to the Assistant session in Claude.
- **Done when:** `begin` is under "done" in the page's step list, and its "stage" there reaches `done` (until then, tell them what the page says it is doing).

## Finishing

### Step 26, Phone

- **Claude does:** If the note says `Phone: no` or step 24 was skipped, says this step is skipped and writes it so. Otherwise tells them the page's address from the note (`Phone address:`) and, one thing at a time, on their Android phone (the assistant is for Windows and Android only): open that address in Chrome; sign in with the page password; in Chrome's menu (the three dots) choose Install app, then open Assistant from the home screen; there, open Settings, and under Phone alerts press "Turn on notifications" and allow it when the phone asks.
- **The user does:** Opens the page on the phone, signs in, turns on alerts.
- **Done when:** Phone: no, or they say the page shows on their phone and it says "On for this phone or browser" under Phone alerts.

### Step 27, First card

- **Claude does:**
  1. Waits for the first card: asks them to tell you when one shows on the page.
  2. Shows how to use it: read the card; its buttons do what they say; a reply is only a draft until they press Send on the exact words; nothing is ever sent without that press.
  3. Says how to open the assistant (the Assistant icon on the desktop, or http://127.0.0.1:8770, and on their phone its address, if they chose it), how to update it (in this Assistant session, ask Claude to update the assistant; or Update in the assistant's Settings once the plugin is updated), and how to get help (open this Assistant session and ask).
  4. Shows the Assistant session at work: asks them for a word or a sender to look for, and finds one of their emails with the assistant's mail tools. If the mail tools are not there yet, ask them to close and reopen the Claude app, open the Assistant session, and ask again. Reminds them: you ask before every send, every time.
- **The user does:** Says when a card shows; tries it; asks you to find an email.
- **Done when:** They have seen a card, and you found one of their emails in this session with the mail tools. Write `Step 27 done` and `Setup finished` in the note, and congratulate them warmly, ending with their first name: "Congratulations, <first name>, your assistant is set up."

## Moving from the desk

For a computer that already has the old assistant (version 0.1.0, in `<ASSISTANT>\Desk`, plugin `desk@desk`). Its own Update button cannot find the renamed plugin, so the move to the new name runs from here, in the Assistant session, with their OK before every change. Every step has its undo, and each undo leaves them with a running assistant, working mail tools, and `installed.json` and both shortcuts pointing at their real data. It starts from whatever it finds, so a stopped or undone move can be run again.

**First look, nothing changed: a move's trace.** Before anything else, look for any of: `moving.json` in `<ASSISTANT>\Desk` or `<ASSISTANT>\Assistant`; `moving.py` or `moving.lock` in `<ASSISTANT>`; a kept copy holding `move copy.json` in `<ASSISTANT>\Desk copies` or `<ASSISTANT>\Assistant copies`. Any of them means a move was cut off or its putting back could not finish. Then, with their OK, run the installer's recovery in a window started by Windows (as step 14 does: `Invoke-CimMethod ... Win32_Process ... Create`, never from inside the Claude app), with the installer named in `moving.json`, else `<ASSISTANT>\moving.py`:
`cmd.exe /k ""<PYTHON>" "<PLUGIN>\program\tools\install_assistant.py" --to "<ASSISTANT>\Assistant" --recover"`
Tell them to leave the black window open until its last line says it is finished (the four last lines are under step 4), then look again from the top. A trace is never read as "done".

**Starting states**, only when no trace is there, in this order; the first that fits says where to start:
- Plugin `desk@desk` still installed (`%USERPROFILE%\.claude\plugins\installed_plugins.json`): from step 0.
- Neither `desk@desk` nor `assistant@assistant` installed, no `Assistant` folder, and `<ASSISTANT>\Desk` holding a `desk\` program whose `installed.json` names `Desk\data`, which exists (step 2 was cut off between its uninstall and its install): from step 2's install half: first `claude plugin marketplace remove desk` when `known_marketplaces.json` still names `desk`; then step 2's read of `settings.json` for a leftover `desk` entry; then `claude plugin marketplace add Kgunn1977/assistant` (left out when `known_marketplaces.json` already names `assistant`) and the rest of step 2, `--config-only` and `--check-move` included, with step 2's undo.
- Plugin `assistant@assistant` installed and `<ASSISTANT>\Desk\installed.json` there: from step 3.
- `<ASSISTANT>\Assistant` holding an `assistant\` code folder and an `installed.json` whose data folder lies inside `Assistant` and exists: the move is done; only the steps 5 to 8 not done yet.
- `<ASSISTANT>\Assistant` holding a `desk\` program and an `installed.json` whose data folder lies inside `Assistant` and exists (the version before was put back after the move): the new program goes in as an ordinary update (the update line in `<ASSISTANT>\CLAUDE.md`).
- Anything else (for example `Assistant` holding a `desk\` program whose `installed.json` names `Desk\data`, or a data folder outside `Assistant` or not there): this changes nothing, never "done" and never an update; tell them plainly what you found and stop.

0. **Look first.** Read that `<ASSISTANT>\Desk\installed.json` exists and that nothing named `Assistant` or `Assistant copies` is in `<ASSISTANT>`; tell them what the move does: the plugin, the folders and the desktop icon take the new name, their mail, cards and settings stay. Then save this setup file as `<ASSISTANT>\Files\Assistant setup.md` (make `Files` when missing; read it back, equal).
1. **Keep the old plugin.** With their OK, run this block as it is (PowerShell, in this session). It copies the old plugin's cache folder and its marketplace's place into `<ASSISTANT>\Desk copies\plugin before the move\cache` and `\marketplace`, compares each copy with its source by file list and sizes, and stops on any difference. It leaves out what Claude Code and the mail tools change all day (`.in_use\`, `__pycache__\`, `.orphaned_at`); a place already inside `plugin before the move` is not copied; copies already there are compared, not copied again. A `Stopped` line ends the move here, nothing changed: tell them what it says.
   ```powershell
   $plugins = Join-Path $env:USERPROFILE '.claude\plugins'
   $keep = '<ASSISTANT>\Desk copies\plugin before the move'
   $known = Get-Content -LiteralPath (Join-Path $plugins 'known_marketplaces.json') -Raw | ConvertFrom-Json
   $from = [ordered]@{ cache = (Join-Path $plugins 'cache\desk\desk\0.1.0'); marketplace = $known.desk.installLocation }
   function Get-Listed([string]$root) {
     $root = (Resolve-Path -LiteralPath $root).Path.TrimEnd('\')
     @(Get-ChildItem -LiteralPath $root -Recurse -File -Force | ForEach-Object { $_.FullName.Substring($root.Length + 1) + '|' + $_.Length } |
       Where-Object { $_ -notmatch '(^|\\)(\.in_use|__pycache__)\\' -and $_ -notmatch '(^|\\)\.orphaned_at\|' } | Sort-Object)
   }
   $stop = $false
   foreach ($name in $from.Keys) {
     $src = $from[$name]; $dst = Join-Path $keep $name
     if (-not $src -or -not (Test-Path -LiteralPath $src)) { "Stopped: the old plugin's $name folder is not there."; $stop = $true; break }
     $full = (Resolve-Path -LiteralPath $src).Path.TrimEnd('\')
     if ($full.StartsWith($keep + '\', [StringComparison]::OrdinalIgnoreCase)) { "$name lies inside plugin before the move: nothing copied."; continue }
     if (Test-Path -LiteralPath $dst) { "$name is kept already: compared, not copied again." }
     else {
       foreach ($f in (Get-Listed $full)) {
         $rel = $f.Substring(0, $f.LastIndexOf('|')); $to = Join-Path $dst $rel
         New-Item -ItemType Directory -Force (Split-Path $to) | Out-Null
         Copy-Item -LiteralPath (Join-Path $full $rel) -Destination $to
       }
       "$name copied."
     }
     $a = Get-Listed $full; $b = Get-Listed $dst
     if (($a -join "`n") -ne ($b -join "`n")) {
       "Stopped: the copy of $name differs from the old plugin:"
       $a | Where-Object { $b -notcontains $_ } | ForEach-Object { "  only in the plugin: $_" }
       $b | Where-Object { $a -notcontains $_ } | ForEach-Object { "  only in the copy: $_" }
       $stop = $true; break
     }
   }
   if (-not $stop) { 'Step 1 done: the old plugin is kept in plugin before the move.' }
   ```
2. **Swap the plugin.** With their OK: `claude plugin uninstall desk@desk`, then `claude plugin marketplace remove desk` (the running assistant goes on; it runs from its own folder). Read `%USERPROFILE%\.claude\settings.json` and show them any `desk` entry left under `enabledPlugins` or `extraKnownMarketplaces`, removed only with their OK. Then `claude plugin marketplace add Kgunn1977/assistant` and `claude plugin install assistant@assistant --scope user`. Find the new plugin's folder (`<PLUGIN>`): `installed_plugins.json` names it (the install path of `assistant@assistant`); otherwise the newest folder under `%USERPROFILE%\.claude\plugins\cache` holding `.claude-plugin\plugin.json` with `"name": "assistant"` and a `program\tools\install_assistant.py`; write it in the note as `Plugin folder:`. Then run `"<PYTHON>" "<PLUGIN>\program\tools\install_assistant.py" --to "<ASSISTANT>\Desk" --plugin "<PLUGIN>" --config-only`, so the new mail tools reach the old assistant once loaded. Last, nothing changed: in a window started by Windows (as step 14), the same installer with `--to "<ASSISTANT>\Assistant" --check-move`; read what it writes in `<ASSISTANT>\Desk copies\install.log` and tell them in plain words. A failed check stops the move here, with the assistant running.
   Undo (a command fails, or they say stop): `claude plugin uninstall assistant@assistant`, `claude plugin marketplace remove assistant`, `claude plugin marketplace add "<ASSISTANT>\Desk copies\plugin before the move\marketplace"` (if its `.claude-plugin\marketplace.json` no longer says `desk`, use `<ASSISTANT>\Desk copies\plugin before the move\cache` instead), `claude plugin install desk@desk --scope user`, and the kept `config.json` (in `plugin before the move\cache`) copied back into the reinstalled plugin's folder.
3. **End the old mail tools.** Tell them the mail tools in every open Claude session stop until they reopen the Claude app at step 6. With their OK, run the installer with `--end-old-connectors` (same line as `--check-move`, in this session), and tell them how many it ended. Undo: none needed; reopening the app starts them again.
4. **The move.** Before it starts, tell them: close any Explorer window open on the Assistant folder; and leave the black window open until its last line says it is finished. Then, with their OK, in a window started by Windows (as step 14):
   `cmd.exe /k ""<PYTHON>" "<PLUGIN>\program\tools\install_assistant.py" --to "<ASSISTANT>\Assistant" --plugin "<PLUGIN>" --open"`
   Its last line is one of four; tell them what it means:
   - "Finished: you can close this window." The move is done (or a cut-off move was finished): the page opens under its new name. Go on with step 5.
   - "Stopped before anything changed: <why>. You can close this window." Nothing changed and the old assistant runs as before. Tell them the why in plain words (for example a program still holding a file in `Desk`: close it), and with their OK run step 4 again.
   - "Put back as it was: <why>. You can close this window." The move was undone whole: the old assistant runs on their data as before. Tell them the why in plain words; with their OK run step 4 again once it is fixed.
   - "Not finished: <what is left>. You can close this window; tell Claude in your Assistant session." Putting it back could not finish. Tell them in plain words what is left (for example "close the Explorer window on the Assistant folder"), then, with their OK, run the recovery line from the first look above.
   Check: `<ASSISTANT>\Assistant\installed.json` exists; the last lines of `<ASSISTANT>\Assistant copies\install.log` say it is finished; http://127.0.0.1:8770 answers with a Server header starting `assistant`; `Assistant.lnk` is on their desktop.
5. **The Assistant folder's note.** Show them each change and make it with their OK: in `<ASSISTANT>\CLAUDE.md`, the folder names, the page's name and the update commands (`claude plugin marketplace update assistant`, `claude plugin update assistant@assistant`, and where this file is kept, `<ASSISTANT>\Files\Assistant setup.md`); in `Setup progress.txt`, the names. Then do step 23's points 1 to 3 only (list the tasks, open the backups, judge), which change nothing. When a task covers the Assistant folder, with their OK write step 23's covered lines and no others: the note's `Step 23 skipped: already backed up by <task>` and the backup line, the one line of `<ASSISTANT>\CLAUDE.md` starting `- Backup:`, as "- Backup: backed up by <task>, a backup already on this computer.". When none covers, change nothing and say so; the next run of this file offers step 23. The move makes no task, and changes or removes none.
6. **Reopen the app.** They close and reopen the Claude app, so the mail tools come back under their new name; check them with one mail search. Then, if `claude auth status --json`, run with `CLAUDE_CONFIG_DIR` set to `%USERPROFILE%\.assistant-app`, does not say signed in, they press Sign in on the card at the top of the assistant's page, then Authorize on the browser page that opens (as step 16).
7. **The mail add-on.** The page shows a card for the new mail add-on; they put it in Thunderbird from the path it shows (as step 17).
8. **The nightly backup.** The move changes no backup task and no backup script. Tell them what step 5's reading found and whether the note now marks step 23 as covered. With no Assistant Backup task there, go on: it is not an error and stops nothing; a task that is there is left as it is. Undo: nothing to undo.

After the move, updates go the ordinary way, by the update line in `<ASSISTANT>\CLAUDE.md`.
