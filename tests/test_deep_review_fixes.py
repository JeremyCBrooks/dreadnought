"""Fixes for the issues found in the deep review of December 2026."""

from __future__ import annotations

import asyncio
import json
import random

import pytest
import tcod.event

from data.enemies import enemy_by_name
from engine.game_state import Engine
from game.actions import InteractAction, ScanAction, ToggleSwitchAction
from game.entity import Entity, Fighter
from game.factories import build_enemy, build_item_entity
from tests.conftest import (
    MockEngine,
    dock_pirates,
    enter_mission,
    enter_ship,
    make_arena,
    make_scanner,
    new_game,
)
from ui.game_over_state import FADE_IN_DURATION, GameOverState
from ui.tactical_state import TacticalState
from web.key_map import WebKeyEvent, mod_flags
from web.save_load import dict_to_engine, engine_to_dict
from world import tile_types
from world.dungeon_gen import generate_dungeon
from world.galaxy import Galaxy

K = tcod.event.KeySym

NAV_UNIT = {"char": "⌂", "color": (0, 255, 200), "name": "Navigation Unit", "type": "nav_unit", "value": 1}
MEDKIT = {"char": "!", "color": (0, 255, 100), "name": "Med-kit", "type": "heal", "value": 5}


def _container(x: int, y: int, name: str, loot: dict | None, hazard: dict | None = None) -> Entity:
    furnishing = {"kind": name.lower(), "hazard": hazard, "loot": loot}
    return Entity(x=x, y=y, name=name, blocks_movement=False, interactable=furnishing)


def _reload(engine: Engine) -> Engine:
    loaded = Engine()
    dict_to_engine(json.loads(json.dumps(engine_to_dict(engine))), loaded)
    return loaded


# ---------------------------------------------------------------------------
# 1. A scavenger never makes off with what the run depends on
# ---------------------------------------------------------------------------


class TestScavengersLeaveMissionItems:
    def _scavenger_among(self, *things: Entity):
        game_map = make_arena(20, 12)
        player = Entity(x=2, y=2, name="Player", fighter=Fighter(20, 20, 0, 1))
        scavenger = build_enemy(enemy_by_name("Rival Scavenger"), 14, 8, random.Random(0))
        scavenger.inventory = []
        game_map.entities += [player, scavenger, *things]
        engine = MockEngine(game_map, player)
        for _ in range(40):
            scavenger.ai.perform(scavenger, engine)
        return game_map, scavenger

    def test_a_terminal_holding_a_navigation_unit_is_left_alone(self):
        terminal = _container(13, 8, "Nav Terminal", dict(NAV_UNIT))
        game_map, scavenger = self._scavenger_among(terminal)
        assert terminal in game_map.entities
        assert scavenger.inventory == []

    def test_a_loose_navigation_unit_is_left_alone(self):
        unit = build_item_entity(NAV_UNIT, 13, 8)
        game_map, scavenger = self._scavenger_among(unit)
        assert unit in game_map.entities
        assert scavenger.inventory == []

    def test_everything_else_is_still_taken(self):
        """A unit close by must not hold it up either."""
        terminal = _container(13, 8, "Nav Terminal", dict(NAV_UNIT))
        crate, loose = _container(10, 5, "Crate", dict(MEDKIT)), build_item_entity(MEDKIT, 8, 8)
        game_map, scavenger = self._scavenger_among(terminal, crate, loose)
        assert crate not in game_map.entities
        assert [item.name for item in scavenger.inventory] == ["Med-kit", "Med-kit"]


# ---------------------------------------------------------------------------
# 2. A browser or window shortcut is not a move
# ---------------------------------------------------------------------------


def _play(engine: Engine, *events: WebKeyEvent) -> None:
    """Feed *events* through the loop the server runs."""

    async def discard(_frame: dict) -> None:
        pass

    async def run() -> None:
        queue: asyncio.Queue = asyncio.Queue()
        for event in (*events, None):
            queue.put_nowait(event)
        await engine.run_async(discard, queue)

    asyncio.run(run())


class TestShortcuts:
    @pytest.mark.parametrize("held", ["ctrl", "alt", "meta"])
    def test_a_move_key_pressed_with_a_modifier_costs_no_turn(self, held):
        engine, _ = new_game(1)
        enter_mission(engine)
        mod = mod_flags(**{"shift": False, "ctrl": False, "alt": False, "meta": False, held: True})
        before = (engine.player.x, engine.player.y, engine.turn_counter)
        _play(engine, *(WebKeyEvent(sym=sym, mod=mod, type="keydown") for sym in (K.L, K.K, K.J, K.H, K.LEFT)))
        assert (engine.player.x, engine.player.y, engine.turn_counter) == before

    def test_letting_go_of_ctrl_first_does_not_turn_a_copy_into_a_command(self):
        """Other keys act on release: Ctrl+C must not open the cargo hold."""
        engine, strategic = new_game(1)
        ctrl = mod_flags(shift=False, ctrl=True, alt=False)
        _play(engine, WebKeyEvent(sym=K.C, mod=ctrl, type="keydown"), WebKeyEvent(sym=K.C, type="keyup"))
        assert engine.current_state is strategic

    def test_the_key_works_again_afterwards(self):
        """The release never arrives when the shortcut moved the focus elsewhere."""
        engine, strategic = new_game(1)
        ctrl = mod_flags(shift=False, ctrl=True, alt=False)
        _play(
            engine,
            WebKeyEvent(sym=K.C, mod=ctrl, type="keydown"),
            WebKeyEvent(sym=K.C, type="keydown"),
            WebKeyEvent(sym=K.C, type="keyup"),
        )
        assert engine.current_state is not strategic

    def test_shift_is_not_a_shortcut(self):
        engine, _ = new_game(1)
        state = enter_mission(engine)
        shift = mod_flags(shift=True, ctrl=False, alt=False)
        _play(engine, WebKeyEvent(sym=K.Q, mod=shift, type="keydown"), WebKeyEvent(sym=K.Q, mod=shift, type="keyup"))
        assert engine.current_state is not state


# ---------------------------------------------------------------------------
# 4. An asteroid briefed as airless has no air in places
# ---------------------------------------------------------------------------


class TestAsteroidVacuum:
    @pytest.mark.parametrize("first_seed", range(0, 60, 15))
    def test_the_briefing_matches_the_rock(self, first_seed):
        for galaxy_seed in range(first_seed, first_seed + 15):
            for system in Galaxy(seed=galaxy_seed).systems.values():
                for i, loc in enumerate(system.locations):
                    if loc.loc_type != "asteroid":
                        continue
                    game_map, _, exit_pos = generate_dungeon(
                        width=120, height=42, seed=galaxy_seed * 100 + i, loc_type="asteroid"
                    )
                    airless = game_map.airless_tiles() & game_map.tiles["walkable"]
                    assert airless[exit_pos] == ("vacuum" in loc.environment), (galaxy_seed, loc.name)

    def test_every_breach_is_a_hole_onto_space(self):
        breach_id, space_id = int(tile_types.hull_breach["tile_id"]), int(tile_types.space["tile_id"])
        for seed in range(60):
            game_map, _, _ = generate_dungeon(width=120, height=42, seed=seed, loc_type="asteroid")
            assert game_map.hull_breaches, f"seed {seed}"
            for x, y in game_map.hull_breaches:
                ids = game_map.tiles["tile_id"]
                assert ids[x, y] == breach_id, f"seed {seed}"
                beside = [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
                assert any(game_map.in_bounds(*p) and ids[p] == space_id for p in beside), f"seed {seed}"


# ---------------------------------------------------------------------------
# 5. A scan paid for once stays paid for
# ---------------------------------------------------------------------------


class TestScansOutliveAReload:
    TRAP = {"type": "explosive", "damage": 3, "equipment_damage": False}

    def _scan_a_trap(self, engine) -> tuple[int, int]:
        """Trap a furnishing, stand beside it and scan it. Returns where it is."""
        furnishing = next(
            e
            for e in engine.game_map.entities
            if e.interactable and e.fighter is None and engine.game_map.is_walkable(e.x, e.y)
        )
        furnishing.interactable["hazard"] = dict(self.TRAP)
        engine.player.x, engine.player.y = furnishing.x + 1, furnishing.y
        assert ScanAction(scanner=make_scanner(scan_range=1)).perform(engine, engine.player)
        assert furnishing.interactable["scanned"]
        return furnishing.x, furnishing.y

    @staticmethod
    def _scanned(engine) -> set[tuple[int, int]]:
        return {(e.x, e.y) for e in engine.game_map.entities if (e.interactable or {}).get("scanned")}

    def test_at_a_location(self):
        engine, _ = new_game(1)
        state = enter_mission(engine, "derelict")
        spot = self._scan_a_trap(engine)
        scanned = self._scanned(engine)
        loaded = _reload(engine)
        location = next(
            loc for s in loaded.galaxy.systems.values() for loc in s.locations if loc.name == state.location.name
        )
        loaded.push_state(TacticalState(location=location, depth=0))
        assert spot in scanned
        assert self._scanned(loaded) == scanned

    def test_the_trap_really_stays_quiet(self):
        engine, _ = new_game(1)
        state = enter_mission(engine, "derelict")
        spot = self._scan_a_trap(engine)
        loaded = _reload(engine)
        location = next(
            loc for s in loaded.galaxy.systems.values() for loc in s.locations if loc.name == state.location.name
        )
        loaded.push_state(TacticalState(location=location, depth=0))
        furnishing = next(e for e in loaded.game_map.entities if e.interactable and (e.x, e.y) == spot)
        furnishing.interactable["hazard"] = dict(self.TRAP)
        loaded.player.x, loaded.player.y = spot[0] + 1, spot[1]
        hp = loaded.player.fighter.hp
        assert InteractAction(-1, 0).perform(loaded, loaded.player)
        assert loaded.player.fighter.hp == hp

    def test_aboard_the_ship(self):
        engine, _ = new_game(1)
        enter_ship(engine)
        self._scan_a_trap(engine)
        scanned = self._scanned(engine)
        loaded = _reload(engine)
        enter_ship(loaded)
        assert self._scanned(loaded) == scanned

    def test_on_a_wreck(self):
        from game.wreck import WreckRecord, build_wreck_map
        from web.save_load import _wreck_from_dict, _wreck_to_dict

        record = WreckRecord(ship_seed=5)
        game_map, _, _ = build_wreck_map(record)
        furnishing = next(e for e in game_map.entities if e.interactable)
        furnishing.interactable["scanned"] = True
        record.refresh(game_map)
        rebuilt, _, _ = build_wreck_map(_wreck_from_dict(json.loads(json.dumps(_wreck_to_dict(record)))))
        scanned = [(e.x, e.y) for e in rebuilt.entities if (e.interactable or {}).get("scanned")]
        assert scanned == [(furnishing.x, furnishing.y)]


# ---------------------------------------------------------------------------
# 6. A holed ship is as airless with pirates docked as without
# ---------------------------------------------------------------------------


class TestVacuumWhileDocked:
    @staticmethod
    def _docked_without_an_airlock():
        for seed in range(1, 60):
            engine, _ = new_game(seed)
            engine.ship.damage_hull(1, random.Random(seed))
            dock_pirates(engine)
            enter_ship(engine)
            if engine.game_map.hull_breaches and not engine.game_map.airlocks:
                return engine
        pytest.fail("no docking here used up every airlock")

    def test_the_vented_rooms_use_up_oxygen(self):
        from game.environment import apply_environment_tick

        engine = self._docked_without_an_airlock()
        engine.game_map.recalculate_hazards()
        vented = engine.game_map.hazard_overlays["vacuum"] & engine.game_map.tiles["walkable"]
        engine.player.x, engine.player.y = (int(v) for v in next(zip(*vented.nonzero(), strict=True)))
        before = engine.suit.current_pools["vacuum"]
        for _ in range(8):
            apply_environment_tick(engine)
        assert engine.suit.current_pools["vacuum"] < before

    def test_a_ship_that_cannot_leak_is_still_simply_pressurised(self):
        engine, _ = new_game(1)
        engine.ship.game_map.airlocks.clear()
        enter_ship(engine)
        assert not engine.environment


# ---------------------------------------------------------------------------
# 7. An exterior door does not close on what lies in it
# ---------------------------------------------------------------------------


class TestExteriorDoorBlockedByAnItem:
    @staticmethod
    def _open_airlock():
        game_map = make_arena(10, 10)
        game_map.tiles[1, 3] = tile_types.airlock_switch_on
        game_map.tiles[1, 6] = tile_types.airlock_ext_open
        game_map.airlocks.append(
            {"interior_door": (1, 4), "exterior_door": (1, 6), "direction": (0, 1), "switch": (1, 3)}
        )
        player = Entity(x=2, y=3, name="Player", fighter=Fighter(10, 10, 0, 1))
        game_map.entities.append(player)
        return MockEngine(game_map, player), player

    def test_it_stays_open_and_costs_no_turn(self):
        engine, player = self._open_airlock()
        engine.game_map.entities.append(build_item_entity(NAV_UNIT, 1, 6))
        assert ToggleSwitchAction(-1, 0).perform(engine, player) == 0
        assert engine.game_map.is_walkable(1, 6)
        assert int(engine.game_map.tiles["tile_id"][1, 3]) == int(tile_types.airlock_switch_on["tile_id"])
        assert any("blocking the exterior door" in text for text, _ in engine.message_log.messages)

    def test_an_empty_doorway_still_closes(self):
        engine, player = self._open_airlock()
        assert ToggleSwitchAction(-1, 0).perform(engine, player) == 1
        assert not engine.game_map.is_walkable(1, 6)


# ---------------------------------------------------------------------------
# 20. The last screen always ends up saying how to go on
# ---------------------------------------------------------------------------


class TestGameOverPrompt:
    def test_the_fade_is_not_over_until_the_prompt_has_been_drawn(self, monkeypatch):
        from tests.conftest import render_collecting

        now = [100.0]
        monkeypatch.setattr("ui.game_over_state.time.time", lambda: now[0])
        engine, _ = new_game(1)
        state = GameOverState(cause="Lost to the void")
        engine.push_state(state)

        def text() -> str:
            return "\n".join(line for _, _, line, *_ in render_collecting(state, engine))

        now[0] += FADE_IN_DURATION - 0.01
        assert "Press Enter" not in text()
        now[0] += 0.02  # the fade ran out while the frame was on its way
        assert state.needs_animation
        assert "Press Enter" in text()
        assert not state.needs_animation
