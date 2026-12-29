"""Serialization helpers: engine ↔ JSON dict for between-mission save state."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.game_state import Engine

# Goes up whenever saves already written would load wrongly: a change to what is
# saved, or to how places are generated (saves rebuild them from the seed).
SAVE_VERSION = 19


class OutdatedSaveError(Exception):
    """The save was written by another version of the game."""


# ── Entity ────────────────────────────────────────────────────────────────────


def _entity_to_dict(entity) -> dict:
    d: dict = {
        "name": entity.name,
        "char": entity.char,
        "color": list(entity.color),
        "item": entity.item,
        "blocks_movement": entity.blocks_movement,
        "x": entity.x,
        "y": entity.y,
        "organic": entity.organic,
        "max_inventory": entity.max_inventory,
        "interactable": entity.interactable,
        # Drifting / decompression
        "drifting": entity.drifting,
        "drift_direction": list(entity.drift_direction),
        "decompression_moves": entity.decompression_moves,
        "decompression_direction": list(entity.decompression_direction),
        "move_cooldown": entity.move_cooldown,
    }
    if entity.gore_color is not None:
        d["gore_color"] = list(entity.gore_color)
    if entity.fighter:
        f = entity.fighter
        d["fighter"] = {
            "hp": f.hp,
            "max_hp": f.max_hp,
            "defense": f.defense,
            "power": f.power,
            "base_power": f.base_power,
        }
    if entity.ai is not None:
        d["has_ai"] = True
        d["ai_config"] = entity.ai_config
        d["ai_state"] = entity.ai_state
        d["ai_target"] = list(entity.ai_target) if entity.ai_target is not None else None
        d["ai_wander_goal"] = list(entity.ai_wander_goal) if entity.ai_wander_goal is not None else None
        d["ai_turns_since_seen"] = entity.ai_turns_since_seen
        d["ai_stuck_turns"] = entity.ai_stuck_turns
        d["ai_energy"] = entity.ai_energy

    # Inventory + loadout + stolen_loot - indices preserve in-graph identity.
    inv = entity.inventory
    d["inventory"] = [_entity_to_dict(child) for child in inv]
    if entity.loadout is not None:
        slot1_idx = inv.index(entity.loadout.slot1) if entity.loadout.slot1 in inv else None
        slot2_idx = inv.index(entity.loadout.slot2) if entity.loadout.slot2 in inv else None
        d["loadout"] = {"slot1_idx": slot1_idx, "slot2_idx": slot2_idx}
    if entity.stolen_loot:
        d["stolen_loot_idxs"] = [inv.index(it) for it in entity.stolen_loot if it in inv]
    return d


def _entity_from_dict(d: dict):
    from game.entity import Entity, Fighter

    fighter = None
    if "fighter" in d:
        f = d["fighter"]
        fighter = Fighter(f["hp"], f["max_hp"], f["defense"], f["power"])
        fighter.base_power = f["base_power"]

    gore_color = tuple(d["gore_color"]) if d.get("gore_color") is not None else None

    entity = Entity(
        x=d["x"],
        y=d["y"],
        char=d["char"],
        color=tuple(d["color"]),
        name=d["name"],
        item=d["item"],
        fighter=fighter,
        blocks_movement=d["blocks_movement"],
        organic=d["organic"],
        gore_color=gore_color,
        max_inventory=d["max_inventory"],
    )
    entity.interactable = d["interactable"]
    entity.drifting = d["drifting"]
    entity.drift_direction = tuple(d["drift_direction"])
    entity.decompression_moves = d["decompression_moves"]
    entity.decompression_direction = tuple(d["decompression_direction"])
    entity.move_cooldown = d["move_cooldown"]

    if d.get("has_ai"):
        from game.ai import CreatureAI

        entity.ai = CreatureAI()
        entity.ai_config = d["ai_config"]
        entity.ai_state = d["ai_state"]
        target = d["ai_target"]
        entity.ai_target = tuple(target) if target is not None else None
        wander = d["ai_wander_goal"]
        entity.ai_wander_goal = tuple(wander) if wander is not None else None
        entity.ai_turns_since_seen = d["ai_turns_since_seen"]
        entity.ai_stuck_turns = d["ai_stuck_turns"]
        entity.ai_energy = d["ai_energy"]

    entity.inventory = [_entity_from_dict(child) for child in d["inventory"]]

    lo_data = d.get("loadout")
    if lo_data is not None:
        from game.loadout import Loadout

        lo = Loadout()
        s1 = lo_data["slot1_idx"]
        s2 = lo_data["slot2_idx"]
        if s1 is not None and 0 <= s1 < len(entity.inventory):
            lo.slot1 = entity.inventory[s1]
        if s2 is not None and 0 <= s2 < len(entity.inventory):
            lo.slot2 = entity.inventory[s2]
        entity.loadout = lo

    stolen_idxs = d.get("stolen_loot_idxs", [])
    entity.stolen_loot = [entity.inventory[i] for i in stolen_idxs if 0 <= i < len(entity.inventory)]

    return entity


# ── Ship ──────────────────────────────────────────────────────────────────────


def _ship_to_dict(ship, floor_items: list | None = None, companions: list | None = None) -> dict | None:
    """Serialize *ship*, with *floor_items* as cargo and *companions* as crew, without touching the live ship."""
    if ship is None:
        return None
    from game.helpers import scanned_entity_indices
    from game.shipboard import at_large

    return {
        "fuel": ship.fuel,
        "max_fuel": ship.max_fuel,
        "hull": ship.hull,
        "max_hull": ship.max_hull,
        "scanner_quality": ship.scanner_quality,
        "nav_units": ship.nav_units,
        "suits": list(ship.suits),
        "cargo": [_entity_to_dict(e) for e in [*ship.cargo, *(floor_items or [])]],
        # The interior is regenerated from the galaxy seed on load; this is
        # what keeps searched lockers from refilling.
        "consumed_furnishings": ship.consumed_furnishing_indices(),
        "scanned_furnishings": scanned_entity_indices(ship.furnishings),
        # ...and what keeps the holes in the hull where they were.
        "hull_breaches": [list(pos) for pos in ship.hull_breach_positions()],
        # Those out in the hold while the player is aboard go back into hiding.
        "stowaways": [*ship.stowaways, *at_large(ship.game_map, "stowaway")],
        "crew": [*ship.crew, *at_large(ship.game_map, "crew"), *(c.ai_config["species"] for c in companions or ())],
    }


def _ship_from_dict(d: dict | None):
    if d is None:
        return None
    from game.ship import Ship

    ship = Ship(
        fuel=d["fuel"],
        max_fuel=d["max_fuel"],
        scanner_quality=d["scanner_quality"],
        hull=d["hull"],
        max_hull=d["max_hull"],
    )
    ship.nav_units = d["nav_units"]
    ship.cargo = [_entity_from_dict(e) for e in d["cargo"]]
    ship.stowaways = list(d["stowaways"])
    ship.crew = list(d["crew"])
    ship.suits = list(d["suits"])
    return ship


# ── Interdiction ──────────────────────────────────────────────────────────────


def _interdiction_to_dict(interdiction) -> dict | None:
    """Serialize an Interdiction.

    The composite map is NOT serialized - it's deterministically rebuilt
    from ``pirate_ship_seed`` + the saved airlock interior positions when
    the player next enters the ship, then ``tile_changes`` are replayed on
    top. Only living pirates are saved; the dead stay dead.
    """
    if interdiction is None:
        return None
    alive_pirates = [p for p in interdiction.pirate_entities if p.fighter is not None and p.fighter.hp > 0]
    return {
        "started": interdiction.started,
        "resolved": interdiction.resolved,
        "docked": interdiction.composite_map is not None,
        "pirate_ship_seed": interdiction.pirate_ship_seed,
        "player_offset": list(interdiction.player_offset) if interdiction.player_offset else None,
        "pirate_offset": list(interdiction.pirate_offset) if interdiction.pirate_offset else None,
        "player_airlock_interior": (
            list(interdiction.player_airlock_interior) if interdiction.player_airlock_interior else None
        ),
        "pirate_airlock_interior": (
            list(interdiction.pirate_airlock_interior) if interdiction.pirate_airlock_interior else None
        ),
        "attach_direction": (list(interdiction.attach_direction) if interdiction.attach_direction else None),
        "pirate_entities": [_entity_to_dict(p) for p in alive_pirates],
        "tile_changes": [list(change) for change in interdiction.tile_changes()],
        "consumed_overlay": interdiction.consumed_overlay_indices(),
        "scanned_overlay": interdiction.scanned_overlay_indices(),
    }


def _interdiction_from_dict(d: dict | None):
    if d is None:
        return None
    from game.interdiction import Interdiction

    interdiction = Interdiction(
        started=d["started"],
        resolved=d["resolved"],
    )
    interdiction.pirate_ship_seed = d["pirate_ship_seed"]
    interdiction.player_offset = tuple(d["player_offset"]) if d["player_offset"] else None
    interdiction.pirate_offset = tuple(d["pirate_offset"]) if d["pirate_offset"] else None
    interdiction.player_airlock_interior = tuple(d["player_airlock_interior"]) if d["player_airlock_interior"] else None
    interdiction.pirate_airlock_interior = tuple(d["pirate_airlock_interior"]) if d["pirate_airlock_interior"] else None
    interdiction.attach_direction = tuple(d["attach_direction"]) if d["attach_direction"] else None
    interdiction.pirate_entities = [_entity_from_dict(p) for p in d["pirate_entities"]]
    interdiction.saved_tile_changes = [tuple(change) for change in d["tile_changes"]]
    interdiction.saved_consumed_overlay = list(d["consumed_overlay"])
    interdiction.saved_scanned_overlay = list(d["scanned_overlay"])
    interdiction.saved_docked = d["docked"]
    return interdiction


# ── Galaxy ────────────────────────────────────────────────────────────────────


def _wreck_to_dict(wreck) -> dict | None:
    """Serialize a pirate wreck's record: its seed and the player's changes to it."""
    if wreck is None:
        return None
    return {
        "ship_seed": wreck.ship_seed,
        "tile_changes": [list(change) for change in wreck.tile_changes],
        "consumed_furnishings": list(wreck.consumed_furnishings),
        "scanned_furnishings": list(wreck.scanned_furnishings),
        "community": wreck.community,
    }


def _wreck_from_dict(d: dict | None):
    if d is None:
        return None
    from game.wreck import WreckRecord

    return WreckRecord(
        ship_seed=d["ship_seed"],
        tile_changes=[tuple(change) for change in d["tile_changes"]],
        consumed_furnishings=list(d["consumed_furnishings"]),
        scanned_furnishings=list(d["scanned_furnishings"]),
        community=d["community"],
    )


def _galaxy_to_dict(galaxy) -> dict | None:
    if galaxy is None:
        return None
    systems = {}
    for name, sys in galaxy.systems.items():
        systems[name] = {
            "gx": sys.gx,
            "gy": sys.gy,
            "depth": sys.depth,
            "star_type": sys.star_type,
            "connections": sys.connections,
            "locations": [
                {
                    "name": loc.name,
                    "loc_type": loc.loc_type,
                    "environment": loc.environment,
                    "visited": loc.visited,
                    "scanned": loc.scanned,
                    "has_nav_unit": loc.has_nav_unit,
                    "nav_signal": loc.nav_signal,
                    "is_dreadnought": loc.is_dreadnought,
                    "tile_changes": [list(change) for change in loc.tile_changes],
                    "consumed_entities": list(loc.consumed_entities),
                    "scanned_entities": list(loc.scanned_entities),
                    "seal_findings": list(loc.seal_findings),
                    "seal_settled": loc.seal_settled,
                    "left_items": [_entity_to_dict(item) for item in loc.left_items],
                    "accounts": {species: dict(account) for species, account in loc.accounts.items()},
                    "system_name": loc.system_name,
                    "wreck": _wreck_to_dict(loc.wreck),
                }
                for loc in sys.locations
            ],
            "interdiction": _interdiction_to_dict(sys.interdiction),
        }

    return {
        "seed": galaxy.seed,
        "home_system": galaxy.home_system,
        "current_system": galaxy.current_system,
        "dreadnought_system": galaxy.dreadnought_system,
        "jumps": getattr(galaxy, "jumps", 0),
        "generated_frontiers": list(galaxy._generated_frontiers),
        "unexplored_frontier": list(galaxy._unexplored_frontier),
        "nav_unit_rings": {str(k): v for k, v in galaxy._nav_unit_rings.items()},
        "systems": systems,
    }


def _galaxy_from_dict(d: dict | None):
    if d is None:
        return None
    from world.galaxy import DREADNOUGHT_LOCATION_NAME, DREADNOUGHT_SYSTEM_NAME, Galaxy, Location, StarSystem

    galaxy = Galaxy.__new__(Galaxy)
    galaxy.seed = d["seed"]
    galaxy.systems = {}
    galaxy._used_names: set[str] = {DREADNOUGHT_SYSTEM_NAME, DREADNOUGHT_LOCATION_NAME}
    galaxy._occupied_positions: dict = {}
    galaxy._generated_frontiers: set[str] = set(d["generated_frontiers"])
    galaxy._unexplored_frontier: set[str] = set(d["unexplored_frontier"])
    galaxy._nav_unit_rings: dict[int, str] = {int(k): v for k, v in d["nav_unit_rings"].items()}
    galaxy.dreadnought_system = d["dreadnought_system"]
    galaxy.jumps = d["jumps"]

    # Lazy data tables (populated on first use by methods that need generation)
    from data.names import LOCATION_TYPES, LOCATION_WORDS, SYSTEM_WORDS

    galaxy._sw = SYSTEM_WORDS
    galaxy._loc_types = LOCATION_TYPES
    galaxy._loc_words = LOCATION_WORDS

    for name, sys_data in d["systems"].items():
        locations = []
        for loc_data in sys_data["locations"]:
            loc = Location(
                name=loc_data["name"],
                loc_type=loc_data["loc_type"],
                environment=loc_data["environment"] or None,
                system_name=loc_data["system_name"],
                depth=sys_data["depth"],
            )
            loc.visited = loc_data["visited"]
            loc.scanned = loc_data["scanned"]
            loc.has_nav_unit = loc_data["has_nav_unit"]
            loc.nav_signal = loc_data["nav_signal"]
            loc.is_dreadnought = loc_data["is_dreadnought"]
            loc.wreck = _wreck_from_dict(loc_data["wreck"])
            loc.tile_changes = [tuple(change) for change in loc_data["tile_changes"]]
            loc.consumed_entities = list(loc_data["consumed_entities"])
            loc.scanned_entities = list(loc_data["scanned_entities"])
            loc.seal_findings = list(loc_data["seal_findings"])
            loc.seal_settled = loc_data["seal_settled"]
            loc.left_items = [_entity_from_dict(item) for item in loc_data["left_items"]]
            loc.accounts = {species: dict(account) for species, account in loc_data["accounts"].items()}
            locations.append(loc)
            galaxy._used_names.add(loc_data["name"])

        system = StarSystem(
            name=name,
            locations=locations,
            depth=sys_data["depth"],
            star_type=sys_data["star_type"],
            gx=sys_data["gx"],
            gy=sys_data["gy"],
        )
        system.connections = sys_data["connections"]
        system.interdiction = _interdiction_from_dict(sys_data["interdiction"])
        galaxy.systems[name] = system
        galaxy._occupied_positions[(sys_data["gx"], sys_data["gy"])] = name
        galaxy._used_names.add(name)

    galaxy.home_system = d["home_system"]
    galaxy.current_system = d["current_system"]

    return galaxy


# ── saved_player ─────────────────────────────────────────────────────────────


def _saved_player_to_dict(sp: dict | None) -> dict | None:
    if sp is None:
        return None

    inventory: list = sp.get("inventory", [])
    loadout = sp.get("loadout")

    slot1_idx: int | None = None
    slot2_idx: int | None = None
    if loadout is not None:
        if loadout.slot1 is not None:
            try:
                slot1_idx = inventory.index(loadout.slot1)
            except ValueError:
                pass
        if loadout.slot2 is not None:
            try:
                slot2_idx = inventory.index(loadout.slot2)
            except ValueError:
                pass

    return {
        "hp": sp["hp"],
        "max_hp": sp["max_hp"],
        "defense": sp["defense"],
        "power": sp["power"],
        "base_power": sp["base_power"],
        "inventory": [_entity_to_dict(e) for e in inventory],
        "loadout": {"slot1_idx": slot1_idx, "slot2_idx": slot2_idx},
    }


def _saved_player_from_dict(d: dict | None) -> dict | None:
    if d is None:
        return None

    from game.loadout import Loadout

    inventory = [_entity_from_dict(e) for e in d["inventory"]]

    slot1_idx = d["loadout"]["slot1_idx"]
    slot2_idx = d["loadout"]["slot2_idx"]

    lo = Loadout()
    if slot1_idx is not None and slot1_idx < len(inventory):
        lo.slot1 = inventory[slot1_idx]
    if slot2_idx is not None and slot2_idx < len(inventory):
        lo.slot2 = inventory[slot2_idx]

    return {
        "hp": d["hp"],
        "max_hp": d["max_hp"],
        "defense": d["defense"],
        "power": d["power"],
        "base_power": d["base_power"],
        "inventory": inventory,
        "loadout": lo,
    }


# ── Suit ──────────────────────────────────────────────────────────────────────


def _suit_to_dict(suit) -> dict | None:
    if suit is None:
        return None
    return {
        "name": suit.name,
        "resistances": dict(suit.resistances),
        "defense_bonus": suit.defense_bonus,
        "current_pools": dict(suit.current_pools),
        "drain_ticks": dict(suit._drain_ticks),
    }


def _suit_from_dict(d: dict | None):
    if d is None:
        return None
    from game.suit import Suit

    suit = Suit(d["name"], d["resistances"], defense_bonus=d["defense_bonus"])
    suit.current_pools = dict(d["current_pools"])
    suit._drain_ticks = dict(d["drain_ticks"])
    return suit


# ── MessageLog ────────────────────────────────────────────────────────────────


def _log_to_list(log) -> list:
    return [[text, list(color)] for text, color in log.messages]


def _log_from_list(lst: list):
    from engine.message_log import MessageLog

    log = MessageLog()
    for text, color in lst:
        log.add_message(text, tuple(color))
    return log


# ── Public API ────────────────────────────────────────────────────────────────


def is_mid_mission(engine: Engine) -> bool:
    """True if any TacticalState is somewhere on the engine's state stack, and the run is still live.

    Ending the run from here is a death. Losing the connection is not: the
    save made then brings the player back at the helm.
    """
    from ui.tactical_state import TacticalState

    return engine.has_state(TacticalState) and _game_over_record(engine) is None


def make_death_save_dict(cause: str = "Mission abandoned") -> dict:
    """Build the minimal save record used when a player force-ends mid-mission.

    Loading this dict pushes a GameOverState - the next login lands on the
    death screen instead of teleporting them back to the ship.
    """
    return {"version": SAVE_VERSION, "dead": True, "cause": cause}


def _game_over_record(engine: Engine) -> dict | None:
    """Save record for a run that has already ended, or None while it is still live.

    Covers the death/victory screen, the death fade leading up to it, and a
    player drifting off into space, which nobody survives: a disconnect at any
    of these points cannot bring them back.
    """
    from game.turn import LOST_TO_VOID
    from ui.game_over_state import GameOverState
    from ui.tactical_state import TacticalState

    def ended_with(screen: GameOverState) -> dict:
        return {**make_death_save_dict(screen.cause), "title": screen.title, "victory": screen.victory}

    for state in engine.states:
        if isinstance(state, GameOverState):
            return ended_with(state)
        if isinstance(state, TacticalState) and getattr(state, "_death_cause", None) is not None:
            return ended_with(GameOverState(cause=state._death_cause))
        if isinstance(state, TacticalState) and engine.player is not None and engine.player.drifting:
            return ended_with(GameOverState(cause=LOST_TO_VOID))
    return None


def engine_to_dict(engine: Engine) -> dict:
    """Serialize between-mission engine state to a JSON-safe dict.

    A run that has ended is saved as its game-over record. For mid-mission
    disconnects, ask the active TacticalState to flush its in-flight state
    (refresh saved_player, report floor items) so the save accurately
    reflects current player HP/inventory and cargo. The live session is left
    untouched - a reconnect resumes the same engine.
    """
    from game.shipboard import companions_at_heel
    from ui.tactical_state import TacticalState

    game_over = _game_over_record(engine)
    if game_over is not None:
        return game_over

    floor_items: list = []
    stowaway: str | None = None
    for state in engine.states:
        if isinstance(state, TacticalState):
            floor_items = state.flush_for_save(engine)
            stowaway = state.stowaway(engine)
            break

    return {
        "version": SAVE_VERSION,
        "galaxy": _galaxy_to_dict(engine.galaxy),
        # Loading puts the player at the helm, so whoever would have followed them out comes too.
        "ship": _ship_to_dict(engine.ship, floor_items, companions_at_heel(engine, engine.game_map)),
        "saved_player": _saved_player_to_dict(engine.saved_player),
        "message_log": _log_to_list(engine.message_log),
        "suit": _suit_to_dict(engine.suit),
        "environment": dict(engine.environment) if engine.environment else None,
        "active_effects": [dict(e) for e in engine.active_effects],
        "turn_counter": engine.turn_counter,
        "mid_mission": is_mid_mission(engine),
        "stowaway": stowaway,
    }


def milestone(engine: Engine) -> tuple:
    """How far the run has come, in the steps worth saving at: a run or a mission begun or over, another system."""
    galaxy = engine.galaxy
    where = (galaxy.seed, galaxy.current_system) if galaxy is not None else None
    return where, _game_over_record(engine), is_mid_mission(engine)


def _finish_mission(engine: Engine, stowaway: str | None) -> None:
    """Do for a save made mid-mission what walking out would have done.

    Loading puts the player at the helm, so salvage in their pack goes to the
    ship, a *stowaway* may slip aboard, and a boarding craft they had cleared is
    left behind as a wreck.
    """
    from game.interdiction import current_interdiction, resolve_if_cleared
    from game.salvage import unload_mission_salvage
    from game.shipboard import take_on_stowaway
    from game.wreck import leave_wreck

    if engine.saved_player is not None and engine.ship is not None:
        unload_mission_salvage(engine, engine.saved_player["inventory"])
    take_on_stowaway(engine, stowaway)
    resolve_if_cleared(engine)
    interdiction = current_interdiction(engine)
    if interdiction is not None and interdiction.resolved:
        leave_wreck(engine, interdiction)
        interdiction.saved_docked = False


def dict_to_engine(data: dict, engine: Engine) -> None:
    """Restore engine state from a save dict and push the appropriate state.

    Game-over saves (death, force-end mid-mission, victory) push
    GameOverState directly, so the player can't resume a finished run. A save
    with no galaxy was taken on the title screen after one, and loads there.

    Raises OutdatedSaveError, leaving *engine* as it was, if another version wrote it.
    """
    if data.get("version") != SAVE_VERSION:
        raise OutdatedSaveError(f"save version {data.get('version')}, expected {SAVE_VERSION}")

    if data.get("dead"):
        from ui.game_over_state import GameOverState

        engine.push_state(
            GameOverState(
                victory=data.get("victory", False),
                cause=data["cause"],
                title=data.get("title", "MISSION FAILED"),
            )
        )
        return

    if data["galaxy"] is None:
        from ui.title_state import TitleState

        engine.push_state(TitleState())
        return

    from ui.strategic_state import StrategicState

    engine.galaxy = _galaxy_from_dict(data["galaxy"])
    engine.ship = _ship_from_dict(data["ship"])
    engine.saved_player = _saved_player_from_dict(data["saved_player"])
    engine.message_log = _log_from_list(data["message_log"])
    engine.suit = _suit_from_dict(data["suit"])
    engine.environment = dict(data["environment"]) if data["environment"] else None
    engine.active_effects = [dict(e) for e in data["active_effects"]]
    engine.turn_counter = data["turn_counter"]

    if engine.ship is not None:
        from game.helpers import mark_scanned

        engine.ship.generate_interior(engine.galaxy.seed)
        mark_scanned(engine.ship.furnishings, data["ship"]["scanned_furnishings"])
        engine.ship.remove_furnishings(data["ship"]["consumed_furnishings"])
        engine.ship.restore_hull_breaches([tuple(pos) for pos in data["ship"]["hull_breaches"]])
        # Active interdictions: composite map is rebuilt lazily in
        # prepare_ship_entry when the player next presses [S].

    if data["mid_mission"]:
        _finish_mission(engine, data["stowaway"])

    engine.push_state(StrategicState(engine.galaxy))
