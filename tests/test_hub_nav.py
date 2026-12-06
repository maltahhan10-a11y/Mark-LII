"""Every hub section stays reachable from the rail and the palette."""
import hub_nav
import ui


def _rail_keys():
    return [k for _grp, items in hub_nav.GROUPS for k, _g, _l in items]


def test_every_section_is_on_the_rail():
    sections = set(ui.MainWindow.section_names())
    assert sections == set(_rail_keys())


def test_rail_has_no_duplicates():
    keys = _rail_keys()
    assert len(keys) == len(set(keys))


def test_views_behind_rail_entries_exist():
    views = {k for k, _l, _i in ui.MainWindow.VIEWS}
    assert {"screen", "camera", "tasks", "telemetry"} <= views


def test_palette_lists_sections_and_actions():
    entries = ui.MainWindow._palette_entries(ui.MainWindow)
    keys = {e[0] for e in entries}
    assert set(ui.MainWindow.section_names()) <= keys
    assert {"act:mute", "act:fullscreen", "act:interrupt"} <= keys


def test_fuzzy_score_prefers_prefix_then_substring_then_subsequence():
    s = hub_nav._score
    assert s("mem", "Memory") > s("mem", "Remember me") > 0
    assert s("tl", "Telemetry") > 0
    assert s("zzz", "Telemetry") == 0
    assert s("", "anything") > 0
