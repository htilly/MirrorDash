# Upstream backlog

Ideas and fixes that may be proposed to [Menturan/MirrorDash](https://github.com/Menturan/MirrorDash) (or
its SDK) one day, so nothing is forgotten. **Nothing here has been sent upstream:** no issue, PR or comment is
opened there until the owner of this fork decides to.

Each item: what, why, where in the code, a suggested change, and its status (`idea`, `ready`, `sent: <link>`).

---

## 1. Emoji on the mirror

**Status:** idea (this fork brings the font with the app since 0.24.0.post3, so it needs no new OS image)

**What:** let modules show emoji (🍂 🎄 ⛷️ 🐣 ☀️), as an option next to Lucide icons.

**Why:** some modules read better with them, for example a countdown to a school holiday or Christmas that
children look at. MagicMirror modules use them a lot, so porting one to MirrorDash today means redrawing it
(found while porting MMM-Skollov to `mirrordash-skollov`, which now uses Lucide icons instead).

**Today:**
- DESIGN.md (*Icons*): "No emoji and no coloured icons." The SDK's MODULE_AGENTS.md says the same.
- The image installs no colour emoji font (`scripts/configure_image.sh` has only `fonts-liberation`, plus Inter
  in `mirrordash_core/static/fonts`), so an emoji shows as a box or in black and white in the kiosk browser,
  even if a module uses one anyway.

**Suggested change:**
1. Install `fonts-noto-color-emoji` in the image (about 10 MB) and add it to the font stack after Inter, so
   emoji render in colour in the kiosk and in the admin page's preview.
2. Loosen the design rule from "never" to "Lucide by default; emoji only as a look the owner chooses",
   e.g. a module's `layout`/"Look" setting with *Icons* and *Emoji*. Keeps the calm default.
3. `mirrordash-sdk validate`: no error for emoji in a template; perhaps a note when there is no setting to turn
   them off.

**Workaround today:** a module can ship its emoji as inline SVG images (Twemoji, CC-BY 4.0): they render in
colour without a font. `mirrordash-skollov` does so, with a *Look* setting (Emoji by default, or Icons). A font
in the image would save every module from carrying its own copies.

**Open questions:** does Noto Color Emoji render well in the kiosk's WebKit at large sizes (a 4em hero)?
Cost in image size and memory on a Pi 3?

---

## 2. The SDK's dev mirror runs no modules on macOS

**Status:** idea

**What:** `uvx mirrordash-sdk start` starts the mirror on a Mac, but the module host crashes, so no module
is shown.

**Why:** `mirrordash_core/features/modules/forkserver.py` calls `prctl(PR_SET_DUMPABLE, ...)` through libc,
which only Linux has: `AttributeError: dlsym(RTLD_DEFAULT, prctl): symbol not found`, and the host is
restarted again and again. MODULE_GUIDE.md's tutorial assumes a working dev mirror.

**Suggested change:** skip the Linux-only hardening (`prctl`, and anything else of the sandbox's) when
`sys.platform != "linux"`, with one warning in the log that modules run unsandboxed in development. The Pi
keeps the full sandbox.

**Found:** 2026-12-13, mirrordash 0.21.5 from PyPI, macOS, Python 3.14.

---

## 3. MCP endpoint

**Status:** idea, running in this fork (`mirrordash_core/features/mcp/`, see FORK.md)

**What:** `POST /mcp`, a Model Context Protocol server with its own token, so an AI assistant can read
status and logs, turn the screen, brightness and privacy on and off, and change modules' settings. Answers
[discussion #6](https://github.com/Menturan/MirrorDash/discussions/6).

**Before proposing:** upstream wants no MCP endpoint in the core before 1.0 (discussion #6), so wait for 1.0,
and run it on the real mirror for a while first. Tests are in `tests/test_mcp.py`.

---

## 4. A calm look by default, and a colour look allowed beside it

**Status:** idea

**What:** make the rule explicit for every module: its **default look follows DESIGN.md** (black, white and
greys, the few accents sparingly, Lucide outlines). A module **may also offer a second look** that the owner
chooses, with colours, team colours, coloured status, emoji and so on. A colour look is never the default.

**Why:** the calm black-and-white mirror is what makes MirrorDash readable through glass, and a new user
should get it whatever modules they install. But many MagicMirror modules people port have colour as their
point (a league table with team colours, open/closed in green and red), and their users expect it.
Today DESIGN.md only says "no coloured icons" and "accents are low-saturation and rare", so a porter either
breaks the rule or drops what the original looked like. Found while porting `mirrordash-shl` and
`mirrordash-openinghours`: both now have a *Look* setting, *Mirror grey* by default and *Colour* (the
original's) as the choice; `mirrordash-skollov` does the same with emoji (item 1).

**Today:**
- DESIGN.md (*Colours*, *Icons*): the palette and "no emoji and no coloured icons"; nothing about a module
  offering another look.
- `mirrordash-sdk validate` doesn't look at colours at all.

**Suggested change:**
1. DESIGN.md: one paragraph, *A module's looks*: "The default follows this page. A module may offer other
   looks in a setting the owner chooses (for example *Look*: *Mirror* / *Colour*); colour is never the
   default."
2. A shared convention for the setting, so every module reads the same on the admin page: the key `look`,
   the first value the mirror's (`"mirror"` or `"grey"`), titles *Mirror* and *Colour*. Perhaps a standard
   setting the core offers (like `show_header`), passed to the template as `look`.
3. `mirrordash-sdk validate`: a note (not an error) when a template uses colours outside the design tokens
   and the schema has no `look` setting, and an error when `look`'s default is a colour look.
4. MODULE_GUIDE.md / MODULE_AGENTS.md: the same rule, so AI-assisted ports get it right the first time.

**Open questions:** one global "allow colour looks" switch in Settings on top (an owner who wants a strictly
calm mirror)? Should the core own the palette of the colour look, or each module?

---

## 5. Calendar: the event's location, and only its first line

**Status:** idea (for the module [Menturan/mirrordash-calendar](https://github.com/Menturan/mirrordash-calendar), not the core)

**What:** two settings in the calendar module, per calendar or for the instance:
1. **Show location**: the event's `LOCATION` under or after its title (the classroom of a lesson).
2. **First line of the title only**: cut the title at its first line break.

**Why:** a school schedule as an ICS feed (here one per child, one instance each, "Märta: Schema") has the
room in `LOCATION` and a `SUMMARY` with more lines after the subject (teacher, group). MagicMirror's calendar
does both (`showLocation: true`, and a `customEvents` transform that cuts at the first `\n`), which is what
the family's mirror uses today; without them the room is missing and the title runs on until it is cut with
"…". Found when moving the children's schedules from MagicMirror to MirrorDash.

**Today:**
- `mirrordash_calendar/plugin.py` reads `summary`, `dtstart`, `dtend` and the repeat rule; `location` isn't
  read.
- `templates/widget.html` shows `ev.time_str` (start–end, fine as it is) and `ev.summary`, on one line with
  `text-overflow: ellipsis`.

**Suggested change:**
1. Read `str(event.get("location", ""))` with the summary; show it in the list look as a second, dimmed line
   under the title (`--color-standard-gray`), only when the setting is on and the event has one.
2. `title_first_line` (default off): `summary.splitlines()[0].strip()` when on.
3. Tests with an ICS event that has a location and a multi-line summary.

---

## 6. Clock: the week number

**Status:** idea (for the module [Menturan/mirrordash-clock](https://github.com/Menturan/mirrordash-clock), not the core)

**What:** a switch **Show week number** (default off) that adds the ISO week to the date: *måndag 14
december · vecka 51*.

**Why:** in Sweden (and the Nordics, Germany) the week number is how school, work and holidays are planned
("lovet är vecka 8"). MagicMirror's clock has it (`showWeek: true`), and the family's mirror shows it today.
Found when comparing that mirror's modules with MirrorDash's before moving.

**Today:** `templates/clock.html` formats the date in the browser with `Intl.DateTimeFormat` (`dateStyle`
or `yyyy-MM-dd`, line 77); `Intl` has no week number, so nothing gives it.

**Suggested change:**
1. `config_schema.json`: `show_week` (boolean, default false), shown for the layouts that have a date line
   (the same `show_if` as `date_format`).
2. `clock.html`: the ISO 8601 week in a few lines of JavaScript (the Thursday of the current week, then
   `Math.ceil((thatThursday - Jan 1) / 7 days)`), computed in the clock's own time zone, appended to the date
   line after " · ", with the word from the translations (`week`: "vecka", "week", "Woche", "semaine").
   ISO, not the US count: weeks start on Monday and week 1 is the one with the year's first Thursday, so
   29 December 2026 is week 53 and 1 January 2027 is still week 53.
3. A test for the year boundary (28 Dec 2026 → 53, 4 Jan 2027 → 1) and one that the line is absent when off.

---

## 7. Weather: sunrise and sunset

**Status:** idea (for the module [Menturan/mirrordash-weather](https://github.com/Menturan/mirrordash-weather), not the core)

**What:** a switch **Show sunrise and sunset** (default off) for one line under today's weather: the
next one first, *upp 08:41 · ner 14:48* with Lucide's `sunrise` and `sunset` icons.

**Why:** in a Nordic winter (or summer) the sun's times change by minutes a day and are worth a glance.
MagicMirror's weather has it (`showSun: true`), and the family's mirror shows it today. Found when
comparing that mirror's modules with MirrorDash's before moving.

**Today:** `plugin.py` asks Open-Meteo for `current`, `daily` (code, max, min) and `hourly`; SMHI's
forecast (`snow1g`) has no sun times at all, and neither has the module's `current` dict.

**Suggested change:**
1. Work the times out on the mirror instead of asking a provider, so it works with all four providers the
   same (SMHI included) and costs no call: NOAA's solar equations (declination and the equation of time) from
   the mirror's latitude and longitude and the date, about 30 lines in a `sun.py`, in the owner's time zone.
   Accurate to about a minute, which is enough here.
2. Near the poles there may be no sunrise or sunset: show *midnattssol* / *polarnatt* (translated) instead
   of times.
3. `config_schema.json`: `show_sun` (boolean, default false); the line in the current-weather part of the
   template, in `--color-standard-gray`, with the time format from the global setting (24h/12h).
4. Tests: Stockholm on 21 June and 21 December against a known table (within 2 min), and Kiruna on
   21 June (no sunset).

**Open question:** Open-Meteo has `sunrise,sunset` in `daily` at no cost; using it for that provider and the
calculation for the rest would be two code paths for one line, so the calculation alone is suggested.

---

## Not for upstream

- App updates from this fork's GitHub releases (`mirrordash_core/features/updates/source.py`) and the
  fork-only workflows: these exist only because this is a fork.
