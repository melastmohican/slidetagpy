# KODAKMemoryLink: Kodak SlideTag uploader

Python CLI that uploads images to a Kodak SlideTag (MS01, 1.54" six-colour e-ink keychain) over Bluetooth LE
from macOS. Built from the Kodak Memory Link Android APK plus https://github.com/umsie121/slidetag-studio.

## Status (end of 2026-12-23)

**Working, confirmed on hardware:** `slidetag.py send <image>` uploads one image to slideshow slot 1. The tag
acknowledged the save, beeped and refreshed. Verified with a 4-page white image (since deleted) and `mocha.jpg` (16 pages).

**Also confirmed on hardware (2026-12-23):** `send --mode single images/mocha.jpg` (mode 1, the app's single-photo path)
works: tag acknowledged every step, beeped, photo looks good. Colours, crop and orientation of mocha are good in
both modes. Slow pacing is now the default, so no pacing flags are needed.

**The one thing that mattered: pacing.** The same bytes failed until writes were slowed:

| Pacing | Result |
|---|---|
| 20 ms/page, no gap between BLE writes | tag replies `0x68` (pages missing) |
| 2 ms/page, no gap | no reply |
| 2 ms/page, small image (4 pages) | OK |
| **`--page-gap 0.05 --chunk-gap 0.01`** | **OK (16 pages)** |

Cause is inferred, not proven: bursts of back-to-back write-without-response packets get lost (macOS
CoreBluetooth or the tag's buffer). The app avoids it on Android with a high connection priority and big MTU,
which macOS will not let us set.

## Run it

The tag is only connectable for a short time after pressing the button on its back. It then advertises as
`MS01-Find My`. Start the scan first, then press the button. The CLI connects the moment it sees the tag.

1. Force-quit the Kodak app on the phone (it grabs the tag first).
2. Start the command (use a long `--timeout`):
   ```
   cd slidetagpy
   PYTHONUNBUFFERED=1 uv run slidetag.py -v send images/mocha.jpg -y --timeout 240
   ```
3. Press the tag's button while it scans.

Other commands: `scan`, `preview <images> --out dir/` (dither to PNG and `.xtek`, no Bluetooth),
`send ... --dry-run`. `send --no-wipe --slot N` overwrites one slideshow slot only. Plain `send` wipes all
slides first. Find My pairing is not touched.

Note: when running in the background with output redirected, set `PYTHONUNBUFFERED=1` or the log stays empty.

## Protocol (verified)

- Service `00002760-08c2-11e1-9073-0e8ac72e1001`, write `...e0001` (write-without-response only), notify `...e0002`.
- Command: `"XTE" 01 <len> <sum(cmd+params)&FF> <cmd> <params>`. Page: `"XTE" 02 <len16> <sum(bytes 7..)&FF> <total> <index> <up to 1211 bytes>`. Reply: `"XTE" 04 <len> <sum> <cmd> <status>`, status `FF` = ok.
- Slideshow send: `0x07` clock, `0x1C` play order, `0x1B` mode 3 action 5 (delete all), then per slot `0x01` clear
  (length), pages, `0x1B` mode 3 action 1 (save and show) or 2 (save only).
- Slot file is `XTEK`: 240x240, two pixels per byte (black 0, white 1, yellow 2, red 3, blue 5, green 6),
  each half run-length encoded. Target size is at most about 19.5 KB.
- Reply status `0x68` means pages missing. The app's parser reads a bitmap after byte 8 for commands 4 and 5.
- `slidetag.py` output is byte-identical to slidetag-studio's `protocol.js` (checked with node on a random image).
- No pairing, bind or auth step exists in the app's image path (read from `HH_BleCommunicator.GetFDDBLE` and
  `RetoTransport.runSession`). Connect, wait 500 ms, enable notify, send commands.

## App modes found in the APK (`BLEControlJni.RetoMode`)

1 app display, 2 albums, 3 slideshow, 4 calendar, 5 countdown. App features: Album, SlideShow, Calendar,
CountDown, To-Do List, QR Code, Name Badge (Camera is just a photo source).

- **Mode 1 (single image) works** (`send --mode single`). Format taken from an Android HCI snoop capture of the
  real app: `07` clock, `01` clear with 13 bytes (len32 28838 + 9 zeros), 24 pages of an XTEK file, then `1B`
  mode 1 action 0 index 0 interval 0. The file is XTEK with the same 17-byte head and checksum but
  uncompressed: image header compress byte 0, body = 28800 bytes of packed nibbles, 28838 bytes total, no
  padding (`encode_raw()`). Action 0 shows the image without touching the slideshow slots.
- **Albums (mode 2) work** (`send --mode albums`, up to 12 images, confirmed on hardware 2026-12-23: tag saved
  3 of 3 slots, beeped; a double press of the tag button moves to the next photo).
- **All other modes decoded from a snoop capture of the app (2026-12-23).** Every send is `07` clock, per
  file `01` clear (13 bytes: len32 + 8 zeros + slot/index byte), pages, then `1B`. Only the `1B` bytes differ:

  | Feature | `1B` params (mode action index interval time extra) |
  |---|---|
  | Album | `1C 00`, delete all `02 05 00 00`; slots 2..N `02 02 <slot> 00`, slot 1 last `02 01 01 00` |
  | Slideshow | `1C 00`, delete all `03 05 00 00`; slot 2 `03 02 02 01`, slot 1 last `03 01 01 01` (interval 1) |
  | To-Do, QR Code, Name Badge | `01 00 00 00` (mode 1, display only). Rendered images, 4-6 pages, small RLE files |
  | Calendar | `04 01 <layout> 00`. Layout F was index 6 (A=1). Small image (4 pages, 4096 bytes) |
  | Countdown | `05 01 <type> 00 <now u32> <target date u32>`. Type B was index 2 (A=1). 5 pages |
  | Delete one photo | No such command. The app sends delete-all (action 5) and re-uploads the remaining photos |
  | Delete all (CLI `delete`) | `1C 00`, then `1B <mode> 04 00 00`. Action 4 refreshes the screen to a black page; action 5 (`--no-refresh`) deletes without redrawing, so the old photo stays visible. Both confirmed on hardware 2026-12-23 (albums) |

  Files are XTEK either raw (compress byte 0, 28838 bytes, 24 pages) or RLE, whichever the app finds smaller.
  Both are accepted. Highest slot is sent first, slot 1 last.
- **QR works** (`slidetag.py qr "<link>" --title "<title>"`, confirmed on hardware 2026-12-23: shows on the tag,
  scans with a phone). Mode 1 action 0, temporary, slideshow/album untouched. Layout copied from the app's
  captured image (decoded with the capture scripts): bold title centred at about y=25, QR in a 165 px box with top at
  y=54, version 4 (33x33 modules) at 5 px per module. The app's QR encodes the link only; the title is a separate
  field. The exact ECC level was not identified (not needed to scan). Needs `segno` (inline dependency).
- **Countdown** (`slidetag.py countdown --title X --date YYYY-MM-DD [--layout A|B|C|D]`). All four layouts confirmed on
  hardware 2026-12-23 (B looks like the app; A, C, D each sent once and judged good by eye). The image is the app's
  template (`templates_orig/countdown_X.jpg`) plus the event title and "DAY(S) LEFT" label drawn with the layout's
  font and text boxes (constants from the decompiled JS, see `COUNTDOWN_LAYOUTS` in `slidetag.py`); the tag draws
  the number itself. Command: `07` clock, indexed `01` clear, pages, `1B 05 01 <layout 1-4> 00 <fw now> <fw target>`.
  Fonts (`fonts/`): A Cardo Bold, B Oswald Bold, C KodachromeNeueLabel (Kodak's, local only; Arimo 600 is the open fallback, confirmed on hardware 2026-12-23), D Lato Regular. Layout B
  was fitted against the captured image (title/label 24/23 px, letter spacing 0.5/0.25, +0.08*size vertical shift;
  text pixels differ in about 670 of 2300, bboxes within 1 px). The same vertical shift is applied to A, C, D, which
  have no capture to compare. Label wording from the app: D "Days Left"/"Day Left" (mixed case, title not
  upper-cased), others "DAYS LEFT"/"DAY LEFT" and an upper-cased title; singular when exactly 1 day.
- **Firmware timestamp** (from `RetoTime.toFirmwareTimestamp`): every `1B` time field is
  `unix + local UTC offset - 28800` (`fw_ts()`); only the `07` clock sync is plain unix. Applied to all modes in
  the CLI as of 2026-12-23. Re-tested on hardware after the change: single photo and album (3 slots), and
  countdown, calendar, QR, To-Do and badge were all sent with it and work. Slideshow `send` re-tested with 2 images (ME1, ME3) and works.
- **Calendar works, all six layouts** (`slidetag.py calendar --upload --layout 1..6`, A-F; all six layouts (A-F) confirmed on
  hardware 2026-12-23, the others share the same code path). The tag draws the grid itself. Send: `07` clock, indexed `01` clear, background pages,
  `1B 04 01 <layout 1-6> 00 <fw now> 0`. The background is the app's template image (`templates_orig/calendar_X.jpg`,
  from the APK) converted to the six inks by nearest colour; this reproduces the app's captured layout F with 0
  differing pixels. Activate-only (no `--upload`, the app's `activateCalendar`) returned status `0x68` on the tag, so a
  background has to be uploaded first.
- **To-Do works** (`slidetag.py todo "a" "b" "c" [--done 2,3]`, up to 5 tasks, confirmed on hardware
  2026-12-23, including `--done`, looks like the app). Mode 1 action 0, rendered like the app: yellow, 18px black rounded checkbox at x=14, text at x=42, rows
  46px apart from y=19. A done task is the same box with a yellow tick drawn inside (pixel-identical to the app's
  box; text unchanged, no strikethrough). Done is purely in the image; there is no command for it.
- **Name Badge works** (`slidetag.py badge --first A [--last B --phone P --email E --note N]`, confirmed on
  hardware 2026-12-23 with placeholder data, looks like the app). Mode 1 action 0. Layout measured from the
  capture: yellow, bold first name (cap top y=19) and last name (y=41), 4px rule at y=69-72 from x=17 to 222,
  CONTACT label (y=85), phone (y=106), email (y=127), NOTE label (y=170), up to 2 note lines (y=191, 21px pitch).
  Fixed positions, so empty fields keep their blank height like the app. No personal data is stored in the repo
  (the captured badge image is excluded from `decoded/`; the raw log still contains it).
- To-Do and badge were re-sent after a code restore (2026-12-23) and both still look right.
- Slideshow delete confirmed on hardware 2026-12-23 (`delete slideshow`, action 4): acknowledged, screen refreshed to white (albums delete refreshed to black).

## Own templates

`make_templates.py` draws original (non-Kodak) backgrounds into `templates/*.png`. `slidetag.py` prefers those over
the app's `templates_orig/*.jpg` (`SLIDETAG_TEMPLATES=app` forces the app's). Done: countdown A (blue frame, green studs) calendar A (blue board, pill tabs, panels at the app's positions) calendar B (green board, white panel, red bar) calendar C (black, yellow dots, green rules) calendar D (green, yellow stripes, red bar) calendar E (blue, white frame, red line) calendar F (red, white panel, green outline) countdown B (yellow, blue dotted bands) countdown C (blue, yellow dots, white rules) and countdown D (black, green rounded frame),
all confirmed on hardware 2026-12-23. Lesson: the firmware draws the countdown number at an unknown spot in the middle,
so a first design with yellow rules there collided with it. Keep the middle empty. All ten layouts now have an original template.

## Open items, in rough order

1. ~~Make slow pacing the default~~ done 2026-12-23.
2. Check whether `--page-gap` / `--chunk-gap` can be smaller (faster upload, shorter wake window needed).
3. ~~Confirm mocha look~~ done: good.
4. ~~Albums~~, ~~QR~~, ~~countdown~~, ~~calendar~~ and ~~delete~~ done. Slideshow delete done (screen went white)
   (= delete-all plus re-upload).
5. Optional: Kodachrome slide-frame overlay (the app composes the photo into a film-slide frame).
6. ~~Multi-image slideshow~~ done: 2 images work. The CLI now sends in the app's order (slots 2..N, then slot 1 with
   save+show) so the tag ends on the first image; the earlier in-order send ended on the last image.
7. If pacing ever proves unreliable, capture the real app's traffic (iPhone Bluetooth logging profile plus
   PacketLogger, or Android HCI snoop log) and compare.

## Capture notes (Android HCI snoop, 2026-12-23)

Parsers, how-to and notes (the raw log, command list and decoded images are local only): in `captures/` (`captures/README.md`, scripts in `captures/tools/`).
CLI hardware run logs (pacing failures and every feature send): `captures/2026-12-23-cli-logs/` (local only, git-ignored). The raw
log is private (it contains a name badge image); keep it out of anything shared.

- An Android phone with Developer options, USB debugging and "Enable Bluetooth HCI snoop log" on, plus
  `brew install --cask android-platform-tools`. Send a photo in the app, then `adb bugreport <dir>`; the log is
  `FS/data/log/bt/btsnoop_hci.log` inside the zip (not readable directly over adb).
- No Wireshark/tshark installed here; parsed with a small Python reader (btsnoop, ACL, L2CAP CID 4, ATT opcode
  0x52). Scripts and extracted files are in the session scratchpad, not the project.
- The app writes 244-byte chunks (MTU 247) about 10 ms apart and about 90-97 ms per page (median). No pairing or
  auth traffic. Matches the slow pacing that works on macOS.

## Panel guess

Six inks, 240x240, 1.54": consistent with E Ink Spectra 6. Only match in a local epd.db panel database
is `GDEH0154E01` (Good Display, ED2208 controller, 24-pin FPC, ~15 s full refresh, not owned). Hypothesis only; the
tag's real panel maker is not named in the APK.

- If a scan finds nothing right after a button press, the press may just have missed the short wake window.
  A broad BLE scan (name `MS01-Find My`) showed the tag at about -50 dBm when it was awake. Press once, retry.

## Gotchas

- Scan and connect before the button press expires. Starting the scan after the tag has gone back to sleep finds nothing.
- The `MS01` entry seen when the tag is idle (different address) is not the connectable one. Use `MS01-Find My`.
- CoreBluetooth addresses are per-session UUIDs. Do not hardcode `--address`.
- A dry run does not validate `--slot` without `--no-wipe` (the check is after the dry-run return). Real sends do.
- `ast.parse` will not catch a `global` declared after its use. Run the script (for example `--dry-run`) after edits.

## Files

- `slidetag.py`: the CLI (uv inline dependencies: bleak, pillow, numpy).
- `images/`: test images (`mocha.jpg`, `ME1.png` to `ME6.png`).
- `images/ME1.png` to `ME6.png`: portraits, mostly AI-generated, added 2026-12-23 as varied test images. Fine to publish (owner's decision).
  ME1 to ME5 fit the slot budget (14-19.4 KB); ME6 has not been sent.
- `application-c362499a-bf40-43a0-9d31-1fd25bb94839.apk`: Kodak Memory Link Android app (about 150 MB). SHA-256
  `fc52c05da62209ac11fc1afd03056ab29a19ed8b8158fa1636c9f612943f89f0`.
- `jadx-out/`: full jadx decompile of the APK (key code: `com/xt/xtandroidbleditherprotocol/XTBleProtocol.java`,
  `com/xt/xthh4/reto/`, `co/retopro/memorylink/bridge/`). The throwaway `jadx-rt/` fallback decompile and the slidetag-studio
  reference clone were removed (credit and licence kept in `NOTICE`). `RetoTransport.runSession` needs the
  `--fallback --single-class` recipe in the tooling notes.

## Reading the app's JS (Hermes) with hermes-dec

The JS bundle is Hermes bytecode version 98. `hermes-dec` parses and decompiles it despite the "not formally
supported" warning (5 seconds, a few "unknown register" warnings). Run (approved once, 2026-12-23, it executes code
fetched from GitHub):

```
mkdir -p out && uvx --from "git+https://github.com/P1sec/hermes-dec" hbc-decompiler assets/index.android.bundle out/out.js
```

The output (about 42 MB, not kept in the repo) has component names such as `CountdownLayoutAArtwork`,
`CalendarLayoutFArtwork`, asset descriptors (`countdown_template_A..D`, `calendar_template_A..F` with MD5 hashes) and
the layout constants (text boxes, `widthRatio`, `offsetYRatio`, fonts). The hashes match the APK's `res/*.jpg` files
(see `templates_orig/README.md`). Fonts are in the APK too (`res/*.ttf|otf`): Cardo-Bold, Oswald, Ultra, Lato (open
licences) and KodachromeNeue* (Kodak's own, local use only).

## Tooling notes

- REA's Android provider needs a separate `REA_JADX_MCP_JAR` (jadx-headless-mcp 0.7.1) that is not installed. The APK
  was decompiled with the local `jadx` CLI (`/opt/homebrew/bin/jadx`) instead. REA's `open_binary` and
  `inspect_artifact` worked for the archive inventory.
- Some jadx methods do not decompile (for example `RetoTransport.runSession`). Use
  `jadx --fallback --single-class <class> --single-class-output <dir>`.
- The app's JS bundle is Hermes bytecode (`assets/index.android.bundle`). UI strings are greppable.
- Sending to the tag replaces slideshow slides. Get confirmation before a wipe on a tag with photos the user wants.
