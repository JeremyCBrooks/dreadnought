"""Tests for navigation unit placement, collection and installation."""

from collections import deque

import pytest

from game.entity import Entity
from game.ship import Ship
from tests.conftest import make_engine
from world.dungeon_gen.nav_unit import NAV_UNIT_MIN_STEPS
from world.galaxy import Galaxy, Location

# ---- Galaxy assignment tests ----


class TestLocationHasNavUnit:
    def test_default_false(self):
        loc = Location("Test", "derelict")
        assert loc.has_nav_unit is False

    def test_home_system_never_has_nav_unit(self):
        """Ring 0 (home) should never contain a nav unit."""
        galaxy = Galaxy(seed=42)
        home = galaxy.systems[galaxy.home_system]
        for loc in home.locations:
            assert loc.has_nav_unit is False

    def test_at_most_one_nav_unit_per_ring(self):
        """Each ring (1-6) should have at most one nav unit."""
        galaxy = Galaxy(seed=42)
        # Expand enough systems to populate rings
        for _ in range(20):
            for name in list(galaxy.systems):
                galaxy._expand_frontier(name)

        ring_counts: dict[int, int] = {}
        for sys in galaxy.systems.values():
            ring = abs(sys.gx) + abs(sys.gy)
            for loc in sys.locations:
                if loc.has_nav_unit:
                    ring_counts[ring] = ring_counts.get(ring, 0) + 1

        for ring, count in ring_counts.items():
            assert count <= 1, f"Ring {ring} has {count} nav units"
            assert 1 <= ring <= 6, f"Nav unit found in ring {ring}"

    def test_nav_units_only_in_derelicts(self):
        """Nav units should only be assigned to derelict locations."""
        galaxy = Galaxy(seed=42)
        for _ in range(20):
            for name in list(galaxy.systems):
                galaxy._expand_frontier(name)

        for sys in galaxy.systems.values():
            for loc in sys.locations:
                if loc.has_nav_unit:
                    assert loc.loc_type == "derelict", f"{loc.name} is {loc.loc_type}, not derelict"

    def test_deterministic_assignment(self):
        """Same seed must produce same nav unit assignments."""

        def get_nav_locations(seed):
            galaxy = Galaxy(seed=seed)
            for _ in range(15):
                for name in list(galaxy.systems):
                    galaxy._expand_frontier(name)
            result = set()
            for sys in galaxy.systems.values():
                for loc in sys.locations:
                    if loc.has_nav_unit:
                        result.add(loc.name)
            return result

        a = get_nav_locations(123)
        b = get_nav_locations(123)
        assert a == b
        assert len(a) > 0  # sanity: at least one nav unit was placed


def _explore(galaxy: Galaxy, rings: int) -> None:
    """Visit every system within *rings* of home, closest first, as a thorough player would."""
    visited = {galaxy.home_system}
    while unvisited := [
        (abs(s.gx) + abs(s.gy), name)
        for name, s in galaxy.systems.items()
        if name not in visited and abs(s.gx) + abs(s.gy) <= rings
    ]:
        _, name = min(unvisited)
        visited.add(name)
        galaxy.current_system = name
        galaxy.arrive_at(name)


def _nav_sites(galaxy: Galaxy) -> list[tuple[int, Location]]:
    """(ring, location) of every nav unit placed so far."""
    return [(abs(s.gx) + abs(s.gy), loc) for s in galaxy.systems.values() for loc in s.locations if loc.has_nav_unit]


class TestEveryGalaxyCanBeWon:
    # In these, every system of ring 1 was built without a derelict to hold its unit.
    SHORT_OF_A_DERELICT = (12, 20, 64, 82)

    @pytest.mark.parametrize("seed", [*SHORT_OF_A_DERELICT, *range(1, 9)])
    def test_a_thorough_explorer_finds_exactly_six_units(self, seed):
        galaxy = Galaxy(seed=seed)
        _explore(galaxy, rings=8)
        sites = _nav_sites(galaxy)
        assert len(sites) == Ship().max_nav_units
        assert all(loc.loc_type == "derelict" for _, loc in sites)

    def test_a_full_ring_without_a_derelict_passes_its_unit_to_the_next(self):
        galaxy = Galaxy(seed=20)
        for cell in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            galaxy._occupied_positions.setdefault(cell, "somewhere")
        galaxy._nav_unit_rings = {2: "somewhere"}
        _build_derelicts_at(galaxy, [(3, 0), (0, -3)])
        assert set(galaxy._nav_unit_rings) == {1, 2, 3}

    def test_a_ring_that_can_still_grow_a_derelict_keeps_its_unit(self):
        """Ring 1 has empty cells and no derelict yet: ring 2 must not take more than its own unit."""
        galaxy = Galaxy(seed=20)
        assert not galaxy._ring_is_full(1)
        galaxy._nav_unit_rings = {2: "somewhere"}
        _build_derelicts_at(galaxy, [(2, 0), (0, -2), (1, 1), (-1, -1)])
        assert galaxy._nav_unit_rings == {2: "somewhere"}

    def test_a_loaded_short_galaxy_hands_out_the_missing_unit(self):
        """Saves made before the fix heal themselves as the player explores on."""
        galaxy = Galaxy(seed=20)
        galaxy._nav_unit_rings = {ring: "found" for ring in range(2, 7)}
        _build_derelicts_at(galaxy, [(8, 0), (9, 0)])
        assert set(galaxy._nav_unit_rings) == set(range(1, 7))


def _build_derelicts_at(galaxy: Galaxy, cells: list[tuple[int, int]]) -> None:
    """Generate systems at the free *cells*, with nothing but derelicts in them."""
    galaxy._loc_types = ["derelict"]
    for cell in cells:
        if cell not in galaxy._occupied_positions:
            galaxy._generate_system(*cell)


# ---- Ship counter tests ----


class TestShipNavUnits:
    def test_starts_at_zero(self):
        ship = Ship()
        assert ship.nav_units == 0


# ---- Mission exit: install nav units ----


class TestNavUnitInstallOnExit:
    def _make_nav_unit(self):
        return Entity(
            char="\u2302",
            color=(0, 255, 200),
            name="Navigation Unit",
            blocks_movement=False,
            item={"type": "nav_unit", "value": 1},
        )

    def test_nav_unit_installed_on_exit(self):
        """Nav unit items should convert to ship.nav_units on mission exit."""
        from ui.tactical_state import TacticalState

        engine = make_engine()
        engine.ship = Ship(fuel=5, max_fuel=10)
        nav = self._make_nav_unit()
        engine.player.inventory.append(nav)

        state = TacticalState.__new__(TacticalState)
        state.location = None
        state.depth = 0
        state.on_exit(engine)

        assert engine.ship.nav_units == 1
        saved_inv = engine.saved_player["inventory"]
        assert all(i.item.get("type") != "nav_unit" for i in saved_inv), "Nav unit should be removed from inventory"

    def test_multiple_nav_units_installed(self):
        """Multiple nav units should all convert."""
        from ui.tactical_state import TacticalState

        engine = make_engine()
        engine.ship = Ship(fuel=5, max_fuel=10)
        for _ in range(3):
            engine.player.inventory.append(self._make_nav_unit())

        state = TacticalState.__new__(TacticalState)
        state.location = None
        state.depth = 0
        state.on_exit(engine)

        assert engine.ship.nav_units == 3

    def test_no_ship_no_crash(self):
        """If ship is None, nav units stay in inventory without crashing."""
        from ui.tactical_state import TacticalState

        engine = make_engine()
        engine.ship = None
        nav = self._make_nav_unit()
        engine.player.inventory.append(nav)

        state = TacticalState.__new__(TacticalState)
        state.location = None
        state.depth = 0
        state.on_exit(engine)

        saved_inv = engine.saved_player["inventory"]
        assert any(i.item.get("type") == "nav_unit" for i in saved_inv)


# ---- Dungeon generation: a nav unit deep in the ship ----

GAME_MAP = {"width": 120, "height": 42}  # what a 160x50 console leaves for the map


def _derelict(seed: int, **options):
    from world.dungeon_gen import generate_dungeon

    return generate_dungeon(**{**GAME_MAP, "seed": seed, "loc_type": "derelict", "has_nav_unit": True, **options})


def _nav_holders(game_map) -> list[Entity]:
    """Every furnishing on *game_map* with a navigation unit in it."""
    return [
        e for e in game_map.entities if e.interactable and (e.interactable.get("loot") or {}).get("type") == "nav_unit"
    ]


def _steps_from(game_map, start: tuple[int, int]) -> dict[tuple[int, int], int]:
    """How many steps a player needs from *start* to every tile they can walk to, opening doors on the way."""
    from game.helpers import is_diagonal_blocked, is_door_closed

    def enterable(x: int, y: int) -> bool:
        return game_map.is_walkable(x, y) or is_door_closed(game_map, x, y)

    steps = {start: 0}
    queue = deque([start])
    while queue:
        x, y = queue.popleft()
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                there = (x + dx, y + dy)
                if there in steps or not enterable(*there):
                    continue
                if dx and dy and is_diagonal_blocked(game_map, x, y, dx, dy):
                    continue
                steps[there] = steps[(x, y)] + 1
                queue.append(there)
    return steps


def _room_at(rooms, x: int, y: int):
    return next((r for r in rooms if r.x1 < x < r.x2 and r.y1 < y < r.y2), None)


def _layout_of(game_map) -> tuple:
    """Everything about a place but what holds its navigation unit."""
    holders = _nav_holders(game_map)
    things = [
        (e.name, e.x, e.y, e.item, e.interactable, [i.name for i in e.inventory])
        for e in game_map.entities
        if e not in holders
    ]
    return game_map.tiles["tile_id"].tolist(), things


class TestNavUnitInDungeon:
    @pytest.mark.parametrize("first_seed", range(0, 60, 10))
    def test_finding_it_takes_a_walk_through_the_ship(self, first_seed):
        for seed in range(first_seed, first_seed + 10):
            game_map, rooms, exit_pos = _derelict(seed)
            (holder,) = _nav_holders(game_map)
            steps = _steps_from(game_map, exit_pos)
            assert steps[(holder.x, holder.y)] >= NAV_UNIT_MIN_STEPS, f"seed {seed}"
            room = _room_at(rooms, holder.x, holder.y)
            assert room is not None and room is not rooms[0], f"seed {seed}"

    def test_it_is_not_always_in_the_same_kind_of_room(self):
        kinds = set()
        for seed in range(30):
            game_map, rooms, _ = _derelict(seed)
            (holder,) = _nav_holders(game_map)
            kinds.add(_room_at(rooms, holder.x, holder.y).label)
        assert len(kinds) >= 2

    def test_nothing_shares_its_tile_or_booby_traps_it(self):
        for seed in range(30):
            game_map, _, _ = _derelict(seed, max_enemies=0)
            (holder,) = _nav_holders(game_map)
            assert [e.name for e in game_map.entities if (e.x, e.y) == (holder.x, holder.y)] == ["Nav Terminal"]
            assert holder.interactable["hazard"] is None

    def test_only_the_terminal_that_holds_it_is_called_a_nav_terminal(self):
        """An empty namesake on the bridge would pass for a unit that is not there."""
        for seed in range(30):
            game_map, _, _ = _derelict(seed)
            assert [e for e in game_map.entities if e.name == "Nav Terminal"] == _nav_holders(game_map), f"seed {seed}"

    def test_the_same_seed_puts_it_in_the_same_place(self):
        for seed in range(5):
            first, second = (_nav_holders(_derelict(seed)[0])[0] for _ in range(2))
            assert (first.x, first.y) == (second.x, second.y)

    def test_it_changes_nothing_else_about_the_ship(self):
        for seed in range(10):
            assert _layout_of(_derelict(seed)[0]) == _layout_of(_derelict(seed, has_nav_unit=False)[0])

    def test_a_ship_too_small_for_the_walk_still_holds_one(self):
        short_walks = 0
        for seed in range(40):
            game_map, _, exit_pos = _derelict(seed, width=24, height=16)
            (holder,) = _nav_holders(game_map)
            steps = _steps_from(game_map, exit_pos)
            assert (holder.x, holder.y) in steps and (holder.x, holder.y) != exit_pos, f"seed {seed}"
            short_walks += steps[(holder.x, holder.y)] < NAV_UNIT_MIN_STEPS
        assert short_walks, "no ship here was small enough to try the fallback"

    def test_no_nav_unit_when_false(self):
        for seed in range(20):
            assert not _nav_holders(_derelict(seed, has_nav_unit=False)[0]), f"seed {seed}"


class TestHint:
    """Nothing else on screen says where to look, so the start of a run and the galaxy map do."""

    @staticmethod
    def _map_text(engine) -> str:
        from tests.conftest import render_collecting
        from ui.galaxy_map_state import GalaxyMapState

        return "\n".join(text for _, _, text, _ in render_collecting(GalaxyMapState(engine.galaxy), engine))

    @staticmethod
    def _log(engine) -> str:
        return "\n".join(text for text, _ in engine.message_log.messages)

    def test_a_new_run_opens_with_it(self):
        from tests.conftest import new_game

        engine, _ = new_game(1)
        assert "derelicts" in self._log(engine) and "signal: a navigation unit" in self._log(engine)

    def test_it_is_not_repeated_once_under_way(self):
        from engine.game_state import Engine
        from tests.conftest import new_game
        from ui.strategic_state import StrategicState

        started, _ = new_game(1)
        started.galaxy.jumps = 1
        engine = Engine()
        engine.galaxy, engine.ship = started.galaxy, started.ship
        engine.push_state(StrategicState(engine.galaxy))
        assert "navigation unit" not in self._log(engine)

    def test_the_galaxy_map_shows_it_while_units_are_missing(self):
        from tests.conftest import new_game

        engine, _ = new_game(1)
        engine.ship.nav_units = engine.ship.max_nav_units - 1
        assert "signal: a navigation unit" in self._map_text(engine)

    def test_the_galaxy_map_drops_it_once_every_unit_is_installed(self):
        from tests.conftest import new_game

        engine, _ = new_game(1)
        engine.ship.nav_units = engine.ship.max_nav_units
        assert "navigation unit" not in self._map_text(engine)

    def test_it_is_true(self):
        """Most units, and usually all six, really are that close."""
        near = total = 0
        for seed in range(20):
            galaxy = Galaxy(seed=seed)
            for name in list(galaxy.systems):
                galaxy.arrive_at(name)
            while sum(loc.has_nav_unit for s in galaxy.systems.values() for loc in s.locations) < 6:
                for name in list(galaxy.systems):
                    galaxy.arrive_at(name)
            rings = [abs(s.gx) + abs(s.gy) for s in galaxy.systems.values() for loc in s.locations if loc.has_nav_unit]
            near += sum(ring <= 6 for ring in rings)
            total += len(rings)
        assert near / total > 0.9
