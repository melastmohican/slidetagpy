# slidetag

Python CLI for the Kodak SlideTag (MS01, 1.54" six-colour e-ink keychain). It talks to the tag over Bluetooth LE
from macOS, the way the Kodak Memory Link app does. One file, no install: `uv run slidetag.py ...`
(dependencies are declared inline: bleak, pillow, numpy, segno).

This is an unofficial, independent project. It is not made by, affiliated with or endorsed by Kodak. "Kodak",
"Kodachrome" and "SlideTag" belong to their owners. It sends images to a tag you own; use it at your own risk (a send
replaces the photos on the tag).

Protocol notes, what was verified on hardware and the open items are in [AGENTS.md](AGENTS.md).

## Wake the tag first

The tag only accepts a connection for a short time after you press the button on its back. It then advertises as
`MS01-Find My`.

1. Force-quit the Kodak app on every phone (it grabs the tag first) and turn off Bluetooth on a phone that was
   just used with the tag.
2. Run a command with a long `--timeout` (the scan keeps waiting). Wait for `Scanning for a tag...`.
3. Press the tag's button once. The CLI connects the moment it sees the tag. If nothing connects, press once more
   after the scan has started; do not press repeatedly.

## Commands

Every sending command takes `--address` (skip scanning), `--timeout` (seconds to scan, default 15) and
`--dry-run` (render only, no Bluetooth). Add `-v` before the command to print raw BLE traffic.

| What | Command | Effect on the tag |
|---|---|---|
| Find the tag | `slidetag.py scan` | none |
| Preview images | `slidetag.py preview a.jpg --out previews/` | none (no Bluetooth) |
| Slideshow | `slidetag.py send a.jpg b.png -y` | **replaces all slideshow slides** (up to 12) |
| One photo | `slidetag.py send photo.jpg --mode single` | temporary display, slides untouched |
| Album | `slidetag.py send a.jpg b.jpg --mode albums -y` | **replaces the album** (up to 12) |
| QR code | `slidetag.py qr "https://example.com" --title Example` | temporary display |
| Countdown | `slidetag.py countdown --title Trip --date 2027-01-31 [--layout A\|B\|C\|D]` | countdown mode, layouts A-D (all tested) |
| Calendar | `slidetag.py calendar --upload [--layout 1-6]` | calendar mode, layouts A-F (F and D tested) |
| To-Do | `slidetag.py todo "Buy milk" "Call dentist" --done 2` | temporary display, up to 5 tasks |
| Delete all | `slidetag.py delete albums -y` (or `slideshow`) | **deletes every photo** in it; the screen goes black |
| Name badge | `slidetag.py badge --first Alex --last Sample --phone "555 010 0199" --email a@example.com --note "Hello"` | temporary display |

Notes:
- `send` options: `--fit cover|contain`, `--contrast`, `--saturation`; slideshow only: `--no-wipe --slot N` writes
  slots without wiping the rest. Plain `send` asks before wiping unless you pass `-y`.
- Images are dithered to the six panel inks and must fit about 19.5 KB per slot; `preview` shows the result.
- Calendar without `--upload` only works when a background is already on the tag; the tag replied `0x68` when none was.
- Layout backgrounds are our own original designs in `templates/` (drawn by `make_templates.py`). The app's own
  images (`templates_orig/`) and Kodak's font are optional, local use only (`SLIDETAG_TEMPLATES=app` uses the app's
  images). Without Kodak's font, countdown C uses Arimo.
- Pacing defaults (`--page-gap 0.05 --chunk-gap 0.01`, before the command) are the slow settings that worked on
  macOS. Faster settings dropped packets. Change them only if you want to experiment.
- There is no delete-one: the app deletes all and re-sends the rest, so use `send` for that. `delete --no-refresh`
  deletes without redrawing (the old photo stays on screen until something new is shown).
- Find My pairing is never touched.

## Examples

```
cd slidetagpy
uv run slidetag.py preview images/mocha.jpg --out previews/        # look before sending
PYTHONUNBUFFERED=1 uv run slidetag.py send images/mocha.jpg --mode single --timeout 240
uv run slidetag.py qr "https://example.com" --title Example --dry-run --out qr.png
```

Use `PYTHONUNBUFFERED=1` when running in the background with output redirected, or the log stays empty.

## Repo contents

- `slidetag.py`: the CLI.
- `captures/`: the Android HCI capture of the real app, its parsers and a how-to for making your own (README inside; the captured data
  is private).
- `templates/`: our own layout backgrounds (`make_templates.py` draws them). `templates_orig/`: the app's (local only).
  `fonts/`: open fonts plus Kodak's (see their READMEs).
- `jadx-out/`, the APK: reverse-engineering sources (see AGENTS.md). `NOTICE`: credit and MIT licence for the ported slidetag-studio code.
- `images/`: test images (`mocha.jpg`, `ME1.png` to `ME6.png`).
