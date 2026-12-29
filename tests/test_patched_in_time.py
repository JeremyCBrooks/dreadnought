"""Air that is back stops rushing out: sealing the last hole ends a decompression, begun or not."""

from __future__ import annotations

from game.entity import Entity, Fighter
from game.turn import _process_decompression
from tests.conftest import MockEngine
from world import tile_types
from world.game_map import GameMap

DOOR, BREACH = (4, 1), (8, 1)


def _corridor():
    """A corridor with air, a shut door, and a room with a hole in it: x = 1-3, 4, 5-8, then space."""
    game_map = GameMap(11, 3)
    game_map.tiles[:] = tile_types.wall
    for x in (1, 2, 3, 5, 6, 7):
        game_map.tiles[x, 1] = tile_types.floor
    game_map.tiles[DOOR] = tile_types.door_closed
    game_map.tiles[BREACH] = tile_types.hull_breach
    game_map.tiles[9:, 1] = tile_types.space
    game_map.has_space = True
    game_map.hull_breaches.append(BREACH)
    player = Entity(x=2, y=1, name="Player", blocks_movement=True, fighter=Fighter(10, 10, 0, 1))
    game_map.entities.append(player)
    game_map.recalculate_hazards()
    return MockEngine(game_map, player, environment={"vacuum": 1})


def _open_the_door(engine) -> None:
    engine.game_map.tiles[DOOR] = tile_types.door_open
    engine.game_map.invalidate_hazards()
    engine.game_map.recalculate_hazards()


def test_opening_the_door_drags_the_player():
    engine = _corridor()
    _open_the_door(engine)
    _process_decompression(engine)
    assert engine.player.x > 2


def test_not_if_the_hole_is_sealed_before_the_air_moves():
    engine = _corridor()
    _open_the_door(engine)
    engine.game_map.seal_hull_breach(*BREACH, tile_types.wall)
    engine.game_map.recalculate_hazards()
    _process_decompression(engine)
    assert engine.game_map.pending_decompression is None
    assert (engine.player.x, engine.player.fighter.hp) == (2, 10)
    assert not engine.message_log.messages


def test_not_if_the_door_is_shut_again_before_the_air_moves():
    engine = _corridor()
    _open_the_door(engine)
    engine.game_map.tiles[DOOR] = tile_types.door_closed
    engine.game_map.invalidate_hazards()
    _process_decompression(engine)
    assert engine.player.x == 2
    assert not engine.message_log.messages


def test_a_rush_already_under_way_stops_with_the_hole():
    engine = _corridor()
    _open_the_door(engine)
    _process_decompression(engine)
    assert engine.player.decompression_moves > 0
    x, hp = engine.player.x, engine.player.fighter.hp
    engine.game_map.seal_hull_breach(*BREACH, tile_types.wall)
    _process_decompression(engine)
    assert (engine.player.x, engine.player.fighter.hp) == (x, hp)
    assert engine.player.decompression_moves == 0
    assert engine.game_map.pull_directions is None


def test_it_does_not_stop_while_another_hole_is_open():
    engine = _corridor()
    second = (6, 0)
    engine.game_map.tiles[second] = tile_types.hull_breach
    engine.game_map.hull_breaches.append(second)
    engine.game_map.invalidate_hazards()
    engine.game_map.recalculate_hazards()
    engine.game_map.pending_decompression = None
    _open_the_door(engine)
    engine.game_map.seal_hull_breach(*BREACH, tile_types.wall)
    _process_decompression(engine)
    assert engine.player.x > 2


def test_patching_the_nearer_of_two_holes_turns_the_rush_towards_the_other():
    """A corridor between two holes, x = 1 and x = 13: the player is dragged left until that one is sealed."""
    near, far = (1, 1), (13, 1)
    game_map = GameMap(15, 3)
    game_map.tiles[:] = tile_types.wall
    game_map.tiles[2:13, 1] = tile_types.floor
    for hole, beyond in ((near, (0, 1)), (far, (14, 1))):
        game_map.tiles[hole] = tile_types.hull_breach
        game_map.tiles[beyond] = tile_types.space
        game_map.hull_breaches.append(hole)
    game_map.has_space = True
    player = Entity(x=6, y=1, name="Player", blocks_movement=True, fighter=Fighter(10, 10, 0, 1))
    game_map.entities.append(player)
    game_map._vacuum_baseline_set = True  # the air is still there: both holes have only just opened
    engine = MockEngine(game_map, player, environment={"vacuum": 1})
    _process_decompression(engine)
    assert player.x == 3 and player.decompression_moves > 0
    game_map.seal_hull_breach(*near, tile_types.wall)
    _process_decompression(engine)
    assert player.x > 3
    assert player.fighter.hp == 10, "slammed into the patch"
