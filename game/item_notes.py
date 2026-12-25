"""What each kind of item is for, in a sentence the player can read before deciding to carry it."""

from __future__ import annotations

from typing import Any

from game.entity import BARE_HANDS
from game.suit import Suit

# Item type → its note. Filled in from the item itself, plus ``damage`` and ``turns`` (see item_note).
_NOTES: dict[str, str] = {
    "heal": "Heals {value} HP.",
    "max_hp": "Raises your maximum HP by {value} for the rest of the run.",
    "repair": "Mends a worn or damaged item you have equipped.",
    "o2": "Refills {turns} turns of oxygen in a suit that carries it.",
    "hull_repair": "Seals a hull breach up to 2 tiles away. Good for {value} more.",
    "scanner": "Equip it and scan to reveal what is around you, range {range}.",
    "fuel": "Take it back to your ship: adds {value} fuel, or waits in the hold until the tank has room.",
    "reactor_core": "Take it back to your ship: adds {value} fuel, or waits in the hold until the tank has room.",
    "suit": "Take it back to your ship to wear it on later missions.",
    "nav_unit": "Take it back to your ship. Enough of them will locate the Dreadnought.",
    "dreadnought_core": "What you came for. Take it to your home system to win.",
}

_WEAPON_NOTES: dict[str, str] = {
    "melee": "Melee weapon: {damage} damage, less the target's armour.",
    "ranged": "Ranged weapon: {damage} damage, less the target's armour, range {range}. {ammo} shots left.",
}


def item_note(item: dict[str, Any] | None) -> str:
    """What the item with this data does, with its own numbers, or "" if it has no particular use."""
    if not item:
        return ""
    value = item.get("value", 0)
    facts = item | {"turns": value * Suit.DRAIN_INTERVAL, "damage": value}
    if item.get("type") != "weapon":
        return _NOTES.get(item.get("type"), "").format_map(facts)
    weapon_class = item.get("weapon_class")
    if weapon_class == "melee":
        facts["damage"] += BARE_HANDS
    return _WEAPON_NOTES.get(weapon_class, "").format_map(facts)
