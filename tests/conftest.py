"""Pytest fixtures shared across all test modules."""

from types import SimpleNamespace

import pytest

from engine.game_state import Engine
from engine.message_log import MessageLog
from game.ai import CreatureAI
from game.entity import Entity, Fighter
from world import tile_types
from world.game_map import GameMap


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    """Reset in-memory rate-limit storage so limits don't bleed between tests."""
    from web.auth import limiter

    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture(autouse=True)
def _reset_debug_flags():
    """Reset all debug flags before each test so dev toggles don't break the suite."""
    import debug

    debug.GOD_MODE = False
    debug.DISABLE_OXYGEN = False
    debug.DISABLE_HAZARDS = False
    debug.DISABLE_ENEMY_AI = False
    debug.ONE_HIT_KILL = False
    debug.VISIBLE_ALL = False
    debug.MAX_NAV_UNITS = None
    debug.START_INVENTORY = list(debug._DEFAULT_START_INVENTORY)


@pytest.fixture
def pirates_never_miss(monkeypatch):
    """Pirates board in every system they can, instead of now and then."""
    monkeypatch.setattr("game.interdiction.boarding_chance", lambda depth: 1.0)


@pytest.fixture
def engine():
    """Engine instance for testing (no tcod window)."""
    return Engine()


def make_arena(w=10, h=10):
    """Create a GameMap with floor tiles surrounded by walls."""
    gm = GameMap(w, h)
    for x in range(1, w - 1):
        for y in range(1, h - 1):
            gm.tiles[x, y] = tile_types.floor
    return gm


def make_engine(env=None, suit=None):
    """Create an Engine with a 10x10 arena, player at (5,5), optional env/suit."""
    engine = Engine()
    gm = make_arena()
    player = Entity(x=5, y=5, name="Player", fighter=Fighter(10, 10, 0, 1))
    gm.entities.append(player)
    engine.game_map = gm
    engine.player = player
    engine.environment = env
    engine.suit = suit
    return engine


class MockEngine:
    """Minimal engine stand-in for tests that don't need the full Engine."""

    def __init__(self, game_map, player, suit=None, environment=None):
        self.game_map = game_map
        self.player = player
        self.message_log = MessageLog()
        self.suit = suit
        self.environment = environment
        self.active_effects = []
        self.killed_by = None
        self.player_committed = False
        self.area_cache = {}
        self._state_stack = []
        self.saved_player = None
        self.ship = None
        self.scan_results = None
        self.scan_glow = None
        self.mission_loadout = []
        self.screen_request = None
        self.galaxy = None
        self._switched_state = None
        self.current_state = None
        self.turn_counter = 0

    def rng(self, salt: str):
        """Mirror Engine.rng for parity in tests."""
        from engine.game_state import seeded_rng

        return seeded_rng(self.galaxy.seed if self.galaxy is not None else 0, self.turn_counter, salt)

    def switch_state(self, state):
        self._switched_state = state


class _ForcedRng:
    """Test helper: a Random-like object whose draws are pinned."""

    def __init__(self, value: float = 0.0) -> None:
        self.value = value

    def random(self) -> float:
        return self.value

    def choice(self, seq):
        return seq[0]

    def randint(self, a: int, b: int) -> int:
        return a


def force_rng(engine, value: float = 0.0) -> None:
    """Pin engine.rng() so .random() returns *value* and .choice() picks index 0.

    Useful when tests previously relied on patching module-level random.* -
    after the deterministic-RNG refactor, RNG flows through engine.rng(salt).
    """
    forced = _ForcedRng(value)
    engine.rng = lambda _salt: forced


# ---- Shared helpers for common entity creation ----


def make_weapon(name="Laser Pistol", weapon_class="ranged", value=3, ammo=5, max_ammo=5, range_=5):
    """Create a weapon Entity."""
    return Entity(
        char=")",
        color=(255, 200, 100),
        name=name,
        blocks_movement=False,
        item={
            "type": "weapon",
            "weapon_class": weapon_class,
            "value": value,
            "ammo": ammo,
            "max_ammo": max_ammo,
            "range": range_,
        },
    )


def make_melee_weapon(name="Combat Knife", value=3):
    """Create a melee weapon Entity."""
    return Entity(
        char=")",
        color=(200, 200, 200),
        name=name,
        blocks_movement=False,
        item={"type": "weapon", "weapon_class": "melee", "value": value},
    )


def make_scanner(name="Scanner", tier=1, scan_range=8):
    """Create a scanner Entity."""
    return Entity(
        char="~",
        color=(100, 200, 255),
        name=name,
        blocks_movement=False,
        item={"type": "scanner", "scanner_tier": tier, "range": scan_range, "value": tier, "uses": 99},
    )


def make_heal_item(name="Medkit", value=5):
    """Create a heal consumable Entity."""
    return Entity(
        char="+",
        color=(0, 255, 0),
        name=name,
        blocks_movement=False,
        item={"type": "heal", "value": value},
    )


DEFAULT_AI_CONFIG = {
    "ai_initial_state": "wandering",
    "aggro_distance": 8,
    "sleep_aggro_distance": 3,
    "can_open_doors": False,
    "flee_threshold": 0.0,
    "memory_turns": 15,
    "vision_radius": 8,
    "move_speed": 4,
}


def make_creature(x=3, y=3, hp=5, power=1, defense=0, name="Drone", ai_config=None, ai_state="wandering", organic=True):
    """Create an enemy Entity with CreatureAI."""
    cfg = dict(DEFAULT_AI_CONFIG)
    if ai_config:
        cfg.update(ai_config)
    e = Entity(
        x=x,
        y=y,
        char="d",
        color=(255, 100, 100),
        name=name,
        blocks_movement=True,
        fighter=Fighter(hp=hp, max_hp=hp, defense=defense, power=power),
        ai=CreatureAI(),
        organic=organic,
    )
    e.ai_config = cfg
    e.ai_state = ai_state
    return e


class FakeEvent:
    """Minimal tcod event stand-in for UI state tests."""

    def __init__(self, sym, mod=0):
        self.sym = sym
        self.mod = mod


def rush_of_air(engine, way: tuple[int, int], *, moves: int) -> None:
    """Have the air around the player rush out, dragging them *way* for up to *moves* tiles.

    The hole is as far that way as there is deck, so that it can be done in any room, and they have air of their own.
    """
    from game.suit import Suit

    player, game_map = engine.player, engine.game_map
    engine.suit = Suit("EVA", {"vacuum": 50})
    x, y = player.x, player.y
    while game_map.is_walkable(x + way[0], y + way[1]):
        x, y = x + way[0], y + way[1]
    game_map.hull_breaches.append((x, y))
    game_map._vacuum_baseline_set = False  # it has begun already: nothing more is about to open
    game_map.invalidate_hazards()
    game_map.pull_directions = {(player.x, player.y): way}
    player.decompression_moves, player.decompression_direction = moves, way


def render_collecting(state, engine, width: int = 160, height: int = 50) -> list[tuple]:
    """Render *state* onto a stub console; return every print as (x, y, string, fg)."""
    import numpy as np

    engine.CONSOLE_WIDTH = width
    engine.CONSOLE_HEIGHT = height
    printed: list[tuple] = []
    console = SimpleNamespace(
        width=width,
        height=height,
        rgb=np.zeros((width, height), dtype=[("ch", np.int32), ("fg", "3u1"), ("bg", "3u1")]),
        bg=np.zeros((width, height, 3), dtype=np.uint8),
    )
    console.print = lambda *, x, y, string, fg=(255, 255, 255): printed.append((x, y, string, fg))
    console.draw_rect = lambda *a, **kw: None
    state.on_render(console, engine)
    return printed


def row_text(printed: list[tuple], y: int, width: int = 160) -> str:
    """Reassemble everything printed on row *y* into the line the player sees."""
    row = [" "] * width
    for x, py, string, _ in printed:
        if py != y:
            continue
        for i, char in enumerate(string):
            if 0 <= x + i < width:
                row[x + i] = char
    return "".join(row)


# ---- Whole-game helpers: a real Engine driven through real states ----


def new_game(seed: int = 1):
    """A fresh game on the strategic screen: (engine, strategic_state)."""
    from game.ship import Ship
    from ui.strategic_state import StrategicState
    from world.galaxy import Galaxy

    engine = Engine()
    engine.galaxy = Galaxy(seed=seed)
    engine.ship = Ship()
    engine.ship.generate_interior(engine.galaxy.seed)
    strategic = StrategicState(engine.galaxy)
    engine.push_state(strategic)
    return engine, strategic


def find_location(engine, loc_type: str):
    """First generated location of *loc_type*; fails the test if the seed has none."""
    for system in engine.galaxy.systems.values():
        for loc in system.locations:
            if loc.loc_type == loc_type:
                return loc
    pytest.fail(f"seed has no {loc_type}")


def enter_mission(engine, loc_type: str = "colony"):
    from ui.tactical_state import TacticalState

    state = TacticalState(location=find_location(engine, loc_type), depth=0)
    engine.push_state(state)
    return state


def glass_in(game_map, x: int, y: int) -> None:
    """Shut the tile at (x, y) in behind windows: in plain sight, and out of reach."""
    from world import tile_types

    floor = game_map.tiles[x, y].copy()
    game_map.tiles[x - 1 : x + 2, y - 1 : y + 2] = tile_types.structure_window
    game_map.tiles[x, y] = floor
    game_map.clear_fov_cache()


def enter_ship(engine):
    from ui.tactical_state import TacticalState

    state = TacticalState(explore_ship=True)
    engine.push_state(state)
    return state


def dock_pirates(engine):
    """Dock a boarding craft with the player's ship, in the current system. Returns the Interdiction."""
    import random

    from game.interdiction import Interdiction, start_interdiction

    for seed in range(200):
        interdiction = Interdiction()
        start_interdiction(interdiction, engine.ship, random.Random(seed))
        if interdiction.started:
            engine.galaxy.systems[engine.galaxy.current_system].interdiction = interdiction
            return interdiction
    pytest.fail("no boarding craft can dock with this ship")


def key_for(direction: tuple[int, int]) -> int:
    """A key that moves in *direction*."""
    from engine.keys import move_keys

    return next(key for key, move in move_keys().items() if move == direction)


def free_step_from(engine, x: int, y: int) -> tuple[int, int]:
    """A cardinal (dx, dy) from (x, y) onto a walkable tile with nothing standing on it."""
    game_map = engine.game_map
    return next(
        (dx, dy)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
        if game_map.is_walkable(x + dx, y + dy)
        and not game_map.get_blocking_entity(x + dx, y + dy)
        and not game_map.get_interactable_at(x + dx, y + dy)
    )
