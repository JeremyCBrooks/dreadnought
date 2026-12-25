"""Hand mission salvage over to the ship when the player comes back aboard."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import TYPE_CHECKING

from data.colors import EQUIP_MSG

if TYPE_CHECKING:
    from engine.game_state import Engine
    from game.entity import Entity
    from world.galaxy import Location, StarSystem
    from world.game_map import GameMap

type SalvageHandler = Callable[[Engine, Entity], None]


def _install_nav_unit(engine: Engine, unit: Entity) -> None:
    engine.ship.add_nav_unit()
    engine.message_log.add_message("Navigation unit installed.", (0, 255, 200))


def _stow_dreadnought_core(engine: Engine, core: Entity) -> None:
    engine.ship.add_cargo(core)
    engine.message_log.add_message("Dreadnought core secured in cargo hold.", (255, 50, 50))


# Clockwise from east, in the order of the angles atan2 gives on a map whose y grows southward.
_COMPASS = ("east", "south-east", "south", "south-west", "west", "north-west", "north", "north-east")


def nav_unit_hint(engine: Engine) -> str | None:
    """Where to look for the navigation units still missing, or None if there are none."""
    from world.galaxy import NAV_UNIT_RINGS

    ship = engine.ship
    if ship is None or engine.galaxy is None or ship.nav_units >= ship.max_nav_units:
        return None
    here = engine.galaxy.systems[engine.galaxy.current_system]
    nearest = engine.galaxy.nearest_nav_signal()
    if nearest is None:
        return (
            f"No signal from any navigation unit. Most lie within {NAV_UNIT_RINGS[-1]} systems of home: explore there."
        )
    if nearest is here:
        return "Strong signal: there is a navigation unit in this system."
    away = here.distance_to(nearest)
    return (
        f"Strongest signal: a navigation unit to the {_bearing(nearest.gx - here.gx, nearest.gy - here.gy)}, "
        f"{away} system{'s' if away > 1 else ''} away."
    )


def _bearing(dx: int, dy: int) -> str:
    """The compass direction of an offset on the galaxy map, where y grows southward."""
    return _COMPASS[round(math.atan2(dy, dx) / (math.pi / 4)) % len(_COMPASS)]


def nav_signals(engine: Engine, system: StarSystem) -> list[Location]:
    """The places in *system* with a navigation unit the ship still needs."""
    if engine.ship is None or engine.ship.nav_units >= engine.ship.max_nav_units:
        return []
    return [location for location in system.locations if getattr(location, "nav_signal", False)]


def holds_nav_unit(game_map: GameMap, player: Entity | None = None) -> bool:
    """True if there is a navigation unit anywhere on *game_map* but on *player*: lying about, stowed or carried."""

    def is_unit(item: dict | None) -> bool:
        return (item or {}).get("type") == "nav_unit"

    return any(
        is_unit(entity.item)
        or is_unit((entity.interactable or {}).get("loot"))
        or any(is_unit(carried.item) for carried in entity.inventory)
        for entity in game_map.entities
        if entity is not player
    )


def reveal_dreadnought_if_ready(engine: Engine) -> None:
    """Spawn the Dreadnought system once every nav unit is installed."""
    if engine.ship.nav_units < engine.ship.max_nav_units:
        return
    if not engine.galaxy or engine.galaxy.dreadnought_system:
        return
    engine.galaxy.spawn_dreadnought()
    engine.message_log.add_message(
        "All navigation units installed. The Dreadnought's coordinates are locked in!",
        (255, 200, 0),
    )


# Whatever the ship can burn: loose fuel cells, and the cores of other ships.
_FUEL_TYPES = frozenset({"fuel", "reactor_core"})


def _burn(engine: Engine, source: Entity) -> bool:
    """Turn *source* into fuel if the tank has room for all of it. Returns True if it did."""
    ship, fuel = engine.ship, source.item["value"]
    if ship.max_fuel - ship.fuel < fuel:
        return False
    ship.add_fuel(fuel)
    engine.message_log.add_message(f"{source.name} converted to fuel. (+{fuel} fuel)", EQUIP_MSG)
    return True


def _refuel(engine: Engine, source: Entity) -> None:
    """Burn what was brought back, or put it in the hold if some of it would go to waste."""
    if _burn(engine, source):
        return
    engine.ship.add_cargo(source)
    engine.message_log.add_message(
        f"The tank has no room for all of the {source.name}. It goes in the hold until it is needed.", EQUIP_MSG
    )


def refuel_from_hold(engine: Engine) -> None:
    """Burn whatever in the hold there is room in the tank for."""
    for source in [item for item in engine.ship.cargo if item.item and item.item.get("type") in _FUEL_TYPES]:
        if _burn(engine, source):
            engine.ship.remove_cargo(source)


def _hang_up_suit(engine: Engine, suit: Entity) -> None:
    ship = engine.ship
    if suit.name in ship.suits:
        ship.add_cargo(suit)
        return
    ship.suits.append(suit.name)
    engine.message_log.add_message(f"{suit.name} stowed. You can pick it at your next briefing.", EQUIP_MSG)


# Item type → (what the ship does with one, what happens after all of that type are in).
# Order is the order the messages appear in. Add a salvage type here, nowhere else.
_SALVAGE: dict[str, tuple[SalvageHandler, Callable[[Engine], None] | None]] = {
    "reactor_core": (_refuel, None),
    "fuel": (_refuel, refuel_from_hold),
    "suit": (_hang_up_suit, None),
    "nav_unit": (_install_nav_unit, reveal_dreadnought_if_ready),
    "dreadnought_core": (_stow_dreadnought_core, None),
}


def is_salvage(item: Entity) -> bool:
    """True for something the ship has a use for rather than the player."""
    return bool(item.item) and item.item.get("type") in _SALVAGE


def unload_mission_salvage(engine: Engine, inventory: list[Entity]) -> None:
    """Give the ship every salvage item in *inventory*, removing each from the list."""
    for item_type, (handle, afterwards) in _SALVAGE.items():
        for item in [i for i in inventory if i.item and i.item.get("type") == item_type]:
            handle(engine, item)
            inventory.remove(item)
        if afterwards is not None:
            afterwards(engine)
