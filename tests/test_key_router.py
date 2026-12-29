"""Which key events the game acts on (engine.keys.KeyRouter)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import tcod.event

from engine.keys import KeyRouter

K = tcod.event.KeySym
CTRL, ALT, SHIFT = tcod.event.Modifier.CTRL, tcod.event.Modifier.ALT, tcod.event.Modifier.LSHIFT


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


class TestAScreenThatChangesUnderAHeldKey:
    """What a key was held for ended with the screen it was pressed on."""

    def _walk_across(self, *events) -> list:
        """Whether each of (sym, what, screen) is acted on."""
        router = KeyRouter()
        return [
            router.accepts(_event(sym, repeat=what == "repeat"), pressed=what != "up", screen=screen)
            for sym, what, screen in events
        ]

    def test_its_repeats_do_nothing_on_the_next_screen(self):
        walk = [(K.UP, "down", "ship"), (K.UP, "repeat", "ship"), (K.UP, "repeat", "helm"), (K.UP, "repeat", "helm")]
        assert self._walk_across(*walk) == [True, True, False, False]

    def test_nor_if_the_first_screen_comes_back(self):
        walk = [(K.Y, "down", "ship"), (K.Y, "repeat", "dialog"), (K.Y, "repeat", "ship")]
        assert self._walk_across(*walk) == [True, False, False]

    def test_pressed_afresh_it_works_and_repeats(self):
        walk = [(K.UP, "down", "ship"), (K.UP, "repeat", "helm"), (K.UP, "up", "helm")]
        walk += [(K.UP, "down", "helm"), (K.UP, "repeat", "helm")]
        assert self._walk_across(*walk) == [True, False, False, True, True]

    def test_pressed_afresh_it_works_even_if_its_release_was_lost(self):
        assert self._walk_across((K.UP, "down", "ship"), (K.UP, "down", "helm")) == [True, True]

    def test_another_key_is_not_held_up_by_it(self):
        assert self._walk_across((K.UP, "down", "ship"), (K.DOWN, "down", "helm"), (K.DOWN, "repeat", "helm")) == [
            True,
            True,
            True,
        ]

    def test_a_letter_let_go_of_on_the_next_screen_still_counts(self):
        assert self._walk_across((K.S, "down", "ship"), (K.S, "up", "helm")) == [False, True]


class TestAKeyHeldSinceBeforeTheGameWasListening:
    """The page connected, or the window came to the front, with it already down."""

    @pytest.mark.parametrize("sym", [K.S, K.UP])
    def test_it_does_nothing_until_it_is_pressed_afresh(self, sym):
        assert _acted_on((sym, "repeat", 0), (sym, "repeat", 0), (sym, "up", 0)) == []

    def test_then_it_works(self):
        before = [(K.S, "repeat", 0), (K.S, "up", 0)]
        assert _acted_on(*before, (K.S, "down", 0), (K.S, "up", 0)) == [K.S]


@pytest.mark.parametrize(("pressed_with", "repeated_with"), [(SHIFT, 0), (0, 0)])
def test_a_key_held_long_enough_to_repeat_keeps_the_modifiers_it_was_pressed_with(pressed_with, repeated_with):
    router = KeyRouter()
    router.accepts(_event(K.Q, pressed_with), pressed=True)
    for _ in range(3):
        router.accepts(_event(K.Q, repeated_with, repeat=True), pressed=True)
    release = _event(K.Q)
    assert router.accepts(release, pressed=False)
    assert release.mod == pressed_with


def _play(engine, *events: tuple[int, str]) -> None:
    """Send (sym, "down" | "repeat" | "up") events through the real input loop."""
    import asyncio

    from web.key_map import WebKeyEvent

    async def ignore(frame: dict) -> None:
        pass

    async def play() -> None:
        queue: asyncio.Queue = asyncio.Queue()
        for sym, what in events:
            queue.put_nowait(WebKeyEvent(sym=sym, type="keyup" if what == "up" else "keydown", repeat=what == "repeat"))
        queue.put_nowait(None)
        await engine.run_async(ignore, queue)

    asyncio.run(play())


def _held(sym, *, repeats: int = 5) -> list[tuple[int, str]]:
    return [(sym, "down"), *[(sym, "repeat")] * repeats, (sym, "up")]


def _hold(engine, sym, *, repeats: int = 5) -> None:
    """Hold *sym* down through the real input loop."""
    _play(engine, *_held(sym, repeats=repeats))


class TestWalkingBackToTheHelm:
    def _one_step_from_the_hatch(self, seed: int):
        """(engine, helm, key back to the hatch) for a way back that points at another system, or None."""
        from tests.conftest import FakeEvent, key_for, new_game
        from ui.tactical_state import TacticalState

        engine, helm = new_game(seed)
        helm.focus = "navigation"
        helm.ev_key(engine, FakeEvent(K.S))
        assert isinstance(engine.current_state, TacticalState)
        ex, ey = engine.current_state.exit_pos
        for way in helm._connection_by_direction():
            spot = (ex - way[0], ey - way[1])
            if engine.game_map.is_walkable(*spot) and not engine.game_map.get_blocking_entity(*spot):
                engine.player.x, engine.player.y = spot
                engine.game_map.invalidate_entity_index()
                return engine, helm, key_for(way)
        return None

    def test_neither_a_held_key_nor_another_tap_flies_the_ship(self):
        from tests.conftest import FakeEvent

        tried = 0
        for seed in range(1, 13):
            for held in (True, False):
                scene = self._one_step_from_the_hatch(seed)
                if scene is None:
                    continue
                engine, helm, key = scene
                where, fuel = engine.galaxy.current_system, engine.ship.fuel
                if held:
                    _hold(engine, key)
                else:
                    engine.current_state.ev_key(engine, FakeEvent(key))
                    assert engine.current_state is helm
                    helm.ev_key(engine, FakeEvent(key))
                assert (engine.galaxy.current_system, engine.ship.fuel) == (where, fuel), f"seed {seed}"
                assert engine.current_state is helm
                tried += 1
        assert tried >= 6

    def test_holding_a_steering_key_makes_one_jump(self):
        from tests.conftest import key_for, new_game

        for seed in range(1, 9):
            engine, helm = new_game(seed)
            engine.ship.fuel = engine.ship.max_fuel = 50
            helm.focus = "navigation"
            way, there = next(iter(helm._connection_by_direction().items()))
            _hold(engine, key_for(way))
            assert engine.galaxy.current_system == there, f"seed {seed}"

    @pytest.mark.parametrize("answer", [K.Y, K.N])
    def test_holding_the_answer_to_a_question_does_not_walk_the_player_off(self, answer):
        from game.actions import WaitAction
        from game.caution import Caution
        from tests.conftest import enter_mission, new_game
        from ui.caution_state import CautionState

        engine, _ = new_game(1)
        state = enter_mission(engine)
        question = WaitAction()
        question.steers = False
        engine.push_state(CautionState(Caution("SURE?", (), question)))
        spot = (engine.player.x, engine.player.y)
        _hold(engine, answer)
        assert engine.current_state is state
        assert (engine.player.x, engine.player.y) == spot


class TestAQuestionAnsweredWithAHeldKey:
    """The dungeon asks some things without another screen, and what its keys mean changes all the same."""

    def _between_two_doors(self):
        """(engine, state): shut doors to the left and right of the player, and clear deck beyond them."""
        from tests.conftest import enter_mission, new_game
        from world import tile_types

        engine, _ = new_game(1)
        state = enter_mission(engine)
        game_map = engine.game_map
        game_map.entities[:] = [engine.player]
        game_map.tiles[1:18, 1:6] = tile_types.wall
        game_map.tiles[2:17, 3] = tile_types.floor
        for x in (8, 10):
            game_map.tiles[x, 3] = tile_types.door_closed
        engine.player.x, engine.player.y = 9, 3
        game_map.invalidate_entity_index()
        game_map.invalidate_hazards()
        game_map.update_fov(9, 3)
        return engine, state

    def test_it_opens_the_door_and_no_more(self):
        from game.helpers import is_door_closed

        engine, state = self._between_two_doors()
        _play(engine, (K.E, "down"), (K.E, "up"), *_held(K.RIGHT))
        assert not state._interact_pending
        assert not is_door_closed(engine.game_map, 10, 3)
        assert engine.player.x == 9

    def test_pressed_afresh_it_walks_through(self):
        engine, _ = self._between_two_doors()
        _play(engine, (K.E, "down"), (K.E, "up"), *_held(K.RIGHT), (K.RIGHT, "down"))
        assert engine.player.x == 10

    def test_a_key_held_since_before_the_question_does_not_answer_it(self):
        engine, state = self._between_two_doors()
        turn = engine.turn_counter
        _play(engine, (K.UP, "down"), (K.E, "down"), (K.E, "up"), (K.UP, "repeat"), (K.UP, "up"))
        assert state._interact_pending
        assert engine.turn_counter == turn

    def test_a_key_that_moved_the_cursor_does_not_walk_the_player(self):
        engine, state = self._between_two_doors()
        looking = [(K.X, "down"), (K.X, "up")]
        _play(engine, *looking, (K.LEFT, "down"), (K.LEFT, "repeat"))
        assert state._look_cursor == (7, 3), "it repeats while nothing changes"
        state._look_cursor = None
        engine.game_map.tiles[8, 3] = engine.game_map.tiles[7, 3]
        _play(engine, *looking, (K.LEFT, "down"), *looking, (K.LEFT, "repeat"), (K.LEFT, "repeat"))
        assert state._look_cursor is None and engine.player.x == 9
