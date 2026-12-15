"""What the screen map (templates/screen_map.html) shows besides a module's name: the marks for its core
settings that differ from the default, and the carousel groups that take turns in one place."""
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
