"""Out of sight, the map shows a place as the player last saw it, whatever has happened there since."""

from types import SimpleNamespace

import numpy as np
import pytest
import tcod.console

from data.interactables import INTERACTABLES
from game.actions import ToggleDoorAction, ToggleSwitchAction
from game.creatures import _close_doors, _scavenge, disguise_as, reveal
from game.entity import Entity, Fighter
from game.interdiction import current_interdiction, prepare_ship_entry, restore_original_ship_map
from game.ship import Ship
from tests.conftest import MockEngine
from tests.test_interdiction_lifecycle import _enter_ship, _make_ship_engine_with_galaxy, dock_pirates
from world import tile_types
from world.game_map import GameMap

HERE = (4, 5)  # in the west room
THERE = (14, 5)  # in the east room
SPOT = (12, 3)  # a tile of the east room, out of sight from HERE
BLANK = (ord(" "), (255, 255, 255), (0, 0, 0))


def _two_rooms() -> GameMap:
    gm = GameMap(20, 10)
    gm.tiles[1:9, 1:9] = tile_types.floor
    gm.tiles[10:19, 1:9] = tile_types.floor
    return gm


def _cell(gm: GameMap, x: int, y: int) -> tuple:
    console = tcod.console.Console(gm.width, gm.height, order="F")
    gm.render(console, 0, 0, 0, 0, gm.width, gm.height)
    cell = console.rgb[x, y]
    return int(cell["ch"]), tuple(cell["fg"].tolist()), tuple(cell["bg"].tolist())


def _glyph(gm: GameMap, x: int, y: int) -> str:
    return chr(_cell(gm, x, y)[0])


def _tile_glyph(tile: np.ndarray) -> str:
    return chr(int(tile["dark"]["ch"]))


def _visit(gm: GameMap) -> None:
    """Look over the east room, then go back to the west one."""
    gm.update_fov(*THERE)
    gm.update_fov(*HERE)
    assert gm.explored[SPOT] and not gm.visible[SPOT]


def _item(**kwargs) -> Entity:
    return Entity(*SPOT, "!", (200, 100, 50), "Medkit", blocks_movement=False, item={"type": "heal"}, **kwargs)


def _locker() -> Entity:
    return Entity(*SPOT, "L", (200, 100, 50), "Locker", blocks_movement=False, interactable={"kind": "locker"})


def _creature(**ai_config) -> Entity:
    creature = Entity(*SPOT, "g", (0, 255, 0), "Ghoul", fighter=Fighter(5, 5, 0, 1))
    creature.ai_config = ai_config
    return creature


class TestTiles:
    def _airlock(self) -> tuple[GameMap, MockEngine]:
        gm = _two_rooms()
        gm.tiles[3, 5] = tile_types.airlock_switch_off
        gm.tiles[SPOT] = tile_types.airlock_ext_closed
        gm.airlocks.append({"interior_door": (11, 3), "exterior_door": SPOT, "direction": (1, 0), "switch": (3, 5)})
        player = Entity(*HERE, "@", name="Player", fighter=Fighter(10, 10, 0, 1))
        gm.entities.append(player)
        return gm, MockEngine(gm, player)

    def test_an_airlock_door_worked_from_out_of_sight_looks_the_same(self):
        gm, engine = self._airlock()
        _visit(gm)
        before = _cell(gm, *SPOT)
        assert ToggleSwitchAction(-1, 0).perform(engine, engine.player) == 1
        gm.update_fov(*HERE)
        assert _cell(gm, *SPOT) == before
        assert gm.tiles["tile_id"][SPOT] == tile_types.airlock_ext_open["tile_id"]

    def test_the_door_is_put_right_once_seen_again(self):
        gm, engine = self._airlock()
        _visit(gm)
        ToggleSwitchAction(-1, 0).perform(engine, engine.player)
        _visit(gm)
        assert _glyph(gm, *SPOT) == _tile_glyph(tile_types.airlock_ext_open)

    def test_an_airlock_door_never_seen_stays_unknown(self):
        gm, engine = self._airlock()
        gm.update_fov(*HERE)
        ToggleSwitchAction(-1, 0).perform(engine, engine.player)
        gm.update_fov(*HERE)
        assert _cell(gm, *SPOT) == BLANK

    def test_a_door_in_sight_changes_at_once(self):
        gm = _two_rooms()
        gm.tiles[5, 5] = tile_types.door_closed
        player = Entity(*HERE, "@", name="Player", fighter=Fighter(10, 10, 0, 1))
        gm.update_fov(*HERE)
        ToggleDoorAction(1, 0).perform(MockEngine(gm, player), player)
        assert _glyph(gm, 5, 5) == _tile_glyph(tile_types.door_open)

    def test_a_door_a_creature_closes_out_of_sight_looks_open(self):
        gm = _two_rooms()
        gm.tiles[SPOT] = tile_types.door_open
        _visit(gm)
        creature = _creature()
        creature.x += 1
        gm.entities.append(creature)
        assert _close_doors(MockEngine(gm, _creature()), creature)
        gm.update_fov(*HERE)
        assert _glyph(gm, *SPOT) == _tile_glyph(tile_types.door_open)

    def test_remembered_tiles_of_a_lit_place_use_their_lit_look(self):
        gm = _two_rooms()
        gm.fully_lit = True
        _visit(gm)
        assert _cell(gm, *SPOT)[1] == tuple(tile_types.floor["lit"]["fg"].tolist())

    def test_a_pressure_light_is_remembered_dimmed(self):
        gm = _two_rooms()
        gm.tiles[SPOT] = tile_types.door_closed
        vacuum = gm._empty_bool_grid()
        vacuum[13:19, 1:9] = True
        gm.hazard_overlays["vacuum"] = vacuum
        _visit(gm)
        dimmed = tuple(c // 2 for c in tile_types.PRESSURE_LIGHT)
        assert _cell(gm, *SPOT)[1] == dimmed
        gm.hazard_overlays["vacuum"] = gm._empty_bool_grid()
        gm.update_fov(*HERE)
        assert _cell(gm, *SPOT)[1] == dimmed


class TestObjects:
    @pytest.mark.parametrize("make", [_item, _locker])
    def test_an_object_is_remembered_dimmed(self, make):
        gm = _two_rooms()
        thing = make()
        gm.entities.append(thing)
        _visit(gm)
        glyph, colour, _ = _cell(gm, *SPOT)
        assert chr(glyph) == thing.char
        assert colour == tuple(c // 2 for c in thing.color)

    @pytest.mark.parametrize("make", [_item, _locker])
    def test_an_object_taken_out_of_sight_is_remembered_until_the_tile_is_seen(self, make):
        gm = _two_rooms()
        thing = make()
        gm.entities.append(thing)
        _visit(gm)
        thief = _creature()
        assert _scavenge(MockEngine(gm, _creature()), thief)
        assert thing not in gm.entities
        gm.update_fov(*HERE)
        assert _glyph(gm, *SPOT) == thing.char
        _visit(gm)
        assert _glyph(gm, *SPOT) == _tile_glyph(tile_types.floor)

    def test_an_object_left_out_of_sight_is_not_shown(self):
        gm = _two_rooms()
        _visit(gm)
        gm.entities.append(_item())
        gm.update_fov(*HERE)
        assert _glyph(gm, *SPOT) == _tile_glyph(tile_types.floor)

    def test_an_object_never_seen_is_not_shown(self):
        gm = _two_rooms()
        gm.entities.append(_item())
        gm.update_fov(*HERE)
        assert _cell(gm, *SPOT) == BLANK

    @pytest.mark.parametrize("motion", [{"drifting": True}, {"decompression_moves": 2}])
    def test_an_object_on_the_move_is_not_remembered(self, motion):
        gm = _two_rooms()
        thing = _item()
        for name, value in motion.items():
            setattr(thing, name, value)
        gm.entities.append(thing)
        _visit(gm)
        assert _glyph(gm, *SPOT) == _tile_glyph(tile_types.floor)


class TestCreatures:
    @pytest.mark.parametrize("config", [{}, {"hidden": True}])
    def test_a_creature_is_not_remembered(self, config):
        gm = _two_rooms()
        gm.entities.append(_creature(**config))
        _visit(gm)
        assert _glyph(gm, *SPOT) == _tile_glyph(tile_types.floor)

    def test_what_a_creature_stands_on_is_remembered(self):
        gm = _two_rooms()
        gm.entities.extend([_creature(), _item()])
        _visit(gm)
        assert _glyph(gm, *SPOT) == "!"

    def test_a_disguised_creature_is_remembered_as_its_furnishing(self):
        gm = _two_rooms()
        mimic = _creature()
        disguise_as(mimic, INTERACTABLES[0])
        gm.entities.append(mimic)
        _visit(gm)
        assert _glyph(gm, *SPOT) == INTERACTABLES[0].char
        reveal(MockEngine(gm, _creature()), mimic)
        mimic.x += 2
        gm.update_fov(*HERE)
        assert _glyph(gm, *SPOT) == INTERACTABLES[0].char


class TestLight:
    def test_a_light_that_changes_out_of_sight_is_remembered_as_it_was(self):
        gm = _two_rooms()
        gm.add_light_source(12, 4, 5, (100, 200, 255))
        _visit(gm)
        before = _cell(gm, *SPOT)
        assert before[1] != tuple(tile_types.floor["dark"]["fg"].tolist())  # its light is part of the memory
        gm.open_hull_breach(18, 5)
        gm.recalculate_hazards()
        gm.update_fov(*HERE)
        assert _cell(gm, *SPOT) == before

    def test_a_glowing_creature_does_not_light_remembered_tiles(self):
        gm = _two_rooms()
        _visit(gm)
        before = _cell(gm, *SPOT)
        gm.entities.append(_creature(light=[4, (0, 255, 0)]))
        gm.update_fov(*HERE)
        assert _cell(gm, *SPOT) == before

    def test_light_still_falls_on_tiles_in_sight(self):
        gm = _two_rooms()
        gm.update_fov(*HERE)
        before = _cell(gm, 5, 5)
        gm.add_light_source(5, 5, 4, (0, 255, 0))
        assert _cell(gm, 5, 5) != before


class TestScan:
    def test_a_scan_is_remembered_but_not_the_creatures_in_it(self):
        gm = _two_rooms()
        creature = _creature()
        creature.x += 1
        gm.entities.extend([_item(), creature])
        gm.update_fov(*HERE)
        gm.apply_scan_glow(*SPOT, 3)
        gm.update_fov(*HERE)
        assert _glyph(gm, *SPOT) == "!"
        assert _glyph(gm, creature.x, creature.y) == _tile_glyph(tile_types.floor)


class TestShip:
    def test_cargo_stowed_on_leaving_is_not_remembered_on_the_deck(self):
        gm = _two_rooms()
        gm.entities.append(_item())
        _visit(gm)
        Ship.collect_floor_items(SimpleNamespace(cargo=[], floor_items=Ship.floor_items), gm)
        assert _glyph(gm, *SPOT) == _tile_glyph(tile_types.floor)

    def test_stowing_unseen_cargo_reveals_nothing(self):
        gm = _two_rooms()
        gm.entities.append(_item())
        gm.update_fov(*HERE)
        Ship.collect_floor_items(SimpleNamespace(cargo=[], floor_items=Ship.floor_items), gm)
        assert not gm.explored[SPOT]
        assert _cell(gm, *SPOT) == BLANK

    def _boarded(self):
        """The player aboard their ship with pirates docked, having seen the ship before that."""
        engine = _make_ship_engine_with_galaxy()
        home = engine.ship.game_map
        home.update_fov(*engine.ship.exit_pos)
        seen = home.explored.copy()
        dock_pirates(engine)
        return engine, home, seen

    def test_the_docked_map_remembers_the_ship(self):
        engine, home, seen = self._boarded()
        px, py = current_interdiction(engine).player_offset
        docked = engine.ship.game_map.memory[px : px + home.width, py : py + home.height]
        assert seen.any()
        assert (docked[seen] == home.memory[seen]).all()

    def test_the_breach_is_shown_without_what_lies_in_it(self):
        engine, _, _ = self._boarded()
        interdiction = current_interdiction(engine)
        room = interdiction.craft_room
        spot = room.center
        engine.ship.game_map.entities.append(Entity(*spot, "!", name="Medkit", blocks_movement=False, item={}))
        prepare_ship_entry(engine)
        gm = engine.ship.game_map
        for x, y in [*interdiction.connector_tiles, spot]:
            assert gm.explored[x, y]
        assert chr(int(gm.memory["ch"][spot])) != "!"

    def test_going_back_aboard_does_not_refresh_the_breach(self):
        engine, _, _ = self._boarded()
        prepare_ship_entry(engine)
        gm = engine.ship.game_map
        spot = current_interdiction(engine).craft_room.center
        before = gm.memory[spot].copy()
        gm.tiles[spot] = tile_types.door_closed
        prepare_ship_entry(engine)
        assert gm.memory[spot] == before

    def test_what_was_seen_while_docked_is_remembered_afterwards(self):
        engine, home, seen = self._boarded()
        _enter_ship(engine)
        interdiction = current_interdiction(engine)
        docked = engine.ship.game_map
        px, py = interdiction.player_offset
        x, y = next((int(x), int(y)) for x, y in np.argwhere(seen & home.tiles["walkable"]))
        docked.entities.append(Entity(x + px, y + py, "!", name="Medkit", blocks_movement=False, item={}))
        docked.update_fov(x + px, y + py)
        restore_original_ship_map(interdiction, engine.ship)
        assert engine.ship.game_map is home
        assert home.explored[x, y]
        assert chr(int(home.memory["ch"][x, y])) == "!"

    def test_the_departed_craft_is_not_remembered(self):
        engine, home, _ = self._boarded()
        _enter_ship(engine)
        engine.ship.game_map.apply_scan_glow(*current_interdiction(engine).attach_pos, 30)
        space = home.tiles["tile_id"] == tile_types.space["tile_id"]
        before = home.memory[space].copy()
        restore_original_ship_map(current_interdiction(engine), engine.ship)
        assert (home.memory[space] == before).all()
