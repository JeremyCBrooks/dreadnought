"""Which key events the game acts on (engine.keys.KeyRouter)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import tcod.event

from engine.keys import KeyRouter

K = tcod.event.KeySym
CTRL, ALT = tcod.event.Modifier.CTRL, tcod.event.Modifier.ALT


def _event(sym, mod=0, *, repeat=False):
    return SimpleNamespace(sym=sym, mod=mod, repeat=repeat)


def _acted_on(*events) -> list:
    """The keys the game acts on, of (sym, "down" | "repeat" | "up", modifier) in order."""
    router, acted = KeyRouter(), []
    for sym, what, mod in events:
        if router.accepts(_event(sym, mod, repeat=what == "repeat"), pressed=what != "up"):
            acted.append(sym)
    return acted


def test_a_letter_acts_once_when_let_go_of():
    assert _acted_on((K.S, "down", 0), (K.S, "repeat", 0), (K.S, "up", 0)) == [K.S]


def test_a_move_key_acts_when_pressed_and_as_it_repeats():
    assert _acted_on((K.UP, "down", 0), (K.UP, "repeat", 0), (K.UP, "up", 0)) == [K.UP, K.UP]


@pytest.mark.parametrize("mod", [CTRL, ALT])
@pytest.mark.parametrize("sym", [K.S, K.L, K.RIGHT])
def test_a_shortcut_never_acts_whichever_key_is_let_go_of_first(sym, mod):
    assert _acted_on((sym, "down", mod), (sym, "up", mod)) == []
    assert _acted_on((sym, "down", mod), (sym, "up", 0)) == []


@pytest.mark.parametrize("sym", [K.S, K.L, K.RIGHT])
def test_a_shortcut_that_repeats_after_ctrl_is_up_still_never_acts(sym):
    assert _acted_on((sym, "down", CTRL), (sym, "repeat", CTRL), (sym, "repeat", 0), (sym, "up", 0)) == []


def test_the_key_works_again_after_a_shortcut():
    shortcut = [(K.S, "down", CTRL), (K.S, "repeat", 0), (K.S, "up", 0)]
    assert _acted_on(*shortcut, (K.S, "down", 0), (K.S, "up", 0)) == [K.S]


def test_the_key_works_again_even_if_the_shortcut_took_its_release_away():
    assert _acted_on((K.S, "down", CTRL), (K.S, "down", 0), (K.S, "up", 0)) == [K.S]
    assert _acted_on((K.L, "down", CTRL), (K.L, "down", 0)) == [K.L]


def test_a_release_nobody_saw_the_press_of_does_nothing():
    """Option+S arrives in a browser as another character, but is let go of as an S."""
    assert _acted_on((K.S, "up", 0)) == []
    assert _acted_on((K.S, "down", 0), (K.S, "up", 0), (K.S, "up", 0)) == [K.S]


def test_an_event_that_does_not_say_whether_it_repeats_is_a_press():
    router = KeyRouter()
    assert not router.accepts(SimpleNamespace(sym=K.S, mod=0), pressed=True)
    assert router.accepts(SimpleNamespace(sym=K.S, mod=0), pressed=False)
