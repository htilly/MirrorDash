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


THIRD = 100 / 3  # a card wider than this share of the screen reaches into the next column


def reach(position: str, width: int) -> set[str]:
    """The other columns of its band a card this wide (percent of the screen) reaches into: from the center
    both ways, from a side toward the other side."""
    column = position.rsplit("_", 1)[-1]
    if width <= THIRD:
        return set()
    if column == "center":
        return {"left", "right"}
    other = "right" if column == "left" else "left"
    return {"center", other} if width > 2 * THIRD else {"center"}


def band_rows(screen_layout: dict, positions: list[str]) -> list[dict]:
    """A band of the map as rows, from the edge its positions are pinned to inward: {"cells": [(position,
    items)], "first"} with each position's stacks (stacks()) up to its next wide card, and {"wide": m,
    "position", "covers"} for a card wider than its column, across the band at its place in the order.
    covers names the modules it may lie over on the mirror: those in the columns it reaches when nothing
    of its own position is between it and the edge."""
    # ponytail: the map doesn't know how tall a card is, so "may cover" only looks at the order: a wide card
    # after something of its own position counts as clear, though a tall card next to it can still reach it.
    split = {}
    for position in positions:
        parts, wides = [[]], []
        for item in stacks(screen_layout.get(position, [])):
            tile = item.get("tile")
            if len(positions) > 1 and tile and (tile.get("width_percent") or 0) > THIRD:
                wides.append(tile)
                parts.append([])
            else:
                parts[-1].append(item)
        split[position] = (parts, wides)

    def names(position):
        return [m["name"] for item in split[position][0][0] for m in item.get("members") or [item["tile"]]]

    rows = []
    for k in range(max(len(wides) for _, wides in split.values()) + 1):
        cells = [(p, split[p][0][k] if k < len(split[p][0]) else []) for p in positions]
        if k == 0 or any(items for _, items in cells):
            rows.append({"cells": cells, "first": k == 0})
        for position in positions:
            parts, wides = split[position]
            if k < len(wides):
                m = wides[k]
                at_edge = k == 0 and not parts[0]
                covers = [name for p in positions if p.rsplit("_", 1)[-1] in reach(position, m["width_percent"])
                          for name in names(p)] if at_edge else []
                rows.append({"wide": m, "position": position, "covers": covers})
    return rows
