# What's new

Each version's changes, newest first. After an update, a card shows the lines for every version since the one you had.

## 0.1.43.6
- Saving an email as a draft works again: it was refused with "this mailbox has no Drafts folder" even when the mailbox had one. If a mailbox really has no Drafts folder, the message now says where it looked.

## 0.1.43.5
- The assistant can save an email you have finished as a draft in a mail account's Drafts folder, attachments included, so you can read it there and send it yourself. It never sends it, and nothing is typed or clicked on your screen.

## 0.1.43
- Cards, their checks and the chat no longer fail with "the connector it needs had not attached" because the name of a Claude app connection (Gmail, say) stands in the mail or in what you wrote. A connection that says it needs to be connected is left off your list until it works again.
## 0.1.42
- The answer buttons in the chat stay up until each question is answered. Pressing one answer takes away only that question's buttons, and you can press the next one straight away.

## 0.1.41
- Add-ons are built and changed only from Settings, under Add-ons: Add an add-on opens a new, empty add-on in its own section, and Change next to an add-on opens that add-on's section. There is no add-on card any more. Asked anywhere else, the assistant says where those buttons are.
- In that section you talk the add-on over in the chat at its top, with the builder, and the add-on grows in front of you after each answer. The whole talk is kept word for word, also across restarts, and the builder sees all of it each time.
- The builder asks and guides without pushing toward one kind of add-on, quotes your own words, says up front what your connections can and cannot do, tries each part on your real data without changing anything, and says what passed and what waits for your OK.
- When you say it is done, your assistant checks it first, then an independent check judges it against everything you said. What the check finds goes back to the builder to fix, at most twice; anything still left is told to you in the chat.
- Nothing of a new or changed add-on runs on its own until you say yes to that part in the chat. Cancel while building takes off what was built, or puts a changed add-on back as it was.
- When the assistant asks you something in the chat, each answer is a button at the bottom of the chat, so you can press instead of typing.
- A rule proposed in the chat is approved right there in the chat, with Approve and Cancel; no card is made for it.
- Every add-on in Settings has three buttons: Change, its own Settings, and Remove. Settings is greyed out when the add-on has no settings of its own, and Change and Remove on a ready-made add-on.
- An add-on can use any number of your connections, or none, and every part of it reaches all of them.
- Every add-on gets a small set of ready-made page pieces (lists with buttons on each row, an upload box, plain waiting, empty and failed states) that follow your chosen look.
- An add-on card left open from before this version closes at the update, with a line saying to use the buttons in Settings. An add-on you are building is left alone when add-ons are fitted to a new version.

## 0.1.40
- You approve a change where you ask for it. Change next to an add-on in Settings opens its card right there, under the add-on, with its plan, Approve and Cancel; Add an add-on does the same. You never have to go to Cards to find it. It is the same one card: it shows in Cards only if you leave it unfinished.
- Asking for a change inside an add-on's own section, on a card, or in the chat opens the add-on's card right where you are, to approve there. The chat no longer sends you to Settings.
- A rule made inside an add-on waits for your Approve or Cancel inside that add-on's section, with no card in Cards. Once approved it works like any other rule.
- Approve on an add-on's card now disappears the moment you press it and stays gone while the add-on is built, as every other button does.
- An add-on's section no longer loads everything again each time you switch to it: it stays as it was while you look elsewhere, and each add-on keeps its own data in your assistant, so after a reload or restart it shows what it had at once and refreshes quietly. New and changed add-ons are built this way; to have one you made before draw from its kept data first, press Change next to it and ask for it.
- An add-on is checked before it is accepted: a button or background step that calls something the app's connection does not have is sent back to be built again, and is not added if it still would not work.
- An add-on can do anything your assistant can: its section can hand any job to your assistant (find a file, upload it, add a memo), which does it with every tool and shows the result there. A button can run the add-on's own regular job right away, show that it is running, and show what it found when it ends. Anything that sends, deletes or pays still waits for your Allow.
- Your assistant now has every tool everywhere, and only what really matters waits for you: sending, deleting, paying, and changes outside your computer that cannot be undone. Everything else just runs, in the chat, on cards, in add-ons and in its background work, including sorting and sent mail.
- The chat and cards can do any work you ask, write, close and park any card, archive mail at any time, and open a new add-on's card right where you are; trash and delete for good still wait for your press. Rules can archive too, since archiving can be undone.
- Long work is never cut off by a clock: a run stops only if it has printed nothing for 10 minutes. Scheduled tasks use your normal model, can run every minute, and a run that comes due while the last is still open waits and then runs instead of being skipped.
- Every run has your own skills and your CLAUDE.md, can read files you name with @, and can use Chrome. Your passwords, cookies and Claude sign-ins stay out of reach.
- Runs get every server your Claude Code has, including ones set up for a project or by your organization.
- Web pages open freely, on this computer and your home network too, and links in your mail reach your assistant whole; only the assistant's own page never opens. A link that would carry your email address, phone number or name to a site still waits for your Allow.
- Ids in a task's answer come back whole; only real secrets are hidden. Allow works for a tool of any of your connections, and an old Claude Code gets a plain line saying to update it.
- Work that does not read mail no longer waits while mail is not linked. A "new tools off" entry in the Claude app that cannot be matched switches nothing off.
- An add-on can use every tool and several of your connections, do any work, run every minute, keep far more data, read other add-ons' saved data but never change another add-on, and show pictures from the web.
- A connector add-on lets you work its items directly, in its section or on a card: fill in fields, upload a file or photo, and clear or mark an item done. The button that does it is drawn by your assistant beside the add-on, and only your own press on it does that one thing, once. Photos and files of any normal size arrive whole, from an add-on or from a card's own form.
- When your words change a card, the reply now comes with the new card, never ahead of it, and it never tells you what the card will say.
- Documents open full size in a new tab, from cards, mail, texts, the chat and add-ons, instead of a small viewer.
- A card can show up to twenty views, and a card's own form can do things too, each waiting for your Allow on the card.
- In the Broadsheet look, your own sent texts read in black.
- On websites, clicking, typing and filling in forms just run. Only a step that sends, buys, pays, deletes, posts, signs up, books or subscribes waits for your Allow, and so does a click when nothing says what it presses.
- New connector tools and unfamiliar programs are judged by what they really do, by your usual AI model, which may read a script before deciding. Installing a program just runs.
- Your assistant can now change its own program files and Claude's skills folder (with a copy kept to undo). It still never touches your browser's passwords and cookies, Claude's sign-ins and settings, or the safety check itself.
- A very long Allow is shortened to fit instead of being dropped, and an Allow with no card to show it on gets one.
- Several calendar entries or contacts can be changed at once, and mailbox searches go past 50 results.

## 0.1.39
- A button you press disappears at once, so you can see it was pressed and cannot press it twice: on cards, on an add-on's card, Allow, the chat's Send, and the Settings buttons that start work. If the press does not go through, the button comes back with the reason. A double click, or the same button pressed in a second open tab, is done only once.
- A button that settles a card closes the card the moment you press it. What it does then happens out of sight; if that fails, a new card tells you what was not done and why. Buttons that leave work to show on the card keep it open: only the button you pressed goes while it works, and the card shows what came of it.
- Your own add-ons can be changed: press Change next to one in Settings, under Add-ons. Its card opens with its plan as it is now and asks what you would like to change; Approve then rebuilds only the parts that change, and it stays one add-on. If its card is already open, Change opens that card. Asked to change an add-on, the chat now points you to this button.

## 0.1.38
- An add-on is one thing: one entry in Settings, under Add-ons, by the name you call it (like Slack), with one switch and one Remove, and exactly one section on the page, where you use it. What it needs to work inside (bringing messages in, sending, background work) is never listed or shown on its own, and the cards it makes go into Cards like mail and texts. An add-on made earlier in several pieces now shows as one.
- The button that takes your own add-on off is called Remove. It takes off the whole add-on at once, and a copy is kept.
- An add-on is planned with the fewest pieces that do the job: one way in for its messages, and no two pieces doing the same thing.
- A new add-on's card asks "What would you like to do?" from the moment it opens. As you talk, the plan shows on the card at once, with Approve and Cancel. Cancel closes the card and builds nothing. The card never shows Got it, Hide these, Mark as spam or Remind me.
- What you ask on an add-on's card while it is being built is taken in: the plan changes on the card, the changed or added piece is built right after, and the card stays open until it is.
- An add-on's practice runs on made-up data in its own folder no longer ask for your Allow. Any Allow a build did ask for closes when the build ends, and nothing more is asked after it.
- After the assistant restarts, Thunderbird and the text link get ten minutes to link again by themselves before a card says they are not linked.

## 0.1.37
- When you remove an add-on or undo a change, everything waiting for it goes with it: its Allow cards and questions close with one line saying why, and nothing new is asked for it afterwards.
- An Allow or a button's steps say in plain words what will happen. Any command or code behind it sits under a closed "Show what it runs" link; cards and chat replies fold code away the same way, under "Show the code".
- A card never shows two buttons with the same name. An action waiting for your Allow has exactly one Allow and one Don't allow; Don't allow drops it, and nothing is done.
- After an update, every open tab of the page reloads itself, not only the one where you pressed Update.

## 0.1.36
- Scheduled tasks, as Claude has them: ask in the chat or on a card for something to be done every day, on certain days, every so often or once later, and your assistant makes the task and says so. Each run does the work with every tool and shows what came of it as a card; anything that sends, deletes or pays still waits for your press there. Settings has a Scheduled tasks section where you see each one, change its name, what it does and when, switch it off, run it now, delete it, and look at its past runs.
- A scheduled task never runs twice at once: a run due while the last one's card is still being written or waits for you is skipped, and Past runs says so. A run whose card could not be made is tried again at the next look, and after three failures a card says the task could not run and why. A task that is switched off shows no next run. The chat and cards always know the date and time, so "in 2 hours" or "at 3 today" become an exact time.
- Add an add-on in Settings now opens the new add-on's own card, and all talk about the add-on happens on that card. The chat no longer makes add-ons; asked for one, it points you to the button.
- A timed job the chat made for you before this version, standing alone with no page, becomes a scheduled task with the same timing, once, when the assistant starts, and a copy of the old one is kept; a card says what moved and where the copy is. One that ran more often than once a day arrives switched off, since each run uses AI; tick On in Settings, Scheduled tasks to have it run. Add-ons you asked for as add-ons, and anything with a page, stay as they are.
- Greenscreen looks like an old terminal: the whole page sits inside a small faceted metal bezel, lit from the upper right, behind raised green glass with a rolled edge that catches the same light. When the screen changes after sitting still, the old screen lingers on the glass for a moment, like burn-in.
- Cards' corners follow the look: square in the square looks, rounded in the rounded ones.
- Broadsheet looks like a newspaper's front web page: plain white, a blackletter masthead, file tabs for the sections, and cards as tiles in two columns showing headline, points and byline. Moving between sections turns pages, and cards flip open and closed.
- Glass has no dark strips behind its headings and section bar; the bar looks clear and hides what scrolls under it.
- Five looks now: Glass, Broadsheet, Retro, Starship and Greenscreen, each with its own one theme; the light and dark choice is gone from Settings. A look that was taken out opens as Glass.
- Retro looks like Windows 95: a program window on the teal desktop, a taskbar along the bottom with a Start menu and a clock, and Windows 95 buttons, fields, tabs and scroll bars.
- Starship looks like the TNG ship's computer: a frame of colour bars with curved corners on black, the sections as the stacked blocks down the side, and tall narrow lettering throughout.
- The chat always knows what you are looking at: each message carries the open tab and what it shows (the open card and the cards in view, the open Settings parts, an add-on's name and what it does, the open email or conversation), so the chat never says it cannot see your page.

## 0.1.35
- An add-on's card always says where the add-on stands: not built yet, being built, built, or not made and why. One that was not made can be talked over on its card again, and Approve comes back for the changed list.
- When an add-on is not made, the card says why in plain words, without the program's own names.
- Every part of the assistant can now use every tool your Claude has: your connectors, files, the web, scripts and Chrome. Reading and looking things up just happen; anything that sends, deletes or pays, or reaches an address it found by itself, waits on the card for your Allow.
- One Allow on a card covers that task's steps in a website until the card's turn ends; inside it, a step that sends, buys, pays or deletes still waits for its own Allow.
- A button that does a job for you shows, under it, each step its press will do.
- A new connector's tools that only look things up work at their first use, with no Allow.
- Searches of your home and Documents folders work; they skip the assistant's own records and sign-ins.
- A card button can do a whole job at once, such as fetching a receipt and putting it on the right charge; your press is the yes for exactly those steps. Trash and Archive on a card are buttons the same way.
- Changes made inside an app (such as filling in a memo) are listed on the card that made them.
- A card can carry files: photos, receipts or documents the assistant found are put on the card.
- The assistant uses your one Claude sign-in for everything. When it is signed out, the card has a Sign in button. Setup uses the same Sign in, and no code is copied or kept any more.
- Skills from your Claude plugins work in the assistant too.
- When an add-on needs something the assistant cannot do yet, a card says so plainly.
- An add-on's list of what it may use is in plain words.
- An open card's form now follows Windows when it switches between light and dark.
- A card form can no longer bring its own look through a hidden part of the page.

## 0.1.34
- Cards think ahead: each card is written to have ready what you will want when you open it, even for something new. Only your own rules act; anything that sends, changes, pays or deletes still waits for your press, Send or Allow.
- A card can show the thing itself: a rule to read and change, a whole text or email conversation, a contact, a file, your calendar for a day or a week, an order or invoice it found, an add-on's own view, or the assistant's version and change log.
- A card can build a small form of its own, such as quotes side by side or a checklist, drawn in the assistant's own style: a form cannot bring a look of its own. What you press in it goes back to the card, which answers there; nothing goes back without your own press.
- A form you used as it was meant is kept for later cards. Settings, Cards, Card formats lists every format, with what it is for, when it was added and how often it was used; Remove takes out a saved form.
- A card a rule shaped has a Rules applied link that shows each rule, how it changed the card and why.
- When an update changes the mail add-on, a card of its own at the top says to update it in Thunderbird, with the steps, instead of a line at the end of What's new. It closes itself once Thunderbird runs the new add-on.
- On a card about a text or an add-on's message, every button, choice and line speaks of texts or messages, never email: Hide these and Mark as spam offer This number (This sender for an add-on's message), and say the texts stay in your texts; Email address and Subject are only on email cards.
- Every waiting draft is shown in its own words, on a card and in Drafts: a message to an add-on reads "Message to", a calendar invite "Invite to" with the event, when, where and guests, a text "Text to"; only an email shows From, To and Subject.
- Microsoft mailboxes are now recognised on Thunderbird 161, so they really show every folder.
- After this update your open cards are written again once, in the new way.

## 0.1.33
- An add-on is proposed on one card with its build list, one line for each part, and one Approve builds it all. Talk on the card to change the list first.
- The Rule book shows each rule as one line, its title only; the words show when you open it. New rules get a short title.
- A text draft on a card names its conversation as the Texts tab lists it (a name, or the number when there is no name), and says when it is a group text.
- Setup and Settings now say priority people's cards come first when you sort by Importance.
- Settings, Checking and AI: a Clear notes button clears the notes your assistant carries between chat sessions. Start a new chat session keeps them.
- A new rule's own card shows the rule as the Rule book does, with Yes, No and Change it under it. Change it opens its words to edit; once the new words are checked, the rule asks for your yes again, and only Yes puts it in use. A rule waiting for your yes in the Rule book or on a card has Change it too.

## 0.1.32
- On a card about a text, Open the text this card is about, and any Background line from a text, open the whole conversation in Texts at that text, marked.
- A card's Background also lists your own replies in its conversation, each dated and linked.
- The Today panel and the Calendar tab read your calendar again as soon as Thunderbird's link comes back, instead of waiting for a reload.
- Microsoft mailboxes in Thunderbird show every folder, not only subscribed ones, with nothing for you to set.
- Setup checks that every Microsoft mailbox shows all its folders, and tells you how to fix it if not.
- The Mail tab lists every folder each mailbox has, such as Archive, Deleted Items and Conversation History, each with a name of its own; Drafts, Junk and Trash open again.
- Mail in folders the assistant had not seen before is read into search on its own; filed mail it finds is kept without making cards, and never keeps a copy in another mailbox from getting its card.
- Archive, Deleted Items and other folders listed by date open at their newest mail, however large.
- After an update that changes Thunderbird's add-on, the What's new card says how to update it in Thunderbird, and marks it done once it is.
- Settings, Checking and AI: a switch for a new chat session every day, and a button that clears the chat and starts a new session now.
- Each AI run now counts only its own use, so the day's total and the daily limit are right for the page chat and cards.
- In Settings, the Hide list and the calendar lists have their name on top and open with one press.
- Cards sort by Newest first or Oldest first, by date alone; priority people come first only under Importance. Waiting longest is gone (it was Oldest first).

## 0.1.31
- A card made from a Slack or other app message opens that message straight from your saved messages.
- A message edited in its app is updated in your saved messages and search.

## 0.1.30
- An add-on that keeps an app's messages now reads them with exact lookups instead of open-ended questions, so it gets every message and uses far less of your AI allowance.

## 0.1.29
- Messages brought in from an app keep who sent them and who got them.
- A new add-on that runs on a schedule runs for the first time at once.

## 0.1.28
- An add-on for an app that carries messages, like Slack, also keeps every message in and out with your mail and texts, every 15 minutes, so they are searched and sorted into cards the same way.

## 0.1.27
- An add-on page no longer says an app is missing or signed out when the app was only slow to connect; it waits and tries again.
- Links on an add-on page, such as Open in Slack, open in a new tab.

## 0.1.26
- An add-on for a connected app now shows that app's own items on its page, can reach everything the app's connection can do, and is checked for being useful before it is made. Anything it would send or change still waits for your Allow.

## 0.1.25
- While your connected apps are being checked, the chat says so plainly, without old errors or advice to restart.

## 0.1.24
- The lookup of the apps connected to your Claude app, and every use of them, works again with the newest Claude.

## 0.1.23
- Every rule now starts folded to its name, with an On switch, so a long list stays short. Switch a rule off to stop it without losing it.
- Each rule has a name you can change.
- Deleting a rule removes it completely. Rules are no longer kept as retired; any retired ones are deleted by this update.

## 0.1.22
- The chat now finds the apps you have connected to Claude, such as Ramp and Slack, the first time you ask, instead of saying it sees none.

## 0.1.21
- Ask in the chat to close a card and it closes, even one you have not opened.
- Tell the chat how something should be done from now on and it becomes a rule. A rule can now give each message it fits a card of its own.
- Texts you send yourself no longer get their own card by themselves. Tell the chat you want that, and it becomes your rule.
- Changes to the program itself come only as add-ons.
- When you send a message from a card that asks someone to do the work, the card waits for their reply instead of closing.
- Changes you asked for that only change how the assistant works now show in the Rule book, not in Add-ons.
- An answer that leaves work to do, like I'll fix it myself, keeps the card open as your next step instead of closing it.
- Cards stay in the order you picked in Sort by, also when new messages come in while the page is open.
- In Texts, a picture shows under its words, never squeezed beside them.

## 0.1.20
- After an update, cards are written again only when the update changes how cards are written.
- A Card button reads Building until its card is started, and you can press Card on several messages one after another.
- Each text you send yourself gets its own card.

## 0.1.19
- No changes: this version proves a new version reaches you from GitHub by itself.

## 0.1.18
- Every 15-minute check, Check now and Update ask GitHub for a newer version and fetch it, so the card saying a new version is ready comes by itself. Settings, Updates says when GitHub was last checked.

## 0.1.17
- The card saying a new version is ready lists what that version changes, and has Not now to close it without updating. Update in Settings puts it in later.
- Settings, Updates shows the version you run and any newer one waiting, with a Show the change log button.

## 0.1.16
- Settings has an Add-ons section: official add-ons you just turn on, your own, and an Add an add-on button that starts a talk with the assistant. An add-on uses only the Claude connection you name for it.
- Each add-on that is on gets its own page, which changes looks with the rest.
- All add-ons live in one Mods folder, one folder each. An update refreshes only the official ones and never touches yours.
- Thunderbird shows every folder of a Microsoft mailbox, not only the subscribed ones.

## 0.1.15
- Every note from the first setup run is checked as done.
- A long draft scrolls inside its window, so Send, Edit and Drop stay in view.
- No look draws a line down the left of the sections any more (Starship keeps its console corners).
- A new install goes in your own user folder when no folder is named, outside OneDrive.

## 0.1.14
- The card saying a new version is ready shows at once with its Update button.
- Fixed: a card's own button for an action the assistant offered could be refused, leaving the card without it.

## 0.1.13
- This card now shows the moment an update is in, without waiting for the cards to be rewritten.
- Cards speak only about your matter, never about the assistant's own checks or troubles.
- Each look has its own typefaces back, such as Starship's tall console letters. They come from this computer, not the internet.

## 0.1.12
- Settings, Checking and AI: a Check now button runs the 15-minute check at once: new mail and texts, cards that are due, and a new version.

## 0.1.11
- The looks are back in full on every tab: each one's colors, borders and shapes, with Starship as a full Star Trek style console. The layout does not move.

## 0.1.10
- After an update, this card shows what changed. It stays until you press Got it.
- The area buttons on Cards are now one Areas button. It opens a tick list with All first and each area's card count, and it never wraps.

## 0.1.9
- A card at the top tells you when a new version is ready, with an Update button. It closes itself once the update is in.

## 0.1.8
- When you answer a card, its helper works out the next steps and sets them up, such as drafting the email for your Send.
- Cards that ask a question no longer get a Got it button beside their answers.
- After you press Update, the page reloads by itself once the assistant is back.

## 0.1.7
- The Card button shows only on an opened email, not on every row of the Mail list.
- The Cards page has a row of area buttons: all start on, and a press hides or shows that area's cards.
- Got it is never used as an answer to a question.
- Cards the assistant makes itself are rewritten after an update like the rest.
- The weekly "Keep the Card button?" card is gone.

## 0.1.6
- Pressing Hide these saves its rule at once, in use at level 2.
- A rule you approve on a card is in use right away; no second approval in the Rule book.
- Rules are built to work from what you meant, with everything their action needs.
- A new rule acts on the open cards it fits.
- The Rule book is in Settings, and the Texts list shows names only.
