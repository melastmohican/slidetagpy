# Fonts used by the countdown layouts

Oswald, Cardo and Lato were extracted from the Kodak Memory Link APK (`res/*.ttf|otf`, identified by their font name
tables). All four open fonts are under the SIL Open Font License 1.1: the full texts are in `licenses/`.

| File | Font | Licence |
|---|---|---|
| Oswald-Bold.ttf | Oswald Bold (layout B) | SIL Open Font License 1.1 |
| Cardo-Bold.ttf | Cardo Bold (layout A) | SIL Open Font License 1.1 |
| Lato-Regular.ttf | Lato Regular (layout D) | SIL Open Font License 1.1 |
| KodachromeNeueLabel.otf | Kodak's own font (layout C) | no licence text: LOCAL USE ONLY, do not publish |
| Arimo.ttf | Arimo variable font, weight 600 (open stand-in for Kodachrome in layout C) | SIL Open Font License 1.1 (Google Fonts) |

Without these files the CLI falls back to system fonts (Arial) and the look differs.

Layout C uses `KodachromeNeueLabel.otf` when present and falls back to `Arimo.ttf` at weight 600 when it is not
(`FONT_SUBSTITUTES` in `slidetag.py`). Arimo 600 matches its stroke weight (ink 10260 vs 10277) and is about 2% wider.
So the Kodak font can be left out of anything published.
