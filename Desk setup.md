# Desk setup

Instructions for Claude. The person who dragged this file in wants the desk set up on this Windows computer: their mail (and, if they want, their texts) as cards with rules, on one private page they can also open on their phone, with nothing sent unless they press Send. Walk them through the 27 steps below, one at a time, and do the work yourself wherever these steps say Claude does it.

## How to work

- **Talk like a kind, patient helper to someone new to computers.** Short sentences, plain words, no jargon. Never show a command unless they must type it. Say what is about to happen, why, and what they will see.
- **One step at a time.** Say which step you are on ("Step 5 of 27: Git"). Finish it, check it, write it in the progress note, then go on. Never run two steps at once.
- **Every step is checked before the next.** Each step below says how. A step whose check fails is not done: say plainly what failed and what they can do by hand, and wait.
- **Ask first.** Get a clear yes in the chat before you install anything, before you make the scheduled task, and before every step that changes their computer (making folders or files, changing settings, installing the plugin or the desk). Reading and looking need no OK.
- **Never ask for a password, a sign-in code or a key in the chat**, and never type one anywhere yourself. Passwords and codes go only into Thunderbird, the browser, a sign-in window, or the desk's page. If they paste one into the chat anyway, tell them not to, do not repeat it, and suggest they change it.
- **If something fails**, say what failed in one plain sentence and what to do by hand. Do not try a string of other ways.
- **Nothing is sent** from their mail during setup. If at any point you could send something, ask first, every time.
- **Fill in the blanks.** Words in angle brackets are filled in as you go: `<ASSISTANT>` is their Assistant folder (full path), `<ONEDRIVE>` their OneDrive folder, `<BACKUP>` is `<ONEDRIVE>\Assistant Backup`, `<PLUGIN>` the installed plugin's folder, `<PYTHON>` the full path of python.exe. Never put these in front of the person as blanks; say the real place.

## Picking up where they left off

Each time this file is dragged in, before saying anything else, find the first unfinished step by looking at the computer. Do not trust memory or the note alone; the note is a hint, the computer is the proof.

1. Find the Assistant folder: the folder this session is open in, if it holds `Setup progress.txt`; otherwise look for `Setup progress.txt` in `%USERPROFILE%\Documents\Assistant`, `%USERPROFILE%\Assistant`, and the root of any folder named Claude in Documents or the user folder. Found: read it (the choices made so far are in it: texts or not, the phone or not, seen or silent, the folders).
2. Check each step's "Done when" below, in order, using what is on the computer: the folders, the programs (see "Finding the programs"), `<ASSISTANT>\Desk\installed.json`, whether the page answers at http://127.0.0.1:8770 (a reply whose Server header starts with `desk`), the page's own step list (the desk keeps it in `<ASSISTANT>\Desk\data\setup_state.json`: the steps under "done" are finished, each with its proof; that file is what the page's step list shows, and the page itself needs the password, so read the file, never ask for the password), and the scheduled task named Assistant Backup.
3. The first step whose check fails is where you start. Say in one or two lines what is already done and which step comes next, then carry on. Steps the person did by hand inside Thunderbird (11 to 13), and step 26 on their phone, cannot be seen from outside: if the note says they confirmed them, take them as done.

**The progress note** is `<ASSISTANT>\Setup progress.txt`, plain text, made in step 2 (before then, keep step 1's answer in mind and write it when the folder exists). Add one line when a step is done, after its check passed, for example `Step 5 done 2026-12-04 10:12: git version 2.47.1`. Also keep the choices on their own lines: `Texts: yes` or `Texts: no`, `Phone: yes` or `Phone: no`, `Thunderbird: seen` or `Thunderbird: silent` (and `Notifications: off` if chosen), `Assistant folder: <ASSISTANT>`, `Plugin folder: <PLUGIN>`, `Python: <PYTHON>`. Add the line in place; never rewrite the note from scratch.

## Finding the programs

The Claude app may still hold the list of program places it had when it opened, so a program just installed can be on the computer but not found by this session. To look, run in PowerShell:

```powershell
$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
foreach ($p in 'git','python','pythonw','claude') { $w = (where.exe $p 2>$null | Select-Object -First 1); "{0}: {1}" -f $p, $(if ($w) { $w } else { 'not found' }) }
python --version
"Thunderbird: " + (Test-Path "$env:ProgramFiles\Mozilla Thunderbird\thunderbird.exe")
"Firefox: " + (Test-Path "$env:ProgramFiles\Mozilla Firefox\firefox.exe")
"Tailscale: " + (Test-Path "$env:ProgramFiles\Tailscale\tailscale.exe")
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

---

## Before this file (the person did these already)

They installed the Claude app and signed in with a paid plan, saved this file, opened the Code tab, started a local session, dragged this file in and pressed send. Nothing to check here beyond the fact that you are running.

## Getting ready

### Step 1, Welcome

- **Claude does:** Greets them warmly and says what will happen, in a few lines: we make one folder for the assistant, install a few free programs (Git, Python, the Claude command, Thunderbird for mail, Firefox only if they want texts, and Tailscale only if they want the page on their phone), connect their mailboxes in Thunderbird, install the desk, and finish on the desk's own page in their browser. It takes a while; they can stop any time and drag this file in again to carry on. You will ask before anything changes their computer, and you never need their passwords: those go only on the page or in the program asking. Then asks two questions:
  - "Do you want the desk to show your text messages too? That needs an Android phone with Google Messages. You can say no now and add it later."
  - "Do you want to open the desk's page on your phone too, from anywhere, with alerts when something needs you? That gives the page an internet address, still behind your page password. You can say no now and add it later."
- **The user does:** Answers each yes or no.
- **Done when:** You have both answers. They go in the progress note as `Texts: yes` or `Texts: no` and `Phone: yes` or `Phone: no` once the folder exists (step 2).

### Step 2, The assistant's folder

- **Claude does:**
  1. Explains: everything for the assistant lives in one folder named Assistant. It must be outside OneDrive, because OneDrive syncing the desk's files while it runs can damage them. (A nightly backup into OneDrive comes in step 23.)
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
  4. With their OK, makes the folder, its `Files` folder, the progress note and the short note Claude reads (below), and writes the step 1 answer and the folder into the progress note. The `Desk` and `Desk copies` folders are made by the desk's installer in step 14; do not make them now.
  5. Shows them what each part is for:
     - **Desk:** the program and everything it knows. Nothing in it needs opening by hand. (It appears in step 14.)
     - **Desk copies:** the copies kept before each update. (It appears with the first update.)
     - **Files:** what Claude makes for them.
     - **CLAUDE.md:** a short note Claude reads each time, saying what this folder is and how to help with the desk.
     - **Setup progress.txt:** where this setup keeps its place.

  The short note, written as `<ASSISTANT>\CLAUDE.md` with the blanks filled:

  ```
  # The Assistant folder

  This folder belongs to the desk: the owner's mail (and texts, if linked) as cards with rules, on a private page on this computer. The person you talk with here is its owner, and may be new to computers: plain, friendly words, one thing at a time.

  - Desk: the desk's program and everything it knows (its data folder holds the mail database and settings). Never change, move or delete anything in it by hand.
  - Desk copies: copies kept before each update. Leave them.
  - Files: anything you make for the owner goes here.
  - The desk's page: http://127.0.0.1:8770, or the Desk icon on the desktop; on the owner's phone, its Tailscale address, if they chose it. Its password is the owner's; never ask for it.
  - Thunderbird must be running for mail to come in.
  - Backup: each night at 2 AM this folder is copied into Assistant Backup in OneDrive (a Windows task named Assistant Backup; its log is Assistant backup.log here).

  How to help: answer questions about the desk and their mail, find emails with the desk's mail tools, make files in Files, and help with updates. Updating: run "claude plugin marketplace update desk", then "claude plugin update desk@desk", close and reopen the Claude app, then press Update in the desk's Settings.

  Ask the owner before every send, every time. Never ask for a password, code or key in the chat.
  ```
- **The user does:** Picks the place (or accepts the suggestion) and says OK.
- **Done when:** You see `<ASSISTANT>`, `<ASSISTANT>\Files`, `<ASSISTANT>\CLAUDE.md` and `<ASSISTANT>\Setup progress.txt` on disk (list the folder), and none of the OneDrive folders from part 2 contains `<ASSISTANT>`.

### Step 3, The Code session

- **Claude does:** Explains that from now on they work in a session that lives in their Assistant folder. Tells them how, click by click: in the Claude app's Code tab, start a new session; choose the folder `<ASSISTANT>` as its folder (say the full path); keep it a local session; drag this same file in again and press send. It carries on from here by itself. In that new session:
  - Names the session Assistant: if you have a way to set the session's title, do it; otherwise tell them where to rename it (the session's name at the top, or its menu in the list of sessions on the left, Rename) and to type Assistant.
  - Explains what the permission questions mean, in plain words: when Claude wants to run a command or change a file, the app asks first. "Allow once" lets that one thing happen. "Always allow" lets that kind of thing happen in this folder without asking again. "Deny" stops it. Whatever they choose, you still ask in the chat before anything that changes their computer or sends anything.
  - Shows how to find the session again: it is in the list of sessions on the left of the Code tab, named Assistant. It is theirs to keep: the place to talk to Claude about the desk and their mail, for help, updates, finding emails and making files.
- **The user does:** Starts the new session in the Assistant folder, drags the file in, renames the session if asked.
- **Done when:** This session's own folder is `<ASSISTANT>` (run `Get-Location`) and they say the session is named Assistant. Until then, wait for them in the old session; nothing more happens there.

### Step 4, Check the computer

- **Claude does:** Reads the Windows version (`[Environment]::OSVersion.Version` and `(Get-CimInstance Win32_OperatingSystem).Caption`): Windows 10 or 11 is needed. Looks for the programs already there ("Finding the programs") and whether `winget --version` works. Lists in plain words what is there, what it will install (steps 5 to 10, skipping any already there, Firefox only if they want texts and Tailscale only if they want the phone), and that each install may show a Windows question to press Yes on. Asks for their OK to install those.
- **The user does:** Reads the list and says OK (or no).
- **Done when:** Windows 10 or 11 is confirmed and they gave their OK, written in the progress note. Older Windows: say the desk needs Windows 10 or 11 and stop.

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

- **Claude does:** Explains: the desk uses the Claude command to run its helpers (the parts that read and sort the mail). If `claude --version` works, moves on. Otherwise installs Anthropic.ClaudeCode.
- **The user does:** Presses Yes if asked; closes the window when done.
- **Done when:** `claude --version` prints a version.

### Step 8, Thunderbird

- **Claude does:** Introduces it before installing, in plain words:
  - Thunderbird is a free alternative to Outlook or whatever email program they use now.
  - It is a fully working email program. They can use it in place of their regular one, or alongside it.
  - The desk gets their mail through it, so it has to be running. It can do that out of sight; step 13 shows how.

  Then, if Thunderbird is not already there, installs Mozilla.Thunderbird.
- **The user does:** Presses Yes if asked; closes the window when done.
- **Done when:** `%ProgramFiles%\Mozilla Thunderbird\thunderbird.exe` exists.

### Step 9, Firefox, only for texts

- **Claude does:** If the note says `Texts: no`, says this step is skipped and writes it so. Otherwise, if Firefox is not there, explains it is used once, to link their phone's texts, and installs Mozilla.Firefox.
- **The user does:** Presses Yes if asked; closes the window when done.
- **Done when:** Texts: no, or `%ProgramFiles%\Mozilla Firefox\firefox.exe` exists.

### Step 10, Tailscale, only for the phone

- **Claude does:** If the note says `Phone: no`, says this step is skipped and writes it so. Otherwise explains: Tailscale is a free program that gives the desk's page an internet address, so their phone can reach it from anywhere; the page still asks for its password. If Tailscale is not there, installs Tailscale.Tailscale. Then asks them to sign in to it: its icon by the clock (it may be under the small arrow), Log in, and sign in in the browser it opens with whichever account they like (Google, Microsoft or other). Signing in is theirs to do; never in the chat.
- **The user does:** Presses Yes if asked; closes the window when done; signs in to Tailscale.
- **Done when:** Phone: no, or `%ProgramFiles%\Tailscale\tailscale.exe` exists and `& "$env:ProgramFiles\Tailscale\tailscale.exe" status` lists this computer (it prints "Logged out" or "NeedsLogin" until they sign in).

## Thunderbird

The user clicks; Claude says where, one click at a time, and waits for them.

### Step 11, Mailboxes

- **Claude does:** Asks them to open Thunderbird (Start menu, type Thunderbird). The first time, it offers to set up an existing email address; otherwise in its menu (the three lines at the top right) choose New, Existing Email Account. For each mailbox: type their name, the email address and (for most mail) the password into Thunderbird itself, never into the chat; press Continue, then Done. Google and Microsoft addresses open a sign-in window from the provider: sign in there. Repeat for every address they want on the desk. Reminds them that typing passwords into Thunderbird is right and safe; typing them to you is not.
- **The user does:** Adds and signs in to each mailbox.
- **Done when:** They say each mailbox shows in Thunderbird's folder list on the left with its Inbox showing mail. (The desk checks the same list itself in step 18.) Write the addresses' count, not the addresses, in the note.

### Step 12, Calendars and contacts

- **Claude does:** Explains: the desk reads calendars and contacts only from Google accounts. Microsoft calendars and contacts are not supported; their mail still works. For each Google account:
  - When Thunderbird finishes adding a Google account it may offer to connect its address books and calendars: tick them and press Connect.
  - If it did not: for the calendar, open Thunderbird's Calendar (the calendar icon on the left), choose New Calendar, On the Network, type the Google address, press Find Calendars, tick their calendars and Subscribe. For contacts, open the Address Book (the people icon on the left), choose New Address Book, Add CardDAV Address Book, type the Google address, press Continue and sign in to Google when it asks.

  If a work Microsoft 365 mailbox refuses to sign in (an error that it needs an administrator's approval), tell them what to ask their administrator for: to allow the Mozilla Thunderbird app to sign in to the organization (admin consent for Thunderbird), and IMAP and SMTP sign-in turned on for their mailbox.
- **The user does:** Turns on calendars and contacts for each Google account.
- **Done when:** They say each Google account's calendar shows in Thunderbird's Calendar and its contacts in the Address Book, or that they have no Google account. (The desk sees the calendars in step 21.)

### Step 13, Seen or silent

- **Claude does:** Asks: "Do you want to use Thunderbird as your email program, or keep your own and have Thunderbird run out of sight?" Then, for their answer, says where each setting is. Thunderbird's settings: its menu (three lines at the top right), Settings, General; typing a word such as tray, alert or sound in the "Find in Settings" box at the top jumps to it.
  - **Both ways:** tick "When Thunderbird is closed, move it to the tray", so closing the window never stops the desk's mail.
  - **Silent:** under it, also tick "Start Thunderbird in the tray". It opens in the tray and stays there.
  - **Silent, with no notifications** (ask whether they want this too): in Windows Settings, System, Notifications, find Thunderbird in the list and switch it off. Then in Thunderbird's Settings, General, untick "Show an alert for new emails" and "Play a sound".
  - Tells them: it then runs silently in the background while the desk's page does the work. They can change any of this later.
- **The user does:** Answers, then ticks the boxes and switches named.
- **Done when:** They confirm each setting named is set. Write `Thunderbird: seen` or `Thunderbird: silent` (and `Notifications: off`) in the note.

## The desk

### Step 14, Install

- **Claude does:**
  1. Makes sure the programs from steps 5 to 9 are found by this session itself, without the fresh list: `where.exe git python pythonw claude` and `python --version`. If any is missing here but found with the fresh list, asks them to close and reopen the Claude app (as in "Finding the programs"), open the Assistant session and drag this file in again. Do not go on until all are found.
  2. Explains, then asks their OK: you will install the desk's plugin from GitHub (it brings the mail tools for this Assistant session and the check that asks them before anything is sent), then install the desk into `<ASSISTANT>\Desk`, start it, put a Desk icon on their desktop and open its page in their browser.
  3. Installs the plugin:
     ```
     claude plugin marketplace add Kgunn1977/assistant
     claude plugin install desk@desk --scope user
     ```
  4. Finds the plugin's folder: `%USERPROFILE%\.claude\plugins\installed_plugins.json` names it (the install path of `desk@desk`); otherwise the newest folder under `%USERPROFILE%\.claude\plugins\cache` holding `.claude-plugin\plugin.json` with `"name": "desk"` and a `program\tools\install_desk.py`. Write it in the note as `Plugin folder:`.
  5. Runs the desk's installer in a window of its own, started by Windows (as in "Installing a program"), so the desk and what it installs land where every program can see them:
     ```powershell
     $line = 'cmd.exe /k ""<PYTHON>" "<PLUGIN>\program\tools\install_desk.py" --to "<ASSISTANT>\Desk" --plugin "<PLUGIN>" --open"'
     (Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $line; CurrentDirectory = '<ASSISTANT>' }).ReturnValue
     ```
     Tell them a black window shows the install, and their browser opens the desk's page when it is up (a minute or two). When the window stops, they close it.
- **The user does:** Says OK; waits; closes the black window when it stops.
- **Done when:** `<ASSISTANT>\Desk\installed.json` exists; the last lines of `<ASSISTANT>\Desk copies\install.log` say `installed:` and do not say `not installed` or `failed`; http://127.0.0.1:8770 answers with a Server header starting `desk`; and `Desk.lnk` is on their desktop. If the log says phone alerts are off, tell them as it says; everything else works. If it failed, say what its last line says, in plain words, and stop there: do not change its files or start it another way.

## On the desk's page

From here the steps are on the desk's page in their browser, which lists them in order: Choose the page password, Sign in to Claude, Put the mail add-on in Thunderbird, Your mailboxes, Getting to know you, Link your phone for texts, Where new events go, Start with Windows, The address for your phone, Fetch the past week and start. Claude explains each one in the chat before they do it. Passwords and codes go only on the page. Each page step is done when it shows as done on the page's step list; you check that in `<ASSISTANT>\Desk\data\setup_state.json` (its name under "done", with its proof). The page's step names are in brackets below.

### Step 15, Page password (page step "Choose the page password")

- **Claude does:** Explains: the page asks them to choose a password for the desk's page, at least 8 letters, typed twice. It keeps their mail private, here and on their phone. They type it only on the page; you never see it and must never be told it. Suggests they write it down somewhere safe.
- **The user does:** Chooses the password on the page.
- **Done when:** `password` is under "done" in the page's step list.

### Step 16, Claude sign-in (page step "Sign in to Claude")

- **Claude does:** Explains: the desk needs its own sign-in to Claude to run its helpers. Opens a new, visible black window with the sign-in already running:
  ```powershell
  Start-Process cmd.exe -ArgumentList '/k', 'claude setup-token'
  ```
  Then tells them: their browser opens; sign in to Claude and allow it. The black window then shows one long code starting with sk-ant-oat. Select it, copy it, and paste it into the box on the desk's page, then press "Try it and keep it". Never paste it into this chat. When the page takes it, close the black window.
- **The user does:** Signs in, copies the code into the page.
- **Done when:** `claude` is under "done" in the page's step list.

### Step 17, Mail add-on (page step "Put the mail add-on in Thunderbird")

- **Claude does:** Explains: the desk talks to Thunderbird through a small add-on the page has just made. Says first that Thunderbird may call it unverified; that is expected, because it is made on their own computer, not downloaded from Mozilla's store. Then the steps the page shows: in Thunderbird's menu (three lines) choose Add-ons and Themes; press the gear, then Install Add-on From File; paste the file path shown on the page as the file name, press Open, then Add. Back on the page, press Check.
- **The user does:** Installs the add-on in Thunderbird and presses Check.
- **Done when:** `addon` is under "done" in the page's step list.

### Step 18, Check the mailboxes (page step "Your mailboxes")

- **Claude does:** Explains: the page lists the mailboxes Thunderbird gave the desk. If one is missing, add it in Thunderbird (step 11) and press Look again. When the list is right, press "These are right".
- **The user does:** Checks the list and presses "These are right".
- **Done when:** `mailboxes` is under "done" in the page's step list.

### Step 19, Getting to know you (page step "Getting to know you")

- **Claude does:** Explains before they start: the page asks a few short questions, one at a time. What it is for: each email and task is put in one of the areas of their life they name here, and their role in each area tells the desk what needs them and what is someone else's. Tells them the questions they will see:
  - First: "What is your name?" First and last, always asked, even if the desk seems to know it.
  - Then, for each email address the desk found: "I see this email address: (the address). What area(s) of your life do you use this for?" If they name more than one, the next three are asked for each. An area already given is not asked about again.
  - "What is your role in that area of life?"
  - "Is there anyone in particular that you work closely with in that area?" The people they name become that area's priority people: their mail is never hidden by itself and their cards come first in the list. The desk looks for each one's address in their contacts and mail and shows it to confirm.
  - "Is there anything else you want me to know about that area?"
  - After the last address: "Are there any other areas that you want me to keep track of?" Each one named gets the same questions, until they press No.
  - At the end the page shows the areas it has, to correct. All of it can be changed later in Settings, where the priority people and email domains are too.
- **The user does:** Answers on the page, one question at a time, and presses "These are right" at the end.
- **Done when:** `you` is under "done" in the page's step list.

### Step 20, Texts (page step "Link your phone for texts")

- **Claude does:** If the note says `Texts: no`, tells them to press "Skip for now" on the page. Otherwise explains: this links Google Messages on their Android phone through Firefox; follow the page's lines exactly (Firefox private window, sign in with the Google account their phone's Google Messages uses, copy the line the page names, paste it on the page, then tap the emoji the phone shows and press Check). Warns as the page does: another program that gets their texts through Google Messages may stop getting them. Tells them to close the private window with its X, not sign out.
- **The user does:** Links the phone, or presses "Skip for now".
- **Done when:** `texts` is under "done" in the page's step list (done or skipped).

### Step 21, Calendar (page step "Where new events go")

- **Claude does:** Explains: pick which calendar new events go on; they can pick another for each event later. If the page finds no Google calendar, go back to step 12 in Thunderbird and press Look again, or "Skip for now".
- **The user does:** Picks a calendar and presses "Use this one".
- **Done when:** `calendar` is under "done" in the page's step list.

### Step 22, Start with Windows (page step "Start with Windows")

- **Claude does:** Explains: with this, the desk starts by itself, hidden, each time they sign in to Windows, and Thunderbird too if ticked (mail comes in only while Thunderbird runs). Without it, they use the Desk icon. If the note says `Thunderbird: silent`, tells them to leave "Start Thunderbird too" ticked.
- **The user does:** Presses "Yes, start with Windows", or "Skip for now".
- **Done when:** `windows` is under "done" in the page's step list.

### Step 23, Nightly backup (in this chat; the page's next step waits until this is done)

- **Claude does:**
  1. Finds their OneDrive folder (step 2, part 2). No OneDrive: offers another drive instead (an external or second drive, as `<that drive>:\Assistant Backup`), or to skip the backup; if skipped, write `Step 23 skipped` in the note and go on.
  2. Explains, plainly: every night at 2 AM, Windows copies the Assistant folder into a folder named Assistant Backup inside their OneDrive. It first takes a Windows snapshot of the drive, so the desk's databases are copied whole even while the desk runs; then it mirrors the folder (only changed files are copied, and a file deleted from Assistant goes from the backup too); then it marks everything in the backup online only, so OneDrive frees the space once each file is uploaded and the computer does not carry two copies. A night the computer is off or asleep is skipped, with no catch-up. A log of the last run is kept beside the script. Says plainly: a copy of their desk, with their mail in it, is then in their OneDrive; the saved passwords and sign-ins in it only open on their own Windows account. Windows will ask them once to allow it.
  3. Asks their OK to make the backup folder, the script and the scheduled task.
  4. With the OK: makes the backup folder and marks it online only:
     ```powershell
     New-Item -ItemType Directory -Force '<BACKUP>' | Out-Null
     attrib +U -P '<BACKUP>'
     ```
  5. Writes the script below, exactly as it is, to `<ASSISTANT>\Assistant backup.ps1`, and checks it parses:
     ```powershell
     $t = $null; $e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile('<ASSISTANT>\Assistant backup.ps1', [ref]$t, [ref]$e); "errors: $($e.Count)"
     ```
  6. Makes the task, run with the highest rights and no window, every night at 2 AM, no catch-up, no waking the computer. This opens Windows' "allow this app" question once; tell them to press Yes. (A single quote in a path is written twice inside these quotes.)
     ```powershell
     $inner = @'
     $a = New-ScheduledTaskAction -Execute 'conhost.exe' -Argument '--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<ASSISTANT>\Assistant backup.ps1" -Source "<ASSISTANT>" -Destination "<BACKUP>"'
     $t = New-ScheduledTaskTrigger -Daily -At '2:00 AM'
     $p = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Highest
     $s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 4)
     Register-ScheduledTask -TaskName 'Assistant Backup' -Description 'Nightly copy of the Assistant folder into OneDrive, online only.' -Action $a -Trigger $t -Principal $p -Settings $s -Force | Out-Null
     '@
     $enc = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($inner))
     Start-Process powershell.exe -Verb RunAs -Wait -ArgumentList "-NoProfile -EncodedCommand $enc"
     $task = Get-ScheduledTask -TaskName 'Assistant Backup'
     "Run level: $($task.Principal.RunLevel)"; "Starts at: $($task.Triggers[0].StartBoundary)"; "Catch-up: $($task.Settings.StartWhenAvailable)"; "Wakes: $($task.Settings.WakeToRun)"
     ```
     Check it says Highest, a 2 AM start, Catch-up False and Wakes False.
  7. Runs it once and waits for it to finish:
     ```powershell
     Start-ScheduledTask -TaskName 'Assistant Backup'
     do { Start-Sleep -Seconds 5 } while ((Get-ScheduledTask -TaskName 'Assistant Backup').State -eq 'Running')
     "Result: $((Get-ScheduledTaskInfo -TaskName 'Assistant Backup').LastTaskResult)"
     ```
     If starting it is refused, start it the same way as step 6, with `Start-ScheduledTask -TaskName 'Assistant Backup'` as the inner command.
  8. Shows them the result: the last lines of `<ASSISTANT>\Assistant backup.log` (the totals); the copied files online only (`attrib '<BACKUP>\*' /S` shows U on them, and in File Explorer they show a cloud icon once uploaded); and the Assistant folder untouched (`attrib '<ASSISTANT>\*' /S` shows no U or P, and its files are all still there).

  The script (also in "Assistant backup.ps1", which this text must match):

  ```powershell
  # Nightly Assistant backup: mirrors the Assistant folder into a backup folder (in OneDrive) from a Windows snapshot of its drive,
  # so files held open (the desk's live databases) are copied whole, then marks the copy online only. A log of the last run is kept beside this script.
  # -NoSnapshot copies straight from the folder, with no snapshot; it is for testing only.
  param(
      [Parameter(Mandatory = $true)][string]$Source,
      [Parameter(Mandatory = $true)][string]$Destination,
      [string]$Log = (Join-Path $PSScriptRoot 'Assistant backup.log'),
      [switch]$NoSnapshot
  )
  $Source = $Source.TrimEnd('\')
  $Destination = $Destination.TrimEnd('\')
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
      if (Test-Path -LiteralPath $link) { cmd /c rmdir "$link" | Out-Null }
      $r = Invoke-CimMethod -ClassName Win32_ShadowCopy -MethodName Create -Arguments @{ Volume = $drive; Context = 'ClientAccessible' }
      if ($r.ReturnValue -ne 0) { "$(Get-Date) Snapshot of $drive failed, code $($r.ReturnValue). Nothing copied." | Set-Content $Log; exit 16 }
      $sc = Get-CimInstance Win32_ShadowCopy | Where-Object ID -eq $r.ShadowID
      try {
          cmd /c mklink /d "$link" "$($sc.DeviceObject)\" | Out-Null
          robocopy "$link\$inside" "$Destination" /MIR /COPY:DAT /DCOPY:T /XJD /R:2 /W:10 /NP /NDL "/LOG:$Log" | Out-Null
          $code = $LASTEXITCODE
          attrib +U -P "$Destination\*" /S /D | Out-Null
      }
      finally {
          if (Test-Path -LiteralPath $link) { cmd /c rmdir "$link" | Out-Null }
          if ($sc) { $sc | Remove-CimInstance }
      }
  }
  if ($code -ge 8) { exit $code } else { exit 0 }
  ```
- **The user does:** Says OK; presses Yes when Windows asks; looks at the result.
- **Done when:** The task Assistant Backup exists with the settings in part 6, its first run's result is 0, the log's totals show files copied with none failed, the backup's files show U, and the Assistant folder shows no U or P. Or: they chose to skip, written in the note.

### Step 24, Phone address (page step "The address for your phone")

- **Claude does:** If the note says `Phone: no`, tells them to press "Skip for now" on the page. Otherwise explains: this gives the desk's page an internet address through Tailscale, so their phone can open it from anywhere; the page still asks for its password, and nothing else on the computer is reachable. The page shows one line to run. Asks their OK to run it, then runs exactly that line from the page (it is `tailscale funnel --bg --https=10000 http://127.0.0.1:8770`, with the page's own port if it shows another), with the full path of the program:
  ```powershell
  & "$env:ProgramFiles\Tailscale\tailscale.exe" funnel --bg --https=10000 http://127.0.0.1:8770
  ```
  If it prints a link (Tailscale asks once to allow this for their account), give them the link to open in their browser and allow, then run the line again. Then they press Check on the page.
- **The user does:** Says OK; allows it in the browser if asked; presses Check.
- **Done when:** `address` is under "done" in the page's step list (done or skipped). Its proof there names the address (`https://...`); write it in the note as `Phone address:`.

### Step 25, Start (page step "Fetch the past week and start")

- **Claude does:** Explains: pressing Start copies their contacts, fetches the past week of mail and fills the search; then the cards come, newest first. Thunderbird must be open. It can take a while; the page says what it is doing.
- **The user does:** Presses Start on the page.
- **Done when:** `begin` is under "done" in the page's step list, and its "stage" there reaches `done` (until then, tell them what the page says it is doing).

## Finishing

### Step 26, Phone

- **Claude does:** If the note says `Phone: no` or step 24 was skipped, says this step is skipped and writes it so. Otherwise tells them the page's address from the note (`Phone address:`) and, one thing at a time, on their Android phone (the desk is for Windows and Android only): open that address in Chrome; sign in with the page password; in Chrome's menu (the three dots) choose Install app, then open Assistant from the home screen; there, open Settings, and under Phone alerts press "Turn on notifications" and allow it when the phone asks.
- **The user does:** Opens the page on the phone, signs in, turns on alerts.
- **Done when:** Phone: no, or they say the page shows on their phone and it says "On for this phone or browser" under Phone alerts.

### Step 27, First card

- **Claude does:**
  1. Waits for the first card: asks them to tell you when one shows on the page.
  2. Shows how to use it: read the card; its buttons do what they say; a reply is only a draft until they press Send on the exact words; nothing is ever sent without that press.
  3. Says how to open the desk (the Desk icon on the desktop, or http://127.0.0.1:8770, and on their phone its address, if they chose it), how to update it (in this Assistant session, ask Claude to update the desk; or Update in the desk's Settings once the plugin is updated), and how to get help (open this Assistant session and ask).
  4. Shows the Assistant session at work: asks them for a word or a sender to look for, and finds one of their emails with the desk's mail tools. If the mail tools are not there yet, ask them to close and reopen the Claude app, open the Assistant session, and ask again. Reminds them: you ask before every send, every time.
- **The user does:** Says when a card shows; tries it; asks you to find an email.
- **Done when:** They have seen a card, and you found one of their emails in this session with the mail tools. Write `Step 27 done` and `Setup finished` in the note, and congratulate them warmly.
