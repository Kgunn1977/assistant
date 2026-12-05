---
name: setup
description: Puts the assistant on this computer (or updates it), starts it hidden and opens its first page, where the rest is done. Use when the person types /assistant:setup.
disable-model-invocation: true
argument-hint: "[folder]"
---

# Set up the assistant

Plain words, one thing at a time. The folder the person named, if any: $ARGUMENTS

1. Run `python --version`. If it does not print Python 3.12 or newer, say that Python 3.12 from python.org is needed, installed with "Add python.exe to PATH" ticked, and that Claude Code must be closed and opened again afterwards. Stop there.
2. Run this one command, with a timeout of 5 minutes. With no folder named, leave out `--to` and what follows it:

```
python "${CLAUDE_PLUGIN_ROOT}/program/tools/install_assistant.py" --plugin "${CLAUDE_PLUGIN_ROOT}" --open --to "<the folder>"
```

3. It ended with 0: say that the assistant is running, that its first page is open in the browser (http://127.0.0.1:8770/ unless the command printed another), that every further step is on that page, and that the Assistant icon on the desktop opens it again. If a line says phone alerts are off, say that too, as it is.
   Anything else: say what its last line says, in plain words, and stop. Do not try another way, do not change its files, do not start it yourself.

Never ask for a password, a code or a key here: those are typed on the page only.
