"""A save only loads in the version of the game that wrote it. Any other is dropped, never half-loaded."""

from __future__ import annotations

import asyncio
import json

import pytest
import pytest_asyncio

import web.db as db
import web.game_manager as gm
from engine.game_state import Engine
from tests.conftest import new_game
from ui.game_over_state import GameOverState
from ui.strategic_state import StrategicState
from web.save_load import SAVE_VERSION, OutdatedSaveError, dict_to_engine, engine_to_dict, make_death_save_dict

_OUTDATED = [{"version": SAVE_VERSION - 1}, {"version": SAVE_VERSION + 1}, {"version": None}]


def _saved(**changes) -> dict:
    return {**json.loads(json.dumps(engine_to_dict(new_game(1)[0]))), **changes}


def test_every_kind_of_save_says_which_version_wrote_it():
    engine, _ = new_game(1)
    assert engine_to_dict(engine)["version"] == SAVE_VERSION
    assert make_death_save_dict()["version"] == SAVE_VERSION
    engine.push_state(GameOverState(victory=True, cause="Rich"))
    assert engine_to_dict(engine)["version"] == SAVE_VERSION


def test_a_save_from_this_version_loads():
    loaded = Engine()
    dict_to_engine(_saved(), loaded)
    assert isinstance(loaded.current_state, StrategicState)


@pytest.mark.parametrize("changes", _OUTDATED)
def test_a_save_from_another_version_is_refused_and_leaves_the_engine_alone(changes):
    loaded = Engine()
    with pytest.raises(OutdatedSaveError):
        dict_to_engine(_saved(**changes), loaded)
    assert loaded.states == () and loaded.galaxy is None


def test_a_save_from_before_versions_is_refused():
    data = _saved()
    del data["version"]
    with pytest.raises(OutdatedSaveError):
        dict_to_engine(data, Engine())


class TestConnecting:
    pytestmark = pytest.mark.asyncio

    @pytest_asyncio.fixture
    async def player(self, tmp_path, monkeypatch):
        monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
        monkeypatch.setattr(gm, "_sessions", {})
        await db.init_db()
        await db.create_user("alice", "hash")
        user = await db.get_user_by_name("alice")
        return user["id"], await db.create_session(user["id"])

    async def _connect(self, token: str):
        from tests.test_connection_races import FakeSocket
        from web.server import game_session

        ws = FakeSocket(token)
        playing = asyncio.create_task(game_session(ws))
        await asyncio.sleep(0.2)
        ws.hang_up()
        await asyncio.wait_for(playing, timeout=5)
        return ws

    async def test_a_player_with_an_outdated_save_is_sent_to_the_portal_free_to_start_again(self, player):
        user_id, token = player
        await db.save_game(user_id, json.dumps(_saved(version=SAVE_VERSION - 1)))
        ws = await self._connect(token)
        assert ws.accepted
        assert ws.sent == [{"type": "portal_redirect"}]
        assert gm.get("alice") is None
        assert not await db.has_game(user_id)

    async def test_a_player_with_a_current_save_keeps_it(self, player):
        user_id, token = player
        await db.save_game(user_id, json.dumps(_saved()))
        ws = await self._connect(token)
        assert {"type": "portal_redirect"} not in ws.sent
        assert await db.has_game(user_id)
