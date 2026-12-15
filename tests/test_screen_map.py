"""The screen map's marks and carousel stacks (features/modules/screen_map.py)."""
from mirrordash_core.features.modules.screen_map import badges, stacks
from mirrordash_core.forms import DAYS


def test_no_marks_for_settings_at_their_default():
    assert badges({}) == []
    assert badges({"schedule": {"days": list(DAYS), "from": "", "to": ""}, "show_in_privacy": False,
                   "width_percent": 0, "height_percent": 0}) == []


def test_marks_for_a_schedule_privacy_and_a_size():
    marks = badges({"schedule": {"days": ["sun", "sat"], "from": "18:00", "to": ""}, "show_in_privacy": True,
                    "width_percent": 40, "height_percent": 0})
    assert [(m["icon"], m["text"]) for m in marks] == [
        ("fa-calendar-days", "18:00–24:00 Sat, Sun"),  # the week's order, a blank end is midnight
        ("fa-eye", ""),
        ("fa-expand", "W 40%"),
    ]
    assert badges({"schedule": {"days": [], "from": "", "to": ""}})[0]["text"] == "No days"
    assert badges({"schedule": "junk", "width_percent": "40"}) == []


def test_a_carousel_group_is_one_stack_where_its_first_member_is():
    placed = [{"id": "a"}, {"id": "b", "carousel_group": "cal", "carousel_interval": 20}, {"id": "c"},
              {"id": "d", "carousel_group": "cal"}, {"id": "e", "carousel_group": "other"}]
    items = stacks(placed)
    assert [item.get("tile", {}).get("id") or [m["id"] for m in item["members"]] for item in items] == [
        "a", ["b", "d"], "c", ["e"]]
    assert items[1]["group"] == "cal" and items[1]["interval"] == 20
    assert items[3]["interval"] == 15  # the setting's default


def test_the_map_draws_a_group_as_a_stack_and_the_marks():
    from mirrordash_core.admin import templates
    from mirrordash_core.features.modules import routes  # noqa: F401  registers screen_stacks

    def tile(instance_id, name, **more):
        return {"id": instance_id, "name": name, "icon": "fa-clock", "enabled": True, "module": "m", "package": None,
                "disabled_reason": None, "carousel_group": "", "carousel_interval": None,
                "badges": badges(more), **{k: v for k, v in more.items() if k.startswith("carousel")}}
    layout = {"top_left": [tile("a", "Familj", carousel_group="cal", carousel_interval=20),
                           tile("b", "Clock", show_in_privacy=True), tile("c", "Uno", carousel_group="cal")]}
    html = templates.env.get_template("screen_map.html").render(screen_layout=layout, interactive=True)
    stack = html[html.index('<div class="mirror-stack">'):html.index('aria-label="Clock on the mirror"')]
    assert "every 20 s" in stack and "Familj" in stack and "Uno" in stack  # both members, before Clock
    assert '<span class="sr-only">Shown in privacy mode</span>' in html
    assert 'aria-label="Move Uno down"' in html  # the arrows still go by the whole position
