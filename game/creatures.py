"""What creatures do beyond walking and biting: temperaments, disguises, death throes and chores.

Each behaviour reads the creature's ``ai_config`` (built from its data
definition and saved with it), so a creature is configured entirely in
``data.enemies``.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import asdict
from typing import TYPE_CHECKING

from data.colors import INTERACT_SAFE, NEUTRAL, WARNING
from data.enemies import TEMPERAMENTS, Temperament

if TYPE_CHECKING:
    from data.enemies import Community
    from data.interactables import InteractableDef
    from engine.game_state import Engine
    from game.entity import Entity
    from world.game_map import GameMap

# ai_config key holding a disguised creature's real look until it is found out.
_TRUE_FORM = "true_form"
_AMBUSH = "The {furnishing} was a {creature}!"


# ---- Who lives where ----


def community_of(location) -> Community | None:
    """The community living at *location*: always the same one for the same place.

    The Dreadnought is never a peaceful place.
    """
    from data.enemies import COMMUNITIES, DREADNOUGHT, pick_community

    if getattr(location, "is_dreadnought", False):
        return pick_community(DREADNOUGHT, location.name) or COMMUNITIES[DREADNOUGHT][0]
    record = getattr(location, "wreck", None)
    if record is not None:
        # A wreck holds only what has moved in since it was left.
        from data.enemies import community_named

        return community_named(record.community) if record.community else None
    return pick_community(location.loc_type, location.name, depth=getattr(location, "depth", 0))


def expected_danger(community: Community | None, depth: int) -> float:
    """Roughly how much there is to fight where *community* lives, *depth* jumps out: its foes' HP times power.

    How many creatures the region allows, times what the average one amounts
    to. Harmless ones count for nothing, but take up room. Swarms come in
    greater numbers than loners.
    """
    from data.regions import region_at

    residents = community.creatures(depth) if community else []
    if not residents:
        return 0.0
    foes = [c for c in residents if TEMPERAMENTS[c.temperament].attacks_on_sight]
    worth = sum(c.spawn_weight * c.hp * c.power * (sum(c.group) / 2) ** 0.5 for c in foes)
    return region_at(depth).per_place * worth / sum(c.spawn_weight for c in residents)


# Danger at which each rating begins, worst first.
_THREAT_LEVELS: tuple[tuple[float, str], ...] = ((90, "EXTREME"), (30, "HIGH"), (20, "MODERATE"), (0, "LOW"))


def threat_level(community: Community | None, depth: int) -> str:
    """The threat rating a briefing gives a place: how much of a fight to expect there."""
    danger = expected_danger(community, depth)
    return next(rating for least, rating in _THREAT_LEVELS if danger >= least)


# ---- Feuds ----


def take_sides(game_map: GameMap) -> None:
    """Set the two sides of the community that lives here against each other, if it has any."""
    community = game_map.community
    if community is None or community.sides is None:
        return
    ours, theirs = community.sides
    for creature in game_map.entities:
        if creature.ai is None:
            continue
        species = creature.ai_config["species"]
        if species in ours:
            creature.ai_config["rivals"] = list(theirs)
        elif species in theirs:
            creature.ai_config["rivals"] = list(ours)


def _take_after(young: Entity, parent: Entity) -> None:
    """Give *young* what *parent* has come by since it was built: its feud, and its ways of doing without air."""
    if parent.ai_config.get("rivals"):
        young.ai_config["rivals"] = list(parent.ai_config["rivals"])
    if parent.ai_config.get("braced"):
        young.ai_config["braced"] = True
    if is_immune(parent, "vacuum"):
        make_immune(young, "vacuum")


def rivals_in_sight(engine: Engine, creature: Entity) -> list[Entity]:
    """The living rivals *creature* can see, nearest first."""
    return _in_sight(engine, creature, _one_of(creature.ai_config.get("rivals", ())))


def prey_in_sight(engine: Engine, creature: Entity) -> list[Entity]:
    """The vermin it hunts that *creature* can see, nearest first, if it is crew aboard the player's ship."""
    if creature.ai_config.get("aboard") != "crew":
        return []
    return _in_sight(engine, creature, _one_of(creature.ai_config.get("hunts", ())))


def threats_in_sight(engine: Engine, creature: Entity) -> list[Entity]:
    """Whatever a timid *creature* can see and is afraid of: all that is awake and attacks on sight, bar its prey."""
    if not creature.ai_config.get("timid"):
        return []
    is_prey = _one_of(creature.ai_config.get("hunts", ()))
    return _in_sight(
        engine,
        creature,
        lambda other: (
            other.ai_state != "sleeping"
            and temperament_of(other).attacks_on_sight
            and not is_hidden(other)
            and not is_prey(other)
        ),
    )


def _one_of(species: Collection[str]) -> Callable[[Entity], bool]:
    return lambda creature: creature.ai_config.get("species") in species


def _in_sight(engine: Engine, creature: Entity, wanted: Callable[[Entity], bool]) -> list[Entity]:
    """The living creatures *creature* can see that are *wanted*, nearest first."""
    from game.helpers import chebyshev

    sight = creature.ai_config.get("vision_radius", 8)
    near = [
        (distance, other)
        for other in engine.game_map.entities
        if other is not creature
        and other.ai is not None
        and other.fighter is not None
        and other.fighter.hp > 0
        and not is_disguised(other)
        and wanted(other)
        and (distance := chebyshev(creature.x, creature.y, other.x, other.y)) <= sight
    ]
    if not near:
        return []
    seen = engine.game_map.fov_from(creature.x, creature.y, sight)
    return [other for _, other in sorted(near, key=lambda pair: pair[0]) if seen[other.x, other.y]]


# ---- Temperament ----


def temperament_of(creature: Entity) -> Temperament:
    """How *creature* treats the player right now (it can change when provoked)."""
    return TEMPERAMENTS[(creature.ai_config or {}).get("temperament", "hostile")]


def is_companion(creature: Entity) -> bool:
    """True for a creature that tags along with the player and is never fought by bumping."""
    return creature.ai is not None and temperament_of(creature).on_sight == "follow"


def start_hunting(engine: Engine, creature: Entity) -> None:
    """Turn on the player, wherever they are."""
    creature.ai_state = "hunting"
    creature.ai_target = (engine.player.x, engine.player.y)
    creature.ai_turns_since_seen = 0
    creature.ai_stuck_turns = 0
    creature.ai_wander_goal = None


def provoke(engine: Engine, creature: Entity) -> None:
    """React to being hurt by the player: give itself away, turn on them, or bolt."""
    if creature.ai is None or creature.fighter is None or creature.fighter.hp <= 0:
        return
    reveal(engine, creature)
    creature.ai_config["wronged"] = True  # it will not deal with the player again
    if creature.ai_config.get("sealed_in") and offers_service(creature):
        # Others are replaced between visits, but whoever was locked in here is still the same person.
        update_account(engine.game_map, creature, wronged=True)
    became = temperament_of(creature).when_hurt
    if became is not None:
        creature.ai_config["temperament"] = became
    if temperament_of(creature).attacks:
        if creature.ai_state != "fleeing":
            start_hunting(engine, creature)
    else:
        creature.ai_state = "fleeing"
        creature.ai_wander_goal = None


def alarm_defenders(engine: Engine, victim: Entity) -> None:
    """Whoever looks after *victim*'s kind and saw the player harm it turns on the player."""
    species = (victim.ai_config or {}).get("species")
    if not species:
        return
    player = engine.player
    for defender in list(engine.game_map.entities):
        if defender is victim or defender.ai is None or defender.fighter is None or defender.fighter.hp <= 0:
            continue
        if species not in defender.ai_config.get("defends", ()) or temperament_of(defender).attacks_on_sight:
            continue
        sight = defender.ai_config.get("vision_radius", 8)
        if not engine.game_map.fov_from(defender.x, defender.y, sight)[player.x, player.y]:
            continue
        engine.message_log.add_message(f"The {defender.name} shouts in alarm!", WARNING)
        provoke(engine, defender)


# ---- Services: what a creature does for a player who interacts with it ----


def offer_service(engine: Engine, creature: Entity) -> int:
    """Interact with a creature that offers something. Returns the turns it took."""
    if creature.ai_config.get("wronged"):
        engine.message_log.add_message(f"The {creature.name} won't deal with you now.", WARNING)
        return 0
    return _SERVICES[creature.ai_config["service"]](engine, creature)


def update_account(game_map: GameMap, creature: Entity, **entries: int) -> None:
    """Change how the player stands with *creature*: a medic's charges, a trader's credit, a wrong not forgotten.

    The place keeps the account, not the creature: its residents are replaced
    on every visit, and the next one to do the same job takes over the books.
    """
    creature.ai_config.update(entries)
    game_map.accounts.setdefault(creature.ai_config["species"], {}).update(entries)


def restore_accounts(game_map: GameMap, accounts: dict[str, dict[str, int]]) -> None:
    """Keep this visit's accounts in *accounts*, and give the residents what earlier visits left in them."""
    game_map.accounts = accounts
    for creature in game_map.entities:
        if creature.ai is not None:
            creature.ai_config.update(accounts.get(creature.ai_config.get("species"), {}))


def _heal(engine: Engine, medic: Entity) -> int:
    fighter = engine.player.fighter
    if fighter.hp >= fighter.max_hp:
        engine.message_log.add_message(f"The {medic.name} scans you and finds nothing to fix.", NEUTRAL)
        return 0
    if medic.ai_config.get("charges", 0) <= 0:
        engine.message_log.add_message(f"The {medic.name}'s supplies are spent.", NEUTRAL)
        return 0
    healed = min(medic.ai_config.get("service_strength", 5), fighter.max_hp - fighter.hp)
    fighter.hp += healed
    update_account(engine.game_map, medic, charges=medic.ai_config["charges"] - 1)
    engine.message_log.add_message(f"The {medic.name} patches you up. (+{healed} HP)", INTERACT_SAFE)
    return 1


def _nav_hint(engine: Engine, hermit: Entity) -> int:
    galaxy = engine.galaxy
    here = galaxy.systems[galaxy.current_system] if galaxy else None
    leads = [
        (system, loc)
        for system in (galaxy.systems.values() if galaxy else ())
        for loc in system.locations
        if loc.nav_signal
    ]
    if not leads or here is None:
        engine.message_log.add_message(f'The {hermit.name} shrugs. "Nothing left out there worth the trip."', NEUTRAL)
        return 1
    system, loc = min(leads, key=lambda lead: abs(lead[0].gx - here.gx) + abs(lead[0].gy - here.gy))
    engine.message_log.add_message(
        f'The {hermit.name} says: "There\'s a navigation unit aboard {loc.name}, in the {system.name} system."',
        INTERACT_SAFE,
    )
    return 1


def _trade(engine: Engine, trader: Entity) -> int:
    # The UI opens the trade screen once the action is done (ui.screens).
    engine.screen_request = ("trade", trader)
    return 0


def _reward(engine: Engine, captive: Entity) -> int:
    from game.seals import reward_rescuer

    return reward_rescuer(engine, captive)


_SERVICES: dict[str, Callable[[Engine, Entity], int]] = {
    "heal": _heal,
    "nav_hint": _nav_hint,
    "trade": _trade,
    "reward": _reward,
}


def offers_service(entity: Entity) -> bool:
    return entity.ai is not None and bool((entity.ai_config or {}).get("service"))


# ---- Disguise ----


def is_disguised(entity: Entity) -> bool:
    """True while a creature is passing itself off as a furnishing."""
    return bool(entity.ai_config) and _TRUE_FORM in entity.ai_config


def is_target(entity: Entity) -> bool:
    """True for a living creature the player would know to aim at."""
    return entity.fighter is not None and entity.fighter.hp > 0 and not is_disguised(entity) and not is_hidden(entity)


# ---- Darkness ----

# Light-map brightness above which a tile counts as lit.
_LIT = 0.08


def is_hidden(entity: Entity) -> bool:
    """True while a dark-dwelling creature is out of the light and out of reach."""
    return bool(entity.ai_config) and bool(entity.ai_config.get("hidden"))


def update_concealment(engine: Engine, creature: Entity) -> None:
    """A dark-dweller is seen only when its tile is lit, or when it is right beside the player."""
    if not creature.ai_config.get("unseen_in_dark"):
        return
    from game.helpers import chebyshev

    game_map = engine.game_map
    lit = game_map.fully_lit or float(game_map.get_light_map()[creature.x, creature.y].max()) > _LIT
    close = chebyshev(creature.x, creature.y, engine.player.x, engine.player.y) <= 1
    creature.ai_config["hidden"] = not (lit or close)


# ---- Brood, detonation, splitting ----


def _free_tile_beside(engine: Engine, x: int, y: int) -> tuple[int, int] | None:
    game_map = engine.game_map
    for nx, ny in _neighbours(x, y):
        if game_map.is_walkable(nx, ny) and not game_map.get_blocking_entity(nx, ny):
            return nx, ny
    return None


def _count_species(engine: Engine, species: str) -> int:
    return sum(
        1
        for e in engine.game_map.entities
        if e.ai is not None and e.fighter and e.fighter.hp > 0 and e.ai_config.get("species") == species
    )


def tend_brood(engine: Engine, mother: Entity) -> None:
    """While awake, a mother births one of her young every few turns, up to her brood's size."""
    brood = mother.ai_config.get("spawns")
    if not brood or mother.ai_state != "hunting":
        return
    timer = mother.ai_config.get("brood_timer", 0) + 1
    mother.ai_config["brood_timer"] = timer
    if timer % brood["every"] or _count_species(engine, brood["species"]) >= brood["max"]:
        return
    spot = _free_tile_beside(engine, mother.x, mother.y)
    if spot is None:
        return
    from data.enemies import enemy_by_name
    from game.factories import build_enemy

    young = build_enemy(enemy_by_name(brood["species"]), *spot, engine.rng(f"brood:{mother.x},{mother.y}"))
    _take_after(young, mother)
    engine.game_map.entities.append(young)
    engine.game_map.invalidate_entity_index()
    start_hunting(engine, young)
    announce(engine, *spot, f"The {mother.name} births a {young.name}!")


def detonate(engine: Engine, creature: Entity) -> None:
    """Blow the creature up where it stands, taking everything beside it along."""
    from game.death import die

    die(engine, creature)


def split(engine: Engine, creature: Entity) -> None:
    """A wounded splitter divides its remaining strength with a new copy of itself beside it."""
    if not creature.ai_config.get("splits") or creature.fighter.hp < 2:
        return
    from data.enemies import enemy_by_name
    from game.factories import build_enemy

    defn = enemy_by_name(creature.ai_config["species"])
    if defn.max_per_place is not None and _count_species(engine, defn.name) >= defn.max_per_place:
        return
    spot = _free_tile_beside(engine, creature.x, creature.y)
    if spot is None:
        return
    offspring = build_enemy(defn, *spot, engine.rng(f"split:{creature.x},{creature.y}"))
    offspring.inventory = []
    _take_after(offspring, creature)
    if creature.ai_config.get("sealed_in"):
        offspring.ai_config["sealed_in"] = True  # it is the occupant as much as the other half
    shed = creature.fighter.hp // 2
    creature.fighter.hp -= shed
    creature.fighter.max_hp = creature.fighter.hp
    offspring.fighter.hp = offspring.fighter.max_hp = shed
    engine.game_map.entities.append(offspring)
    engine.game_map.invalidate_entity_index()
    start_hunting(engine, offspring)
    engine.message_log.add_message(f"The {creature.name} splits in two!", WARNING)


def disguise_as(creature: Entity, furnishing: InteractableDef) -> None:
    """Make *creature* look, read and search like *furnishing* until it is revealed."""
    creature.ai_config[_TRUE_FORM] = {
        "char": creature.char,
        "color": list(creature.color),
        "name": creature.name,
    }
    creature.char = furnishing.char
    creature.color = furnishing.color
    creature.name = furnishing.name
    creature.interactable = {"kind": furnishing.name.lower(), "hazard": None, "loot": None}


def reveal(engine: Engine, creature: Entity, template: str = _AMBUSH) -> None:
    """Drop a creature's disguise and say so (*template* gets ``furnishing`` and ``creature``)."""
    if not is_disguised(creature):
        return
    furnishing = creature.name
    true_form = creature.ai_config.pop(_TRUE_FORM)
    creature.char = true_form["char"]
    creature.color = tuple(true_form["color"])
    creature.name = true_form["name"]
    creature.interactable = None
    engine.message_log.add_message(template.format(furnishing=furnishing, creature=creature.name), WARNING)


def spring_ambush(engine: Engine, creature: Entity) -> None:
    """A disguised creature is touched or approached: it throws off its shell and strikes."""
    from game.actions import MeleeAction

    reveal(engine, creature)
    start_hunting(engine, creature)
    if engine.player.fighter and engine.player.fighter.hp > 0:
        MeleeAction(engine.player).perform(engine, creature)
    creature.ai_energy = 0


# ---- Death throes ----


def release_death_effect(engine: Engine, creature: Entity) -> None:
    """Let a dying creature's death effect hit everything standing next to it."""
    effect = (creature.ai_config or {}).get("death_effect")
    if not effect:
        return
    from data.hazards import HAZARD_BY_TYPE
    from game.actions import _apply_damage_and_death
    from game.hazards import trigger_hazard
    from game.helpers import chebyshev

    hazard = asdict(HAZARD_BY_TYPE[effect["hazard"]])
    engine.message_log.add_message(effect["message"].format(name=creature.name), WARNING)
    for other in list(engine.game_map.entities):
        if other is creature or other.fighter is None or other.fighter.hp <= 0:
            continue
        if chebyshev(creature.x, creature.y, other.x, other.y) > 1:
            continue
        if other is engine.player:
            trigger_hazard(engine, hazard, creature.name)
        elif hazard["type"] not in (other.ai_config or {}).get("hazard_immunities", ()):
            _apply_damage_and_death(engine, creature, other, hazard["damage"])


def is_immune(creature: Entity, hazard_type: str) -> bool:
    """True if *creature* shrugs off *hazard_type* (machines never need air)."""
    if hazard_type == "vacuum" and not creature.organic:
        return True
    return hazard_type in (creature.ai_config or {}).get("hazard_immunities", ())


def make_immune(creature: Entity, hazard_type: str) -> None:
    """Let *creature* shrug off *hazard_type* from now on."""
    if not is_immune(creature, hazard_type):
        immunities = creature.ai_config.get("hazard_immunities", ())
        creature.ai_config["hazard_immunities"] = [*immunities, hazard_type]


def acclimatise(game_map: GameMap) -> None:
    """Equip every creature living where there is no air to do without it.

    Much of a wreck or an asteroid is open to space, and whoever lives there
    has a suit or the biology for it. Creatures in pressurised rooms get
    nothing: venting those still kills them.
    """
    airless = game_map.airless_tiles()
    for creature in game_map.entities:
        if creature.ai is not None and airless[creature.x, creature.y]:
            make_immune(creature, "vacuum")


# ---- Chores ----


def perform_chores(engine: Engine, creature: Entity) -> bool:
    """Do the first chore within reach. Returns True if the creature spent its turn on one."""
    return any(_CHORES[chore](engine, creature) for chore in (creature.ai_config or {}).get("chores", ()))


def _neighbours(x: int, y: int) -> list[tuple[int, int]]:
    return [(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (dx, dy) != (0, 0)]


def announce(engine: Engine, x: int, y: int, text: str) -> None:
    """Log what happens at (x, y), if the player can see it."""
    if engine.game_map.visible[x, y]:
        engine.message_log.add_message(text, NEUTRAL)


def _hull_tile_beside(engine: Engine, x: int, y: int):
    """The wall a breach should be patched with: whatever hull surrounds it."""
    from world import tile_types
    from world.dungeon_gen import player_ship_hull_tile

    game_map = engine.game_map
    unusable = {int(tile_types.space["tile_id"]), int(tile_types.hull_breach["tile_id"])}
    for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
        if not game_map.in_bounds(nx, ny) or game_map.tiles["walkable"][nx, ny]:
            continue
        if int(game_map.tiles["tile_id"][nx, ny]) not in unusable:
            return game_map.tiles[nx, ny].copy()
    return player_ship_hull_tile()


def _seal_breaches(engine: Engine, creature: Entity) -> bool:
    game_map = engine.game_map
    # A breach with anyone or anything in it is passed over: the weld would seal them into the hull.
    occupied = {(e.x, e.y) for e in game_map.entities}
    reach = set(_neighbours(creature.x, creature.y)) - occupied
    breach = next((b for b in game_map.hull_breaches if b in reach), None)
    if breach is None:
        return False
    game_map.seal_hull_breach(*breach, _hull_tile_beside(engine, *breach))
    announce(engine, *breach, f"The {creature.name} welds a hull breach shut.")
    return True


def _creatures_beside(game_map: GameMap, x: int, y: int) -> list[Entity]:
    beside = set(_neighbours(x, y))
    return [e for e in game_map.entities if e.ai is not None and (e.x, e.y) in beside]


def _close_doors(engine: Engine, creature: Entity) -> bool:
    """Close an open door within reach, unless it or someone else beside the door is on their way through."""
    from world import tile_types

    game_map = engine.game_map
    open_id = int(tile_types.door_open["tile_id"])
    for x, y in _neighbours(creature.x, creature.y):
        if not game_map.in_bounds(x, y) or int(game_map.tiles["tile_id"][x, y]) != open_id:
            continue
        if game_map.get_blocking_entity(x, y) or game_map.get_non_blocking_entity_at(x, y):
            continue
        if any((x, y) in e.ai.planned_route(e, engine) for e in _creatures_beside(game_map, x, y)):
            continue
        game_map.tiles[x, y] = tile_types.door_closed
        game_map.invalidate_hazards()
        game_map.clear_fov_cache()
        announce(engine, x, y, f"The {creature.name} closes a door.")
        return True
    return False


def _worth_scavenging(thing: Entity) -> bool:
    """True for a loose item or a furnishing a scavenger may empty: never one the player's run depends on."""
    from game.helpers import holds_mission_item, is_mission_item

    if thing.fighter is not None:
        return False
    if thing.item is not None:
        return not is_mission_item(thing)
    return thing.interactable is not None and not holds_mission_item(thing)


def _scavenge(engine: Engine, creature: Entity) -> bool:
    """Pick up a loose item, or empty a container, within reach."""
    game_map = engine.game_map
    reach = {(creature.x, creature.y), *_neighbours(creature.x, creature.y)}
    for thing in list(game_map.entities):
        if (thing.x, thing.y) not in reach or not _worth_scavenging(thing):
            continue
        if thing.item is not None and creature.can_carry():
            game_map.entities.remove(thing)
            creature.inventory.append(thing)
            announce(engine, thing.x, thing.y, f"The {creature.name} pockets the {thing.name}.")
            return True
        if thing.interactable:
            from game.factories import build_item_entity

            loot = thing.interactable.get("loot")
            if loot and not creature.can_carry():
                continue
            if loot:
                creature.inventory.append(build_item_entity(loot))
            game_map.entities.remove(thing)
            announce(engine, thing.x, thing.y, f"The {creature.name} empties the {thing.name}.")
            return True
    return False


def scavenging_targets(engine: Engine, creature: Entity) -> list[tuple[int, int]]:
    """Where a scavenger would like to be: on every loose item and container it can reach."""
    if "scavenge" not in creature.ai_config.get("chores", ()):
        return []
    return [(e.x, e.y) for e in engine.game_map.entities if _worth_scavenging(e)]


_CHORES: dict[str, Callable[[Engine, Entity], bool]] = {
    "seal_breaches": _seal_breaches,
    "close_doors": _close_doors,
    "scavenge": _scavenge,
}
