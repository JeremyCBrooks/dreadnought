"""Item and scanner definitions as Python dataclasses."""

from __future__ import annotations

from dataclasses import asdict, dataclass, is_dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import random as _random_mod


@dataclass(frozen=True, slots=True)
class ItemDef:
    char: str
    color: tuple[int, int, int]
    name: str
    type: str
    value: int
    weapon_class: str | None = None
    durability: int | None = None
    max_durability: int | None = None
    range: int | None = None
    ammo: int | None = None
    max_ammo: int | None = None
    # Where it turns up: from this many jumps out, and how often next to everything else that does.
    min_depth: int = 0
    weight: int = 10


@dataclass(frozen=True, slots=True)
class ScannerDef:
    char: str
    color: tuple[int, int, int]
    name: str
    scanner_tier: int
    range: int
    type: str
    value: int
    min_depth: int = 0
    weight: int = 10


ITEMS: list[ItemDef] = [
    ItemDef(char="!", color=(0, 255, 100), name="Med-kit", type="heal", value=5),
    ItemDef(
        char="/",
        color=(0, 191, 255),
        name="Bent Pipe",
        type="weapon",
        value=2,
        weapon_class="melee",
        durability=5,
        max_durability=5,
    ),
    ItemDef(
        char="/",
        color=(220, 180, 0),
        name="Stun Baton",
        type="weapon",
        value=3,
        weapon_class="melee",
        durability=5,
        max_durability=5,
    ),
    ItemDef(
        char="}",
        color=(200, 80, 80),
        name="Low-power Blaster",
        type="weapon",
        value=3,
        weapon_class="ranged",
        range=5,
        ammo=20,
        max_ammo=20,
    ),
    ItemDef(
        char="}",
        color=(180, 120, 60),
        name="Shotgun",
        type="weapon",
        value=5,
        weapon_class="ranged",
        range=3,
        ammo=10,
        max_ammo=10,
    ),
    ItemDef(char="#", color=(180, 140, 80), name="Repair Kit", type="repair", value=5),
    ItemDef(char="O", color=(100, 200, 255), name="O2 Canister", type="o2", value=20),
    # value: how many breaches it can still seal (see game.consumables).
    ItemDef(char="#", color=(80, 200, 180), name="Hull Patch", type="hull_repair", value=3),
    # value: units of fuel. Goes into the tank back aboard (see game.salvage), like a reactor core.
    ItemDef(char="*", color=(255, 170, 60), name="Fuel Cell", type="fuel", value=2, weight=8),
    # ---- Worth the trip out ----
    ItemDef(char="!", color=(120, 255, 200), name="Trauma Kit", type="heal", value=10, min_depth=2, weight=7),
    ItemDef(
        char="/",
        color=(120, 220, 255),
        name="Plasma Cutter",
        type="weapon",
        value=4,
        weapon_class="melee",
        durability=8,
        max_durability=8,
        min_depth=2,
        weight=8,
    ),
    ItemDef(
        char="}",
        color=(120, 180, 255),
        name="Pulse Rifle",
        type="weapon",
        value=4,
        weapon_class="ranged",
        range=6,
        ammo=15,
        max_ammo=15,
        min_depth=2,
        weight=7,
    ),
    # value: how much it adds to maximum HP, for good.
    ItemDef(char="!", color=(200, 160, 255), name="Nanite Injector", type="max_hp", value=2, min_depth=2, weight=5),
    # Worn, not carried: brought home, it can be picked at a briefing (see game.suit).
    ItemDef(char="&", color=(200, 200, 160), name="Armoured Suit", type="suit", value=1, min_depth=2, weight=4),
]

SCANNERS: list[ScannerDef] = [
    ScannerDef(char="]", color=(100, 200, 255), name="Basic Scanner", scanner_tier=1, range=8, type="scanner", value=1),
    ScannerDef(
        char="]", color=(150, 230, 255), name="Advanced Scanner", scanner_tier=2, range=14, type="scanner", value=2
    ),
    ScannerDef(
        char="]", color=(200, 255, 255), name="Military Scanner", scanner_tier=3, range=20, type="scanner", value=3
    ),
]

# Weapons that are part of a creature (a turret's gun, a spitter's glands).
# Never loot: kept out of ITEMS, never dropped, and they never run dry.
NATURAL_WEAPONS: list[ItemDef] = [
    ItemDef(
        char="'",
        color=(220, 200, 90),
        name="Turret Blaster",
        type="weapon",
        value=3,
        weapon_class="ranged",
        range=7,
        ammo=1,
        max_ammo=1,
    ),
    ItemDef(
        char="'",
        color=(150, 220, 60),
        name="Acid Spit",
        type="weapon",
        value=2,
        weapon_class="ranged",
        range=4,
        ammo=1,
        max_ammo=1,
    ),
    ItemDef(
        char="'",
        color=(170, 170, 255),
        name="Stun Cannon",
        type="weapon",
        value=3,
        weapon_class="ranged",
        range=5,
        ammo=1,
        max_ammo=1,
    ),
]

# Gear that only comes off a particular creature when it is destroyed (see
# EnemyDef.loot_table). Kept out of ITEMS so it never turns up as random loot.
SALVAGE_ITEMS: list[ItemDef] = [
    # Torn from a Sentry Turret's mount: hits harder and reaches further than any blaster you'll find.
    ItemDef(
        char="}",
        color=(230, 210, 100),
        name="Sentry Blaster",
        type="weapon",
        value=4,
        weapon_class="ranged",
        range=7,
        ammo=30,
        max_ammo=30,
    ),
]

_ITEMS_BY_NAME: dict[str, ItemDef] = {i.name: i for i in [*ITEMS, *SALVAGE_ITEMS]}
_NATURAL_WEAPONS_BY_NAME: dict[str, ItemDef] = {w.name: w for w in NATURAL_WEAPONS}
_SCANNERS_BY_NAME: dict[str, ScannerDef] = {s.name: s for s in SCANNERS}

assert len(_ITEMS_BY_NAME) == len(ITEMS) + len(SALVAGE_ITEMS), "Duplicate item name detected"
assert len(_SCANNERS_BY_NAME) == len(SCANNERS), "Duplicate scanner name detected"


def item_by_name(name: str) -> ItemDef:
    """Look up an ItemDef by its name. Raises KeyError if not found."""
    return _ITEMS_BY_NAME[name]


# Items a run cannot be won without: never destroyed with whoever carries them.
MISSION_ITEM_TYPES: frozenset[str] = frozenset({"nav_unit", "dreadnought_core"})

# What everyone sets out with, in their pack.
STARTING_KIT: tuple[str, ...] = ("Bent Pipe", "Basic Scanner", "Med-kit", "O2 Canister")

# What a trader gives (and asks) for each item, in credit.
TRADE_VALUES: dict[str, int] = {
    "Med-kit": 2,
    "Bent Pipe": 1,
    "Stun Baton": 2,
    "Low-power Blaster": 3,
    "Shotgun": 4,
    "Repair Kit": 2,
    "O2 Canister": 1,
    "Hull Patch": 3,
    "Fuel Cell": 3,
    "Trauma Kit": 4,
    "Plasma Cutter": 4,
    "Pulse Rifle": 5,
    "Armoured Suit": 6,
    "Nanite Injector": 6,
    "Basic Scanner": 2,
    "Advanced Scanner": 4,
    "Military Scanner": 6,
    "Sentry Blaster": 6,
}


def item_definition(name: str) -> ItemDef | ScannerDef:
    """Any item or scanner the player can hold, by name. Raises KeyError if there is none."""
    return _ITEMS_BY_NAME[name] if name in _ITEMS_BY_NAME else _SCANNERS_BY_NAME[name]


def natural_weapon_by_name(name: str) -> ItemDef:
    """Look up a creature's built-in weapon by name. Raises KeyError if not found."""
    return _NATURAL_WEAPONS_BY_NAME[name]


def scanner_by_name(name: str) -> ScannerDef:
    """Look up a ScannerDef by its name. Raises KeyError if not found."""
    return _SCANNERS_BY_NAME[name]


def loot_entry(definition: ItemDef | ScannerDef) -> dict[str, Any]:
    """*definition* as a furnishing holds it: plain data, without where it is found or what it lacks."""
    return {k: v for k, v in asdict(definition).items() if v is not None and k not in ("min_depth", "weight")}


def pick_item[D: (ItemDef, ScannerDef)](rng: _random_mod.Random, depth: int, pool: list[D]) -> D:
    """Something from *pool* that turns up *depth* jumps from home."""
    found = [d for d in pool if d.min_depth <= depth]
    return rng.choices(found, weights=[d.weight for d in found])[0]


def pick_loot(rng: _random_mod.Random, depth: int) -> dict[str, Any]:
    """What a furnishing *depth* jumps from home might hold: any item or scanner found there."""
    return loot_entry(pick_item(rng, depth, [*ITEMS, *SCANNERS]))


# Keys that belong in an Entity.item dict (beyond type/value/uses).
_ITEM_EXTRA_KEYS = {"durability", "max_durability", "scanner_tier", "weapon_class", "range", "ammo", "max_ammo"}


def build_item_data(
    definition: ItemDef | ScannerDef | dict[str, Any],
    *,
    rng: _random_mod.Random | None = None,
) -> dict[str, Any]:
    """Extract Entity.item dict from a loot/item definition.

    Accepts a dataclass instance or a plain dict. Pulls ``type``, ``value``,
    and any type-specific keys (durability, max_durability, scanner_tier).

    For scanners, assigns random ``uses`` (1-3) via *rng* (defaults to
    ``random`` module if not provided) unless ``uses`` is already present.
    """
    import random as _random

    # Normalise to dict
    if is_dataclass(definition) and not isinstance(definition, type):
        d = asdict(definition)
    elif isinstance(definition, dict):
        d = definition
    else:
        raise TypeError(f"Expected dataclass or dict, got {type(definition)}")

    result: dict[str, Any] = {"type": d["type"], "value": d["value"]}
    for key in _ITEM_EXTRA_KEYS:
        if key in d and d[key] is not None:
            result[key] = d[key]
    # Scanners get random limited uses (hidden from player)
    if d.get("type") == "scanner" and "uses" not in d:
        r = rng if rng is not None else _random
        result["uses"] = r.randint(1, 3)
    elif "uses" in d:
        result["uses"] = d["uses"]
    return result
