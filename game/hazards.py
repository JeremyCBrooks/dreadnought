"""Trigger hazard effects on the player (from interactable objects)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from data.colors import (
    HAZARD_ELECTRIC,
    HAZARD_EXPLOSIVE,
    HAZARD_GAS,
    HAZARD_RADIATION,
    HAZARD_STRUCTURAL,
)
from data.hazards import HAZARD_EPITAPHS
from game.epitaph import hurt_player
from game.helpers import with_article
from game.loadout import has_usable_durability, recalc_melee_power

if TYPE_CHECKING:
    from engine.game_state import Engine
    from game.entity import Entity, Fighter

GAS_O2_DRAIN = 5

# Maps hazard type -> (message template, color).
# Template receives {source_name} and {damage} via str.format_map().
_HAZARD_MESSAGES = {
    "electric": ("Electric discharge from {source_name}! You take {damage} damage.", HAZARD_ELECTRIC),
    "radiation": ("Radiation leak from {source_name}! You take {damage} damage. You feel sick.", HAZARD_RADIATION),
    "explosive": ("Explosion at {source_name}! You take {damage} damage.", HAZARD_EXPLOSIVE),
    "gas": ("Toxic gas from {source_name}! You take {damage} damage.", HAZARD_GAS),
    "structural": ("Structural collapse at {source_name}! You take {damage} damage.", HAZARD_STRUCTURAL),
}


def apply_hp_damage(fighter: Fighter, amount: int) -> None:
    """Reduce HP by *amount*, clamped to 0."""
    fighter.hp = max(0, fighter.hp - amount)


def _apply_equipment_damage(engine: Engine, player: Entity) -> None:
    """50% chance to damage a random loadout/inventory item with durability."""
    rng = engine.rng(f"hazard_eqdmg:{player.x},{player.y}")
    if rng.random() >= 0.5:
        return
    if getattr(player, "loadout", None):
        candidates = player.loadout.items_with_durability()
    else:
        candidates = [e for e in player.inventory if has_usable_durability(e)]
    if not candidates:
        return
    victim = rng.choice(candidates)
    victim.item["durability"] = max(0, victim.item.get("durability", 1) - 1)
    if victim.item["durability"] <= 0:
        victim.item["damaged"] = True
        recalc_melee_power(player)
        engine.message_log.add_message(f"Your {victim.name} is damaged beyond use!", HAZARD_EXPLOSIVE)
    else:
        engine.message_log.add_message(f"Your {victim.name} is damaged!", HAZARD_ELECTRIC)


def trigger_hazard(engine: Engine, hazard: dict, source_name: str) -> None:
    """Apply hazard effect to the player. hazard has type, severity, damage, equipment_damage."""
    import debug

    if debug.DISABLE_HAZARDS:
        return
    if not engine.player or not engine.player.fighter:
        return
    htype = hazard.get("type", "electric")
    damage = hazard.get("damage", 1)
    player = engine.player

    # A suit made for it takes the hit, and with it whatever would have followed.
    if engine.suit is not None and engine.suit.drain_pool(htype):
        color = _HAZARD_MESSAGES.get(htype, ("", HAZARD_STRUCTURAL))[1]
        engine.message_log.add_message(
            f"{htype.title()} leak from {source_name}! Your {engine.suit.name} takes it.", color
        )
        return

    if not debug.GOD_MODE:
        cause = HAZARD_EPITAPHS.get(htype, "Killed by {source}")
        hurt_player(engine, damage, cause.format(source=with_article(source_name)))

    # Data-driven equipment damage (any hazard type can opt in)
    if hazard.get("equipment_damage", False):
        _apply_equipment_damage(engine, player)

    # Gas-specific side effect: drain suit O2
    suffix = ""
    if htype == "gas" and not debug.DISABLE_OXYGEN:
        if engine.suit and "vacuum" in engine.suit.current_pools:
            engine.suit.current_pools["vacuum"] = max(0, engine.suit.current_pools["vacuum"] - GAS_O2_DRAIN)
            suffix = " Suit O2 contaminated!"

    # Log message from lookup table, with generic fallback for unknown types
    if htype in _HAZARD_MESSAGES:
        template, color = _HAZARD_MESSAGES[htype]
        msg = template.format(source_name=source_name, damage=damage)
    else:
        msg = f"Hazard at {source_name}! You take {damage} damage."
        color = HAZARD_STRUCTURAL
    engine.message_log.add_message(f"{msg}{suffix}", color)

    # Data-driven DoT: if hazard defines dot > 0, add an active effect
    dot = hazard.get("dot", 0)
    duration = hazard.get("duration", 0)
    if dot > 0 and duration != 0:
        engine.active_effects.append({"type": htype, "dot": dot, "remaining": duration, "source": source_name})


def sickness_next_turn(engine: Engine) -> int:
    """HP that apply_dot_effects is about to take from the player."""
    return sum(effect["dot"] for effect in engine.active_effects)


def apply_dot_effects(engine: Engine) -> None:
    """Call each turn: apply all active DoT effects, decrement remaining, remove expired."""
    if not engine.active_effects or not engine.player:
        return
    if not engine.player.fighter:
        return
    import debug

    surviving: list[dict] = []
    for effect in engine.active_effects:
        if not debug.GOD_MODE:
            source = with_article(effect["source"])
            hurt_player(engine, effect["dot"], f"Died of {effect['type']} sickness, caught from {source}")
        engine.message_log.add_message(f"{effect['type'].title()} damage!", HAZARD_RADIATION)
        if effect["remaining"] == -1:
            surviving.append(effect)
        else:
            effect["remaining"] -= 1
            if effect["remaining"] > 0:
                surviving.append(effect)
    engine.active_effects = surviving
