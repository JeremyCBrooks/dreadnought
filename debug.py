"""Flags that alter game behavior, set from a profile: cheats for development, the real game in production.

``DREADNOUGHT_ENV`` picks the profile ("dev" if unset); the Dockerfile sets it to "prod".
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from data.items import ItemDef, ScannerDef
    from engine.game_state import Engine
    from game.entity import Entity


@dataclass(frozen=True, slots=True)
class Profile:
    """One set of flags. The defaults cheat at nothing."""

    god_mode: bool = False  # Player takes no damage from attacks, hazards or exposure
    disable_oxygen: bool = False  # Suit O2 pools never deplete
    disable_hazards: bool = False  # Interactable hazards don't trigger
    disable_enemy_ai: bool = False  # Enemies skip their turns
    one_hit_kill: bool = False  # Player attacks always kill
    visible_all: bool = False  # All tiles visible, lit, and explored
    max_nav_units: int | None = None  # Navigation units needed to find the Dreadnought (None = Ship's default)
    # Extra cargo for a desktop run, on top of data.items.STARTING_KIT: (category, name) tuples,
    # category being "scanner", "item", etc. matching data module categories.
    start_inventory: tuple[tuple[str, str], ...] = ()


PROFILES: dict[str, Profile] = {
    "prod": Profile(max_nav_units=3),
    "dev": Profile(
        god_mode=True,
        max_nav_units=1,
        start_inventory=(
            ("scanner", "Basic Scanner"),
            ("scanner", "Advanced Scanner"),
            ("scanner", "Military Scanner"),
        ),
    ),
}


def _active_profile() -> Profile:
    name = os.environ.get("DREADNOUGHT_ENV", "dev")
    if name not in PROFILES:
        raise ValueError(f"DREADNOUGHT_ENV is {name!r}, but must be one of: {', '.join(PROFILES)}")
    return PROFILES[name]


_PROFILE = _active_profile()

GOD_MODE: bool = _PROFILE.god_mode
DISABLE_OXYGEN: bool = _PROFILE.disable_oxygen
DISABLE_HAZARDS: bool = _PROFILE.disable_hazards
DISABLE_ENEMY_AI: bool = _PROFILE.disable_enemy_ai
ONE_HIT_KILL: bool = _PROFILE.one_hit_kill
VISIBLE_ALL: bool = _PROFILE.visible_all
MAX_NAV_UNITS: int | None = _PROFILE.max_nav_units
START_INVENTORY: list[tuple[str, str]] = list(_PROFILE.start_inventory)

_DEFAULT_START_INVENTORY: list[tuple[str, str]] = list(START_INVENTORY)

_CATEGORY_LOOKUPS: dict[str, str] = {
    "scanner": "scanner_by_name",
    "item": "item_by_name",
}


def build_debug_inventory() -> list[Entity]:
    """Build Entity list from START_INVENTORY definitions. Returns [] if disabled."""
    if not START_INVENTORY:
        return []
    from data import items as items_mod
    from game.factories import build_item_entity

    lookup: dict[str, Callable[[str], ItemDef | ScannerDef]] = {
        cat: getattr(items_mod, fn_name) for cat, fn_name in _CATEGORY_LOOKUPS.items()
    }

    result: list[Entity] = []
    for category, name in START_INVENTORY:
        lookup_fn = lookup.get(category)
        if lookup_fn is None:
            continue
        try:
            defn = lookup_fn(name)
        except KeyError:
            continue
        result.append(build_item_entity(defn))
    return result


def seed_ship_cargo(engine: Engine) -> None:
    """Place debug starting items into ship cargo."""
    for item in build_debug_inventory():
        engine.ship.add_cargo(item)
