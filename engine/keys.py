"""Shared input key maps used across all UI states."""

from functools import cache
from typing import Any


@cache
def move_keys() -> dict[int, tuple[int, int]]:
    """Lazy-build the movement key map. Maps KeySym -> (dx, dy)."""
    import tcod.event

    K = tcod.event.KeySym
    return {
        K.UP: (0, -1),
        K.DOWN: (0, 1),
        K.LEFT: (-1, 0),
        K.RIGHT: (1, 0),
        K.KP_1: (-1, 1),
        K.KP_2: (0, 1),
        K.KP_3: (1, 1),
        K.KP_4: (-1, 0),
        K.KP_6: (1, 0),
        K.KP_7: (-1, -1),
        K.KP_8: (0, -1),
        K.KP_9: (1, -1),
        K.H: (-1, 0),
        K.J: (0, 1),
        K.K: (0, -1),
        K.L: (1, 0),
        K.Y: (-1, -1),
        K.U: (1, -1),
        K.B: (-1, 1),
        K.N: (1, 1),
    }


@cache
def confirm_keys() -> set[int]:
    """Keys that mean 'confirm / accept'."""
    import tcod.event

    K = tcod.event.KeySym
    return {K.RETURN, K.KP_ENTER}


@cache
def cancel_keys() -> set[int]:
    """Keys that mean 'cancel / go back'."""
    import tcod.event

    K = tcod.event.KeySym
    return {K.ESCAPE}


def is_move_key(sym: int) -> bool:
    """Return True if *sym* is a directional / movement key."""
    return sym in move_keys()


@cache
def action_keys() -> dict[str, tuple[set[int], str, str]]:
    """Action name -> (key_set, display_label, verb)."""
    import tcod.event

    K = tcod.event.KeySym
    return {
        "look": ({K.X}, "x", "look"),
        "fire": ({K.F}, "f", "fire"),
        "inventory": ({K.I}, "i", "inventory"),
        "scan": ({K.S}, "s", "scan"),
        "interact": ({K.E}, "e", "interact"),
        "get": ({K.G, K.COMMA}, "g", "get"),
        "wait": ({K.PERIOD, K.KP_5}, ".", "wait"),
        "quit": ({K.Q}, "Q", "quit"),
        "cargo": ({K.C}, "c", "cargo"),
    }


class KeyRouter:
    """Picks the key events the game acts on: move keys when pressed, so they repeat, and all others when released.

    A key pressed with Ctrl, Alt or the system key held is a shortcut meant
    for the browser or the window, and so are its repeats and its release,
    whichever of the two keys the player lets go of first. A repeat or a
    release counts only if the press did: with a modifier held, a browser may
    report the press as some other character, or not at all, and a key can be
    down already when the page connects.

    A key held down while the screen changes was held for the one before. It
    does nothing on the next until it is pressed afresh, or walking up to the
    helm would steer the ship and answering a question would walk the player off.
    What counts as a screen is up to the caller: anything that compares equal is the same one.

    A key that acts when let go of does so with the modifiers it was pressed
    with, so that Shift+Q works whichever of the two comes up first.
    """

    def __init__(self) -> None:
        self._held: dict[int, int] = {}  # pressed and not let go of yet, with their modifiers; never a shortcut
        self._stale: set[int] = set()  # held since an earlier screen
        self._screen: Any = None

    def accepts(self, event: Any, *, pressed: bool, screen: Any = None) -> bool:
        """True if the game should act on *event*, which goes to *screen*."""
        import tcod.event

        if screen != self._screen:
            self._screen = screen
            self._stale = set(self._held)
        if not pressed:
            ours = event.sym in self._held
            if ours:
                event.mod |= self._held.pop(event.sym)
            self._stale.discard(event.sym)
            return ours and not is_move_key(event.sym)
        if event.mod & (tcod.event.Modifier.CTRL | tcod.event.Modifier.ALT | tcod.event.Modifier.GUI):
            self._held.pop(event.sym, None)
            return False
        if getattr(event, "repeat", False):
            return event.sym in self._held.keys() - self._stale and is_move_key(event.sym)
        # Pressed afresh, even if its release never came: a shortcut can take the focus away.
        self._stale.discard(event.sym)
        self._held[event.sym] = event.mod
        return is_move_key(event.sym)


def is_action(name: str, sym: int) -> bool:
    """Return True if sym matches the named action."""
    return sym in action_keys()[name][0]
