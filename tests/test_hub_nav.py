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


def test_every_older_name_lands_on_a_real_panel():
    assert set(ui.MainWindow.SECTION_ALIASES.values()) <= set(ui.MainWindow.section_names())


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


def test_the_rail_shows_what_is_used_and_folds_the_rest():
    from PyQt6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    rail = hub_nav.NavRail()
    rail.resize(rail.width(), 900)
    seen = lambda: {k for kind, k, *_x in rail._rows() if kind == "item"}          # noqa: E731
    assert len(seen()) == 11 and "gestures" in seen() and not seen() & hub_nav.FOLDED
    rail.set_active("logs")                                      # opened by voice or from Search: it is in the list
    assert "logs" in seen()
    rail.set_active("overview")
    assert not seen() & hub_nav.FOLDED
    rail.unfold()                                                # opened by hand: it stays open
    rail.set_active("tasks")
    assert "audio" in seen()


def test_pages_fade_and_the_wheel_glides(monkeypatch):
    from PyQt6.QtCore import QPoint, QPointF, Qt
    from PyQt6.QtGui import QWheelEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QLabel, QScrollArea, QStackedWidget
    import hub_motion
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(hub_motion, "_still", lambda: False)
    st = QStackedWidget()
    st.resize(300, 200)
    st.addWidget(QLabel("one"))
    area = QScrollArea()
    tall = QLabel("two")
    tall.setFixedSize(200, 2000)
    area.setWidget(tall)
    st.addWidget(area)
    st.show()
    hub_motion.smooth(area)
    hub_motion.smooth(area)
    hub_motion.turn_to(st, 1)
    assert st.currentIndex() == 1 and st.findChildren(hub_motion._Veil)
    QTest.qWait(hub_motion.TRACE_MS + 250)
    app.sendPostedEvents(None, 52)                               # deleteLater
    assert not st.findChildren(hub_motion._Veil)                 # nothing left behind

    def wheel(by):
        app.sendEvent(area.viewport(), QWheelEvent(QPointF(10, 10), QPointF(10, 10), QPoint(), QPoint(0, by), Qt.MouseButton.NoButton,
                                                   Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
    bar = area.verticalScrollBar()
    wheel(-120)
    assert bar.value() < 40                                      # on its way, not there in one jump
    wheel(-120)
    QTest.qWait(300)
    assert bar.value() == 192                                    # both clicks counted
    wheel(1200)
    QTest.qWait(300)
    assert bar.value() == 0
