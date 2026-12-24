# Layout templates from the Kodak Memory Link app

The 240x240 background images the app converts and sends for the calendar (layouts A-F, index 1-6) and countdown
(layouts A-D, index 1-4). Copied from the APK (`res/*.jpg`, obfuscated names); each file's MD5 equals the hash the
app's JS bundle lists for `slide-tag-templates/calendar_template_X.jpg` / `countdown_template_X.jpg`.

| File | APK resource |
|---|---|
| calendar_A..F.jpg | cz, MR, -S, Kb, i8, Ph (res/<name>.jpg) |
| countdown_A..D.jpg | FQ, 0D, lf, gm |

They are the app's own artwork: local use only, do not publish. The calendar conversion is exact: the nearest of the
six panel colours per pixel reproduces the app's captured layout F with 0 differing pixels. Countdown templates are
backgrounds only; the app draws the event title and "DAY(S) LEFT" over them (layout code and fonts are in the
decompiled JS bundle, see AGENTS.md).
