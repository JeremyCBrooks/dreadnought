"""Nothing kills the player, or makes an enemy of a friend, without the game having said it could."""

from __future__ import annotations

import copy
import random

import numpy as np
import pytest
import tcod.event

from game.actions import BumpAction, RangedAction, ToggleDoorAction, ToggleSwitchAction
from game.environment import CLING_DAMAGE, MAX_SLAM_DAMAGE, drags_out
from game.factories import build_enemy
from game.loadout import Loadout
from game.suit import EVA_SUIT, HAZARD_SUIT
from game.turn import advance_turn
from tests.conftest import (
    FakeEvent,
    enter_mission,
    free_step_from,
    make_engine,
    make_weapon,
    new_game,
    render_collecting,
    rush_of_air,
)
from ui.briefing_state import BriefingState
from ui.caution_state import CautionState
from world import tile_types
from world.dungeon_gen import generate_dungeon
from world.galaxy import Galaxy, Location
from world.game_map import GameMap

K = tcod.event.KeySym
_RED_LIGHT = "pressure light is red"


def _corridor(length: int = 24, door: int = 6, breach: int | None = 12):
    """A one-tile corridor along y=2 with a closed door across it and, further on, a hole in its end."""
    engine = make_engine(env={"vacuum": 1}, suit=EVA_SUIT.copy())
    gm = GameMap(length, 5)
    end = breach if breach is not None else length - 1
    gm.tiles[1:end, 2] = tile_types.floor
    gm.tiles[door, 2] = tile_types.door_closed
    if breach is not None:
        gm.tiles[breach + 1 :, 2] = tile_types.space
        gm.open_hull_breach(breach, 2)
        gm.has_space = True
    player = engine.player
    player.x, player.y = door - 1, 2
    gm.entities.append(player)
    engine.game_map = gm
    gm.recalculate_hazards()
    gm.update_fov(player.x, player.y)
    return engine


class TestBriefing:
    def _printed(self, engine, location) -> str:
        briefing = BriefingState(location, depth=1)
        engine.push_state(briefing)
        self.briefing = briefing
        return "\n".join(text for _, _, text, *_ in render_collecting(briefing, engine))

    def test_a_holed_starbase_says_so_and_a_sound_one_is_sound(self):
        """What the briefing lists under hazards is what the place is built with."""
        for seed in range(40):
            for system in Galaxy(seed=seed).systems.values():
                for loc in system.locations:
                    if loc.loc_type != "starbase":
                        continue
                    airless = "vacuum" in loc.environment
                    game_map, _, _ = generate_dungeon(seed=seed, loc_type="starbase", breached=airless)
                    assert bool(game_map.hull_breaches) == airless

    def test_some_starbases_are_holed_and_most_are_not(self):
        bases = [
            loc
            for seed in range(80)
            for system in Galaxy(seed=seed).systems.values()
            for loc in system.locations
            if loc.loc_type == "starbase"
        ]
        holed = sum("vacuum" in loc.environment for loc in bases) / len(bases)
        assert 0.1 < holed < 0.35

    def test_the_mission_is_the_place_that_was_briefed(self):
        from ui.tactical_state import TacticalState

        for airless in (True, False):
            for seed in range(12):
                engine, _ = new_game(1)
                location = Location(f"Base {seed}", "starbase", environment={"vacuum": 1} if airless else None)
                engine.push_state(TacticalState(location=location, depth=0))
                assert bool(engine.game_map.hull_breaches) == airless

    def test_each_condition_is_explained(self):
        text = self._printed(new_game(1)[0], Location("X", "derelict", environment={"vacuum": 1, "low_gravity": 1}))
        assert "no air" in text
        assert "every step takes two turns" in text

    def test_a_suit_without_oxygen_is_warned_about_where_there_is_no_air(self):
        engine, _ = new_game(1)
        engine.suit = HAZARD_SUIT.copy()
        location = Location("X", "derelict", environment={"vacuum": 1})
        assert "no oxygen" not in self._printed(engine, location).lower()  # a suit that has some is picked first
        self.briefing.ev_key(engine, FakeEvent(K.DOWN))
        text = "\n".join(t for _, _, t, *_ in render_collecting(self.briefing, engine)).lower()
        assert "no oxygen" in text

    def test_the_last_suit_worn_is_kept_where_the_air_is_good(self):
        engine, _ = new_game(1)
        engine.suit = HAZARD_SUIT.copy()
        self._printed(engine, Location("X", "colony"))
        assert self.briefing._suits[self.briefing._suit_index].name == "Hazard Suit"

    def test_oxygen_is_given_in_turns(self):
        text = self._printed(new_game(1)[0], Location("X", "derelict", environment={"vacuum": 1}))
        assert f"{EVA_SUIT.turns_left('vacuum')} turns of oxygen" in text


class TestPressureDoors:
    def _look(self, engine, x: int = 6) -> str:
        return " ".join(text for text, _ in engine.game_map.describe_at(x, 2, visible_only=True))

    def test_a_door_holding_the_air_in_says_so(self):
        assert _RED_LIGHT in self._look(_corridor())

    def test_an_ordinary_door_does_not(self):
        assert _RED_LIGHT not in self._look(_corridor(breach=None))

    def test_the_light_shows_on_the_map(self):
        def colour(engine):
            console = tcod.console.Console(24, 5, order="F")
            engine.game_map.render(console, 0, 0, 0, 0, 24, 5)
            assert chr(console.rgb["ch"][6, 2]) == "+"
            return tuple(int(c) for c in console.rgb["fg"][6, 2])

        assert colour(_corridor()) != colour(_corridor(breach=None))

    def test_opening_one_near_a_breach_asks_first(self):
        engine = _corridor()
        assert ToggleDoorAction(1, 0).perform(engine, engine.player) == 0
        assert int(engine.game_map.tiles["tile_id"][6, 2]) == int(tile_types.door_closed["tile_id"])
        assert engine.screen_request[0] == "caution"

    def test_opening_one_far_from_the_breach_does_not(self):
        engine = _corridor(length=40, breach=30)
        assert ToggleDoorAction(1, 0).perform(engine, engine.player) == 1
        assert engine.screen_request is None

    def test_an_ordinary_door_never_asks(self):
        engine = _corridor(breach=None)
        assert ToggleDoorAction(1, 0).perform(engine, engine.player) == 1

    def test_opening_it_from_the_airless_side_never_asks(self):
        engine = _corridor()
        engine.player.x = 7
        engine.game_map.invalidate_entity_index()
        assert ToggleDoorAction(-1, 0).perform(engine, engine.player) == 1

    def test_the_warning_is_right_about_every_door(self):
        """Every door that would drag the player to a breach asks, and no other does."""
        wrong, asked = [], 0
        closed = int(tile_types.door_closed["tile_id"])
        for seed in range(25):
            game_map, _, _ = generate_dungeon(seed=seed, loc_type="derelict", max_enemies=0)
            game_map.recalculate_hazards()
            vacuum = game_map.hazard_overlays["vacuum"]
            for x, y in np.argwhere(game_map.tiles["tile_id"] == closed).tolist():
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    sx, sy = x - dx, y - dy
                    if not game_map.is_walkable(sx, sy) or vacuum[sx, sy]:
                        continue
                    engine = make_engine(env={"vacuum": 1}, suit=EVA_SUIT.copy())
                    engine.game_map, _, _ = generate_dungeon(seed=seed, loc_type="derelict", max_enemies=0)
                    engine.game_map.recalculate_hazards()
                    engine.player.x, engine.player.y = sx, sy
                    engine.game_map.entities.append(engine.player)
                    warned = drags_out(engine.game_map, (x, y), (sx, sy))
                    asked += warned
                    door = ToggleDoorAction(dx, dy)
                    door.confirmed = True
                    door.perform(engine, engine.player)
                    for _ in range(6):
                        advance_turn(engine)
                    if (engine.player.fighter.hp < 10) and not warned:
                        wrong.append((seed, (x, y), engine.player.fighter.hp))
        assert wrong == []
        assert asked > 5


def _switch_scenes(loc_type: str, seeds):
    """(seed, engine, way to the switch) for everyone who could flip an airlock's switch, inner door open and shut."""
    for seed in seeds:
        plan, _, _ = generate_dungeon(seed=seed, loc_type=loc_type, max_enemies=0)
        for airlock in plan.airlocks:
            sx, sy = airlock["switch"]
            for inner in (tile_types.door_closed, tile_types.door_open):
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                    engine = make_engine(env={"vacuum": 1}, suit=EVA_SUIT.copy())
                    engine.game_map = copy.deepcopy(plan)
                    engine.game_map.tiles[airlock["interior_door"]] = inner
                    engine.game_map.invalidate_hazards()
                    if not engine.game_map.is_walkable(sx - dx, sy - dy):
                        continue
                    engine.player.x, engine.player.y = sx - dx, sy - dy
                    engine.game_map.entities.append(engine.player)
                    engine.game_map.recalculate_hazards()
                    engine.game_map.pending_decompression = None
                    yield seed, engine, (dx, dy)


class TestAirlockSwitches:
    @pytest.mark.parametrize("loc_type", ["derelict", "starbase"])
    def test_it_asks_exactly_when_the_player_would_be_blown_out(self, loc_type):
        wrong, asked, quiet = [], 0, 0
        for seed, engine, way in _switch_scenes(loc_type, range(8)):
            engine.player.fighter.hp = CLING_DAMAGE
            turn = ToggleSwitchAction(*way).perform(engine, engine.player)
            warned = engine.screen_request is not None
            assert turn == (0 if warned else 1)
            if warned:
                assert engine.screen_request[0] == "caution"
                go_on = ToggleSwitchAction(*way)
                go_on.confirmed = True
                assert go_on.perform(engine, engine.player) == 1
            for _ in range(8):
                if advance_turn(engine) or engine.player.drifting:
                    break
            gone = engine.player.drifting or engine.player.fighter.hp <= 0
            asked, quiet = asked + warned, quiet + (not warned)
            if gone != warned:
                wrong.append((seed, (engine.player.x, engine.player.y), way, warned))
        assert wrong == []
        assert asked > 5 and quiet > 5

    def test_until_the_player_says_yes_nothing_happens(self):
        for _, engine, way in _switch_scenes("starbase", range(4)):
            before = engine.game_map.tiles["tile_id"].copy()
            if ToggleSwitchAction(*way).perform(engine, engine.player) == 0:
                assert (engine.game_map.tiles["tile_id"] == before).all()
                assert not engine.message_log.messages
                return
        pytest.fail("no switch asked")

    def test_closing_the_outer_door_never_asks(self):
        for _, engine, way in _switch_scenes("starbase", range(4)):
            flip = ToggleSwitchAction(*way)
            flip.confirmed = True
            assert flip.perform(engine, engine.player) == 1
            engine.screen_request = None
            assert ToggleSwitchAction(*way).perform(engine, engine.player) == 1
            assert engine.screen_request is None


class TestHoldingOn:
    def _blown(self, hp: int):
        engine = _corridor()
        engine.player.fighter.hp = hp
        door = ToggleDoorAction(1, 0)
        door.confirmed = True
        assert door.perform(engine, engine.player) == 1
        for _ in range(20):
            epitaph = advance_turn(engine)
            if epitaph or engine.player.decompression_moves == 0 and not engine.player.drifting:
                return engine, epitaph
        pytest.fail("still drifting")

    def test_a_healthy_player_catches_the_edge_of_the_breach(self):
        engine, epitaph = self._blown(10)
        assert epitaph is None
        assert (engine.player.x, engine.player.y) == (12, 2)
        assert not engine.player.drifting
        assert engine.player.fighter.hp == 10 - CLING_DAMAGE
        assert any("catch the edge" in text for text, _ in engine.message_log.messages)

    def test_one_too_badly_hurt_is_lost(self):
        engine, epitaph = self._blown(CLING_DAMAGE)
        assert engine.player.fighter.hp == 0
        assert epitaph.startswith(("Lost to the void", "Slammed into the hull"))

    def test_creatures_cannot_hold_on(self):
        engine = _corridor()
        rat = build_enemy_at(engine, "Rat", 4)
        door = ToggleDoorAction(1, 0)
        door.confirmed = True
        door.perform(engine, engine.player)
        for _ in range(12):
            advance_turn(engine)
        assert rat not in engine.game_map.entities

    def test_being_slammed_never_takes_more_than_its_limit(self):
        engine = _corridor()
        rush_of_air(engine, (0, 1), moves=10)
        engine.game_map.tiles[4, 2] = tile_types.wall
        advance_turn(engine)
        assert engine.player.fighter.hp == 10 - MAX_SLAM_DAMAGE


def build_enemy_at(engine, name: str, x: int, y: int = 2):
    from data.enemies import enemy_by_name

    creature = build_enemy(enemy_by_name(name), x, y, random.Random(0))
    engine.game_map.entities.append(creature)
    engine.game_map.invalidate_entity_index()
    return creature


class TestNoAccidents:
    def test_stepping_out_into_space_asks_first(self):
        engine = _corridor()
        engine.player.x = 12
        assert BumpAction(1, 0).perform(engine, engine.player) == 0
        assert engine.player.x == 12 and not engine.player.drifting
        assert engine.screen_request[0] == "caution"

    def test_confirmed_it_goes_ahead(self):
        engine = _corridor()
        engine.player.x = 12
        step = BumpAction(1, 0)
        step.confirmed = True
        assert step.perform(engine, engine.player) == 1
        assert engine.player.drifting

    @pytest.mark.parametrize("name", ["Trader", "Colonist", "Custodian", "Bloat Grazer"])
    def test_attacking_someone_who_means_no_harm_asks_first(self, name):
        engine = _corridor(breach=None)
        engine.player.x = 3
        neighbour = build_enemy_at(engine, name, 4)
        assert BumpAction(1, 0).perform(engine, engine.player) == 0
        assert neighbour.fighter.hp == neighbour.fighter.max_hp and "wronged" not in neighbour.ai_config

    def test_once_they_have_been_hit_there_is_nothing_left_to_ask(self):
        engine = _corridor(breach=None)
        engine.player.x = 3
        neighbour = build_enemy_at(engine, "Custodian", 4)
        neighbour.ai_config["wronged"] = True
        assert BumpAction(1, 0).perform(engine, engine.player) == 1

    def test_an_enemy_never_asks(self):
        engine = _corridor(breach=None)
        engine.player.x = 3
        build_enemy_at(engine, "Feral Hound", 4)
        assert BumpAction(1, 0).perform(engine, engine.player) == 1

    def test_creatures_never_open_a_dialog(self):
        engine = _corridor()
        rat = build_enemy_at(engine, "Rat", 12)
        BumpAction(1, 0).perform(engine, rat)
        assert engine.screen_request is None


class TestShooting:
    """A shot is no easier to take back than a blow."""

    def _armed(self, name: str):
        engine = _corridor(breach=None)
        engine.player.x = 2
        gun = make_weapon()
        engine.player.inventory.append(gun)
        engine.player.loadout = Loadout(slot1=gun)
        target = build_enemy_at(engine, name, 4)
        engine.game_map.visible[:] = True
        return engine, gun, target

    @pytest.mark.parametrize("name", ["Trader", "Colonist", "Hermit", "Ship's Cat"])
    def test_shooting_someone_who_means_no_harm_asks_first(self, name):
        engine, gun, target = self._armed(name)
        assert RangedAction(target).perform(engine, engine.player) == 0
        assert engine.screen_request[0] == "caution"
        assert target.fighter.hp == target.fighter.max_hp and "wronged" not in target.ai_config
        assert gun.item["ammo"] == gun.item["max_ammo"]

    def test_confirmed_it_goes_ahead(self):
        engine, gun, target = self._armed("Colonist")
        shot = RangedAction(target)
        shot.confirmed = True
        assert shot.perform(engine, engine.player) == 1
        assert gun.item["ammo"] == gun.item["max_ammo"] - 1

    @pytest.mark.parametrize("trigger", [K.F, K.RETURN])
    def test_the_key_that_takes_aim_also_fires(self, trigger):
        engine, _ = new_game(1)
        state = enter_mission(engine)
        dx, dy = free_step_from(engine, engine.player.x, engine.player.y)
        gun = make_weapon()
        engine.player.inventory.append(gun)
        engine.player.loadout = Loadout(slot1=gun)
        build_enemy_at(engine, "Feral Hound", engine.player.x + dx, engine.player.y + dy)
        engine.game_map.update_fov(engine.player.x, engine.player.y)
        state.ev_key(engine, FakeEvent(K.F))
        assert state._ranged_cursor is not None and gun.item["ammo"] == gun.item["max_ammo"]
        state.ev_key(engine, FakeEvent(trigger))
        assert state._ranged_cursor is None and gun.item["ammo"] == gun.item["max_ammo"] - 1

    def test_an_enemy_is_shot_without_question(self):
        engine, _, target = self._armed("Feral Hound")
        assert RangedAction(target).perform(engine, engine.player) == 1
        assert engine.screen_request is None

    def test_a_shot_that_cannot_be_taken_is_not_asked_about(self):
        engine, gun, target = self._armed("Colonist")
        gun.item["range"] = 1
        assert RangedAction(target).perform(engine, engine.player) == 0
        assert engine.screen_request is None

    def _fired_at_the_cat(self):
        from ui.tactical_state import TacticalState

        engine, gun, cat = self._armed("Ship's Cat")
        state = TacticalState.__new__(TacticalState)
        TacticalState.__init__(state)
        engine._state_stack.append(state)
        state._enter_ranged(engine)
        state._handle_ranged_input(engine, K.RETURN)
        assert isinstance(engine.current_state, CautionState)
        return engine, gun, cat, state

    def test_the_key_that_fired_cannot_answer_it(self):
        engine, _, cat, _ = self._fired_at_the_cat()
        for _ in range(3):
            engine.current_state.ev_key(engine, FakeEvent(K.RETURN))
        assert isinstance(engine.current_state, CautionState)
        assert cat.fighter.hp == cat.fighter.max_hp
        text = " ".join(t for _, _, t, *_ in render_collecting_dialog(engine))
        assert "[Y]" in text and "[N]" in text and "[ENTER]" not in text

    @pytest.mark.parametrize("key", [K.N, K.ESCAPE])
    def test_backing_out_costs_nothing(self, key):
        engine, gun, cat, state = self._fired_at_the_cat()
        turn = engine.turn_counter
        engine.current_state.ev_key(engine, FakeEvent(key))
        assert engine.current_state is state
        assert engine.turn_counter == turn and cat.fighter.hp == cat.fighter.max_hp
        assert gun.item["ammo"] == gun.item["max_ammo"]

    def test_yes_fires_and_takes_the_turn(self):
        engine, gun, _, state = self._fired_at_the_cat()
        turn = engine.turn_counter
        engine.current_state.ev_key(engine, FakeEvent(K.Y))
        assert engine.current_state is state
        assert engine.turn_counter == turn + 1
        assert gun.item["ammo"] == gun.item["max_ammo"] - 1


def render_collecting_dialog(engine):
    """What the dialog itself prints, without the mission drawn under it."""
    dialog = engine.current_state
    engine._state_stack.remove(dialog)
    below = list(engine._state_stack)
    engine._state_stack[:] = [dialog]
    printed = render_collecting(dialog, engine)
    engine._state_stack[:] = [*below, dialog]
    return printed


class TestDialog:
    def _asked(self):
        from tests.conftest import enter_mission

        engine, _ = new_game(1)
        state = enter_mission(engine)
        player = engine.player
        free = next(
            (dx, dy)
            for dx in (-1, 0, 1)
            for dy in (-1, 0, 1)
            if (dx or dy) and engine.game_map.is_walkable(player.x + dx, player.y + dy)
        )
        grazer = build_enemy_at(engine, "Bloat Grazer", player.x + free[0], player.y + free[1])
        from tests.conftest import key_for

        state.ev_key(engine, FakeEvent(key_for(free)))
        assert isinstance(engine.current_state, CautionState)
        return engine, state, grazer, key_for(free)

    def test_the_key_that_opened_it_cannot_answer_it(self):
        engine, _, grazer, key = self._asked()
        for _ in range(3):
            engine.current_state.ev_key(engine, FakeEvent(key))
        assert isinstance(engine.current_state, CautionState)
        assert grazer.fighter.hp == grazer.fighter.max_hp

    def test_escape_backs_out_at_no_cost(self):
        engine, state, grazer, _ = self._asked()
        turn = engine.turn_counter
        engine.current_state.ev_key(engine, FakeEvent(K.ESCAPE))
        assert engine.current_state is state
        assert engine.turn_counter == turn and grazer.fighter.hp == grazer.fighter.max_hp

    def test_enter_does_it_and_takes_the_turn(self):
        engine, state, grazer, _ = self._asked()
        turn = engine.turn_counter
        engine.current_state.ev_key(engine, FakeEvent(K.RETURN))
        assert engine.current_state is state
        assert engine.turn_counter == turn + 1
        assert grazer.fighter.hp < grazer.fighter.max_hp or grazer not in engine.game_map.entities

    def test_it_says_what_is_at_stake(self):
        engine, *_ = self._asked()
        text = " ".join(t for _, _, t, *_ in render_collecting(engine.current_state, engine))
        assert "Bloat Grazer" in text and "[ENTER]" in text and "[ESC]" in text
