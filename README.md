# Assistant

A Claude Code plugin for Windows. It puts an assistant on your own computer: your mail and texts as cards, with rules you confirm, on one private page. Nothing is
sent unless you press Send on the exact words.

## What you need

- A Windows 10 or 11 computer, and the Claude app signed in on a paid plan.
- Your email accounts. An Android phone is optional, for texts and for the page on your phone.

Nothing else: the setup installs the rest with you.

## Install

1. Save the file `Assistant setup.md` from this repository (or from the email it came in).
2. Open the Claude app, go to the Code tab and start a local session.
3. Drag the file into the message box and press send.

Claude then walks you through every step, one at a time: your Assistant folder, the free programs it needs (Git, Python, Thunderbird and, if you want them, Firefox and Tailscale), your mailboxes, the assistant itself and its page. It asks before it changes anything on your computer, and never asks for a password in the chat. If you stop, drag the file in again and it carries on where you left off.

## Update

Ask Claude in your Assistant session to update the assistant. Once a newer version has been fetched, the Update button in the assistant's Settings does the same. The whole folder is copied to `Assistant copies` beside it first; your data stays. A version that does not start is taken out again and the one before put back.

## Where things are

- The program and your data are in the assistant's folder; your data is in its `data` folder. Nothing about you is ever in the plugin.
- The page is at http://127.0.0.1:8770/ on your computer, and on your Android phone at the address the setup gives it.
