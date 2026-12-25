"""The player's between-mission record: build the entity, snapshot it, restore it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from game.entity import BARE_HANDS, Entity, Fighter
from game.loadout import Loadout, recalc_melee_power

if TYPE_CHECKING:
    import random

PLAYER_HP = 10
PLAYER_DEFENSE = 0
PLAYER_POWER = BARE_HANDS
# HP recovered on the way between systems.
REST_PER_JUMP = 2


def new_player(x: int, y: int) -> Entity:
    """A player entity with starting stats at (x, y)."""
    return Entity(
        x=x,
        y=y,
        char="@",
        color=(255, 255, 255),
        name="Player",
        blocks_movement=True,
        fighter=Fighter(hp=PLAYER_HP, max_hp=PLAYER_HP, defense=PLAYER_DEFENSE, power=PLAYER_POWER),
    )


def snapshot_player(player: Entity) -> dict:
    """Record of *player* to carry between missions. Power resets to base: the melee bonus is re-derived on restore."""
    fighter = player.fighter
    return {
        "hp": fighter.hp,
        "max_hp": fighter.max_hp,
        "defense": fighter.defense,
        "power": fighter.base_power,
        "base_power": fighter.base_power,
        "inventory": list(player.inventory),
        "loadout": player.loadout,
    }


def rest(snapshot: dict | None) -> int:
    """Let the player in *snapshot* recover for the length of a jump. Returns the HP regained."""
    if snapshot is None:
        return 0
    healed = min(REST_PER_JUMP, snapshot["max_hp"] - snapshot["hp"])
    snapshot["hp"] += healed
    return healed


def fresh_player_snapshot() -> dict:
    """Record of a player who has not been on a mission yet."""
    return {**snapshot_player(new_player(0, 0)), "loadout": Loadout()}


def apply_snapshot(player: Entity, snapshot: dict | None) -> None:
    """Restore stats, inventory and loadout from *snapshot* onto a freshly built player."""
    if not snapshot:
        return
    player.fighter.hp = snapshot["hp"]
    player.fighter.max_hp = snapshot["max_hp"]
    player.fighter.defense = snapshot["defense"]
    player.fighter.power = snapshot["power"]
    player.fighter.base_power = snapshot["base_power"]
    player.inventory = snapshot.get("inventory", [])
    player.loadout = snapshot.get("loadout")
    recalc_melee_power(player)


def starting_snapshot(rng: random.Random | None = None) -> dict:
    """Record of a player about to begin a run: in good health, with the starting kit, its gear in hand.

    *rng* decides how worn the kit is.
    """
    from data.items import STARTING_KIT, item_definition
    from game.factories import build_item_entity
    from game.loadout import is_equippable

    record = fresh_player_snapshot()
    record["inventory"] = [build_item_entity(item_definition(name), rng=rng) for name in STARTING_KIT]
    for item in filter(is_equippable, record["inventory"]):
        record["loadout"].equip(item)
    return record
