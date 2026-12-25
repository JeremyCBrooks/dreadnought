"""How the galaxy changes with distance from home: who is out there, in what numbers, and what a place is like.

Everything that scales with depth reads this table, so the whole difficulty
curve can be seen, and changed, in one place. What turns up where is up to the
``min_depth`` of each creature, community and item.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from world.galaxy import Location


@dataclass(frozen=True, slots=True)
class Region:
    """A stretch of the galaxy, from *from_depth* jumps out to where the next begins."""

    from_depth: int
    name: str  # neighbours may share one: the numbers climb faster than the scenery changes
    arrival: str  # what the player is told on first getting there
    per_room: int  # most encounters in one room
    per_place: int  # most creatures in one place
    boarding_chance: float  # that pirates are waiting in a system reached with cargo aboard
    boarders: tuple[int, int]  # fewest and most pirates aboard their craft


_HOME = ("The Home Reaches", "These are the systems you know.")
_BELT = (
    "The Contested Belt",
    "You enter the Contested Belt. Rivals fight over these wrecks: more trouble, and better gear for whoever survives.",
)
_DEEP = (
    "The Deep",
    "You enter the Deep. Few ships come this far, and fewer go home. What they carried is still here.",
)

REGIONS: tuple[Region, ...] = (
    Region(0, *_HOME, per_room=1, per_place=4, boarding_chance=0.2, boarders=(1, 2)),
    Region(1, *_HOME, per_room=1, per_place=6, boarding_chance=0.25, boarders=(1, 3)),
    Region(2, *_BELT, per_room=2, per_place=8, boarding_chance=0.3, boarders=(2, 3)),
    Region(3, *_BELT, per_room=2, per_place=10, boarding_chance=0.35, boarders=(2, 4)),
    Region(4, *_DEEP, per_room=3, per_place=13, boarding_chance=0.4, boarders=(3, 5)),
    Region(6, *_DEEP, per_room=3, per_place=16, boarding_chance=0.5, boarders=(4, 6)),
)

# Wherever the search happens to end, the last fight is the same size.
DREADNOUGHT_REGION = Region(0, "The Dreadnought", "", per_room=2, per_place=12, boarding_chance=0.0, boarders=(0, 0))


def region_at(depth: int) -> Region:
    """The region a place *depth* jumps from home lies in."""
    return next(region for region in reversed(REGIONS) if region.from_depth <= depth)


def region_of(location: Location | None, depth: int) -> Region:
    """What governs *location*, *depth* jumps out: its region, unless it is the Dreadnought, which is its own."""
    return DREADNOUGHT_REGION if getattr(location, "is_dreadnought", False) else region_at(depth)
