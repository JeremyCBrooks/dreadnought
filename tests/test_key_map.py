"""Tests for web/key_map.py."""

import tcod.event

from web.key_map import KeyReader


def test_arrow_keys_mapped():
    import tcod.event

    from web.key_map import BROWSER_TO_KEYSYM

    K = tcod.event.KeySym
    assert BROWSER_TO_KEYSYM["ArrowUp"] == K.UP
    assert BROWSER_TO_KEYSYM["ArrowDown"] == K.DOWN
    assert BROWSER_TO_KEYSYM["ArrowLeft"] == K.LEFT
    assert BROWSER_TO_KEYSYM["ArrowRight"] == K.RIGHT


def test_confirm_cancel_keys_mapped():
    import tcod.event

    from web.key_map import BROWSER_TO_KEYSYM

    K = tcod.event.KeySym
    assert BROWSER_TO_KEYSYM["Enter"] == K.RETURN
    assert BROWSER_TO_KEYSYM["Escape"] == K.ESCAPE


def test_space_and_period_mapped():
    import tcod.event

    from web.key_map import BROWSER_TO_KEYSYM

    K = tcod.event.KeySym
    assert BROWSER_TO_KEYSYM[" "] == K.SPACE
    assert BROWSER_TO_KEYSYM["."] == K.PERIOD
    assert BROWSER_TO_KEYSYM[","] == K.COMMA


def test_action_keys_mapped():
    import tcod.event

    from web.key_map import BROWSER_TO_KEYSYM

    K = tcod.event.KeySym
    # All keys from engine/keys.py action_keys()
    assert BROWSER_TO_KEYSYM["x"] == K.x
    assert BROWSER_TO_KEYSYM["f"] == K.f
    assert BROWSER_TO_KEYSYM["i"] == K.i
    assert BROWSER_TO_KEYSYM["s"] == K.s
    assert BROWSER_TO_KEYSYM["e"] == K.e
    assert BROWSER_TO_KEYSYM["g"] == K.g
    assert BROWSER_TO_KEYSYM["c"] == K.c
    assert BROWSER_TO_KEYSYM["Q"] == K.Q


def test_vi_movement_keys_mapped():
    import tcod.event

    from web.key_map import BROWSER_TO_KEYSYM

    K = tcod.event.KeySym
    assert BROWSER_TO_KEYSYM["h"] == K.h
    assert BROWSER_TO_KEYSYM["j"] == K.j
    assert BROWSER_TO_KEYSYM["k"] == K.k
    assert BROWSER_TO_KEYSYM["l"] == K.l
    assert BROWSER_TO_KEYSYM["y"] == K.y
    assert BROWSER_TO_KEYSYM["u"] == K.u
    assert BROWSER_TO_KEYSYM["b"] == K.b
    assert BROWSER_TO_KEYSYM["n"] == K.n


def test_page_scroll_keys_mapped():
    import tcod.event

    from web.key_map import BROWSER_TO_KEYSYM

    K = tcod.event.KeySym
    assert BROWSER_TO_KEYSYM["PageUp"] == K.PAGEUP
    assert BROWSER_TO_KEYSYM["PageDown"] == K.PAGEDOWN


def test_numpad_keys_mapped():
    import tcod.event

    from web.key_map import BROWSER_TO_KEYSYM

    K = tcod.event.KeySym
    assert BROWSER_TO_KEYSYM["Numpad1"] == K.KP_1
    assert BROWSER_TO_KEYSYM["Numpad5"] == K.KP_5
    assert BROWSER_TO_KEYSYM["Numpad9"] == K.KP_9


def test_unknown_key_returns_none():
    from web.key_map import BROWSER_TO_KEYSYM

    assert BROWSER_TO_KEYSYM.get("F13") is None
    assert BROWSER_TO_KEYSYM.get("") is None


def test_web_key_event_has_sym_and_mod():
    from web.key_map import WebKeyEvent

    evt = WebKeyEvent(sym=100, mod=0)
    assert evt.sym == 100
    assert evt.mod == 0


def test_web_key_event_type_field():
    from web.key_map import WebKeyEvent

    down = WebKeyEvent(sym=1, mod=0, type="keydown")
    up = WebKeyEvent(sym=1, mod=0, type="keyup")
    assert down.type == "keydown"
    assert up.type == "keyup"


def test_mod_flags_shift():
    from web.key_map import mod_flags

    assert mod_flags(shift=True, ctrl=False, alt=False) & 0x1


def test_mod_flags_ctrl():
    from web.key_map import mod_flags

    assert mod_flags(shift=False, ctrl=True, alt=False) & 0x40


def test_mod_flags_none():
    from web.key_map import mod_flags

    assert mod_flags(shift=False, ctrl=False, alt=False) == 0


def _sent(key: str, code: str, *, up: bool = False, **more) -> dict:
    return {"type": "keyup" if up else "keydown", "key": key, "code": code, **more}


class TestReadingTheBrowser:
    """web.key_map.KeyReader, which turns what one browser sends into key events."""

    def test_a_character_typed_with_shift_is_let_go_of_whichever_key_comes_up_first(self):
        """On a French keyboard "." is Shift and ";", and the release says ";" if Shift is up already."""
        for released_as in (".", ";"):
            keys = KeyReader()
            down = keys.read(_sent(".", "Comma", shift=True))
            up = keys.read(_sent(released_as, "Comma", up=True))
            assert (down.sym, down.type) == (tcod.event.KeySym.PERIOD, "keydown")
            assert (up.sym, up.type) == (tcod.event.KeySym.PERIOD, "keyup")

    def test_a_repeat_is_of_the_key_that_was_pressed(self):
        keys = KeyReader()
        keys.read(_sent(".", "Comma", shift=True))
        assert keys.read(_sent(";", "Comma", repeat=True)).sym == tcod.event.KeySym.PERIOD

    def test_pressed_again_it_is_whatever_it_is_now(self):
        keys = KeyReader()
        keys.read(_sent(".", "Comma", shift=True))
        assert keys.read(_sent(";", "Comma")) is None
        assert keys.read(_sent(";", "Comma", up=True)) is None

    def test_a_key_the_game_has_no_use_for_is_nothing(self):
        assert KeyReader().read(_sent("Dead", "BracketLeft")) is None

    def test_the_number_pad_is_told_apart(self):
        assert KeyReader().read(_sent("4", "Numpad4")).sym == tcod.event.KeySym.KP_4
        assert KeyReader().read(_sent("4", "Digit4")).sym == tcod.event.KeySym.N4

    def test_it_says_whether_the_key_is_still_held_and_with_what(self):
        flags = tcod.event.Modifier
        held = {"shift": flags.SHIFT, "ctrl": flags.CTRL, "alt": flags.ALT, "meta": flags.GUI}
        for name, flag in held.items():
            event = KeyReader().read(_sent("s", "KeyS", **{name: True}))
            assert [other for other, its in held.items() if event.mod & its] == [name], flag
            assert event.repeat is False
        assert KeyReader().read(_sent("s", "KeyS", repeat=True)).repeat is True
