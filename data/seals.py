"""Why a room was sealed, and what still shows it: stories, occupants and clues (see docs/design/sealed-rooms.md).

A clue never lies: it is only used where its story allows. The door shows one
that leaves two stories, one dangerous and one harmless. A trace on the deck and
something to investigate each rule out one more.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

QUARANTINE = "quarantine"
MALFUNCTION = "malfunction"
CAPTIVE = "captive"
HOARD = "hoard"

# What a scanner makes of a room through its walls.
ALIVE, MOVING, NOTHING = "alive", "moving", "nothing"


@dataclass(frozen=True, slots=True)
class Story:
    """Why a room is sealed, and who is in it."""

    name: str
    weight: int  # how often, next to the others
    reading: str  # ALIVE, MOVING or NOTHING
    # (fewest jumps from home, species found from there on): the deepest entry reached applies.
    occupants: tuple[tuple[int, tuple[str, ...]], ...] = ()
    hostile: bool = True  # whether they are a danger; if not, they need air, and are grateful
    greeting: str = "Something moves in there!"  # logged when the door opens on them

    def species_at(self, depth: int) -> tuple[str, ...]:
        """Who may be in there *depth* jumps from home."""
        reached = [species for from_depth, species in self.occupants if from_depth <= depth]
        return reached[-1] if reached else ()


STORIES: tuple[Story, ...] = (
    Story(
        QUARANTINE,
        weight=30,
        reading=ALIVE,
        occupants=(
            (0, ("Vent Lurker", "Feral Hound")),
            (1, ("Vent Lurker", "Acid Slime")),
            (2, ("Acid Slime", "Brood Mother", "Shade")),
        ),
    ),
    Story(
        MALFUNCTION,
        weight=20,
        reading=MOVING,
        occupants=(
            (0, ("Security Drone", "Bot")),
            (1, ("Security Drone", "Demolition Drone")),
            (2, ("Warden", "Security Drone", "Demolition Drone")),
        ),
    ),
    # Always a person: a cat doesn't strike a door three times, and no clue may lie.
    Story(
        CAPTIVE,
        weight=25,
        reading=ALIVE,
        occupants=((0, ("Captive",)),),
        hostile=False,
        greeting="Someone is in there, shielding their eyes from the light.",
    ),
    Story(HOARD, weight=25, reading=NOTHING),
)

# A captive's thanks is something found this many jumps further out than they were.
GIFT_FROM_BEYOND = 2

STORY_BY_NAME: dict[str, Story] = {s.name: s for s in STORIES}


@dataclass(frozen=True, slots=True)
class DoorClue:
    """What was done to the door itself."""

    text: str
    fits: frozenset[str]


_KEPT_SHUT = frozenset({QUARANTINE, HOARD})  # somebody wanted people kept out
_WANTS_OUT = frozenset({MALFUNCTION, CAPTIVE})  # something in there wants out

DOOR_CLUES: tuple[DoorClue, ...] = (
    DoorClue('"KEEP OUT", in the captain\'s hand.', _KEPT_SHUT),
    DoorClue("It was chained as well. Someone has cut the chain.", _KEPT_SHUT),
    DoorClue("Somebody began to weld the frame, and ran out of time halfway round.", _KEPT_SHUT),
    DoorClue("It is dented from within, every dent at the same height.", _WANTS_OUT),
    DoorClue("It shakes: three blows, a pause, three blows.", _WANTS_OUT),
    DoorClue("The call light beside it goes on and off. Something in there keeps setting it off.", _WANTS_OUT),
)


@dataclass(frozen=True, slots=True)
class TraceForm:
    """Marks on the deck leading to the door ("trail") or in front of it ("patch"). They fit every story but one."""

    rules_out: str
    shape: Literal["trail", "patch"]
    chars: str
    color: tuple[int, int, int]
    notice: str  # logged when it first comes into view
    meaning: str  # what a closer look tells


_BLOOD, _DUST = (140, 25, 20), (125, 120, 105)

TRACES: tuple[TraceForm, ...] = (
    TraceForm(
        HOARD,
        "trail",
        ",'`.",
        _BLOOD,
        "A trail of dried blood runs along the deck to a bolted door.",
        "It took several people to force something through that door. It fought them, and one bled all the way here.",
    ),
    TraceForm(
        HOARD,
        "patch",
        "\"'",
        (150, 150, 160),
        "The deck in front of a bolted door is badly gouged.",
        "Boots braced against the deck, over and over: something was shoved in there, struggling.",
    ),
    TraceForm(
        CAPTIVE,
        "patch",
        ":",
        _DUST,
        "Dust lies thick in front of a bolted door.",
        "Not one footprint. Nobody has brought food or water here for months.",
    ),
    TraceForm(
        CAPTIVE,
        "trail",
        ":;",
        _DUST,
        "Old boot prints lead away from a bolted door.",
        "One set, long filled with dust. Nobody ever came back to look after whoever might be in there.",
    ),
    TraceForm(
        MALFUNCTION,
        "patch",
        "~",
        (190, 130, 50),
        "Cables have been torn out of the wall beside a bolted door.",
        "The charging lines to that room, cut long ago. No machine in there is still running.",
    ),
    TraceForm(
        MALFUNCTION,
        "trail",
        "~-",
        (190, 130, 50),
        "A dead power line snakes along the deck from a bolted door.",
        "The charging line to that room, cut and dragged clear months ago. No machine in there is still running.",
    ),
    TraceForm(
        QUARANTINE,
        "patch",
        ".:",
        (210, 210, 190),
        "White powder has been spread in front of a bolted door.",
        "Vermin powder, laid weeks ago. Nothing that crawls has crossed it, in or out.",
    ),
    TraceForm(
        QUARANTINE,
        "trail",
        "'",
        (210, 210, 230),
        "A line of chalk ticks runs along the deck to a bolted door.",
        "The marks of a pest sweep, every one of them clean, right up to the door.",
    ),
)


@dataclass(frozen=True, slots=True)
class ProbeForm:
    """Something to spend time on near the door, or listening at it. What it tells fits every story but one.

    A scan can find it out too, from a distance: it must not say what the player did to learn it.
    """

    rules_out: str
    source: Literal["body", "terminal", "listen"]
    finding: str


# What there is to see of each source of a finding: glyph, colour, name, and what is logged at first sight.
PROBE_OBJECTS: dict[str, tuple[str, tuple[int, int, int], str, str]] = {
    "body": ("%", (170, 140, 120), "Body", "A body lies slumped near a bolted door."),
    "terminal": ("&", (120, 200, 160), "Corridor Terminal", "A terminal by a bolted door still has power."),
}

PROBES: tuple[ProbeForm, ...] = (
    ProbeForm(HOARD, "body", 'On the dead hand, in marker: "ONE INSIDE. STILL MOVING."'),
    ProbeForm(HOARD, "terminal", "The occupancy counter for that room reads: 1."),
    ProbeForm(HOARD, "listen", "Something shifts its weight on the other side."),
    ProbeForm(CAPTIVE, "body", "Her crew list, every name on it crossed off. There was nobody left to lock up."),
    ProbeForm(CAPTIVE, "terminal", "The crew log accounts for everyone aboard. None of them is in that room."),
    ProbeForm(CAPTIVE, "listen", "No voice in there, not even a whisper. Nobody calls for help."),
    ProbeForm(MALFUNCTION, "body", 'An engineer. The end of her checklist: "Nothing with a motor left in there."'),
    ProbeForm(MALFUNCTION, "terminal", "Every machine aboard is accounted for, and none of them is in that room."),
    ProbeForm(MALFUNCTION, "listen", "No hum, no servos, no fans. Whatever is in there, it is not a machine."),
    ProbeForm(QUARANTINE, "body", "A medic. Her quarantine kit is still in its wrapping: she never needed it."),
    ProbeForm(QUARANTINE, "terminal", "The last sweep of that room found no vermin, no spores and no growths."),
    ProbeForm(QUARANTINE, "listen", "Nothing prowls or scrabbles in there. If anything moves, it has no claws."),
)

# What a scan says of the room, by what is in it: a basic scanner only tells something from nothing.
_NOT_JUST_CRATES = "The scan shows something in the sealed room besides what is stored there, but cannot place it."
BASIC_READINGS: dict[str, str] = {
    ALIVE: _NOT_JUST_CRATES,
    MOVING: _NOT_JUST_CRATES,
    NOTHING: "The scan shows nothing in the sealed room but what is stored there.",
}
FULL_READINGS: dict[str, str] = {
    ALIVE: "The scan shows something alive in the sealed room, but cannot place it.",
    MOVING: "The scan shows something moving in the sealed room, but cannot place it. It has no life signs.",
    NOTHING: "The scan shows nothing in the sealed room but what is stored there.",
}
