"""Title screen state."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from data.colors import DARK_GRAY
from engine.game_state import State

if TYPE_CHECKING:
    from engine.game_state import Engine

# Title screen text and colors
_TITLE = "D R E A D N O U G H T"
_SEPARATOR = "_ _ _ _ _ _ _ _ _ _ _"
_TAGLINE = "A roguelike in the void"
_PROMPT = "Press any key to begin"
_QUIT_HINT = "[ESC] to quit"

_TITLE_COLOR = (180, 180, 255)
_SEPARATOR_COLOR = (80, 80, 140)
_TAGLINE_COLOR = (120, 120, 170)
_QUIT_HINT_COLOR = (70, 70, 70)


def _center_x(width: int, text: str) -> int:
    """Return x position to horizontally center *text* in *width* columns."""
    return width // 2 - len(text) // 2


class TitleState(State):
    def ev_key(self, engine: Engine, event: Any) -> bool:
        from engine.keys import cancel_keys

        if event.sym in cancel_keys():
            if engine.on_quit is not None:  # on the server, back to the portal; there is no run here to lose
                engine.on_quit()
                return True
            return False

        from game.new_run import start_run
        from ui.strategic_state import StrategicState

        start_run(engine)
        if engine.on_quit is None:  # the desktop game: on the server, runs start as the portal's do
            import debug

            debug.seed_ship_cargo(engine)
        engine.switch_state(StrategicState(engine.galaxy))
        return True

    def on_render(self, console: Any, engine: Engine) -> None:
        import build_info

        w = engine.CONSOLE_WIDTH
        cy = engine.CONSOLE_HEIGHT // 2

        console.print(x=_center_x(w, _TITLE), y=cy - 10, string=_TITLE, fg=_TITLE_COLOR)
        console.print(x=_center_x(w, _SEPARATOR), y=cy - 8, string=_SEPARATOR, fg=_SEPARATOR_COLOR)
        console.print(x=_center_x(w, _TAGLINE), y=cy - 4, string=_TAGLINE, fg=_TAGLINE_COLOR)
        console.print(x=_center_x(w, _PROMPT), y=cy + 2, string=_PROMPT, fg=DARK_GRAY)
        console.print(x=_center_x(w, _QUIT_HINT), y=cy + 4, string=_QUIT_HINT, fg=_QUIT_HINT_COLOR)
        build = build_info.label()
        console.print(x=_center_x(w, build), y=engine.CONSOLE_HEIGHT - 2, string=build, fg=_QUIT_HINT_COLOR)
