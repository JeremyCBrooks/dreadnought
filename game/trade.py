"""What goods are worth to a trader: the list price when new, less once part used."""

from __future__ import annotations

from typing import TYPE_CHECKING

from data.items import TRADE_VALUES, item_definition

if TYPE_CHECKING:
    from game.entity import Entity

# Item fields that run down with use, and the field holding what they were when new.
_WEAR: dict[str, str] = {"ammo": "max_ammo", "durability": "max_durability", "uses": "max_uses"}
# What anything fetches, however worn.
_SCRAP = 1


def list_price(name: str) -> int:
    """Credit a new item of this name costs, and fetches."""
    return TRADE_VALUES.get(name, _SCRAP)


def _condition(item: Entity) -> tuple[int, int]:
    """How much use *item* has left, as (left, when new)."""
    from game.consumables import charges_left

    charges = charges_left(item)
    if charges is not None:
        return charges, item_definition(item.name).value
    data = item.item or {}
    # Without a record of what it was when new, anything with use left in it passes for new.
    worn = [(data[left], data.get(new) or max(data[left], 1)) for left, new in _WEAR.items() if left in data]
    return min(worn, key=lambda wear: wear[0] / wear[1], default=(1, 1))


def sale_value(item: Entity) -> int:
    """Credit a trader gives for *item*.

    Rounded down, so anything used at all fetches less than a new one costs:
    swapping it for a new one is never free.
    """
    left, when_new = _condition(item)
    return max(_SCRAP, list_price(item.name) * left // when_new)
