"""Procedural on-demand galaxy with star systems and locations."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from data.names import LOCATION_TYPES, LOCATION_WORDS, SYSTEM_WORDS
from data.star_types import pick_star_type
from world.loc_profiles import get_profile

if TYPE_CHECKING:
    from game.entity import Entity
    from game.interdiction import Interdiction
    from game.wreck import WreckRecord

_LOW_GRAVITY_TYPES = frozenset({"asteroid", "derelict"})

DREADNOUGHT_SYSTEM_NAME = "Dreadnought"
DREADNOUGHT_LOCATION_NAME = "The Dreadnought"

# Rings (grid distance from home) that each hold one navigation unit.
NAV_UNIT_RINGS = range(1, 7)

# 8 cardinal/diagonal direction vectors
_DIRECTIONS = [
    (0, -1),
    (0, 1),
    (-1, 0),
    (1, 0),
    (-1, -1),
    (1, -1),
    (-1, 1),
    (1, 1),
]

# Weighted distribution for total desired connections: (count, weight)
_CONNECTION_WEIGHTS = [(1, 5), (2, 30), (3, 40), (4, 20), (5, 5)]


class Location:
    def __init__(
        self, name: str, loc_type: str, environment: dict | None = None, system_name: str = "", depth: int = 0
    ) -> None:
        self.name = name
        self.loc_type = loc_type
        env = environment or {}
        if "low_gravity" in env and loc_type not in _LOW_GRAVITY_TYPES:
            env.pop("low_gravity")
        self.environment = env
        self.scanned = False
        self.visited = False
        self.system_name = system_name
        self.depth = depth  # its system's: how far out it is decides what it is like
        self.has_nav_unit = False  # generated with one; never changes
        self.nav_signal = False  # there is one here now
        self.is_dreadnought = False
        # Set only on a pirate wreck: how to rebuild the ship as the player left it.
        self.wreck: WreckRecord | None = None
        # What the player changed here (x, y, tile_id) and which generated entities
        # are gone (indices in generation order): replayed when the map is rebuilt
        # from its seed, so a reload doesn't restock a looted place.
        self.tile_changes: list[tuple[int, int, int]] = []
        self.consumed_entities: list[int] = []
        self.scanned_entities: list[int] = []
        # What was found out about the sealed room here, and whether whoever was in it is out of the way.
        self.seal_findings: list[str] = []
        self.seal_settled: bool = False
        # Items lying here (or held by a creature that would leave them behind)
        # that the place was not generated with.
        self.left_items: list[Entity] = []
        # What the medics and traders here have left to give, by species.
        self.accounts: dict[str, dict[str, int]] = {}


class StarSystem:
    def __init__(
        self,
        name: str,
        locations: list[Location] | None = None,
        depth: int = 0,
        star_type: str = "yellow_dwarf",
        gx: int = 0,
        gy: int = 0,
    ) -> None:
        self.name = name
        self.locations: list[Location] = locations or []
        self.depth = depth
        self.star_type = star_type
        self.gx = gx
        self.gy = gy
        self.connections: dict[str, int] = {}
        # Set when arrive_at queues a pirate boarding event for this system.
        # Persists for the game's lifetime once created (resolved=True after).
        self.interdiction: Interdiction | None = None

    def distance_to(self, other: StarSystem) -> int:
        """How many jumps apart the two are on the grid, if every link between them were there."""
        return max(abs(other.gx - self.gx), abs(other.gy - self.gy))


def _jumps_from_home(gx: int, gy: int) -> int:
    """The fewest jumps that could reach a grid cell from home, whatever routes turn out to exist.

    A place's depth is this, not the length of today's shortest route: it
    decides how the place is built, so it must never change.
    """
    return max(abs(gx), abs(gy))


def _direction(ax: int, ay: int, bx: int, by: int) -> tuple[int, int]:
    """Snap relative direction from (ax,ay) to (bx,by) to one of 8 cardinal/diagonal."""
    dx = bx - ax
    dy = by - ay
    return ((dx > 0) - (dx < 0), (dy > 0) - (dy < 0))


def _unique_location_name(rng: random.Random, type_words: dict, used: set[str], max_attempts: int = 50) -> str:
    """Generate a location name that isn't already in *used*, then register it."""
    for _ in range(max_attempts):
        adj = rng.choice(type_words["adjectives"])
        noun = rng.choice(type_words["nouns"])
        fmt = rng.randint(0, 2)
        if fmt == 0:
            name = f"{adj} {noun}"
        elif fmt == 1:
            name = noun
        else:
            name = f"{noun} {rng.randint(2, 999)}"
        if name not in used:
            used.add(name)
            return name
    # Fallback: append a number to guarantee uniqueness
    base = f"{rng.choice(type_words['adjectives'])} {rng.choice(type_words['nouns'])}"
    n = 2
    while f"{base} {n}" in used:
        n += 1
    name = f"{base} {n}"
    used.add(name)
    return name


class Galaxy:
    def __init__(self, seed: int | None = None) -> None:
        self.seed = seed if seed is not None else random.randint(0, 2**32 - 1)
        self.systems: dict[str, StarSystem] = {}
        self._used_names: set[str] = {DREADNOUGHT_SYSTEM_NAME, DREADNOUGHT_LOCATION_NAME}
        self._occupied_positions: dict[tuple[int, int], str] = {}
        self._generated_frontiers: set[str] = set()
        self._unexplored_frontier: set[str] = set()
        self._nav_unit_rings: dict[int, str] = {}
        self.jumps = 0  # jumps the player has made (see StrategicState)

        # Cache data tables
        self._sw = SYSTEM_WORDS
        self._loc_types = LOCATION_TYPES
        self._loc_words = LOCATION_WORDS

        self.dreadnought_system: str | None = None

        # Generate home system at (0, 0)
        home = self._generate_system(0, 0)
        self.home_system: str = home.name
        self.current_system: str = home.name

        # Expand home frontier so player has somewhere to go
        self._expand_frontier(home.name, min_exits=2)

    def _system_seed(self, gx: int, gy: int) -> int:
        """Deterministic seed for a grid position."""
        return (self.seed * 2654435761 + gx * 40503 + gy * 65537) & 0xFFFFFFFF

    def _generate_system(self, gx: int, gy: int) -> StarSystem:
        """Create a system at (gx, gy) with name, star type, locations. No connections."""
        base_seed = self._system_seed(gx, gy)
        prop_seed = base_seed ^ 0xA5A5A5A5
        rng = random.Random(prop_seed)

        # Generate unique name
        name = self._generate_system_name(rng)

        depth = _jumps_from_home(gx, gy)

        # Generate locations
        locations: list[Location] = []
        for _ in range(rng.randint(2, 4)):
            lt = rng.choice(self._loc_types)
            type_words = self._loc_words[lt]
            loc_name = _unique_location_name(rng, type_words, self._used_names)
            env = {"vacuum": 1} if rng.random() < get_profile(lt).vacuum_chance else {}
            if lt in ("asteroid", "derelict") and rng.random() < 0.7:
                env["low_gravity"] = 1
            locations.append(Location(loc_name, lt, environment=env or None, system_name=name, depth=depth))

        system = StarSystem(name, locations, depth=depth, star_type=pick_star_type(rng), gx=gx, gy=gy)
        self.systems[name] = system
        self._occupied_positions[(gx, gy)] = name

        self._assign_nav_unit(system, random.Random(base_seed ^ 0x4E415631))
        return system

    def _assign_nav_unit(self, system: StarSystem, rng: random.Random) -> None:
        """Hide a navigation unit in one of *system*'s derelicts, if one is still owed there."""
        derelicts = [loc for loc in system.locations if loc.loc_type == "derelict"]
        owed = self._nav_unit_owed_at(abs(system.gx) + abs(system.gy))
        if not derelicts or owed is None:
            return
        chosen = rng.choice(derelicts)
        chosen.has_nav_unit = chosen.nav_signal = True
        self._nav_unit_rings[owed] = chosen.name

    def _nav_unit_owed_at(self, ring: int) -> int | None:
        """Which ring's unit a derelict in *ring* should hold, or None if there is none to place.

        Its own ring's comes first. A ring can fill up without a single
        derelict, and the game can't be won a unit short, so that ring's unit
        goes further out. Past the last ring any missing unit is handed out.
        """
        missing = [r for r in NAV_UNIT_RINGS if r not in self._nav_unit_rings]
        if ring in missing:
            return ring
        beyond = ring > NAV_UNIT_RINGS[-1]
        return next((r for r in missing if beyond or (r < ring and self._ring_is_full(r))), None)

    def nearest_nav_signal(self) -> StarSystem | None:
        """The system closest to the ship that holds a navigation unit, if the galaxy so far has one left."""
        here = self.systems[self.current_system]
        return min(
            (system for system in self.systems.values() if any(loc.nav_signal for loc in system.locations)),
            key=here.distance_to,
            default=None,
        )

    def _ring_is_full(self, ring: int) -> bool:
        """True once every grid cell at distance *ring* (1 or more) from home holds a system."""
        return sum(abs(x) + abs(y) == ring for x, y in self._occupied_positions) == 4 * ring

    def claim_name(self, name: str) -> bool:
        """Reserve *name* for a system or location. Returns False if it is already taken."""
        if name in self._used_names:
            return False
        self._used_names.add(name)
        return True

    def _generate_system_name(self, rng: random.Random) -> str:
        """Generate a unique system name using the given RNG."""
        sw = self._sw
        for _ in range(100):
            primary = rng.choice(sw["primaries"])
            roll = rng.randint(0, 2)
            if roll == 0:
                name = f"{primary} {rng.choice(sw['suffixes'])}"
            elif roll == 1:
                name = f"{primary}-{rng.randint(1, 999)}"
            else:
                name = primary
            if name not in self._used_names:
                self._used_names.add(name)
                return name
        # Fallback with counter
        base = rng.choice(sw["primaries"])
        n = 2
        name = base
        while name in self._used_names:
            name = f"{base}-{n}"
            n += 1
        self._used_names.add(name)
        return name

    def _used_directions(self, system_name: str) -> set[tuple[int, int]]:
        """Return set of directions already used by connections of a system."""
        sys = self.systems[system_name]
        dirs: set[tuple[int, int]] = set()
        for neighbor_name in sys.connections:
            nb = self.systems[neighbor_name]
            dirs.add(_direction(sys.gx, sys.gy, nb.gx, nb.gy))
        return dirs

    def _expand_frontier(self, system_name: str, min_exits: int = 0) -> bool:
        """Generate new connected systems branching from the given system.

        Returns True if the graph was modified (new systems or connections).
        """
        if system_name in self._generated_frontiers:
            return False
        self._generated_frontiers.add(system_name)
        self._unexplored_frontier.discard(system_name)

        sys = self.systems[system_name]
        base_seed = self._system_seed(sys.gx, sys.gy)
        frontier_seed = base_seed ^ 0x5A5A5A5A
        rng = random.Random(frontier_seed)

        # Roll total desired connections
        population, weights = zip(*_CONNECTION_WEIGHTS)
        desired_total = rng.choices(population, weights=weights, k=1)[0]
        desired_total = max(desired_total, min_exits)

        existing_count = len(sys.connections)
        new_exits = max(0, desired_total - existing_count)

        used_dirs = self._used_directions(system_name)
        available_dirs = [d for d in _DIRECTIONS if d not in used_dirs]
        rng.shuffle(available_dirs)

        base_fuel = 30

        for d in available_dirs:
            if new_exits <= 0:
                break

            tx = sys.gx + d[0]
            ty = sys.gy + d[1]
            target_pos = (tx, ty)

            if target_pos in self._occupied_positions:
                # Existing system - try to connect as cycle
                existing_name = self._occupied_positions[target_pos]
                existing_sys = self.systems[existing_name]
                reverse_dir = _direction(tx, ty, sys.gx, sys.gy)
                reverse_used = self._used_directions(existing_name)
                if reverse_dir not in reverse_used and rng.random() < 0.20:
                    fuel = base_fuel
                    sys.connections[existing_name] = fuel
                    existing_sys.connections[system_name] = fuel
                    new_exits -= 1
                    used_dirs.add(d)
            else:
                # Empty position - generate new system
                new_sys = self._generate_system(tx, ty)
                self._unexplored_frontier.add(new_sys.name)
                fuel = base_fuel
                sys.connections[new_sys.name] = fuel
                new_sys.connections[system_name] = fuel
                new_exits -= 1
                used_dirs.add(d)

        return len(sys.connections) > existing_count

    def is_explored(self, system_name: str) -> bool:
        """True once the player has been to the system."""
        return system_name not in self._unexplored_frontier

    def travel_cost(self, destination: str) -> int:
        """Return fuel cost to travel to *destination*: 2 if frontier, 1 if explored."""
        return 2 if destination in self._unexplored_frontier else 1

    def arrive_at(self, system_name: str, ship=None, rng=None) -> Interdiction | None:
        """Called when the player arrives at a system. Expands its frontier.

        When *ship* and *rng* are provided, also rolls for a pirate
        interdiction; on a hit the boarding craft docks there and then.
        Returns the ``Interdiction`` that just docked, if any. A craft that
        finds no docking point is a non-event: nothing is recorded.
        Both are optional for backwards compatibility with existing callers
        and tests that exercise the galaxy in isolation.
        """
        # Arriving explores a system, even one generated as a dead end (the Dreadnought's).
        self._unexplored_frontier.discard(system_name)
        self._expand_frontier(system_name)
        if not self._unexplored_frontier and system_name != self.dreadnought_system:
            # Graph would close - force at least one new exit from this system
            self._generated_frontiers.discard(system_name)
            self._expand_frontier(system_name, min_exits=len(self.systems[system_name].connections) + 1)

        if ship is None or rng is None:
            return None
        from game.interdiction import Interdiction, should_attempt_interdiction, start_interdiction

        system = self.systems[system_name]
        if not should_attempt_interdiction(system, ship, self, rng):
            return None
        interdiction = Interdiction()
        start_interdiction(interdiction, ship, rng, depth=system.depth)
        if not interdiction.started:
            return None
        system.interdiction = interdiction
        return interdiction

    def _deepest_free_position(self, rng: random.Random) -> tuple[StarSystem, tuple[int, int]]:
        """The deepest system with an empty grid cell beside it, and that cell.

        The deepest systems can all be hemmed in, so shallower ones are tried
        too. The grid is endless, so some system always has room.
        """
        for system in sorted(self.systems.values(), key=lambda s: (-s.depth, s.name)):
            dirs = list(_DIRECTIONS)
            rng.shuffle(dirs)
            dirs.sort(key=lambda d: -_jumps_from_home(system.gx + d[0], system.gy + d[1]))
            for dx, dy in dirs:
                pos = (system.gx + dx, system.gy + dy)
                if pos not in self._occupied_positions:
                    return system, pos
        raise AssertionError("a finite galaxy always has a free cell at its edge")

    def spawn_dreadnought(self) -> str:
        """Spawn the Dreadnought system beyond the deepest system with room beside it.

        Idempotent: returns existing system name if already spawned.
        """
        if self.dreadnought_system is not None:
            return self.dreadnought_system

        rng = random.Random(self.seed ^ 0xDEAD0000)

        parent, (gx, gy) = self._deepest_free_position(rng)
        name = DREADNOUGHT_SYSTEM_NAME
        self._used_names.add(name)

        loc = Location(
            DREADNOUGHT_LOCATION_NAME,
            "derelict",
            environment={"vacuum": 1, "low_gravity": 1},
            system_name=name,
            depth=_jumps_from_home(gx, gy),
        )
        loc.is_dreadnought = True
        system = StarSystem(
            name,
            [loc],
            depth=_jumps_from_home(gx, gy),
            star_type="red_supergiant",
            gx=gx,
            gy=gy,
        )
        self.systems[name] = system
        self._occupied_positions[(gx, gy)] = name

        # Bidirectional connection
        fuel = 30
        system.connections[parent.name] = fuel
        parent.connections[name] = fuel

        # Dead end - won't expand further
        self._generated_frontiers.add(name)
        # Unexplored frontier - travel cost 2
        self._unexplored_frontier.add(name)

        self.dreadnought_system = name
        return name
