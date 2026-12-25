"""Starting a run, and clearing away the one before it."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.game_state import Engine


def clear_run(engine: Engine) -> None:
    """Forget everything about the engine's current run."""
    from engine.message_log import MessageLog

    engine.galaxy = None
    engine.ship = None
    engine.saved_player = None
    engine.mission_loadout = []
    engine.area_cache.clear()
    engine.active_effects.clear()
    engine.killed_by = None
    engine.suit = None
    engine.environment = None
    engine.screen_request = None
    engine.turn_counter = 0
    engine.message_log = MessageLog()


def start_run(engine: Engine, seed: int | None = None) -> None:
    """Give *engine* a new galaxy (a random one without *seed*) and a new ship, with nothing left of any earlier run."""
    from game.player_state import starting_snapshot
    from game.ship import Ship
    from world.galaxy import Galaxy

    clear_run(engine)
    engine.galaxy = Galaxy(seed=seed)
    engine.ship = Ship()
    engine.ship.generate_interior(engine.galaxy.seed)
    engine.saved_player = starting_snapshot(engine.rng("starting_kit"))
