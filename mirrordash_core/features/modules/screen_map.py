"""What the screen map (templates/screen_map.html) shows besides a module's name: the marks for its core
settings that differ from the default, the carousel groups that take turns in one place, and a card wider
than its column as wide as on the mirror."""
from mirrordash_core.forms import DAYS


def day_ranges(days: list) -> str:
    """The days in the week's order, three or more in a row as a range: "Mon–Fri", "Mon–Wed, Sat, Sun"."""
    runs = []
    for i, day in enumerate(DAYS):
        if day not in days:
            continue
        if runs and runs[-1][-1] == i - 1:
            runs[-1].append(i)
        else:
            runs.append([i])
    names = [[DAYS[i].capitalize() for i in run] for run in runs]
    return ", ".join(f"{run[0]}–{run[-1]}" if len(run) >= 3 else ", ".join(run) for run in names)


def badges(instance_config: dict) -> list[dict]:
    """The core settings worth a mark on the tile, each {icon, text, label}: a schedule, being shown in
    privacy mode, a size of its own. Nothing for a setting at its default."""
    marks = []
    schedule = instance_config.get("schedule")
    if isinstance(schedule, dict):
        start, end, days = schedule.get("from") or "", schedule.get("to") or "", schedule.get("days")
        some_days = isinstance(days, list) and set(days) != set(DAYS)
        if start or end or some_days:
            hours = f"{start or '00:00'}–{end or '24:00'}" if start or end else ""
            on = day_ranges(days) if some_days else ""
            marks.append({"icon": "fa-calendar-days", "text": " ".join(filter(None, [hours, on])) or "No days",
                          "label": "Schedule"})
    if instance_config.get("show_in_privacy") is True:
        marks.append({"icon": "fa-eye", "text": "", "label": "Shown in privacy mode"})
    sizes = [f"{name} {value}%" for name, value in (("W", instance_config.get("width_percent")),
                                                     ("H", instance_config.get("height_percent")))
             if isinstance(value, int) and value > 0]
    if sizes:
        marks.append({"icon": "fa-expand", "text": " ".join(sizes), "label": "Size of its own"})
    return marks


def stacks(placed: list[dict]) -> list[dict]:
    """The instances at one position as the mirror shows them: {"tile": m} for one on its own, or
    {"group", "interval", "members"} for a carousel group, where its first member is (core.js puts the
    group's container there too)."""
    items, groups = [], {}
    for m in placed:
        group = m.get("carousel_group") or ""
        if not group:
            items.append({"tile": m})
        elif group in groups:
            groups[group]["members"].append(m)
        else:
            groups[group] = {"group": group, "interval": m.get("carousel_interval") or 15, "members": [m]}
            items.append(groups[group])
    return items


# A card with a Width over this share of the screen gets a row of its own across its band in the map.
# ponytail: Width is a cap, and the mirror (bands.js) measures whether a card really lies across another
# column; the map can't, so it guesses from the setting: half the screen reaches past a neighbour's third
# for sure, while a card a little over a third wide (35 %) is usually narrower than its cap.
WIDE = 50


def band_rows(screen_layout: dict, positions: list[str]) -> list[dict]:
    """A band of the map as rows, from the edge its positions are pinned to inward, as the mirror lays it
    out (static/js/kiosk/bands.js): {"cells": [(position, items)], "first"} with each position's stacks
    (stacks()) up to its next wide card, and {"wide": m, "position"} for a card at least WIDE percent of the
    screen, across the band at its place in the order. A wide card that comes first in its position keeps
    the edge: the other positions start beyond it."""
    split = {}
    for position in positions:
        parts, wides = [[]], []
        for item in stacks(screen_layout.get(position, [])):
            tile = item.get("tile")
            if len(positions) > 1 and tile and (tile.get("width_percent") or 0) >= WIDE:
                wides.append(tile)
                parts.append([])
            else:
                parts[-1].append(item)
        lead = 0
        while lead < len(wides) and not parts[lead]:
            lead += 1
        split[position] = (parts, wides, lead)
    max_lead = max(lead for _, _, lead in split.values())

    rows = []
    for r in range(max(len(parts) + max_lead - lead for parts, _, lead in split.values())):
        at = {p: r - (max_lead - lead) for p, (_, _, lead) in split.items()}
        cells = [(p, split[p][0][at[p]] if 0 <= at[p] < len(split[p][0]) else []) for p in positions]
        first = not any("cells" in row for row in rows)
        if any(items for _, items in cells) or (first and r == max_lead):  # an empty band still has its slots
            rows.append({"cells": cells, "first": first})
        rows += [{"wide": split[p][1][at[p]], "position": p} for p in positions if 0 <= at[p] < len(split[p][1])]
    return rows
