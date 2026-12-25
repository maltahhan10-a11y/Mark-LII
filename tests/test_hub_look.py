"""The hub's look: one for each voice, readable in all of them, and still when there is nothing to show."""
import time

import pytest
from PyQt6.QtCore import QPointF, QRectF
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtWidgets import QApplication, QStackedWidget

import hub_frame
import hub_instrument
import theme

VOICES = ("jarvis", "edith", "ultron")


@pytest.fixture(autouse=True)
def _look():
    QApplication.instance() or QApplication([])
    before = theme.setting(), theme.accent(), theme.livery()
    yield
    theme.configure(*before)
    theme.load()


def wear(voice, mode="dark"):
    theme.configure(mode, theme.DEFAULT_ACCENT, voice)
    theme.load()


def test_there_is_a_look_for_every_voice():
    from core import voices
    assert set(theme.LIVERIES) == set(voices.ALL) == set(VOICES)


@pytest.mark.parametrize("voice", VOICES)
@pytest.mark.parametrize("mode", ["dark", "light"])
def test_words_can_be_read_in_every_look(voice, mode):
    wear(voice, mode)
    t = theme.tokens()
    assert len(set(t.values())) == len(t)                    # a change of look has to know which colour was which
    for text in ("TEXT", "WHITE", "TEXT_MED", "TEXT_DIM", "PRI", "RED", "GREEN"):
        for ground in ("BG", "DARK", "PANEL"):
            assert theme.contrast(t[text], t[ground]) >= 4.5, (text, ground)
    assert theme.contrast(t["ON_FILL"], t["FILL"]) >= 4.5


@pytest.mark.parametrize("voice", VOICES)
def test_no_neon(voice):
    """Tints of metal: none of the hub's own accents is close to a pure, glowing colour."""
    wear(voice)
    for c in (theme.C.PRI, theme.C.FILL, theme.C.ACC, theme.C.GREEN, theme.C.RED):
        assert QColor(c).hsvSaturationF() < .62, c


def test_a_colour_of_ones_own_wins_over_the_voice():
    theme.configure("dark", "#2f9e6e", "ultron")
    green = theme.tokens()["PRI"]
    theme.configure("dark", "#2f9e6e", "jarvis")
    assert theme.accent() == "#2f9e6e" and QColor(green).green() > QColor(green).red()


def _picture(voice):
    wear(voice)
    im = QImage(200, 100, QImage.Format.Format_RGB32)
    im.fill(QColor(theme.C.BG))
    p = QPainter(im)
    hub_frame.plate(p, QRectF(0, 0, 200, 100))
    p.end()
    return im


def test_each_voice_has_its_own_cut():
    a, b, c = (_picture(v) for v in VOICES)
    ground = QColor(theme.LIVERIES["ultron"]["BG"])
    assert c.pixelColor(198, 1) == ground                    # Ultron's corner is cut off
    assert a.pixelColor(198, 3) != QColor(theme.LIVERIES["jarvis"]["BG"])
    assert b.pixelColor(199, 95) != b.pixelColor(199, 50)       # EDITH's is a bracket: bright at the corner only


@pytest.mark.parametrize("voice", VOICES)
def test_the_instrument_draws_and_rests(voice, monkeypatch):
    wear(voice)
    now = [100.0]
    monkeypatch.setattr(hub_instrument.time, "monotonic", lambda: now[0])
    d = hub_instrument.Instrument()
    d.resize(900, 700)
    d.place(QPointF(450, 340), 180)
    d.cpu, d.mem, d.state, d.level = 95.0, 40.0, "THINKING", .8
    d.left = d.right = (("Processor", "95%"), ("Memory", "40%"))
    d.draw_in()

    def run(seconds, **kw):
        for _ in range(int(seconds * 30)):
            now[0] += 1 / 30
            busy = d.step(**kw)
        return busy
    assert run(2)
    im = QImage(900, 700, QImage.Format.Format_ARGB32_Premultiplied)
    im.fill(0)
    d.render(im)
    assert sum(im.pixelColor(x, y).alpha() > 40 for x in range(0, 900, 6) for y in range(0, 700, 6)) > 120
    d.level = 0.0
    assert not run(8, active=False)                          # nobody is using the window: it stops turning
    d.state = "SLEEPING"
    assert not run(8)


def test_the_frames_of_a_new_page_are_found_for_the_trace():
    import hub_cards
    import hub_motion
    wear("jarvis")
    st = QStackedWidget()
    one, two = hub_cards.Page("One"), hub_cards.Page("Two")
    card = hub_cards.GlassCard()
    card.setFixedHeight(80)
    two.add(card)
    st.addWidget(one)
    st.addWidget(two)
    st.resize(500, 400)
    st.show()
    QApplication.processEvents()
    born = time.monotonic()
    hub_motion.turn_to(st, 1)
    st.repaint()
    two.repaint()
    card.repaint()
    found = hub_frame.plates_of(two, born)
    assert any(abs(r.height() - 79) < 2 for r in found)
