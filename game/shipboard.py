"""Life aboard the player's ship, and life that moves into the places they leave behind.

Vermin can stow away in the cargo when the player leaves a mission, and get
up to mischief between jumps (see each creature's ``stowaway``). A friendly
companion at the player's heels may come aboard as crew and hunt them. Wrecks
left alone are settled, in time, by one of the wreck communities.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

from data.colors import INTERACT_SAFE, NEUTRAL, WARNING

if TYPE_CHECKING:
    from engine.game_state import Engine
    from game.entity import Entity
    from world.game_map import GameMap

# How close a companion must be when the player leaves to follow them aboard.
_FOLLOW_ABOARD = 2
# Chance per jump that an unsettled wreck gets settlers.
WRECK_SETTLE_CHANCE = 0.3
# Cargo vermin will eat: supplies, never mission items.
_EDIBLE = frozenset({"heal", "o2"})


def _living(game_map: GameMap) -> list[Entity]:
    return [e for e in game_map.entities if e.ai is not None and e.fighter and e.fighter.hp > 0]


# ---- Leaving a mission ----


def next_stowaway(game_map: GameMap, rng: Any) -> str | None:
    """The species of whichever of the vermin left alive here slips aboard if the player leaves now: one at most."""
    for creature in _living(game_map):
        stowaway = creature.ai_config.get("stowaway")
        if stowaway and rng.random() < stowaway["chance"]:
            return creature.ai_config["species"]
    return None


def take_on_stowaway(engine: Engine, species: str | None) -> None:
    """Let one of *species*, if any, into the cargo hold."""
    if engine.ship is None or species is None:
        return
    engine.ship.stowaways.append(species)
    engine.message_log.add_message("Something scrabbles into the cargo hold behind you.", WARNING)


def companions_at_heel(engine: Engine, game_map: GameMap | None) -> list[Entity]:
    """Friendly companions close enough to follow the player aboard, as many of each kind as the ship has room for."""
    from game.creatures import temperament_of
    from game.helpers import chebyshev

    if engine.ship is None or engine.player is None or game_map is None:
        return []
    player = engine.player
    aboard = Counter([*engine.ship.crew, *at_large(game_map, "crew")])
    companions = []
    for creature in _living(game_map):
        cfg = creature.ai_config
        if cfg.get("aboard") or cfg.get("wronged") or temperament_of(creature).on_sight != "follow":
            continue
        if chebyshev(creature.x, creature.y, player.x, player.y) > _FOLLOW_ABOARD:
            continue
        if aboard[cfg["species"]] >= cfg.get("crew_limit", 0):
            continue
        aboard[cfg["species"]] += 1
        companions.append(creature)
    return companions


def adopt_companions(engine: Engine, game_map: GameMap) -> None:
    """Friendly companions at the player's heels follow them aboard, while there is room for their kind."""
    for creature in companions_at_heel(engine, game_map):
        engine.ship.crew.append(creature.ai_config["species"])
        game_map.entities.remove(creature)
        game_map.invalidate_entity_index()
        engine.message_log.add_message(
            f"The {creature.name} follows you aboard. It has decided you are its crew.", INTERACT_SAFE
        )


# ---- Between jumps ----


def life_between_jumps(engine: Engine, rng: Any) -> int:
    """Crew hunt stowaways, then the rest get up to mischief. Returns the hull damage done."""
    from data.enemies import enemy_by_name

    ship = engine.ship
    if ship is None or not ship.stowaways:
        return 0
    for hunter in ship.crew:
        prey = next((s for s in ship.stowaways if s in enemy_by_name(hunter).hunts), None)
        if prey is not None:
            ship.stowaways.remove(prey)
            engine.message_log.add_message(f"Your {hunter} catches a {prey} in the cargo hold.", INTERACT_SAFE)
    hull_damage = 0
    for species in ship.stowaways:
        mischief = enemy_by_name(species).stowaway.mischief
        if mischief == "chew_hull":
            hull_damage += 1
        elif mischief == "eat_cargo":
            _eat_supplies(engine, species, rng)
    return hull_damage


def _eat_supplies(engine: Engine, species: str, rng: Any) -> None:
    food = [item for item in engine.ship.cargo if item.item and item.item.get("type") in _EDIBLE]
    if not food:
        return
    meal = rng.choice(food)
    engine.ship.cargo.remove(meal)
    engine.message_log.add_message(f"{species}s have been at the stores: a {meal.name} is gone.", WARNING)


# ---- Aboard ----


def welcome_aboard(engine: Engine, game_map: GameMap) -> None:
    """Put stowaways in the cargo hold and the crew at the player's side as they come aboard.

    Whoever is put on the map comes off the ship's lists until settle_ship_life
    puts the survivors back, so one that dies aboard stays dead. The crew know
    how to live in a holed ship, as they do between jumps; stowaways don't.
    """
    from game.creatures import make_immune, start_hunting

    ship = engine.ship
    if ship is None:
        return
    rng = engine.rng("welcome_aboard")
    hold = next((r for r in (ship.rooms or []) if r.label == "cargo"), None)
    out, ship.stowaways = _bring_out(ship.stowaways, "stowaway", game_map, hold.center if hold else ship.exit_pos, rng)
    if engine.player is not None:
        for creature in out:
            start_hunting(engine, creature)
    anchor = (engine.player.x, engine.player.y) if engine.player else ship.exit_pos
    crew, ship.crew = _bring_out(ship.crew, "crew", game_map, anchor, rng)
    for creature in crew:
        make_immune(creature, "vacuum")
    game_map.invalidate_entity_index()


def _bring_out(
    roster: list[str], role: str, game_map: GameMap, near: tuple[int, int] | None, rng: Any
) -> tuple[list[Entity], list[str]]:
    """Put each of *roster* on the map by *near*. Returns those now out, and the species there was no room for."""
    from data.enemies import enemy_by_name
    from game.factories import build_enemy

    out, no_room = [], []
    for species in roster:
        spot = _free_spot(game_map, near, rng)
        if spot is None:
            no_room.append(species)
            continue
        creature = build_enemy(enemy_by_name(species), *spot, rng)
        creature.ai_config["aboard"] = role
        game_map.entities.append(creature)
        out.append(creature)
    return out, no_room


def at_large(game_map: GameMap | None, role: str) -> list[str]:
    """Species of the ship's own "stowaway"s or "crew" out and alive on *game_map*."""
    if game_map is None:
        return []
    return [e.ai_config["species"] for e in _living(game_map) if e.ai_config.get("aboard") == role]


def settle_ship_life(engine: Engine, game_map: GameMap) -> None:
    """As the player leaves the ship, surviving stowaways go back into hiding and surviving crew to their posts."""
    if engine.ship is None:
        return
    engine.ship.stowaways.extend(at_large(game_map, "stowaway"))
    engine.ship.crew.extend(at_large(game_map, "crew"))
    for creature in [e for e in game_map.entities if e.ai is not None and e.ai_config.get("aboard")]:
        game_map.entities.remove(creature)
    game_map.invalidate_entity_index()


def _free_spot(game_map: GameMap, near: tuple[int, int] | None, rng: Any) -> tuple[int, int] | None:
    """A free floor tile as close to *near* as can be found."""
    if near is None:
        return None
    nx, ny = near
    for radius in range(1, 6):
        ring = [
            (nx + dx, ny + dy)
            for dx in range(-radius, radius + 1)
            for dy in range(-radius, radius + 1)
            if max(abs(dx), abs(dy)) == radius
        ]
        rng.shuffle(ring)
        for x, y in ring:
            if game_map.is_walkable(x, y) and not game_map.get_blocking_entity(x, y):
                return x, y
    return None


# ---- Wrecks ----


def colonise_wrecks(galaxy: Any, rng: Any, chance: float = WRECK_SETTLE_CHANCE) -> None:
    """Each unsettled wreck in the galaxy may be moved into by one of the wreck communities."""
    from data.enemies import pick_community
    from data.names import WRECK_LOC_TYPE

    for system in galaxy.systems.values():
        for location in system.locations:
            record = getattr(location, "wreck", None)
            if record is None or record.community or rng.random() >= chance:
                continue
            record.community = pick_community(WRECK_LOC_TYPE, rng).name


def report_settlement(engine: Engine, location: Any) -> None:
    """Note in the log that a wreck the player is entering has been settled."""
    record = getattr(location, "wreck", None)
    if record is not None and record.community:
        engine.message_log.add_message(f"Something has moved into {location.name}.", NEUTRAL)
