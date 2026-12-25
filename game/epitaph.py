"""How the player died, told so that they can see what went wrong."""

from __future__ import annotations

from typing import TYPE_CHECKING

from game.helpers import with_article

if TYPE_CHECKING:
    from engine.game_state import Engine
    from game.entity import Entity

# With this many turns of oxygen left or fewer, running low is part of the story.
_LOW_OXYGEN_TURNS = 20


def hurt_player(engine: Engine, amount: int, cause: str) -> None:
    """Take *amount* HP from the player. If that kills them, *cause* is what they died of.

    *cause* opens the sentence on the death screen ("Mauled by a Feral Hound"). Every
    way the player can lose HP comes through here, so that no death goes unexplained.
    """
    fighter = engine.player.fighter
    if fighter.hp <= 0:
        return
    fighter.hp = max(0, fighter.hp - amount)
    if fighter.hp == 0:
        engine.killed_by = ", ".join([cause, *_troubles(engine, cause)])


def kill_player(engine: Engine, cause: str) -> None:
    """Kill the player outright, however much HP they have."""
    hurt_player(engine, engine.player.fighter.hp, cause)


def epitaph(engine: Engine) -> str:
    """The sentence for the death screen."""
    return f"{engine.killed_by or 'Killed in action'}."


def slain_by(creature: Entity, weapon: Entity | None = None) -> str:
    """The cause of a death at the hands of *creature*, firing *weapon* if one is given."""
    from data.enemies import enemy_by_name

    killer = with_article(creature.name)
    if weapon is not None and not weapon.item.get("natural"):
        return f"Shot by {killer} with {with_article(weapon.name)}"
    species = (creature.ai_config or {}).get("species")
    verb = enemy_by_name(species).kill_verb if species else "Killed"
    return f"{verb} by {killer}"


def _troubles(engine: Engine, cause: str) -> list[str]:
    """What else was going wrong for the player."""
    troubles = [
        f"sick with {kind}"
        for kind in dict.fromkeys(effect["type"] for effect in engine.active_effects)
        if kind not in cause
    ]
    suit = engine.suit
    if suit is not None and "vacuum" in suit.resistances and "vacuum" in (engine.environment or {}):
        turns = suit.turns_left("vacuum")
        if turns == 0:
            troubles.append("out of oxygen")
        elif turns <= _LOW_OXYGEN_TURNS:
            troubles.append(f"with {turns} turn{'s' if turns != 1 else ''} of oxygen left")
    return troubles
