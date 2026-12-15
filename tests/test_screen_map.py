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
    assert badges({"schedule": {"days": ["fri", "mon", "tue", "wed", "thu"]}})[0]["text"] == "Mon–Fri"
    assert badges({"schedule": {"days": ["mon", "tue", "wed", "sat", "sun"]}})[0]["text"] == "Mon–Wed, Sat, Sun"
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
    from mirrordash_core.features.modules import routes  # noqa: F401  registers screen_rows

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


def test_the_bottom_row_stacks_upward_so_its_arrows_turn_round():
    """On the mirror the first module at a bottom position is the lowest (style.css #bottom_*): its arrow up
    moves it later in the order, and it has no arrow down."""
    from mirrordash_core.admin import templates
    from mirrordash_core.features.modules import routes  # noqa: F401  registers screen_rows

    def tile(instance_id, name):
        return {"id": instance_id, "name": name, "icon": "fa-clock", "enabled": True, "module": "m", "package": None,
                "disabled_reason": None, "carousel_group": "", "carousel_interval": None, "badges": []}

    def arrow(html, name, direction):
        i = html.index(f'aria-label="Move {name} {direction}"')
        return html[i:html.index("<i ", i)]
    for position, first_up in (("bottom_center", "down"), ("top_left", "up")):
        html = templates.env.get_template("screen_map.html").render(
            screen_layout={position: [tile("a", "Skollov"), tile("b", "News")]}, interactive=True)
        if position.startswith("bottom_"):
            assert f"direction={first_up}" in arrow(html, "Skollov", "up") and "hidden" not in arrow(html, "Skollov", "up")
            assert "hidden" in arrow(html, "Skollov", "down") and "hidden" in arrow(html, "News", "up")
        else:
            assert "hidden" in arrow(html, "Skollov", "up") and "direction=down" in arrow(html, "Skollov", "down")


def test_a_card_wider_than_its_column_goes_across_the_band_at_its_place():
    """News 100% wide, lowest at bottom center (the mirror stacks the bottom upward): it lies over Opening
    Hours there. Pushed up past Skollov it gets its own row above, and covers nothing."""
    from mirrordash_core.features.modules.screen_map import band_rows

    def m(name, width=0):
        return {"id": name, "name": name, "width_percent": width, "carousel_group": ""}
    bottom = ["bottom_left", "bottom_center", "bottom_right"]
    hours, skollov, news = m("Opening Hours"), m("Skollov"), m("News", 100)

    rows = band_rows({"bottom_left": [hours], "bottom_center": [news, skollov]}, bottom)
    assert [r.get("wide", {}).get("name") for r in rows] == [None, "News", None]
    assert rows[1]["covers"] == ["Opening Hours"]
    assert [[i["tile"]["name"] for i in items] for _, items in rows[0]["cells"]] == [["Opening Hours"], [], []]

    rows = band_rows({"bottom_left": [hours], "bottom_center": [skollov, news]}, bottom)
    assert [[i["tile"]["name"] for i in items] for _, items in rows[0]["cells"]] == [["Opening Hours"], ["Skollov"], []]
    assert rows[1]["wide"]["name"] == "News" and rows[1]["covers"] == [] and len(rows) == 2

    # Half the screen from the left reaches the center only; a third or less stays in its column
    rows = band_rows({"top_left": [m("A", 50)], "top_center": [m("B")], "top_right": [m("C")]},
                     ["top_left", "top_center", "top_right"])
    assert rows[1]["covers"] == ["B"]
    assert len(band_rows({"top_left": [m("A", 30)]}, ["top_left", "top_center", "top_right"])) == 1


def test_the_map_draws_a_wide_card_as_wide_as_on_the_mirror():
    from mirrordash_core.admin import templates
    from mirrordash_core.features.modules import routes  # noqa: F401  registers screen_rows

    def tile(instance_id, name, width=0):
        return {"id": instance_id, "name": name, "icon": "fa-clock", "enabled": True, "module": "m", "package": None,
                "disabled_reason": None, "carousel_group": "", "carousel_interval": None, "badges": [],
                "width_percent": width}
    html = templates.env.get_template("screen_map.html").render(
        screen_layout={"bottom_left": [tile("o", "Opening Hours")], "bottom_center": [tile("n", "News", 100)]},
        interactive=True)
    assert 'mirror-slot--wide" data-position="bottom_center"' in html and "width: 100%" in html
    assert "May cover Opening Hours on the mirror" in html
