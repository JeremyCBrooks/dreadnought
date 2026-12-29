"""Sealed rooms: a side room somebody bolted from the corridor, where the best things aboard are kept.

See docs/design/sealed-rooms.md.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

import numpy as np

from data.interactables import interactable_by_name
from data.items import ITEMS, TRADE_VALUES, pick_item
from data.seals import (
    DOOR_CLUES,
    GIFT_FROM_BEYOND,
    PROBE_OBJECTS,
    PROBES,
    STORIES,
    TRACES,
    DoorClue,
    ProbeForm,
    Story,
    TraceForm,
)
from game.entity import Entity
from world import tile_types
from world.dungeon_gen.rooms import Pos, RectRoom, _near_exit
from world.dungeon_gen.spawning import _make_interactable
from world.game_map import GameMap
from world.grid import CARDINALS, NEIGHBOURS_8, bfs, path_to, walkable

# How many of the most valuable things aboard are kept in a sealed room.
PRIZES = 3
# Never one of them: a captive may need the corridor patched before the door is opened.
_KEPT_OUT = "hull_repair"
# Anything smaller is a cupboard, not a room.
_MIN_TILES = 6
# How many steps from the door a trail starts, and a body or a terminal is found.
_TRAIL_STEPS = range(6, 10)
_PROBE_STEPS = range(2, 6)
# How far from the door any of them can be: ordinary bloodstains keep further off, or they would mislead.
CLUE_RANGE = _TRAIL_STEPS[-1]


@dataclass(frozen=True, slots=True)
class Trace:
    """Marks on the deck, and where they are."""

    form: TraceForm
    tiles: tuple[Pos, ...]


@dataclass(frozen=True, slots=True)
class Probe:
    """Something to investigate, and where it is: nowhere in particular (None) if it is a sound behind the door."""

    form: ProbeForm
    spot: Pos | None


@dataclass(frozen=True, slots=True)
class _Site:
    """A room that could be sealed: its door, the deck outside it, and every tile only reached through it."""

    door: Pos
    outside: Pos
    room: RectRoom
    inside: frozenset[Pos]


@dataclass(frozen=True, slots=True)
class Seal:
    """A sealed room: where it is, why it was sealed, who is in it, and what still shows it."""

    door: Pos
    room: RectRoom
    inside: frozenset[Pos]  # every tile that can only be reached through the door
    story: str  # a data.seals.Story
    occupant: str | None  # a species
    gift: str | None  # what they give whoever lets them out, if they are the grateful kind
    door_clue: DoorClue
    trace: Trace
    probe: Probe


def place_seal(
    game_map: GameMap,
    rooms: list[RectRoom],
    exit_pos: Pos,
    sealable: frozenset[str],
    wall_tile: np.ndarray,
    seed: int | None,
    depth: int = 0,
) -> None:
    """Seal one of the *rooms* with a *sealable* label, if a single door cuts any of them off from the exit.

    Draws from its own random stream, and changes nothing about the place but
    the door, the gaps it could be seen through, which containers hold what,
    and the clues it leaves on the deck outside.
    """
    rng = random.Random(f"seal:{seed}" if seed is not None else None)
    choices = _sealable_rooms(game_map, rooms, exit_pos, sealable)
    if not choices:
        return
    site = rng.choice(choices)
    game_map.tiles[site.door] = tile_types.door_sealed
    _plate_over(game_map, site, wall_tile)
    _move_prize(game_map, site, rng)
    story = rng.choices(STORIES, weights=[s.weight for s in STORIES])[0]
    species = story.species_at(depth)
    trace, probe = _leave_clues(game_map, site, story, exit_pos, rng)
    game_map.seal = Seal(
        door=site.door,
        room=site.room,
        inside=site.inside,
        story=story.name,
        occupant=rng.choice(species) if species else None,
        gift=None if story.hostile else _pick_gift(rng, depth),
        door_clue=rng.choice([clue for clue in DOOR_CLUES if story.name in clue.fits]),
        trace=trace,
        probe=probe,
    )


def _pick_gift(rng: random.Random, depth: int) -> str:
    """The name of something that is not found *depth* jumps from home, or barely."""
    return pick_item(rng, depth + GIFT_FROM_BEYOND, [item for item in ITEMS if item.min_depth > 0]).name


def _leave_clues(
    game_map: GameMap, site: _Site, story: Story, exit_pos: Pos, rng: random.Random
) -> tuple[Trace, Probe]:
    """Mark the deck, and leave something to investigate: each rules out a different story, and never the true one."""
    ruled_out = rng.sample([s.name for s in STORIES if s is not story], 2)
    trace_form = rng.choice([form for form in TRACES if form.rules_out == ruled_out[0]])
    probe_form = rng.choice([form for form in PROBES if form.rules_out == ruled_out[1]])

    deck_id = int(tile_types.floor["tile_id"])
    tile_ids = game_map.tiles["tile_id"]
    steps, parent = bfs(
        [site.outside],
        lambda x, y: game_map.in_bounds(x, y) and int(tile_ids[x, y]) == deck_id,
        max_distance=_TRAIL_STEPS[-1],
        steps=NEIGHBOURS_8,
    )
    if trace_form.shape == "patch":
        tiles = tuple(tile for tile, away in steps.items() if away <= 1)
    else:
        farthest = min(max(steps.values()), _TRAIL_STEPS[0])
        tiles = tuple(path_to(parent, rng.choice([t for t, away in steps.items() if away >= farthest])) or ())
    for tile in tiles:
        _paint(game_map, tile, trace_form, rng)

    spot = None
    if probe_form.source != "listen":
        taken = {(e.x, e.y) for e in game_map.entities}
        spots = [
            t for t, away in steps.items() if away in _PROBE_STEPS and t not in taken and not _near_exit(*t, exit_pos)
        ]
        # Off the trail if there is room, so that each can be looked at.
        spot = rng.choice([t for t in spots if t not in tiles] or spots or [None])
        if spot is None:
            probe_form = next(f for f in PROBES if f.rules_out == probe_form.rules_out and f.source == "listen")
        else:
            char, color, name, _ = PROBE_OBJECTS[probe_form.source]
            game_map.entities.append(
                Entity(x=spot[0], y=spot[1], char=char, color=color, name=name, blocks_movement=False)
            )
    return Trace(trace_form, tiles), Probe(probe_form, spot)


def _paint(game_map: GameMap, tile: Pos, form: TraceForm, rng: random.Random) -> None:
    """Draw one of the marks of *form* on the deck at *tile*."""
    char = ord(rng.choice(form.chars))
    for layer, brightness in (("dark", 0.4), ("light", 1.0), ("lit", 0.7)):
        game_map.tiles[layer]["ch"][tile] = char
        game_map.tiles[layer]["fg"][tile] = [int(part * brightness) for part in form.color]


def _reach(game_map: GameMap, start: Pos, shut: Pos) -> dict[Pos, int]:
    """Every tile that can be walked to from *start*, opening any door but the one at *shut*."""
    standable = walkable(game_map)
    tile_ids, closed_id = game_map.tiles["tile_id"], int(tile_types.door_closed["tile_id"])

    def enterable(x: int, y: int) -> bool:
        if (x, y) == shut:
            return False
        return standable(x, y) or (game_map.in_bounds(x, y) and int(tile_ids[x, y]) == closed_id)

    reached, _ = bfs([start], enterable, steps=NEIGHBOURS_8)
    return reached


def _sealable_rooms(game_map: GameMap, rooms: list[RectRoom], exit_pos: Pos, sealable: frozenset[str]) -> list[_Site]:
    """Every way to seal a room of this place that has air, and nowhere to go but through its door."""
    tile_ids = game_map.tiles["tile_id"]
    ways_out = {int(tile_types.airlock_floor["tile_id"]), int(tile_types.hull_breach["tile_id"])}
    standable = walkable(game_map)
    occupied = {(e.x, e.y) for e in game_map.entities}
    # What an airlock or a breach opens onto, which plating over a room beside it would wall up.
    ways_into_space = [*(airlock["exterior_door"] for airlock in game_map.airlocks), *game_map.hull_breaches]
    beyond = {(x + dx, y + dy) for x, y in ways_into_space for dx, dy in CARDINALS}
    patches = _patches(game_map)
    sites: list[_Site] = []
    for x, y in np.argwhere(tile_ids == int(tile_types.door_closed["tile_id"])).tolist():
        door = (x, y)
        if door in occupied:
            continue
        beside = [(x + dx, y + dy) for dx, dy in CARDINALS if standable(x + dx, y + dy)]
        outside = _reach(game_map, exit_pos, door)
        corridor = [tile for tile in beside if tile in outside]
        room_side = [tile for tile in beside if tile not in outside]
        if not corridor or not room_side:
            continue
        inside = frozenset(_reach(game_map, room_side[0], door))
        shut_in = [r for r in rooms if any((i, j) in inside for i in _span(r.x1, r.x2) for j in _span(r.y1, r.y2))]
        if len(inside) < _MIN_TILES or len(shut_in) != 1 or shut_in[0].label not in sealable:
            continue
        if any(int(tile_ids[tile]) in ways_out for tile in inside):
            continue
        if any((i + dx, j + dy) in beyond for i, j in inside for dx, dy in NEIGHBOURS_8):
            continue
        if patches and patches <= inside:
            continue
        sites.append(_Site(door, corridor[0], shut_in[0], inside))
    return sites


def _patches(game_map: GameMap) -> set[Pos]:
    """Where something to patch the hull with is: a captive may need one before the door is opened."""
    return {
        (e.x, e.y)
        for e in game_map.entities
        if e.fighter is None and ((e.interactable or {}).get("loot") or e.item or {}).get("type") == _KEPT_OUT
    }


def _span(low: int, high: int) -> range:
    """The coordinates strictly between two walls."""
    return range(low + 1, high)


def _plate_over(game_map: GameMap, site: _Site, wall_tile: np.ndarray) -> None:
    """Cover every window and gap around the sealed room, so that nobody can look in.

    All of them, not only those onto the ship: a window can be looked into
    through another one, across open space.
    """
    transparent = game_map.tiles["transparent"]
    for x, y in sorted(site.inside):
        for tile in ((x + dx, y + dy) for dx, dy in NEIGHBOURS_8):
            if tile not in site.inside and game_map.in_bounds(*tile) and transparent[tile]:
                game_map.tiles[tile] = wall_tile


def _worth(container: Entity) -> int:
    loot = container.interactable["loot"]
    return TRADE_VALUES.get(loot["name"], 0) if loot else -1


def _move_prize(game_map: GameMap, site: _Site, rng: random.Random) -> None:
    """Swap the most valuable things in any container aboard into the containers of the sealed room."""
    holders = [e for e in game_map.entities if e.interactable and e.fighter is None]
    sealed_in = [e for e in holders if (e.x, e.y) in site.inside]
    missing = PRIZES - len(sealed_in)
    if missing > 0:
        crates = _add_crates(game_map, site, missing, rng)
        holders += crates
        sealed_in += crates
    worth_locking_up = [e for e in holders if (e.interactable["loot"] or {}).get("type") not in (None, _KEPT_OUT)]
    prizes = sorted(worth_locking_up, key=_worth, reverse=True)[:PRIZES]
    spare = [e for e in sealed_in if e not in prizes]
    for holder in (e for e in prizes if e not in sealed_in):
        if not spare:
            break
        other = spare.pop()
        holder.interactable["loot"], other.interactable["loot"] = (
            other.interactable["loot"],
            holder.interactable["loot"],
        )


def _add_crates(game_map: GameMap, site: _Site, count: int, rng: random.Random) -> list[Entity]:
    """Put up to *count* empty crates in the sealed room, clear of its door."""
    taken = {(e.x, e.y) for e in game_map.entities}
    standable = walkable(game_map)
    clear = [
        (x, y)
        for x, y in sorted(site.inside)
        if standable(x, y) and (x, y) not in taken and max(abs(x - site.door[0]), abs(y - site.door[1])) > 1
    ]
    crate = interactable_by_name("Crate")
    crates = [
        _make_interactable(x, y, crate.char, crate.color, crate.name, hazard=None, loot=None)
        for x, y in rng.sample(clear, min(count, len(clear)))
    ]
    game_map.entities += crates
    return crates
