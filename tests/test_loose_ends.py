"""Small things found in review: cargo in the hold, saves that agree with walking out, honest hints."""

from __future__ import annotations

import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest
import tcod.event

from data.enemies import enemy_by_name
from engine.game_state import Engine
from game.actions import BumpAction
from game.entity import Entity
from game.factories import build_enemy
from game.helpers import chebyshev
from tests.conftest import (
    FakeEvent,
    dock_pirates,
    enter_mission,
    enter_ship,
    free_step_from,
    make_heal_item,
    new_game,
    render_collecting,
)
from ui.confirm_quit_state import ConfirmQuitState
from web.save_load import dict_to_engine, engine_to_dict
from world import tile_types

K = tcod.event.KeySym
SHIFT = tcod.event.Modifier.LSHIFT


def _reload(engine) -> Engine:
    loaded = Engine()
    dict_to_engine(json.loads(json.dumps(engine_to_dict(engine))), loaded)
    return loaded


def _tile_id(tile) -> int:
    return int(tile["tile_id"])


class TestCargoIsLaidOutInTheHold:
    def _aboard(self, seed: int, count: int, *, docked: bool = False, holes: int = 0):
        engine, _ = new_game(seed)
        engine.ship.cargo[:] = [make_heal_item(name=f"Crate {i}") for i in range(count)]
        if holes:
            engine.ship.damage_hull(holes, random.Random(seed))
        if docked:
            dock_pirates(engine)
        enter_ship(engine)
        cargo = [e for e in engine.game_map.entities if e.name.startswith("Crate ")]
        assert len(cargo) + len(engine.ship.cargo) == count
        return engine, cargo

    @pytest.mark.parametrize("docked", [False, True])
    def test_more_than_nine_items_stay_close_by_and_aboard(self, docked):
        for seed in range(1, 9):
            engine, cargo = self._aboard(seed, 18, docked=docked)
            assert len(cargo) == 18
            middle = cargo[0]
            for item in cargo:
                assert engine.ship._is_own_tile(item.x, item.y), f"seed {seed}"
                assert chebyshev(item.x, item.y, middle.x, middle.y) <= 8, f"seed {seed}"

    def test_more_than_the_ship_can_hold_does_not_spill_into_the_craft_docked_with_it(self):
        for seed in (1, 2):
            engine, cargo = self._aboard(seed, 400, docked=True)
            assert cargo
            assert all(engine.ship._is_own_tile(item.x, item.y) for item in cargo), f"seed {seed}"

    def test_none_lies_where_it_would_be_in_the_way(self):
        in_the_way = {
            _tile_id(t)
            for t in (
                tile_types.hull_breach,
                tile_types.airlock_floor,
                tile_types.airlock_ext_open,
                tile_types.door_open,
            )
        }
        for seed in range(1, 9):
            engine, cargo = self._aboard(seed, 40, holes=3)
            for item in cargo:
                assert int(engine.game_map.tiles["tile_id"][item.x, item.y]) not in in_the_way
                assert engine.game_map.get_interactable_at(item.x, item.y) is None
            assert len({(item.x, item.y) for item in cargo}) == len(cargo)


class TestAReloadAgreesWithWalkingOut:
    def _among_rats(self, seed: int):
        engine, _ = new_game(seed)
        enter_mission(engine)
        x, y = engine.player.x, engine.player.y
        dx, dy = free_step_from(engine, x, y)
        for i in range(6):
            engine.game_map.entities.append(build_enemy(enemy_by_name("Rat"), x + dx, y + dy, random.Random(i)))
        engine.game_map.invalidate_entity_index()
        return engine

    def test_the_same_stowaway_comes_along(self):
        came = 0
        for seed in range(1, 13):
            engine = self._among_rats(seed)
            loaded = _reload(engine)
            assert engine.ship.stowaways == [], "saving must not change the live game"
            engine.pop_state()
            assert loaded.ship.stowaways == engine.ship.stowaways
            if engine.ship.stowaways:
                came += 1
                assert any("scrabbles" in text for text, _ in loaded.message_log.messages)
        assert came >= 6

    def test_none_comes_from_the_ship_s_own_hold(self):
        engine, _ = new_game(1)
        engine.ship.stowaways.append("Rat")
        enter_ship(engine)
        assert _reload(engine).ship.stowaways == ["Rat"]

    def _left_behind(self, item):
        engine, _ = new_game(1)
        enter_mission(engine)
        item.x, item.y = engine.player.x, engine.player.y
        item.drifting, item.drift_direction = True, (1, 0)
        engine.game_map.entities.append(item)
        location = engine.current_state.location
        engine.pop_state()
        return [left.name for left in location.left_items]

    def test_what_was_adrift_is_gone(self):
        assert "Medkit" not in self._left_behind(make_heal_item(name="Medkit"))

    def test_except_for_what_the_run_needs(self):
        unit = Entity(name="Navigation Unit", item={"type": "nav_unit", "value": 1})
        assert "Navigation Unit" in self._left_behind(unit)


class TestTheHatchIsClear:
    def test_whoever_stands_on_it_makes_way(self):
        engine, _ = new_game(1)
        exit_pos = engine.ship.exit_pos
        intruder = build_enemy(enemy_by_name("Rat"), *exit_pos, random.Random(0))
        engine.ship.game_map.entities.append(intruder)
        engine.ship.game_map.invalidate_entity_index()
        enter_ship(engine)
        player, game_map = engine.player, engine.game_map
        assert (player.x, player.y) == tuple(exit_pos)
        assert (intruder.x, intruder.y) != (player.x, player.y)
        assert game_map.is_walkable(intruder.x, intruder.y)
        assert chebyshev(intruder.x, intruder.y, player.x, player.y) <= 2
        blocking = [(e.x, e.y) for e in game_map.entities if e.blocks_movement]
        assert blocking.count((player.x, player.y)) == 1


class TestSwappingPlacesInLowGravity:
    @pytest.mark.parametrize(("environment", "turns"), [({"low_gravity": 1}, 2), ({}, 1)])
    def test_it_takes_as_long_as_a_step(self, environment, turns):
        engine, _ = new_game(1)
        enter_mission(engine)
        engine.environment = environment
        dx, dy = free_step_from(engine, engine.player.x, engine.player.y)
        spot = (engine.player.x + dx, engine.player.y + dy)
        cat = build_enemy(enemy_by_name("Ship's Cat"), *spot, random.Random(0))
        engine.game_map.entities.append(cat)
        engine.game_map.invalidate_entity_index()
        assert BumpAction(dx, dy).perform(engine, engine.player) == turns
        assert (engine.player.x, engine.player.y) == spot


class TestWhatIsUnderfoot:
    def _on_a_medkit(self):
        engine, _ = new_game(1)
        state = enter_mission(engine)
        medkit = make_heal_item(name="Medkit")
        medkit.x, medkit.y = engine.player.x, engine.player.y
        engine.game_map.entities.append(medkit)
        engine.game_map.invalidate_entity_index()
        state._update_ground_underfoot(engine)
        return engine, state

    @staticmethod
    def _says_medkit(state) -> bool:
        return any("Medkit" in text for text, _ in state._ground_lines)

    def test_it_is_gone_once_picked_up_and_back_once_dropped(self):
        engine, state = self._on_a_medkit()
        assert self._says_medkit(state)
        engine.player.inventory.clear()
        state.ev_key(engine, FakeEvent(K.G))
        assert [i.name for i in engine.player.inventory] == ["Medkit"]
        assert not self._says_medkit(state)
        state.ev_key(engine, FakeEvent(K.I))
        engine.current_state.ev_key(engine, FakeEvent(K.D))
        while engine.current_state is not state:
            engine.current_state.ev_key(engine, FakeEvent(K.ESCAPE))
        assert engine.player.inventory == []
        assert self._says_medkit(state)


class TestTheDeckDescription:
    def _flavour(self, state) -> str:
        return state._ground_lines[0][0]

    def test_it_stays_the_same_while_the_player_stands_there(self):
        engine, _ = new_game(1)
        state = enter_mission(engine)
        first = self._flavour(state)
        for key in [K.PERIOD] * 12 + [K.X, K.ESCAPE] * 12:
            state.ev_key(engine, FakeEvent(key))
            if state._look_cursor is None:
                assert self._flavour(state) == first

    def test_it_changes_with_the_tile(self):
        engine, _ = new_game(1)
        state = enter_mission(engine)
        for tile in (tile_types.door_open, tile_types.hull_breach):
            engine.game_map.tiles[engine.player.x, engine.player.y] = tile
            state._update_ground_underfoot(engine)
            assert self._flavour(state) in tile_types.TILE_FLAVORS[_tile_id(tile)][1]

    def test_another_tile_of_the_same_kind_can_say_something_else(self):
        engine, _ = new_game(1)
        state = enter_mission(engine)
        said = set()
        engine.game_map.tiles[1:30, 1] = tile_types.floor
        for x in range(1, 30):
            engine.player.x, engine.player.y = x, 1
            state._update_ground_underfoot(engine)
            said.add(self._flavour(state))
        assert len(said) > 1


class TestQuitting:
    @pytest.mark.parametrize("shift_first", [False, True])
    def test_shift_q_works_whichever_key_is_let_go_of_first(self, shift_first):
        from engine.keys import KeyRouter

        engine, _ = new_game(1)
        state = enter_mission(engine)
        router = KeyRouter()
        router.accepts(FakeEvent(K.Q, SHIFT), pressed=True, screen=state)
        release = FakeEvent(K.Q, 0 if shift_first else SHIFT)
        assert router.accepts(release, pressed=False, screen=state)
        state.ev_key(engine, release)
        assert isinstance(engine.current_state, ConfirmQuitState)

    def test_q_alone_does_not(self):
        from engine.keys import KeyRouter

        engine, _ = new_game(1)
        state = enter_mission(engine)
        router = KeyRouter()
        router.accepts(FakeEvent(K.Q), pressed=True, screen=state)
        release = FakeEvent(K.Q)
        router.accepts(release, pressed=False, screen=state)
        state.ev_key(engine, release)
        assert engine.current_state is state

    def test_escape_on_the_title_screen_does_what_it_says(self):
        from ui.title_state import TitleState

        engine, left = Engine(), []
        title = TitleState()
        engine.push_state(title)
        assert any("[ESC] to quit" in string for _, _, string, _ in render_collecting(title, engine))
        assert title.ev_key(engine, FakeEvent(K.ESCAPE)) is False, "the desktop loop quits on this"
        engine.on_quit = lambda: left.append(True)
        title.ev_key(engine, FakeEvent(K.ESCAPE))
        assert left == [True]
        assert engine.current_state is title

    def test_the_readme_names_no_key_that_does_nothing_in_a_dungeon(self):
        readme = Path("README.md").read_text(encoding="utf-8")
        dungeon, helm = readme.split("#### Dungeon exploration")[1].split("#### Star system navigation")
        assert "| `c` |" not in dungeon
        assert "| `s` |" in helm.split("####")[0]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_a_chat_message_fetched_twice_is_shown_once():
    script = r"""
const fs = require("fs");
const src = fs.readFileSync("web/static/portal.js", "utf8").replace(/\ninit\(\);\s*$/, "\n");
const node = (frag) => ({
  frag, children: [], scrollHeight: 0, scrollTop: 0, clientHeight: 0,
  appendChild(x) { this.children.push(...(x.frag ? x.children : [x])); },
  querySelector() { return null; },
  set innerHTML(v) { this.html = v; if (v === "") this.children = []; },
  get innerHTML() { return this.html; },
});
const log = node(false);
global.document = {
  getElementById: () => log, createElement: () => node(false), createDocumentFragment: () => node(true),
};
const db = [{ id: 1, username: "a", body: "hi", created_at: 1 }];
global.fetch = async (url) => {
  const since = Number((url.match(/since=(\d+)/) || [0, 0])[1]);
  const messages = db.filter((m) => m.id > since);
  await new Promise((done) => setTimeout(done, 5));
  const latest_id = messages.length ? messages.at(-1).id : since;
  return { status: 200, ok: true, json: async () => ({ messages, latest_id }) };
};
eval(src + `;(async () => {
  await Promise.all([refreshChat(), refreshChat()]);
  db.push({ id: 2, username: "b", body: "hello", created_at: 2 });
  await Promise.all([refreshChat(), refreshChat()]);
  console.log(log.children.length);
})()`);
"""
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert done.stdout.strip() == "2", done.stderr
