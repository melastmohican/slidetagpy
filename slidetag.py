#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["bleak>=0.22", "pillow>=10", "numpy>=1.26", "segno>=1.6"]
# ///
"""slidetag: upload images to a Kodak SlideTag (MS01 e-ink keychain) over Bluetooth LE.

Protocol sources:
  * Decompiled Kodak Memory Link APK (com.xt.xtandroidbleditherprotocol.XTBleProtocol,
    XTProtocolCommandBuilder, com.xt.xthh4.reto.KodachromeRetoExt/RetoTransport)
  * https://github.com/umsie121/slidetag-studio (js/protocol.js, js/ble.js, js/render.js), MIT, see NOTICE

Usage (see README.md for details):
  uv run slidetag.py scan
  uv run slidetag.py preview a.png b.jpg --out previews/         # no Bluetooth
  uv run slidetag.py send a.png b.jpg ... [--mode slideshow|single|albums] [--dry-run] [-y]
  uv run slidetag.py qr "https://example.com" --title Example
  uv run slidetag.py countdown --title Trip --date 2027-01-31
  uv run slidetag.py calendar --upload
  uv run slidetag.py todo "Buy milk" "Call dentist" --done 2
  uv run slidetag.py delete albums|slideshow -y                  # deletes ALL photos in it
  uv run slidetag.py badge --first Alex --last Sample --phone "555 010 0199" --email a@example.com

WARNING: plain `send` (slideshow) and `send --mode albums` replace every photo in that collection first
(Find My pairing is untouched).
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageEnhance, ImageOps

# --------------------------------------------------------------------------- protocol
SERVICE = "00002760-08c2-11e1-9073-0e8ac72e1001"
WRITE = "00002760-08c2-11e1-9073-0e8ac72e0001"
NOTIFY = "00002760-08c2-11e1-9073-0e8ac72e0002"
NAME_PREFIX = "MS01"
SIZE = 240
PAGE = 1211            # payload bytes per page (XTBleProtocol.PAGE_PAYLOAD_SIZE)
SLOT_BUDGET = 19500    # empirically: slot accepted 19.9 KB, refused 21.3 KB (slidetag-studio)
MAX_SLOTS = 12
CHUNK = 180            # BLE write size (MTU-bound); the Kodak app negotiates MTU, 180 works in practice

# ink order used by the encoder, and the code the tag expects for each
INKS = ["black", "white", "yellow", "red", "blue", "green"]
CODES = [0, 1, 2, 3, 5, 6]
# How the inks look on the panel (calibrated preview palette), used for dithering/previews
PANEL = np.array(
    [[35, 25, 40], [210, 218, 220], [230, 220, 20], [170, 60, 40], [70, 80, 160], [60, 130, 80]],
    dtype=np.float32,
)

XTE = b"XTE"
VERBOSE = False
PAGE_GAP = 0.05    # seconds between pages (hardware-verified; 0.002 loses packets on macOS)
CHUNK_GAP = 0.01   # seconds between BLE writes inside a page (the app uses about 10 ms)
WRITE_MODE = "auto"  # auto/response: acknowledged writes when supported; norsp: write-without-response


def u32(n: int) -> bytes:
    return (n & 0xFFFFFFFF).to_bytes(4, "big")


def command(cmd: int, params: bytes = b"") -> bytes:
    """'XTE' 01 <len> <sum(cmd+params)&FF> <cmd> <params>   (XTProtocolCommandBuilder)"""
    body = bytes([cmd]) + params
    return XTE + bytes([0x01, 6 + len(body), sum(body) & 0xFF]) + body


def fw_ts(unix: float | None = None) -> int:
    """Firmware timestamp used inside 0x1B (RetoTime.toFirmwareTimestamp): unix + local UTC offset - 8 h.
    The 0x07 clock sync still sends plain unix seconds, as the app does."""
    t = int(unix or time.time())
    return t + time.localtime(t).tm_gmtoff - 28800


def time_sync(now: float | None = None) -> bytes:
    return command(0x07, u32(int(now or time.time())))


def play_in_order() -> bytes:
    return command(0x1C, b"\x00")


def delete_all(now: float | None = None) -> bytes:
    # 0x1B mode=3 (slideshow) action=5 (delete all, no refresh) index=0 interval=0 time target=0
    return command(0x1B, bytes([3, 5, 0, 0]) + u32(fw_ts(now)) + u32(0))


def clear_space(nbytes: int) -> bytes:
    return command(0x01, u32(nbytes))


def clear_space_indexed(nbytes: int, index: int = 0) -> bytes:
    # App form (XTBleProtocol.getDeleteFlashOrderWithImageIndex): len32, 0, 0, image index
    return command(0x01, u32(nbytes) + u32(0) + u32(0) + bytes([index & 0xFF]))


def confirm(mode: int, action: int, index: int = 0, interval_days: int = 0, now: float | None = None) -> bytes:
    """0x1B image confirm. mode 1=app display, 2=albums, 3=slideshow; action 0=display only,
    1=save+display, 2=save only, 3=delete one, 4=delete all, 5=delete all w/o refresh."""
    return command(0x1B, bytes([mode, action, index, interval_days]) + u32(fw_ts(now)) + u32(0))


def save_slot(slot: int, show: bool, now: float | None = None, interval_days: int = 1) -> bytes:
    # action 1 = save and display, 2 = save only
    return command(0x1B, bytes([3, 1 if show else 2, slot, interval_days]) + u32(fw_ts(now)) + u32(0))


def pages(payload: bytes) -> list[bytes]:
    """'XTE' 02 <len16 BE> <sum(bytes 7..)&FF> <total> <index> <chunk>   (getPagePackets)"""
    total = -(-len(payload) // PAGE)
    if total > 255:
        raise ValueError(f"too many pages: {total}")
    out = []
    for i in range(total):
        chunk = payload[i * PAGE : (i + 1) * PAGE]
        length = 9 + len(chunk)
        p = bytearray(XTE + bytes([0x02, length >> 8, length & 0xFF, 0, total, i]) + chunk)
        p[6] = sum(p[7:]) & 0xFF
        out.append(bytes(p))
    return out


def _rle(data: bytes) -> bytes:
    """(count, value) pairs, runs capped at 255 (XTBleProtocol.rleHalf)."""
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        j = i + 1
        while j < n and data[j] == data[i] and j - i < 255:
            j += 1
        out += bytes([j - i, data[i]])
        i = j
    return bytes(out)


def _nibbles(idx: np.ndarray) -> bytes:
    codes = np.array(CODES, dtype=np.uint8)[idx.reshape(-1)]
    return ((codes[0::2] << 4) | codes[1::2]).astype(np.uint8).tobytes()


def encode(idx: np.ndarray) -> bytes:
    """idx: 240x240 array of ink indices (0..5). Returns the XTEK file stored in a slot."""
    nib = _nibbles(idx)
    half = len(nib) // 2
    body = _rle(nib[:half]) + _rle(nib[half:])
    head = bytes([0x58, 0x54, 0x45, 0x4B]) + bytes(8) + bytes([1]) + bytes(4)  # 17 bytes
    img = bytes(8) + u32(SIZE) + u32(SIZE) + bytes([1]) + u32(len(body))        # 21 bytes, compress=1
    data = bytearray(head + img + body)
    total = len(data)
    data[8:12] = u32(total)
    data[13:17] = u32(len(head))
    data[4:8] = u32(sum(data[12:]) & 0xFFFFFFFF)
    if total < 4096:
        data += bytes(4096 - total)  # reference sender pads to 4096 (app sends >= 1 flash sector)
    return bytes(data)


def encode_raw(idx: np.ndarray) -> bytes:
    """Mode 1 (single image) payload as captured from the app: same XTEK header, but uncompressed
    (compress byte 0), body = 28800 bytes of packed nibbles, 28838 bytes total, no padding."""
    body = _nibbles(idx)
    head = bytes([0x58, 0x54, 0x45, 0x4B]) + bytes(8) + bytes([1]) + bytes(4)  # 17 bytes
    img = bytes(8) + u32(SIZE) + u32(SIZE) + bytes([0]) + u32(len(body))        # 21 bytes, compress=0
    data = bytearray(head + img + body)
    data[8:12] = u32(len(data))
    data[13:17] = u32(len(head))
    data[4:8] = u32(sum(data[12:]) & 0xFFFFFFFF)
    return bytes(data)


def encoded_size(idx: np.ndarray) -> int:
    nib = _nibbles(idx)
    half = len(nib) // 2
    return max(4096, 38 + len(_rle(nib[:half])) + len(_rle(nib[half:])))


def parse_reply(b: bytes):
    if len(b) < 8 or b[:3] != XTE or b[3] != 0x04:
        return None
    return {"cmd": b[6], "ok": b[7] == 0xFF, "status": b[7], "bitmap": b[8:]}


def missing_pages(reply, count: int) -> list[int]:
    if not reply or reply["ok"] or not reply["bitmap"]:
        return []
    bm = reply["bitmap"]
    return [i for i in range(count) if (i >> 3) < len(bm) and not (bm[i >> 3] >> (7 - (i & 7))) & 1]


# --------------------------------------------------------------------------- imaging
_LO = PANEL.min(axis=0)
_HI = PANEL.max(axis=0)


def load_image(path: Path, mode: str = "cover") -> Image.Image:
    img = ImageOps.exif_transpose(Image.open(path)).convert("RGBA")
    bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
    img = Image.alpha_composite(bg, img).convert("RGB")
    if mode == "cover":
        return ImageOps.fit(img, (SIZE, SIZE), Image.LANCZOS)
    img = ImageOps.contain(img, (SIZE, SIZE), Image.LANCZOS)
    canvas = Image.new("RGB", (SIZE, SIZE), (255, 255, 255))
    canvas.paste(img, ((SIZE - img.width) // 2, (SIZE - img.height) // 2))
    return canvas


def dither(img: Image.Image, strength=0.9, lam=0.0, contrast=1.0, saturation=1.15) -> np.ndarray:
    """Serpentine Floyd-Steinberg into the panel gamut. lam>0 trades detail for compressibility
    by penalising an ink change vs. the pixel two to the left (same nibble of the previous byte)."""
    img = ImageEnhance.Color(img).enhance(saturation)
    a = np.asarray(img, dtype=np.float32)
    a = 128 + (a - 128) * contrast
    v = np.clip(a, 0, 255) / 255.0
    buf = (PANEL[0] + v * (PANEL[1] - PANEL[0])).reshape(-1, 3).tolist()  # into what the inks can make
    pal = PANEL.tolist()
    lo, hi = _LO.tolist(), _HI.tolist()
    out = [0] * (SIZE * SIZE)
    pen = lam * 6000
    for y in range(SIZE):
        ltr = y % 2 == 0
        d = 1 if ltr else -1
        for k in range(SIZE):
            x = k if ltr else SIZE - 1 - k
            i = y * SIZE + x
            px = buf[i]
            r = min(hi[0], max(lo[0], px[0])); g = min(hi[1], max(lo[1], px[1])); b = min(hi[2], max(lo[2], px[2]))
            ref = x - 2 * d
            prev = out[y * SIZE + ref] if pen and 0 <= ref < SIZE else -1
            best, bd = 0, 1e18
            for j in range(6):
                p = pal[j]
                dd = (r - p[0]) ** 2 + (g - p[1]) ** 2 + (b - p[2]) ** 2
                if prev >= 0 and j != prev:
                    dd += pen
                if dd < bd:
                    bd, best = dd, j
            out[i] = best
            er, eg, eb = (r - pal[best][0]) * strength, (g - pal[best][1]) * strength, (b - pal[best][2]) * strength
            for xx, yy, w in ((x + d, y, 7 / 16), (x - d, y + 1, 3 / 16), (x, y + 1, 5 / 16), (x + d, y + 1, 1 / 16)):
                if 0 <= xx < SIZE and yy < SIZE:
                    t = buf[yy * SIZE + xx]
                    t[0] += er * w; t[1] += eg * w; t[2] += eb * w
    return np.array(out, dtype=np.uint8).reshape(SIZE, SIZE)


def _despeckle(idx: np.ndarray) -> None:
    left, mid, right = idx[:, :-2], idx[:, 1:-1], idx[:, 2:]
    m = (left == right) & (mid != left)
    mid[m] = left[m]


def fit(img: Image.Image, **opts):
    """Dither, raising the run penalty (then despeckling) until the slide fits a slot."""
    size = lam = 0
    idx = None
    for lam in (0, 0.1, 0.2, 0.35, 0.55, 0.8, 1.1, 1.5, 2, 3):
        idx = dither(img, lam=lam, **opts)
        size = encoded_size(idx)
        if size <= SLOT_BUDGET:
            break
    passes = 0
    while size > SLOT_BUDGET and passes < 6:
        _despeckle(idx)
        size = encoded_size(idx)
        passes += 1
    return idx, size, lam


def preview_image(idx: np.ndarray) -> Image.Image:
    return Image.fromarray(PANEL.astype(np.uint8)[idx], "RGB")


BOLD_FONTS = ["/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/Library/Fonts/Arial Bold.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


def _bold_font(size: int):
    from PIL import ImageFont

    for f in BOLD_FONTS:
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default(size)


def render_qr(text: str, title: str | None = None, ecc: str = "m") -> np.ndarray:
    """QR code as a 240x240 array of ink indices (black 0 on white 1). With a title it follows the app's
    layout (measured from a captured send): bold title centred near the top, QR in a 165px box below it,
    version 4 or larger, integer module size. Without a title the QR is centred and as large as fits."""
    import segno
    from PIL import ImageDraw

    q = None
    for version in ([4] if title else [None]):
        try:
            q = segno.make(text, error=ecc, version=version, micro=False)
        except Exception:
            q = None
    q = q or segno.make(text, error=ecc, micro=False)
    rows = [list(r) for r in q.matrix]
    n = len(rows)
    box = 165 if title else SIZE - 4  # quiet zone: the box's white margin
    scale = box // n
    if scale < 1:
        sys.exit(f"text too long for a {SIZE}px QR code ({n} modules); shorten it")
    m = np.kron(np.array(rows, dtype=np.uint8), np.ones((scale, scale), dtype=np.uint8))
    img = Image.new("L", (SIZE, SIZE), 255)
    px = np.asarray(img).copy()
    side = m.shape[0]
    x0 = (SIZE - side) // 2
    y0 = 54 if title else (SIZE - side) // 2
    block = np.where(m == 1, 0, 255).astype(np.uint8)
    px[y0 : y0 + side, x0 : x0 + side] = block
    if title:
        img = Image.fromarray(px)
        size = 21
        while size > 10:
            font = _bold_font(size)
            w = ImageDraw.Draw(img).textlength(title, font=font)
            if w <= SIZE - 24:
                break
            size -= 1
        ImageDraw.Draw(img).text(((SIZE - w) / 2, 23), title, fill=0, font=font)
        px = np.asarray(img)
    idx = np.where(px < 128, 0, 1).astype(np.int64)  # ink 0 = black, 1 = white
    print(f"  QR: {n}x{n} modules, {scale}px each ({'scannable' if scale >= 4 else 'small, may be hard to scan'})")
    return idx


TEMPLATES = Path(__file__).resolve().parent / "templates"           # our own original designs (make_templates.py)
APP_TEMPLATES = Path(__file__).resolve().parent / "templates_orig"  # the app's own images (local use only)


def template_path(kind: str, name: str) -> Path:
    """Template image for e.g. ("countdown", "A"): our own design in templates/, else the app's JPEG in
    templates_orig/. Set SLIDETAG_TEMPLATES=app to force the app's images (for comparison)."""
    own = TEMPLATES / f"{kind}_{name}.png"
    if own.exists() and os.environ.get("SLIDETAG_TEMPLATES") != "app":
        return own
    return APP_TEMPLATES / f"{kind}_{name}.jpg"


def quantize_template(path: Path) -> np.ndarray:
    """Nearest panel colour per pixel (what the app does to its flat template images; checked exact on layout F)."""
    px = np.asarray(Image.open(path).convert("RGB"), dtype=np.float32).reshape(-1, 3)
    d = ((px[:, None, :] - PANEL[None, :, :]) ** 2).sum(axis=2)
    return d.argmin(axis=1).reshape(SIZE, SIZE).astype(np.int64)


def render_calendar_background(layout: int = 6) -> np.ndarray:
    """Calendar layout 1-6 (A-F) background: the app's template image, converted to the six inks.
    The tag draws the calendar grid itself on top."""
    path = template_path("calendar", "ABCDEF"[layout - 1])
    if not path.exists():
        sys.exit(f"missing {path} (see templates/README.md)")
    return quantize_template(path)


FONTS = Path(__file__).resolve().parent / "fonts"

# Countdown layouts from the app's JS (hermes-dec of the bundle). Boxes are in a 150-unit view box (x, y, w, h),
# scaled to 240 px. Font size = floor(min(box_w*width_ratio, box_h*height_ratio) * font_scale). Android values.
# Layout B was fitted against the app's captured image (letter spacing, label size, +0.08*size vertical shift);
# A, C and D use the values from the code and have not been compared with a capture.
COUNTDOWN_LAYOUTS = {
    "A": dict(font="Cardo-Bold.ttf", color=(0, 0, 0), upper=True, days=("DAYS LEFT", "DAY LEFT"),
              title=dict(box=(10, 12, 130, 16), wr=0.58, hr=0.71, scale=1.0, off=-0.12, lh=1.15),
              label=dict(box=(10, 96, 130, 20), wr=0.58, hr=0.62, scale=1.0, off=0.08, lh=1.5)),
    "B": dict(font="Oswald-Bold.ttf", color=(0, 0, 0), upper=True, days=("DAYS LEFT", "DAY LEFT"),
              title=dict(box=(10, 32, 130, 16), wr=0.72, hr=0.78, scale=1.2, off=-0.02, lh=1.15, dx=-1, ls=0.5),
              label=dict(box=(10, 98, 130, 16), wr=1.1, hr=1.0, scale=1.0, off=0.0, lh=1.0, size=23, dx=-1, ls=0.25)),
    "C": dict(font="KodachromeNeueLabel.otf", color=(250, 174, 23), upper=True, days=("DAYS LEFT", "DAY LEFT"),
              title=dict(box=(12, 23, 126, 18), wr=0.74, hr=0.88, scale=1.0, off=0.08, lh=1.15),
              label=dict(box=(12, 103, 126, 18), wr=0.74, hr=0.88, scale=1.0, off=0.08, lh=1.15)),
    "D": dict(font="Lato-Regular.ttf", color=(255, 255, 255), upper=False, days=("Days Left", "Day Left"),
              title=dict(box=(22, 32, 106, 18), wr=0.68, hr=0.78, scale=1.0, off=0.0, lh=1.15),
              label=dict(box=(22, 102, 106, 19), wr=0.68, hr=0.78, scale=1.0, off=0.0, lh=1.15)),
}
FALLBACK_FONT = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
# Open stand-ins used when a font file is missing (Kodak's own font is not redistributable).
# Value: (file, variable-font weight or None). Arimo 600 matches Kodachrome Neue Label in stroke weight.
FONT_SUBSTITUTES = {"KodachromeNeueLabel.otf": ("Arimo.ttf", 600)}


def _load_font(font_file: str, size: int):
    """Load a layout font; use an open substitute if the file is absent, system Arial as a last resort."""
    from PIL import ImageFont

    path, wght = FONTS / font_file, None
    if not path.exists() and font_file in FONT_SUBSTITUTES:
        sub, wght = FONT_SUBSTITUTES[font_file]
        path = FONTS / sub
    font = ImageFont.truetype(str(path) if path.exists() else FALLBACK_FONT, size)
    if wght and path.exists():
        font.set_variation_by_axes([wght])
    return font


def _draw_slot(img: Image.Image, text: str, spec: dict, font_file: str, color: tuple[int, int, int]):
    """Draw one centred text slot the way the app's TextSlot lays it out (box scaled 150 -> 240 units)."""
    from PIL import ImageDraw, ImageFont

    k = SIZE / 150
    x, y, w, h = (round(v * k) for v in spec["box"])
    size = spec.get("size") or max(8, int(min(w * spec["wr"], h * spec["hr"]) * spec["scale"]))
    font = _load_font(font_file, size)
    d = ImageDraw.Draw(img)
    while d.textlength(text, font=font) > w and size > 8:  # shrink to the box width
        size -= 1
        font = _load_font(font_file, size)
    asc, desc = font.getmetrics()
    line_h = size * spec["lh"]
    top = y + (h - line_h) / 2 + spec["off"] * size + (line_h - (asc + desc)) / 2 + 0.08 * size + spec.get("dy", 0)
    ls = spec.get("ls", 0.0)  # letter spacing in px
    tw = d.textlength(text, font=font) + ls * (len(text) - 1)
    cx = x + (w - tw) / 2 + spec.get("dx", 0)
    if not ls:
        d.text((cx, top), text, font=font, fill=color)
    else:
        for ch in text:
            d.text((cx, top), ch, font=font, fill=color)
            cx += d.textlength(ch, font=font) + ls


def render_countdown(title: str, days: int, layout: str = "B") -> np.ndarray:
    """Countdown layout A-D: the app's template image plus the event title and "DAY(S) LEFT" label drawn the way
    the app does it. The number is left out: the tag draws it itself. Ink via nearest panel colour."""
    spec = COUNTDOWN_LAYOUTS[layout]
    img = Image.open(template_path("countdown", layout)).convert("RGB")
    _draw_slot(img, title.upper() if spec["upper"] else title, spec["title"], spec["font"], spec["color"])
    _draw_slot(img, spec["days"][1] if days == 1 else spec["days"][0], spec["label"], spec["font"], spec["color"])
    px = np.asarray(img, dtype=np.float32).reshape(-1, 3)
    dist = ((px[:, None, :] - PANEL[None, :, :]) ** 2).sum(axis=2)
    return dist.argmin(axis=1).reshape(SIZE, SIZE).astype(np.int64)


REGULAR_FONTS = ["/System/Library/Fonts/Supplemental/Arial.ttf", "/Library/Fonts/Arial.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
TODO_MAX = 5
# 18x18 checkbox as captured: '#' black, '.' yellow. Corners are rounded; a done task has a yellow tick.
_BOX_OFF = [
    ".################.", "##################", "##################", "##################",
    "##################", "##################", "##################", "##################",
    "##################", "##################", "##################", "##################",
    "##################", "##################", "##################", "##################",
    "##################", ".################.",
]
_BOX_ON = [
    ".################.", "##################", "##################", "##################",
    "#############..###", "############..####", "##########...#####", "#########...######",
    "####.###...#######", "###..##...########", "###...#..#########", "####.....#########",
    "#####...##########", "######..##########", "##################", "##################",
    "##################", ".################.",
]
_BOX_OFF[16] = _BOX_ON[16] = "#################."  # stray edge pixel in the app image
_BOX_ON[10] = "###......#########"


def render_todo(items: list[str], done: set[int] | None = None) -> np.ndarray:
    """To-Do list as captured from the app: yellow background, filled black 18px checkbox at x=14 and text
    at x=42 per row, rows 46px apart starting at y=19, regular sans about 14px. Done tasks (1-based in `done`)
    get a yellow tick inside the box; the text is unchanged (captured from the app)."""
    from PIL import ImageDraw, ImageFont

    if not 1 <= len(items) <= TODO_MAX:
        sys.exit(f"give 1-{TODO_MAX} tasks (the app's layout fits {TODO_MAX} rows)")
    idx = np.full((SIZE, SIZE), 2, dtype=np.int64)  # yellow
    path = next((f for f in REGULAR_FONTS if Path(f).exists()), None)
    font = ImageFont.truetype(path, 14) if path else ImageFont.load_default(14)
    img = Image.new("L", (SIZE, SIZE), 255)
    d = ImageDraw.Draw(img)
    cap_top = d.textbbox((0, 0), "T", font=font)[1]
    max_w = SIZE - 42 - 8
    for k, text in enumerate(items):
        y = 19 + 46 * k
        rows = _BOX_ON if (done and k + 1 in done) else _BOX_OFF
        idx[y : y + 18, 14:32] = np.array([[2 if c == "." else 0 for c in r] for r in rows])
        while d.textlength(text, font=font) > max_w and len(text) > 1:
            text = text[:-2] + "\u2026" if not text.endswith("\u2026") else text[:-2] + "\u2026"
        d.text((42, y + 3 - cap_top), text, fill=0, font=font)
    idx[np.asarray(img) < 128] = 0
    return idx


def render_badge(first: str, last: str = "", phone: str = "", email: str = "", note: str = "") -> np.ndarray:
    """Name badge as captured from the app: yellow, bold first and last name, a 4px rule, CONTACT label with
    phone and email, NOTE label with wrapped note text. Positions are fixed, so empty fields keep their blank
    height (as the app does). Only the layout was copied from the capture; no personal data is stored."""
    from PIL import ImageDraw, ImageFont

    def font(paths, size):
        p = next((f for f in paths if Path(f).exists()), None)
        return ImageFont.truetype(p, size) if p else ImageFont.load_default(size)

    img = Image.new("L", (SIZE, SIZE), 255)
    d = ImageDraw.Draw(img)

    def put(text, fnt, x, cap_top):
        cap = d.textbbox((0, 0), "H", font=fnt)
        d.text((x, cap_top - cap[1]), text, fill=0, font=fnt)

    max_w = 206
    for text, cap_top in ((first, 19), (last, 41)):
        size = 21
        while size > 10 and d.textlength(text, font=font(BOLD_FONTS, size)) > max_w:
            size -= 1
        put(text, font(BOLD_FONTS, size), 17, cap_top)
    d.rectangle([17, 69, 222, 72], fill=0)
    label, body = font(BOLD_FONTS, 16), font(REGULAR_FONTS, 15)
    put("CONTACT", label, 17, 85)
    put(phone, body, 17, 106)
    put(email, body, 17, 127)
    put("NOTE", label, 17, 170)
    lines, cur = [], ""
    for word in note.split():
        trial = (cur + " " + word).strip()
        if d.textlength(trial, font=body) <= max_w:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    for k, line in enumerate(lines[:2]):
        put(line, body, 17, 191 + 21 * k)
    idx = np.full((SIZE, SIZE), 2, dtype=np.int64)  # yellow
    idx[np.asarray(img) < 128] = 0
    return idx


def prepare(paths: list[Path], args) -> list[tuple[Path, np.ndarray, int]]:
    if not paths:
        sys.exit("no images given")
    if len(paths) > MAX_SLOTS:
        sys.exit(f"at most {MAX_SLOTS} slides; got {len(paths)}")
    out = []
    for p in paths:
        t0 = time.time()
        idx, size, lam = fit(load_image(p, args.fit), contrast=args.contrast, saturation=args.saturation)
        fits = size <= SLOT_BUDGET
        print(f"  {p.name}: {size/1000:.1f} KB of {SLOT_BUDGET/1000:.1f} KB (run penalty {lam}) "
              f"{'ok' if fits else 'TOO BIG'} [{time.time()-t0:.1f}s]")
        if not fits:
            sys.exit(f"{p} does not fit a slot even at maximum compression; use a simpler image")
        out.append((p, idx, size))
    return out


# --------------------------------------------------------------------------- BLE
class Tag:
    def __init__(self, address: str | None, timeout: float):
        self.address, self.timeout = address, timeout
        self.client = None
        self.q: asyncio.Queue = asyncio.Queue()

    async def connect(self):
        from bleak import BleakClient, BleakScanner

        if not self.address:
            print(f"Scanning for a tag named {NAME_PREFIX}* ({self.timeout:.0f}s). Close the Kodak app and press the tag button.")
            dev = await BleakScanner.find_device_by_filter(
                lambda d, ad: (d.name or ad.local_name or "").startswith(NAME_PREFIX), timeout=self.timeout)
            if not dev:
                sys.exit("no SlideTag found")
            print(f"Found {dev.name} ({dev.address})")
            self.address = dev.address
        self.client = BleakClient(self.address)
        await self.client.connect()
        await self.client.start_notify(NOTIFY, self._on_notify)
        try:
            self.chunk = max(20, min(CHUNK, self.client.mtu_size - 3))
        except Exception:
            self.chunk = CHUNK
        try:
            props = self.client.services.get_characteristic(WRITE).properties
        except Exception:
            props = []
        self.acked = WRITE_MODE != "norsp" and "write" in props
        print(f"Connected (write chunk {self.chunk} bytes, props {props}, "
              f"{'acknowledged' if self.acked else 'unacknowledged'} writes)")

    def _on_notify(self, _c, data: bytearray):
        if VERBOSE:
            print(f"    <- {bytes(data).hex()}")
        r = parse_reply(bytes(data))
        if r:
            self.q.put_nowait(r)

    async def disconnect(self):
        if self.client and self.client.is_connected:
            await self.client.disconnect()

    async def raw(self, data: bytes):
        n = getattr(self, "chunk", CHUNK)
        for i in range(0, len(data), n):
            await self.client.write_gatt_char(WRITE, data[i : i + n], response=getattr(self, "acked", False))
            if CHUNK_GAP:
                await asyncio.sleep(CHUNK_GAP)

    async def ask(self, label: str, data: bytes, wait: float = 10.0):  # confirm callers pass longer waits
        while not self.q.empty():
            self.q.get_nowait()
        if VERBOSE:
            print(f"    -> {data[:24].hex()}{'...' if len(data) > 24 else ''} (connected={self.client.is_connected})")
        await self.raw(data)
        try:
            r = await asyncio.wait_for(self.q.get(), wait)
        except asyncio.TimeoutError:
            r = None
        print(f"  {label}: {'no reply' if r is None else 'ok' if r['ok'] else f'status {r['status']:02x}'}")
        return r

    async def transfer(self, label: str, pgs: list[bytes], confirm_cmd: bytes) -> dict | None:
        """Send pages, then the confirm command. On 0x68 ("pages missing") ask the tag which pages it has
        (cmd 0x04) and resend those, or all pages if it doesn't say. Up to 3 rounds, like the app."""
        todo, reply = list(range(len(pgs))), None
        for rnd in range(3):
            for i in todo:
                await self.raw(pgs[i])
                await asyncio.sleep(PAGE_GAP)
            reply = await self.ask(f"{label} ({len(pgs)} pages, round {rnd + 1})", confirm_cmd, wait=45)
            if reply is None or reply["ok"]:
                break
            todo = missing_pages(reply, len(pgs))
            if not todo and reply["status"] == 0x68:
                state = await self.ask("page state", command(0x04, b"\x01"), wait=5)
                todo = missing_pages(state, len(pgs)) if state and state["status"] == 0x68 else []
                if not todo:
                    todo = list(range(len(pgs)))
            if not todo:
                break
            print(f"  resending {len(todo)} pages: {todo}")
        return reply

    async def send_single(self, payload: bytes, action: int) -> bool:
        """Mode 1 (app display): clear, pages, confirm. action 0=display only, 1=save+show, 2=save only."""
        await self.connect()
        try:
            await self.ask("clock sync", time_sync())
            pgs = pages(payload)
            await self.ask(f"clear {len(payload)} bytes", clear_space_indexed(len(payload), 0))
            reply = await self.transfer(f"confirm mode 1 action {action}", pgs, confirm(1, action))
            return bool(reply and reply["ok"])
        finally:
            await self.disconnect()

    async def send_slideshow(self, payloads: list[bytes], wipe: bool = True, first_slot: int = 1) -> int:
        await self.connect()
        try:
            await self.ask("clock sync", time_sync())
            await self.ask("play in order", play_in_order())
            if wipe:
                await self.ask("wipe slides", delete_all())
            good = 0
            # The app sends the first image last (slots 2..N, then slot 1 with save+show), so the tag ends on it.
            order = list(range(1, len(payloads))) + [0]
            for k in order:
                payload = payloads[k]
                slot, last = first_slot + k, k == 0
                pgs = pages(payload)
                await self.ask(f"slot {slot}: clear {len(payload)} bytes", clear_space(len(payload)))
                reply = await self.transfer(f"slot {slot}: save{' + show' if last else ''}", pgs, save_slot(slot, last))
                good += bool(reply and reply["ok"])
                await asyncio.sleep(0.1)
            return good
        finally:
            await self.disconnect()


    async def send_countdown(self, payload: bytes, layout: int, target_unix: int) -> bool:
        """Countdown (mode 5), as captured: clock sync, indexed clear, pages, 0x1B mode 5 action 1 with
        the firmware 'now' and the firmware target time."""
        await self.connect()
        try:
            await self.ask("clock sync", time_sync())
            await self.ask(f"clear {len(payload)} bytes", clear_space_indexed(len(payload), layout))
            cmd = command(0x1B, bytes([5, 1, layout, 0]) + u32(fw_ts()) + u32(fw_ts(target_unix)))
            reply = await self.transfer(f"confirm countdown layout {layout}", pages(payload), cmd)
            return bool(reply and reply["ok"])
        finally:
            await self.disconnect()

    async def send_calendar(self, layout: int, payload: bytes | None) -> bool:
        """Calendar (mode 4). With a payload: clock, clear, background pages, 0x1B 04 01 <layout>. Without:
        clock sync and the activate command only (uses the background already stored on the tag)."""
        await self.connect()
        try:
            await self.ask("clock sync", time_sync())
            cmd = command(0x1B, bytes([4, 1, layout, 0]) + u32(fw_ts()) + u32(0))
            if payload is None:
                reply = await self.ask(f"activate calendar layout {layout}", cmd, wait=45)
            else:
                await self.ask(f"clear {len(payload)} bytes", clear_space_indexed(len(payload), layout))
                reply = await self.transfer(f"confirm calendar layout {layout}", pages(payload), cmd)
            return bool(reply and reply["ok"])
        finally:
            await self.disconnect()

    async def delete_all(self, mode: int, refresh: bool = True) -> bool:
        """Delete every photo of a collection (mode 2 albums, 3 slideshow), as the app does before it re-uploads:
        clock sync, play in order (0x1C), then 0x1B <mode> action 5 (delete all, no refresh; the screen keeps the old photo)
        or action 4 (delete all, refresh; from the APK, the app was never seen sending it). The app has no
        delete-one command; to remove one photo it deletes all and re-sends the rest."""
        await self.connect()
        try:
            await self.ask("clock sync", time_sync())
            await self.ask("play in order", play_in_order())
            cmd = command(0x1B, bytes([mode, 4 if refresh else 5, 0, 0]) + u32(fw_ts()) + u32(0))
            reply = await self.ask(f"delete all ({'refresh' if refresh else 'no refresh'})", cmd, wait=45)
            return bool(reply and reply["ok"])
        finally:
            await self.disconnect()

    async def send_album(self, payloads: list[bytes]) -> int:
        """Albums (mode 2), as captured from the app: play order, delete all, then slots 2..N saved
        (action 2), slot 1 last with save+show (action 1). Indexed 13-byte clear before each slot."""
        await self.connect()
        try:
            await self.ask("clock sync", time_sync())
            await self.ask("play in order", play_in_order())
            await self.ask("wipe album", command(0x1B, bytes([2, 5, 0, 0]) + u32(fw_ts()) + u32(0)))
            good = 0
            for slot in list(range(2, len(payloads) + 1)) + [1]:
                payload = payloads[slot - 1]
                last = slot == 1
                pgs = pages(payload)
                await self.ask(f"slot {slot}: clear {len(payload)} bytes", clear_space_indexed(len(payload), slot))
                reply = await self.transfer(f"slot {slot}: save{' + show' if last else ''}", pgs,
                                            confirm(2, 1 if last else 2, slot, 0))
                good += bool(reply and reply["ok"])
                await asyncio.sleep(0.1)
            return good
        finally:
            await self.disconnect()


# --------------------------------------------------------------------------- commands
async def cmd_scan(args):
    from bleak import BleakScanner

    print(f"Scanning {args.timeout:.0f}s...")
    found = await BleakScanner.discover(timeout=args.timeout, return_adv=True)
    hits = [(d, ad) for d, ad in found.values() if (d.name or ad.local_name or "").startswith(NAME_PREFIX)
            or SERVICE in [s.lower() for s in ad.service_uuids]]
    for d, ad in hits:
        print(f"{d.address}  {d.name or ad.local_name}  rssi={ad.rssi}")
    if not hits:
        print("No SlideTag found. Close the Kodak app, press the tag's button, and retry.")


def cmd_preview(args):
    prepared = prepare([Path(p) for p in args.images], args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for n, (p, idx, _size) in enumerate(prepared, 1):
        preview_image(idx).resize((480, 480), Image.NEAREST).save(out / f"{n:02d}_{p.stem}.png")
        (out / f"{n:02d}_{p.stem}.xtek").write_bytes(encode(idx))
    print(f"Wrote previews and .xtek files to {out}/")


async def cmd_qr(args):
    idx = render_qr(args.text, title=args.title, ecc=args.ecc)
    payload = encode(idx)
    if args.out:
        preview_image(idx).resize((480, 480), Image.NEAREST).save(args.out)
        print(f"Wrote preview to {args.out}")
    if args.dry_run:
        print(f"Dry run: QR, {len(pages(payload))} pages, nothing sent.")
        return
    ok = await Tag(args.address, args.timeout).send_single(payload, 0)
    print("done" if ok else "tag did not acknowledge")
    sys.exit(0 if ok else 1)


async def cmd_countdown(args):
    import datetime as dt

    day = dt.date.fromisoformat(args.date)
    target = dt.datetime.combine(day, dt.time(0, 0)).timestamp()
    if target <= time.time():
        sys.exit("the target date must be in the future")
    days = (day - dt.date.today()).days
    idx = render_countdown(args.title, days, args.layout)
    payload = encode(idx)
    if args.out:
        preview_image(idx).resize((480, 480), Image.NEAREST).save(args.out)
        print(f"Wrote preview to {args.out}")
    print(f"  target {dt.datetime.fromtimestamp(target):%Y-%m-%d %H:%M} local, {days} day(s) from today")
    if args.dry_run:
        print(f"Dry run: countdown, {len(pages(payload))} pages, nothing sent.")
        return
    ok = await Tag(args.address, args.timeout).send_countdown(payload, "ABCD".index(args.layout) + 1, int(target))
    print("done" if ok else "tag did not acknowledge")
    sys.exit(0 if ok else 1)


async def cmd_calendar(args):
    if not 1 <= args.layout <= 6:
        sys.exit("--layout must be 1-6 (A=1 ... F=6)")
    payload = None
    if args.upload:
        payload = encode(render_calendar_background(args.layout))
    if args.dry_run:
        print(f"Dry run: calendar layout {args.layout}, {'activate only' if payload is None else str(len(pages(payload))) + ' pages'}, nothing sent.")
        return
    ok = await Tag(args.address, args.timeout).send_calendar(args.layout, payload)
    print("done" if ok else "tag did not acknowledge")
    sys.exit(0 if ok else 1)


async def cmd_todo(args):
    done = {int(x) for x in args.done.split(",") if x.strip()} if args.done else set()
    if any(not 1 <= n <= len(args.tasks) for n in done):
        sys.exit(f"--done numbers must be between 1 and {len(args.tasks)}")
    idx = render_todo(args.tasks, done)
    payload = encode(idx)
    if args.out:
        preview_image(idx).resize((480, 480), Image.NEAREST).save(args.out)
        print(f"Wrote preview to {args.out}")
    if args.dry_run:
        print(f"Dry run: To-Do, {len(pages(payload))} pages, nothing sent.")
        return
    ok = await Tag(args.address, args.timeout).send_single(payload, 0)
    print("done" if ok else "tag did not acknowledge")
    sys.exit(0 if ok else 1)


async def cmd_badge(args):
    idx = render_badge(args.first, args.last, args.phone, args.email, args.note)
    payload = encode(idx)
    if args.out:
        preview_image(idx).resize((480, 480), Image.NEAREST).save(args.out)
        print(f"Wrote preview to {args.out}")
    if args.dry_run:
        print(f"Dry run: badge, {len(pages(payload))} pages, nothing sent.")
        return
    ok = await Tag(args.address, args.timeout).send_single(payload, 0)
    print("done" if ok else "tag did not acknowledge")
    sys.exit(0 if ok else 1)


async def cmd_delete(args):
    mode = {"albums": 2, "slideshow": 3}[args.collection]
    if not args.yes and input(f"This DELETES ALL photos in the {args.collection} on the tag. Continue? [y/N] ").strip().lower() != "y":
        sys.exit("aborted")
    ok = await Tag(args.address, args.timeout).delete_all(mode, refresh=not args.no_refresh)
    print("done" if ok else "tag did not acknowledge")
    sys.exit(0 if ok else 1)


async def cmd_send(args):
    if args.mode == "single":
        if len(args.images) != 1:
            sys.exit("--mode single takes exactly one image")
        prepared = prepare([Path(args.images[0])], args)
        payload = encode_raw(prepared[0][1])
        action = {"display": 0, "save-show": 1, "save": 2}[args.action]
        if args.dry_run:
            print(f"Dry run: single image, {len(pages(payload))} pages, action {args.action}, nothing sent.")
            return
        ok = await Tag(args.address, args.timeout).send_single(payload, action)
        print("done" if ok else "tag did not acknowledge")
        sys.exit(0 if ok else 1)
    prepared = prepare([Path(p) for p in args.images], args)
    payloads = [encode(idx) for _, idx, _ in prepared]
    if args.mode == "albums":
        if len(payloads) > MAX_SLOTS:
            sys.exit(f"albums hold at most {MAX_SLOTS} images")
        if args.dry_run:
            print(f"Dry run: album of {len(payloads)} images, {sum(len(pages(p)) for p in payloads)} pages total, nothing sent.")
            return
        if not args.yes and input(f"This REPLACES the album with {len(payloads)} photos. Continue? [y/N] ").strip().lower() != "y":
            sys.exit("aborted")
        good = await Tag(args.address, args.timeout).send_album(payloads)
        print(f"{good} of {len(payloads)} album slots saved")
        sys.exit(0 if good == len(payloads) else 1)
    if args.dry_run:
        n = sum(len(pages(p)) for p in payloads)
        print(f"Dry run: {len(payloads)} slides, {n} pages total, nothing sent.")
        return
    wipe = not args.no_wipe
    if args.slot + len(payloads) - 1 > MAX_SLOTS:
        sys.exit(f"slots {args.slot}..{args.slot + len(payloads) - 1} exceed {MAX_SLOTS}")
    if wipe and args.slot != 1:
        sys.exit("--slot needs --no-wipe (a wipe starts at slot 1)")
    if wipe and not args.yes:
        ans = input(f"This REPLACES all {len(payloads)}+ photos on the tag. Continue? [y/N] ")
        if ans.strip().lower() != "y":
            sys.exit("aborted")
    good = await Tag(args.address, args.timeout).send_slideshow(payloads, wipe, args.slot)
    print(f"{good} of {len(payloads)} slots saved")
    sys.exit(0 if good == len(payloads) else 1)


def main():
    ap = argparse.ArgumentParser(description="Upload images to a Kodak SlideTag over BLE")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def imaging(p):
        p.add_argument("images", nargs="+")
        p.add_argument("--fit", choices=["cover", "contain"], default="cover", help="crop to fill (default) or letterbox")
        p.add_argument("--contrast", type=float, default=1.0)
        p.add_argument("--saturation", type=float, default=1.15)

    s = sub.add_parser("scan"); s.add_argument("--timeout", type=float, default=8)
    s = sub.add_parser("preview", help="dither and write PNG previews + .xtek files (no Bluetooth)")
    imaging(s); s.add_argument("--out", default="out")
    s = sub.add_parser("qr", help="show a QR code on the tag (mode 1, temporary, slideshow untouched)")
    s.add_argument("text", help="the link or text the QR code encodes")
    s.add_argument("--title", help="title shown above the QR code, like the app's QR screen")
    s.add_argument("--ecc", choices=["l", "m", "q", "h"], default="m", help="error correction (default m)")
    s.add_argument("--out", help="also write a PNG preview here")
    s.add_argument("--address", help="BLE address/UUID (skip scanning)")
    s.add_argument("--timeout", type=float, default=15)
    s.add_argument("--dry-run", action="store_true", help="render only, no Bluetooth")
    s = sub.add_parser("countdown", help="show a countdown to a date (mode 5, layouts A-D; the tag draws the number)")
    s.add_argument("--layout", choices=list("ABCD"), default="B", help="countdown layout (default B)")
    s.add_argument("--title", required=True, help="event name shown on the tag, e.g. TRIP")
    s.add_argument("--date", required=True, help="target date, YYYY-MM-DD (local midnight)")
    s.add_argument("--out", help="also write a PNG preview here")
    s.add_argument("--address", help="BLE address/UUID (skip scanning)")
    s.add_argument("--timeout", type=float, default=15)
    s.add_argument("--dry-run", action="store_true", help="render only, no Bluetooth")
    s = sub.add_parser("calendar", help="show the tag's calendar (mode 4); the tag draws the grid itself")
    s.add_argument("--layout", type=int, default=6, help="layout 1-6 (A-F), default 6 (F)")
    s.add_argument("--upload", action="store_true", help="also upload the captured background image (default: activate only)")
    s.add_argument("--address", help="BLE address/UUID (skip scanning)")
    s.add_argument("--timeout", type=float, default=15)
    s.add_argument("--dry-run", action="store_true", help="no Bluetooth")
    s = sub.add_parser("todo", help="show a To-Do list (mode 1, temporary, up to 5 tasks)")
    s.add_argument("tasks", nargs="+", help="task texts")
    s.add_argument("--done", help="comma-separated task numbers to show as done, e.g. 2 or 1,3")
    s.add_argument("--out", help="also write a PNG preview here")
    s.add_argument("--address", help="BLE address/UUID (skip scanning)")
    s.add_argument("--timeout", type=float, default=15)
    s.add_argument("--dry-run", action="store_true", help="render only, no Bluetooth")
    s = sub.add_parser("badge", help="show a name badge (mode 1, temporary); first name is required")
    s.add_argument("--first", required=True)
    s.add_argument("--last", default="")
    s.add_argument("--phone", default="")
    s.add_argument("--email", default="")
    s.add_argument("--note", default="", help="up to 2 lines")
    s.add_argument("--out", help="also write a PNG preview here")
    s.add_argument("--address", help="BLE address/UUID (skip scanning)")
    s.add_argument("--timeout", type=float, default=15)
    s.add_argument("--dry-run", action="store_true", help="render only, no Bluetooth")
    s = sub.add_parser("delete", help="delete ALL photos of a collection (the app has no delete-one: it deletes all "
                       "and re-sends the rest, so use `send` for that)")
    s.add_argument("collection", choices=["albums", "slideshow"])
    s.add_argument("--address", help="BLE address/UUID (skip scanning)")
    s.add_argument("--timeout", type=float, default=15)
    s.add_argument("--no-refresh", action="store_true", help="action 5: delete without redrawing the screen (what the app does before it re-uploads)")
    s.add_argument("-y", "--yes", action="store_true", help="skip the confirmation")
    s = sub.add_parser("send", help="send 1-12 images as the slideshow (replaces all slides)")
    imaging(s)
    s.add_argument("--mode", choices=["slideshow", "single", "albums"], default="slideshow",
                   help="slideshow replaces all slides; single shows one image (mode 1, no wipe); "
                        "albums replaces the album (mode 2, up to 12)")
    s.add_argument("--action", choices=["display", "save-show", "save"], default="display",
                   help="single mode only: display (temporary, default), save-show, save")
    s.add_argument("--address", help="BLE address/UUID (skip scanning)")
    s.add_argument("--timeout", type=float, default=15)
    s.add_argument("--no-wipe", action="store_true", help="slideshow: keep existing slides, overwrite only the target slots")
    s.add_argument("--slot", type=int, default=1, help="slideshow: first slot to write (1-12), use with --no-wipe")
    s.add_argument("--dry-run", action="store_true", help="encode and paginate only")
    s.add_argument("-y", "--yes", action="store_true", help="skip the wipe confirmation")

    ap.add_argument("--write-mode", choices=["auto", "norsp"], default="auto",
                    help="auto: acknowledged writes if the tag supports them; norsp: write without response")
    ap.add_argument("--page-gap", type=float, default=0.05, help="seconds between pages (default 0.05)")
    ap.add_argument("--chunk-gap", type=float, default=0.01, help="seconds between BLE writes (default 0.01)")
    ap.add_argument("-v", "--verbose", action="store_true", help="print raw BLE traffic")
    args = ap.parse_args()
    global VERBOSE, WRITE_MODE, PAGE_GAP, CHUNK_GAP
    VERBOSE = args.verbose
    WRITE_MODE = args.write_mode
    PAGE_GAP, CHUNK_GAP = args.page_gap, args.chunk_gap
    if args.cmd == "scan":
        asyncio.run(cmd_scan(args))
    elif args.cmd == "preview":
        cmd_preview(args)
    elif args.cmd == "qr":
        asyncio.run(cmd_qr(args))
    elif args.cmd == "countdown":
        asyncio.run(cmd_countdown(args))
    elif args.cmd == "calendar":
        asyncio.run(cmd_calendar(args))
    elif args.cmd == "todo":
        asyncio.run(cmd_todo(args))
    elif args.cmd == "badge":
        asyncio.run(cmd_badge(args))
    elif args.cmd == "delete":
        asyncio.run(cmd_delete(args))
    else:
        asyncio.run(cmd_send(args))


if __name__ == "__main__":
    main()
