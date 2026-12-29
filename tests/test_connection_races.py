"""One player, one game: connecting, ending a run and idling out must not overlap for the same player."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta

import pytest
import pytest_asyncio

import web.db as db
import web.game_manager as gm
from engine.game_state import Engine
from game.entity import Entity
from tests.conftest import enter_mission, new_game
from ui.game_over_state import GameOverState
from ui.strategic_state import StrategicState
from web.auth import end_game
from web.save_load import dict_to_engine, engine_to_dict
from web.server import _evict_idle_sessions, game_session

pytestmark = pytest.mark.asyncio

_STEP = 0.05  # long enough for every other task to run as far as it can


class FakeSocket:
    """The player's end of a websocket: stays open until hang_up()."""

    def __init__(self, token: str, accept_error: Exception | None = None) -> None:
        self.cookies = {"session_token": token}
        self.accepted = False
        self.close_code: int | None = None
        self.sent: list[dict] = []
        self._accept_error = accept_error
        self._gone = asyncio.Event()

    async def accept(self) -> None:
        await asyncio.sleep(0)
        if self._accept_error is not None:
            raise self._accept_error
        self.accepted = True

    async def close(self, code: int = 1000) -> None:
        self.close_code = code

    async def send_json(self, data: dict) -> None:
        self.sent.append(data)

    async def iter_json(self):
        await self._gone.wait()
        return
        yield  # pragma: no cover

    def hang_up(self) -> None:
        self._gone.set()


class Gate:
    """Holds up a db call until opened, to put another request in the middle of it.

    A read is held once it has its answer (now out of date), a write before it lands.
    """

    def __init__(self, monkeypatch, name: str) -> None:
        self.reached = asyncio.Event()
        self.open = asyncio.Event()
        original = getattr(db, name)

        async def gated(*args):
            answer = await original(*args) if name.startswith("load") else None
            self.reached.set()
            await self.open.wait()
            return answer if name.startswith("load") else await original(*args)

        monkeypatch.setattr(db, name, gated)


async def _add_player(name: str) -> tuple[int, str]:
    await db.create_user(name, "hashed")
    user = await db.get_user_by_name(name)
    await db.save_game(user["id"], json.dumps(engine_to_dict(new_game(1)[0])))
    return user["id"], await db.create_session(user["id"])


@pytest_asyncio.fixture
async def player(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    await db.init_db()
    gm._sessions.clear()
    yield await _add_player("alice")
    gm._sessions.clear()


async def _finish(*tasks: asyncio.Task) -> None:
    await asyncio.wait_for(asyncio.gather(*tasks), timeout=5)


async def test_only_one_of_two_simultaneous_connections_gets_the_game(player):
    _, token = player
    sockets = [FakeSocket(token), FakeSocket(token)]
    tasks = [asyncio.create_task(game_session(ws)) for ws in sockets]
    await asyncio.sleep(_STEP * 4)

    accepted = [ws for ws in sockets if ws.accepted]
    refused = [ws for ws in sockets if ws.close_code == 1008]
    for ws in sockets:
        ws.hang_up()
    await _finish(*tasks)

    assert len(accepted) == 1
    assert len(refused) == 1
    assert accepted[0] is not refused[0]


async def test_a_slow_connection_does_not_hold_up_another_player(player, monkeypatch):
    _, alice = player
    bob_id, bob = await _add_player("bob")
    load, opened = db.load_game, asyncio.Event()

    async def slow_for_alice(user_id: int):
        if user_id != bob_id:
            await opened.wait()
        return await load(user_id)

    monkeypatch.setattr(db, "load_game", slow_for_alice)
    first, second = FakeSocket(alice), FakeSocket(bob)
    tasks = [asyncio.create_task(game_session(first)), asyncio.create_task(game_session(second))]
    await asyncio.sleep(_STEP * 4)
    states = first.accepted, second.accepted
    opened.set()
    first.hang_up()
    second.hang_up()
    await _finish(*tasks)
    assert states == (False, True)


async def test_ending_the_run_while_a_tab_is_still_connecting_ends_it_for_good(player, monkeypatch):
    user_id, token = player
    gate = Gate(monkeypatch, "load_game")
    ws = FakeSocket(token)
    connecting = asyncio.create_task(game_session(ws))
    await gate.reached.wait()
    ending = asyncio.create_task(end_game(session_token=token))
    await asyncio.sleep(_STEP)
    gate.open.set()
    await _finish(ending)
    ws.hang_up()
    await _finish(connecting)

    assert gm.get("alice") is None
    assert not await db.has_game(user_id)


async def test_ending_the_run_while_a_closed_tab_is_still_saving_ends_it_for_good(player, monkeypatch):
    user_id, token = player
    ws = FakeSocket(token)
    playing = asyncio.create_task(game_session(ws))
    await asyncio.sleep(_STEP * 4)
    assert ws.accepted
    gate = Gate(monkeypatch, "save_game")
    ws.hang_up()
    await gate.reached.wait()
    ending = asyncio.create_task(end_game(session_token=token))
    await asyncio.sleep(_STEP)
    gate.open.set()
    await _finish(ending, playing)

    assert gm.get("alice") is None
    assert not await db.has_game(user_id)


async def test_a_tab_that_drops_while_connecting_does_not_lock_the_player_out(player):
    _, token = player
    with pytest.raises(RuntimeError):
        await game_session(FakeSocket(token, accept_error=RuntimeError("client went away")))

    ws = FakeSocket(token)
    playing = asyncio.create_task(game_session(ws))
    await asyncio.sleep(_STEP * 4)
    ws.hang_up()
    await _finish(playing)
    assert ws.accepted


async def _play_until_the_tab_closes(token: str, loot: str) -> gm.GameSession:
    """Connect, go on a mission, pick up *loot*, then close the tab there and leave it past the idle limit."""
    from tests.conftest import enter_mission, make_heal_item

    ws = FakeSocket(token)
    playing = asyncio.create_task(game_session(ws))
    await asyncio.sleep(_STEP * 4)
    session = gm.get("alice")
    enter_mission(session.engine, "starbase")
    session.engine.player.inventory.append(make_heal_item(name=loot))
    session.engine.player.fighter.hp = 3
    ws.hang_up()
    await _finish(playing)
    session.idle_since -= timedelta(hours=1)
    return session


async def _load(user_id: int) -> Engine:
    engine = Engine()
    dict_to_engine(await db.load_game(user_id), engine)
    return engine


@pytest.mark.parametrize("gone", ["idled out", "server restarted"])
async def test_closing_the_tab_mid_mission_never_ends_the_run(player, gone):
    """Whichever comes first, the player is back at the helm with what they carried and the wounds they had."""
    user_id, token = player
    await _play_until_the_tab_closes(token, loot="Lucky Med-kit")
    if gone == "idled out":
        await _evict_idle_sessions(ttl_seconds=5)
    else:
        gm._sessions.clear()
    assert gm.get("alice") is None

    loaded = await _load(user_id)
    assert isinstance(loaded.current_state, StrategicState)
    assert "Lucky Med-kit" in [item.name for item in loaded.saved_player["inventory"]]
    assert loaded.saved_player["hp"] == 3


async def test_a_run_that_was_over_when_the_tab_closed_stays_over(player):
    from ui.game_over_state import GameOverState

    user_id, token = player
    ws = FakeSocket(token)
    playing = asyncio.create_task(game_session(ws))
    await asyncio.sleep(_STEP * 4)
    session = gm.get("alice")
    session.engine.push_state(GameOverState(victory=False, cause="Eaten"))
    ws.hang_up()
    await _finish(playing)
    session.idle_since -= timedelta(hours=1)
    await _evict_idle_sessions(ttl_seconds=5)
    assert isinstance((await _load(user_id)).current_state, GameOverState)


async def test_a_player_back_before_eviction_reaches_them_is_left_alone(player, monkeypatch):
    _, token = player
    session = await _play_until_the_tab_closes(token, loot="Med-kit")
    monkeypatch.setattr(gm, "get_idle_usernames", lambda ttl: ["alice"])  # listed just before they came back
    ws = FakeSocket(token)
    playing = asyncio.create_task(game_session(ws))
    await asyncio.sleep(_STEP * 4)
    await _evict_idle_sessions(ttl_seconds=5)

    still_there = gm.get("alice") is session
    ws.hang_up()
    await _finish(playing)
    assert still_there


class PlayingSocket(FakeSocket):
    """A player's socket that can also send something, to have the game draw again."""

    def __init__(self, token: str) -> None:
        super().__init__(token)
        self._keys: asyncio.Queue = asyncio.Queue()

    async def iter_json(self):
        while (message := await self._keys.get()) is not None:
            yield message

    def press(self, key: str) -> None:
        for what in ("keydown", "keyup"):
            self.send_key(what, key)

    def send_key(self, what: str, key: str, **more) -> None:
        self._keys.put_nowait({"type": what, "key": key, "code": key, **more})

    def hang_up(self) -> None:
        self._keys.put_nowait(None)


class TestCheckpoints:
    """A run is saved as it goes, not only when the player disconnects: the server may not live to see that."""

    async def _connected(self, token: str):
        ws = PlayingSocket(token)
        task = asyncio.create_task(game_session(ws))
        await self._until(lambda: ws.sent)
        return ws, task, gm.get("alice").engine

    @staticmethod
    async def _until(done) -> None:
        async with asyncio.timeout(5):
            while not done():
                await asyncio.sleep(0.01)

    @staticmethod
    async def _saved_when(user_id: int, expected) -> dict:
        async with asyncio.timeout(5):
            while not expected(saved := await db.load_game(user_id)):
                await asyncio.sleep(0.01)
        return saved

    async def test_the_end_of_a_run_is_saved_at_once(self, player):
        user_id, token = player
        ws, task, engine = await self._connected(token)
        engine.push_state(GameOverState(cause="Mauled by a Feral Hound"))
        ws.press("Escape")
        saved = await self._saved_when(user_id, lambda save: save.get("dead"))
        assert saved["cause"] == "Mauled by a Feral Hound"
        ws.hang_up()
        await _finish(task)

    async def test_the_next_run_replaces_it_at_once(self, player):
        from game.new_run import start_run

        user_id, token = player
        ws, task, engine = await self._connected(token)
        start_run(engine, 4242)
        ws.press("Escape")
        await self._saved_when(user_id, lambda save: (save.get("galaxy") or {}).get("seed") == 4242)
        ws.hang_up()
        await _finish(task)

    async def test_what_a_mission_brought_home_is_saved_at_once(self, player):
        user_id, token = player
        ws, task, engine = await self._connected(token)
        enter_mission(engine)
        ws.press("Escape")
        await self._saved_when(user_id, lambda save: save["mid_mission"])
        engine.player.inventory.append(Entity(name="Navigation Unit", item={"type": "nav_unit", "value": 1}))
        engine.pop_state()
        ws.press("Escape")
        saved = await self._saved_when(user_id, lambda save: not save["mid_mission"])
        assert saved["ship"]["nav_units"] == 1
        ws.hang_up()
        await _finish(task)

    async def test_reaching_another_system_is_saved_at_once(self, player):
        user_id, token = player
        ws, task, engine = await self._connected(token)
        galaxy = engine.galaxy
        galaxy.current_system = next(name for name in galaxy.systems if name != galaxy.current_system)
        ws.press("Escape")
        await self._saved_when(user_id, lambda save: save["galaxy"]["current_system"] == galaxy.current_system)
        ws.hang_up()
        await _finish(task)

    async def test_the_cause_of_death_is_saved_as_it_turned_out(self, player):
        """Drifting is as good as lost; what they hit on the way is only known later."""
        user_id, token = player
        ws, task, engine = await self._connected(token)
        state = enter_mission(engine)
        engine.player.drifting = True
        state._drift_timer = float("inf")  # hold them there
        ws.press("Escape")
        await self._saved_when(user_id, lambda save: save.get("dead"))
        state._handle_player_death(engine, "Slammed into the hull.")
        ws.press("Escape")
        saved = await self._saved_when(user_id, lambda save: "hull" in save["cause"])
        assert saved["title"] == "YOU DIED"
        ws.hang_up()
        await _finish(task)

    async def test_what_the_browser_says_of_a_key_reaches_the_game(self, player):
        """A key held since before the page connected, or meant for the system, is not a turn."""
        _, token = player
        ws, task, engine = await self._connected(token)
        enter_mission(engine)
        turn = engine.turn_counter
        for more in ({"repeat": True}, {"meta": True}):
            ws.send_key("keydown", ".", **more)
            ws.send_key("keyup", ".")
        ws.press(".")
        await self._until(lambda: engine.turn_counter > turn)
        frames = len(ws.sent)
        ws.press("Escape")
        await self._until(lambda: len(ws.sent) > frames)
        assert engine.turn_counter == turn + 1
        ws.hang_up()
        await _finish(task)

    async def test_an_ordinary_turn_is_not_saved(self, player, monkeypatch):
        user_id, token = player
        ws, task, engine = await self._connected(token)
        enter_mission(engine)
        ws.press("Escape")
        await self._saved_when(user_id, lambda save: save["mid_mission"])
        saves, turn = [], engine.turn_counter
        monkeypatch.setattr(db, "save_game", lambda *args: saves.append(args) or asyncio.sleep(0))
        for _ in range(3):
            ws.press(".")
        await self._until(lambda: engine.turn_counter == turn + 3)
        frames = len(ws.sent)
        ws.press("Escape")
        await self._until(lambda: len(ws.sent) > frames)
        assert saves == []
        ws.hang_up()
        await _finish(task)

    async def test_a_save_that_fails_does_not_end_the_game(self, player, monkeypatch):
        _, token = player
        ws, task, engine = await self._connected(token)
        tried = []

        async def broken(*args) -> None:
            tried.append(args)
            raise OSError("disk full")

        with monkeypatch.context() as patch:
            patch.setattr(db, "save_game", broken)
            enter_mission(engine)
            ws.press("Escape")
            await self._until(lambda: tried)
            frames = len(ws.sent)
            ws.press("Escape")
            await self._until(lambda: len(ws.sent) > frames)
            assert not task.done()
        ws.hang_up()
        await _finish(task)
