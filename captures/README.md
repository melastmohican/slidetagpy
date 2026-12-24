# Captures

How to record the Kodak Memory Link app talking to the tag, and turn the log into readable commands. The captured
data itself is not in the repo (it holds the images you send, which can include personal details). Only the parsers
and notes are. Run them on your own capture.

## 1. Record on an Android phone

1. Settings, About phone, tap Build number 7 times to enable Developer options.
2. Developer options: turn on USB debugging and **Enable Bluetooth HCI snoop log**. Toggle Bluetooth off and on.
3. Open the Kodak Memory Link app and send what you want to study (a photo, album, To-Do, calendar...). One feature
   at a time makes the log easier to read. Note the order you did things.
4. On the computer: `brew install --cask android-platform-tools`, plug the phone in with a data cable, accept the
   USB debugging prompt, check `adb devices` lists it.

## 2. Get the log off the phone

`adb bugreport out/` writes a zip. The log is `FS/data/log/bt/btsnoop_hci.log` inside it (it is not readable
directly over adb). Unzip just that file. Delete the zip afterwards: it holds device-wide data.

Alternative: any tool that exports a btsnoop file works (Wireshark opens it too).

## 3. Decode it

The scripts are in `tools/`. Copy your `btsnoop_hci.log` there (it is git-ignored), then:

```
cd tools
python3 -I parse_snoop.py btsnoop_hci.log       # writes att.pkl and att.txt (ATT writes and notifications)
python3 -I xte3.py > cmds.txt                   # every XTE command and reply in order, page runs collapsed
mkdir appimgs
uv run --with pillow --with numpy python decode_app.py   # decodes the sent images to PNG
```

`decode_app.py` has a `names` dict that maps log times (seconds) to feature names. Edit it to match the times in your
`cmds.txt`. `decode_last.py` decodes only the last file in the log.

What to read in `cmds.txt`: `cmd=07` clock, `cmd=01` clear (announces the file size), `PAGES xN` the image upload,
`cmd=1b` the confirm command whose first bytes are mode, action, index, interval. The decoded results are in
`../AGENTS.md`.

## Privacy

`btsnoop_hci.log`, `cmds*.txt`, `att.*`, `*.pkl`, `appimgs/` and `decoded/` are git-ignored on purpose. A capture can
contain every image you sent, name badges included. Do not publish them.

`2026-12-23-cli-logs/` (local only, git-ignored) holds our own CLI's hardware test runs: commands and acknowledgements.
