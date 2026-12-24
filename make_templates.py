#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pillow>=10"]
# ///
"""Draw original (non-Kodak) template backgrounds for the countdown and calendar layouts.

Flat designs in the tag's six inks, 240x240. The tag firmware draws the countdown number and the calendar
grid itself, so each design keeps the middle clear. Output goes to templates/*.png.
Usage: uv run make_templates.py [A ...]
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "templates"
S = 240
# panel inks as the tag shows them (same values as PANEL in slidetag.py)
BLACK, WHITE, YELLOW, RED, BLUE, GREEN = (35, 25, 40), (210, 218, 220), (230, 220, 20), (170, 60, 40), (70, 80, 160), (60, 130, 80)


def countdown_A() -> Image.Image:
    """Light card with a blue rounded frame and green corner studs. Nothing inside the frame: the firmware number's position is unknown, so the middle stays clear."""
    im = Image.new("RGB", (S, S), WHITE)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((6, 6, S - 7, S - 7), radius=18, outline=BLUE, width=4)
    for x, y in ((6, 6), (S - 7, 6), (6, S - 7), (S - 7, S - 7)):
        d.ellipse((x - 6, y - 6, x + 6, y + 6), fill=GREEN)
    return im


def calendar_A() -> Image.Image:
    """Blue board with seven yellow pill tabs and two white panels. The panels sit exactly where the firmware
    draws its calendar text (x 17-117 and 122-222, y 72-222), and the tabs keep the app's positions, so only colours and corner shapes differ."""
    im = Image.new("RGB", (S, S), BLUE)
    d = ImageDraw.Draw(im)
    # tabs at the app's positions: the firmware may draw into them (seven tabs, one per weekday)
    for x0, x1 in ((17, 39), (46, 68), (75, 97), (115, 137), (143, 165), (171, 193), (200, 222)):
        d.rounded_rectangle((x0, 22, x1, 66), radius=11, fill=YELLOW)
    d.rounded_rectangle((17, 72, 117, 222), radius=8, fill=WHITE)
    d.rounded_rectangle((122, 72, 222, 222), radius=8, fill=WHITE)
    return im


def calendar_B() -> Image.Image:
    """Green board, one large white panel and a red bar under it. Panel and bar sit at the app's positions
    (panel x 17-222, y 15-186; bar y 192-224) because the firmware draws its text there. The bar stays red so
    the firmware's text keeps the same contrast; background and panel colours differ from the app's."""
    im = Image.new("RGB", (S, S), GREEN)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((17, 15, 222, 186), radius=14, fill=WHITE)
    d.rounded_rectangle((17, 192, 222, 224), radius=16, fill=RED)
    return im


def calendar_C() -> Image.Image:
    """Black board with a yellow dot row and a thin green rule at the top and bottom. The middle (y 40-200) stays
    plain black like the app's, because the firmware draws its calendar text there."""
    im = Image.new("RGB", (S, S), BLACK)
    d = ImageDraw.Draw(im)
    for cy in (20, 219):
        for cx in (16, 68, 120, 172, 224):
            d.ellipse((cx - 9, cy - 9, cx + 9, cy + 9), fill=YELLOW)
    for y in (37, 201):
        d.rectangle((7, y, 233, y + 1), fill=GREEN)
    return im


def calendar_D() -> Image.Image:
    """Green board, two yellow stripes with rounded ends (instead of full-width red ones) and the red bar at the
    bottom. The upper area (y 0-138) stays clear and the bar keeps the app's position and colour, because the
    firmware draws its text there."""
    im = Image.new("RGB", (S, S), GREEN)
    d = ImageDraw.Draw(im)
    for y0, y1 in ((139, 151), (162, 174)):
        d.rounded_rectangle((14, y0, 225, y1), radius=6, fill=YELLOW)
    d.rounded_rectangle((9, 186, 230, 227), radius=20, fill=RED)
    return im


def calendar_E() -> Image.Image:
    """Blue board with a white outer frame, a thin red inner line and yellow corner dots. All decoration stays
    outside x/y 21-218, the area the firmware uses for its calendar text (blue in the app's too)."""
    im = Image.new("RGB", (S, S), BLUE)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((7, 7, S - 8, S - 8), radius=12, outline=WHITE, width=3)
    d.rounded_rectangle((14, 14, S - 15, S - 15), radius=6, outline=RED, width=2)
    for x, y in ((10, 10), (S - 11, 10), (10, S - 11), (S - 11, S - 11)):
        d.ellipse((x - 4, y - 4, x + 4, y + 4), fill=YELLOW)
    return im


def calendar_F() -> Image.Image:
    """Red board with a white panel outlined in green and a thin yellow rule under it. The panel (x 15-224,
    y 60-223) and the header strip above it (y 0-59) keep the app's layout, and the board stays red, so the
    firmware's header text keeps its contrast; only the panel colour, outline and bottom rule are new."""
    im = Image.new("RGB", (S, S), RED)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((15, 60, 224, 223), radius=16, fill=WHITE, outline=GREEN, width=3)
    d.rectangle((40, 231, S - 41, 232), fill=YELLOW)
    return im


def countdown_B() -> Image.Image:
    """Yellow card with a blue band across the top and the bottom, each with a row of white dots (instead of the
    app's red/yellow checkerboard). The bands stay within y 0-43 and 196-239, so the title (y 51-77), the label
    (y 157-183) and the firmware's number in the middle sit on plain yellow like the app's."""
    im = Image.new("RGB", (S, S), YELLOW)
    d = ImageDraw.Draw(im)
    for y0, y1, cy in ((0, 43, 21), (196, 239, 218)):
        d.rectangle((0, y0, S - 1, y1), fill=BLUE)
        for i in range(8):
            cx = 15 + i * 30
            d.ellipse((cx - 7, cy - 7, cx + 7, cy + 7), fill=WHITE)
    return im


def countdown_C() -> Image.Image:
    """Blue card; at the top and bottom a centred row of three yellow dots between two thin white rules (instead
    of the app's twin yellow bars). Everything stays within y 0-38 and 201-239: the yellow title (y 37-66), the
    label (y 165-194) and the firmware's number in the middle sit on plain blue like the app's."""
    im = Image.new("RGB", (S, S), BLUE)
    d = ImageDraw.Draw(im)
    for cy in (19, 220):
        d.rectangle((30, cy - 1, 90, cy), fill=WHITE)
        d.rectangle((150, cy - 1, 210, cy), fill=WHITE)
        for cx in (105, 120, 135):
            d.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), fill=YELLOW)
    return im


def countdown_D() -> Image.Image:
    """Black card with a green rounded-square frame and a thin yellow line inside it (instead of the app's round
    double ring). The inside stays plain black: the white title (y 51-80), the label (y 163-193) and the
    firmware's number in the middle sit there like in the app's."""
    im = Image.new("RGB", (S, S), BLACK)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((8, 8, S - 9, S - 9), radius=40, outline=GREEN, width=5)
    d.rounded_rectangle((16, 16, S - 17, S - 17), radius=34, outline=YELLOW, width=2)
    return im


DRAWERS = {"countdown_A": countdown_A, "calendar_A": calendar_A, "calendar_B": calendar_B, "calendar_C": calendar_C,
           "calendar_D": calendar_D,
           "calendar_E": calendar_E, "calendar_F": calendar_F,
           "countdown_B": countdown_B, "countdown_C": countdown_C,
           "countdown_D": countdown_D}

if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    want = sys.argv[1:]
    for name, fn in DRAWERS.items():
        if want and name.split("_")[1] not in want:
            continue
        fn().save(OUT / f"{name}.png")
        print("wrote", OUT / f"{name}.png")
