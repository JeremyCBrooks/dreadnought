"""Modal confirmation dialog for setting off with an empty tank."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ui.confirm_dialog import ConfirmDialogState, DialogLine

if TYPE_CHECKING:
    from engine.game_state import Engine
    from ui.strategic_state import StrategicState


class AdriftState(ConfirmDialogState):
    """Pushed when the player steers a ship without fuel. ENTER lets it drift, ESC stays."""

    title = "OUT OF FUEL"
    confirm_label = "[ENTER] Drift"
    cancel_label = "[ESC] No, stay"
    opened_by_steering = True

    def __init__(self, strategic: StrategicState) -> None:
        self.strategic = strategic

    def body(self, engine: Engine) -> list[DialogLine]:
        from data.colors import GRAY, HP_RED, HP_YELLOW
        from ui.strategic_state import DRIFT_HULL_DAMAGE

        ship, galaxy = engine.ship, engine.galaxy
        lines: list[DialogLine] = [("You can only drift, with no say in where you end up.", GRAY)]
        if ship.cargo:
            lines.append(("Something from the hold will be lost on the way.", GRAY))
        else:
            hull_after = max(0, ship.hull - DRIFT_HULL_DAMAGE)
            lines.append((f"It will wear the hull (leaving {hull_after}/{ship.max_hull}).", GRAY))
            if hull_after <= 0:
                lines.append(("THIS WILL DESTROY YOUR SHIP.", HP_RED))
        if any(c.item and c.item.get("type") == "dreadnought_core" for c in ship.cargo):
            lines.append(("The Dreadnought core could be lost.", HP_YELLOW))
        if any(not location.visited for location in galaxy.systems[galaxy.current_system].locations):
            lines.append(("There may be fuel in the places here not yet searched.", GRAY))
        return lines

    def on_confirm(self, engine: Engine) -> None:
        engine.pop_state()
        self.strategic._drift(engine)
