"""A run starts the same way wherever it is started from: the portal, or the title screen after an earlier one."""

from __future__ import annotations

import asyncio

import pytest
import tcod.event

from engine.game_state import Engine
from game.new_run import start_run
from tests.conftest import FakeEvent, enter_mission, new_game
from ui.game_over_state import GameOverState
from ui.strategic_state import StrategicState
from ui.title_state import TitleState
from web.key_map import WebKeyEvent
from web.save_load import dict_to_engine, engine_to_dict

RETURN = tcod.event.KeySym.RETURN


def _leave_the_game_over_screen(engine) -> None:
    over = GameOverState(cause="Eaten")
    engine.switch_state(over)
    over._fade_start = 0.0
    over.ev_key(engine, FakeEvent(RETURN))
    assert isinstance(engine.current_state, TitleState)


def _finished_run(*, on_server: bool) -> Engine:
    """An engine at the title screen, with a run full of history behind it."""
    engine, _ = new_game(1)
    if on_server:
        engine.on_quit = lambda: None
    enter_mission(engine, "starbase")
    engine.turn_counter = 500
    engine.message_log.add_message("Something from the last run.")
    _leave_the_game_over_screen(engine)
    return engine


def _portal_run(seed: int) -> Engine:
    """A run as the portal makes it: started, saved, and loaded when the player connects."""
    made = Engine()
    start_run(made, seed)
    engine = Engine()
    dict_to_engine(engine_to_dict(made), engine)
    return engine


def _saved(engine) -> dict:
    """The save of *engine*, with the lists that are really sets in a fixed order."""
    data = engine_to_dict(engine)
    for key in ("generated_frontiers", "unexplored_frontier"):
        data["galaxy"][key].sort()
    return data


def test_a_run_from_the_title_screen_is_the_run_the_portal_would_have_made(monkeypatch):
    monkeypatch.setattr("world.galaxy.random.randint", lambda a, b: 77)  # the title screen's choice of seed
    engine = _finished_run(on_server=True)
    engine.current_state.ev_key(engine, FakeEvent(RETURN))
    assert isinstance(engine.current_state, StrategicState)
    monkeypatch.undo()
    assert _saved(engine) == _saved(_portal_run(77))


def test_nothing_of_the_last_run_is_left_in_the_log():
    engine = _finished_run(on_server=False)
    engine.current_state.ev_key(engine, FakeEvent(RETURN))
    assert "Something from the last run." not in [text for text, _ in engine.message_log.messages]


@pytest.mark.parametrize("on_server", [True, False])
def test_debug_items_are_only_handed_out_by_the_desktop_game(on_server):
    engine = _finished_run(on_server=on_server)
    engine.current_state.ev_key(engine, FakeEvent(RETURN))
    assert bool(engine.ship.cargo) is not on_server


def _frames(engine, *events) -> list[dict]:
    """The frames sent while the web loop handles *events*."""
    frames: list[dict] = []

    async def play() -> None:
        queue: asyncio.Queue = asyncio.Queue()
        for event in (*events, None):
            queue.put_nowait(event)

        async def send(frame: dict) -> None:
            frames.append(frame)

        await engine.run_async(send, queue)

    asyncio.run(play())
    return frames


def _tap(sym) -> tuple[WebKeyEvent, WebKeyEvent]:
    return WebKeyEvent(sym=sym, type="keydown"), WebKeyEvent(sym=sym, type="keyup")


def test_the_browser_is_told_the_seed_of_a_run_started_from_the_title_screen():
    engine = _finished_run(on_server=True)
    seeds = [frame["seed"] for frame in _frames(engine, *_tap(RETURN)) if "seed" in frame]
    assert seeds == [engine.galaxy.seed]


def test_the_browser_is_told_when_there_is_no_run_to_show_a_seed_for():
    engine, _ = new_game(1)
    over = GameOverState(cause="Eaten")
    engine.push_state(over)
    over._fade_start = 0.0
    seeds = [frame["seed"] for frame in _frames(engine, *_tap(RETURN)) if "seed" in frame]
    assert seeds == [1, None]


def test_the_seed_is_not_sent_again_while_it_stays_the_same():
    engine, _ = new_game(1)
    tab = WebKeyEvent(sym=tcod.event.KeySym.TAB, type="keyup")
    assert ["seed" in frame for frame in _frames(engine, tab, tab)] == [True, False, False]
