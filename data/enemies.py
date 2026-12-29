"""Creature definitions: the galaxy's menagerie, from boarding pirates to ship's cats.

Everything a creature is and does lives here as data: how common it is and
how deep it starts turning up (``spawn_weight``, ``min_depth``, ``group``),
how it treats the player (``temperament``) and any special trait (a built-in
weapon, an immunity, a death throe, a glow, a disguise, chores it keeps
doing). The AI and spawners only interpret these fields.

Creatures are never scattered at random: each place holds one *community*
(``COMMUNITIES``), a set of creatures that plausibly share it, and some
communities are peaceful.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, replace
from typing import Literal

from data.names import WRECK_LOC_TYPE

# Not location types: the crews of pirate boarding craft, and the Dreadnought itself.
BOARDING = "boarding"
DREADNOUGHT = "dreadnought"

# What a stowaway gets up to between jumps (see game.shipboard).
MISCHIEF: frozenset[str] = frozenset({"chew_hull", "eat_cargo"})

# Upkeep a creature may keep doing while it wanders (see game.creatures).
CHORES: frozenset[str] = frozenset({"close_doors", "seal_breaches", "scavenge"})

_AI_CONFIG_KEYS: tuple[str, ...] = (
    "ai_initial_state",
    "aggro_distance",
    "sleep_aggro_distance",
    "can_open_doors",
    "flee_threshold",
    "memory_turns",
    "vision_radius",
    "move_speed",
    "can_steal",
    "temperament",
)

_ORGANIC_RED = (140, 20, 20)
_MACHINE_OIL = (50, 50, 60)
_INSECT_GREEN = (90, 140, 40)


@dataclass(frozen=True, slots=True)
class Temperament:
    """How a creature treats the player.

    on_sight: what it does on noticing the player ("hunt", "flee", "follow", or nothing).
    attacks: whether it ever fights (cornered or provoked).
    when_hurt: the temperament it takes on once the player hurts it.
    """

    on_sight: Literal["hunt", "flee", "follow"] | None
    attacks: bool
    when_hurt: str | None = None

    @property
    def attacks_on_sight(self) -> bool:
        return self.on_sight == "hunt"


TEMPERAMENTS: dict[str, Temperament] = {
    "hostile": Temperament(on_sight="hunt", attacks=True),
    # Minds its own business; strike it and it fights to the end.
    "territorial": Temperament(on_sight=None, attacks=True, when_hurt="hostile"),
    "skittish": Temperament(on_sight="flee", attacks=False),
    "docile": Temperament(on_sight=None, attacks=False, when_hurt="skittish"),
    "friendly": Temperament(on_sight="follow", attacks=False, when_hurt="skittish"),
}


@dataclass(frozen=True, slots=True)
class DeathEffect:
    """A hazard released on whoever stands next to the creature when it dies."""

    hazard: str  # a key of data.hazards.HAZARD_BY_TYPE
    message: str  # "{name}" is the creature's name


@dataclass(frozen=True, slots=True)
class Service:
    """Something a creature does for the player who interacts with it (see game.creatures)."""

    kind: str  # "heal", "nav_hint", "trade" or "reward"
    uses: int | None = None  # how many times, or None for as often as asked
    strength: int = 0  # e.g. HP restored per heal


@dataclass(frozen=True, slots=True)
class Stowaway:
    """A chance to slip into the player's cargo on the way out, and what it does once aboard."""

    chance: float
    mischief: str  # a MISCHIEF entry


@dataclass(frozen=True, slots=True)
class Brood:
    """Young a stationary mother keeps birthing while she is awake."""

    species: str
    every: int  # turns between births
    max: int  # most of *species* she lets live in one place


@dataclass(frozen=True, slots=True)
class EnemyDef:
    char: str
    color: tuple[int, int, int]
    name: str
    hp: int
    defense: int
    power: int
    organic: bool
    gore_color: tuple[int, int, int]
    description: str = ""
    kill_verb: str = "Killed"  # opens the epitaph of a player it kills: "Mauled" by a Feral Hound
    # --- Behaviour ---
    ai_initial_state: str = "wandering"
    aggro_distance: int = 8
    sleep_aggro_distance: int = 3
    can_open_doors: bool = False
    flee_threshold: float = 0.0  # share of its health at which it runs; at least 1/hp, or it never does
    memory_turns: int = 15
    vision_radius: int = 8
    move_speed: int = 4  # 0 never moves
    temperament: str = "hostile"
    # --- How common, how deep, in what numbers ---
    min_depth: int = 0
    spawn_weight: int = 10
    group: tuple[int, int] = (1, 1)
    max_per_place: int | None = None  # most a single place (or boarding crew) ever holds
    # --- Possessions ---
    loot_table: tuple[tuple[str, float], ...] = ()
    max_inventory: int = 3
    can_steal: bool = False
    natural_weapon: str | None = None  # a data.items.NATURAL_WEAPONS name; never dropped
    # --- Traits ---
    hazard_immunities: tuple[str, ...] = ()
    death_effect: DeathEffect | None = None
    light: tuple[int, tuple[int, int, int]] | None = None  # (radius, colour) it glows with
    disguise: str | None = None  # a floor furnishing it passes for until found out
    chores: tuple[str, ...] = ()
    defends: tuple[str, ...] = ()  # species it turns on you for harming
    unseen_in_dark: bool = False  # only visible when lit or right beside you
    spawns: Brood | None = None
    detonates: bool = False  # blows itself up instead of attacking
    splits: bool = False  # splits in two when hurt
    realm: str = "floor"  # "space": lives and moves only in open space
    service: Service | None = None
    stock: tuple[str, ...] = ()  # what a trader sells (item names)
    stowaway: Stowaway | None = None
    hunts: tuple[str, ...] = ()  # vermin it kills when it is crew, in the hold between jumps or on sight aboard
    timid: bool = False  # runs from anything awake that attacks on sight, unless it hunts it
    crew_limit: int = 0  # how many of its kind will follow a player aboard their ship

    def to_ai_config(self) -> dict[str, object]:
        """The per-creature behaviour config, as plain JSON data (it is saved with the entity)."""
        cfg: dict[str, object] = {k: getattr(self, k) for k in _AI_CONFIG_KEYS}
        cfg["species"] = self.name
        if self.disguise:
            cfg["ai_initial_state"] = "lurking"
        optional: dict[str, object] = {
            "hazard_immunities": list(self.hazard_immunities),
            "chores": list(self.chores),
            "death_effect": (
                {"hazard": self.death_effect.hazard, "message": self.death_effect.message}
                if self.death_effect
                else None
            ),
            "light": [self.light[0], list(self.light[1])] if self.light else None,
            "defends": list(self.defends),
            "unseen_in_dark": self.unseen_in_dark,
            "hidden": self.unseen_in_dark,
            "spawns": {"species": self.spawns.species, "every": self.spawns.every, "max": self.spawns.max}
            if self.spawns
            else None,
            "detonates": self.detonates,
            "splits": self.splits,
            "realm": self.realm if self.realm != "floor" else None,
            "service": self.service.kind if self.service else None,
            "service_strength": self.service.strength if self.service else None,
            "stock": list(self.stock),
            "stowaway": {"chance": self.stowaway.chance, "mischief": self.stowaway.mischief} if self.stowaway else None,
            "hunts": list(self.hunts),
            "timid": self.timid,
            "crew_limit": self.crew_limit,
        }
        cfg.update({key: value for key, value in optional.items() if value})
        if self.service and self.service.uses is not None:
            cfg["charges"] = self.service.uses
        if self.service and self.service.kind == "trade":
            cfg["credit"] = 0
        return cfg


_PIRATE_LOOT: tuple[tuple[str, float], ...] = (
    ("Med-kit", 0.4),
    ("Bent Pipe", 0.3),
    ("Stun Baton", 0.15),
    ("Low-power Blaster", 0.15),
    ("O2 Canister", 0.2),
)

_PIRATE_BASE = EnemyDef(
    char="p",
    color=(0, 0, 0),
    name="",
    hp=5,
    defense=1,
    power=3,
    organic=True,
    gore_color=(0, 0, 0),
    description="",
    kill_verb="Cut down",
    aggro_distance=8,
    sleep_aggro_distance=4,
    can_open_doors=True,
    flee_threshold=0.3,
    memory_turns=15,
    vision_radius=8,
    move_speed=4,
    spawn_weight=4,
    loot_table=_PIRATE_LOOT,
    can_steal=True,
)

ENEMIES: list[EnemyDef] = [
    # ---- Vermin and old machines: the background hum of any ruin ----
    EnemyDef(
        char="r",
        color=(127, 127, 0),
        name="Rat",
        kill_verb="Gnawed to death",
        hp=1,
        defense=0,
        power=1,
        organic=True,
        gore_color=_ORGANIC_RED,
        description="A ship rat, fat on ration packs and wiring insulation.",
        aggro_distance=5,
        sleep_aggro_distance=2,
        memory_turns=12,
        vision_radius=6,
        move_speed=6,
        stowaway=Stowaway(chance=0.25, mischief="eat_cargo"),
    ),
    EnemyDef(
        char="b",
        color=(127, 0, 180),
        name="Bot",
        kill_verb="Battered to death",
        hp=3,
        defense=0,
        power=2,
        organic=False,
        gore_color=_MACHINE_OIL,
        description="A worker bot whose task list was overwritten with something hostile.",
        can_open_doors=True,
        memory_turns=20,
        move_speed=3,
        spawn_weight=8,
        loot_table=(("Repair Kit", 0.3),),
    ),
    # ---- Pirates: raiders in ruins, and the crews of boarding craft ----
    replace(
        _PIRATE_BASE,
        name="Pirate",
        color=(200, 50, 50),
        gore_color=_ORGANIC_RED,
        description="A human raider in patched armour, eyeing your pack.",
    ),
    replace(
        _PIRATE_BASE,
        name="Xeno Pirate",
        color=(50, 200, 50),
        gore_color=(30, 120, 30),
        description="A green-skinned raider from the outer colonies, quick with a blade and quicker with your gear.",
    ),
    replace(
        _PIRATE_BASE,
        name="Vek Pirate",
        color=(50, 80, 200),
        gore_color=(30, 40, 140),
        description="A blue-scaled Vek raider. Vek crews strip a ship to the frame.",
    ),
    EnemyDef(
        char="p",
        color=(180, 150, 150),
        name="Mech Pirate",
        kill_verb="Cut down",
        hp=6,
        defense=2,
        power=3,
        organic=False,
        gore_color=_MACHINE_OIL,
        description="A pirate more machine than man, every limb a salvaged prosthetic.",
        sleep_aggro_distance=4,
        can_open_doors=True,
        flee_threshold=0.2,
        memory_turns=20,
        move_speed=3,
        min_depth=1,
        spawn_weight=3,
        loot_table=(("Repair Kit", 0.4), ("Low-power Blaster", 0.3), ("Shotgun", 0.1)),
    ),
    EnemyDef(
        char="P",
        color=(220, 140, 60),
        name="Breacher",
        kill_verb="Cut down",
        max_per_place=1,
        min_depth=2,
        hp=9,
        defense=3,
        power=4,
        organic=True,
        gore_color=_ORGANIC_RED,
        description=(
            "A boarding specialist in breach armour, a demolition charge strapped to its chest. "
            "Don't be standing next to it when it goes down."
        ),
        sleep_aggro_distance=4,
        can_open_doors=True,
        memory_turns=20,
        move_speed=2,
        spawn_weight=1,
        loot_table=(("Hull Patch", 0.5), ("Repair Kit", 0.4)),
        death_effect=DeathEffect(hazard="explosive", message="The {name}'s demolition charge detonates!"),
    ),
    # ---- Station security, still on duty ----
    EnemyDef(
        char="d",
        color=(150, 150, 200),
        name="Security Drone",
        kill_verb="Shocked to death",
        hp=4,
        defense=0,
        power=3,
        organic=False,
        gore_color=_MACHINE_OIL,
        description="A floating security drone, still guarding corridors nobody walks any more.",
        ai_initial_state="sleeping",
        aggro_distance=10,
        can_open_doors=True,
        memory_turns=30,
        vision_radius=10,
        move_speed=3,
        spawn_weight=6,
        loot_table=(("Repair Kit", 0.3),),
    ),
    EnemyDef(
        char="T",
        color=(200, 190, 90),
        name="Sentry Turret",
        kill_verb="Gunned down",
        max_per_place=4,
        hp=6,
        defense=2,
        power=2,
        organic=False,
        gore_color=_MACHINE_OIL,
        description="A ceiling-mounted sentry turret. It cannot move, but it watches the whole room.",
        ai_initial_state="sleeping",
        sleep_aggro_distance=7,
        memory_turns=5,
        move_speed=0,
        min_depth=1,
        spawn_weight=4,
        natural_weapon="Turret Blaster",
        # Sometimes the gun survives the turret and can be torn off its mount.
        loot_table=(("Sentry Blaster", 0.45),),
    ),
    EnemyDef(
        char="w",
        color=(120, 200, 255),
        name="Arc Wraith",
        kill_verb="Electrocuted",
        max_per_place=3,
        hp=3,
        defense=0,
        power=2,
        organic=False,
        gore_color=(60, 90, 140),
        description=(
            "A knot of living current that crawled out of a ruptured power main. It hungers for anything conductive."
        ),
        aggro_distance=9,
        sleep_aggro_distance=4,
        vision_radius=9,
        move_speed=8,
        min_depth=2,
        spawn_weight=3,
        hazard_immunities=("electric",),
        death_effect=DeathEffect(hazard="electric", message="The {name} collapses in a crackling discharge!"),
        light=(2, (120, 200, 255)),
    ),
    # ---- Things that moved into the dark ----
    EnemyDef(
        char="L",
        color=(120, 170, 90),
        name="Vent Lurker",
        kill_verb="Throttled",
        hp=4,
        defense=0,
        power=3,
        organic=True,
        gore_color=_INSECT_GREEN,
        description="A pale, eyeless thing that nests in leaking ducts. Gas and radiation don't trouble it.",
        ai_initial_state="sleeping",
        aggro_distance=6,
        memory_turns=10,
        vision_radius=6,
        move_speed=5,
        spawn_weight=4,
        hazard_immunities=("gas", "radiation"),
    ),
    EnemyDef(
        char="M",
        color=(200, 120, 60),
        name="Scrap Mimic",
        kill_verb="Torn open",
        max_per_place=2,
        hp=5,
        defense=1,
        power=3,
        organic=True,
        gore_color=(120, 90, 40),
        description="A shell-grower that wears scavenged plating like a hermit crab, and waits for hands to reach in.",
        aggro_distance=6,
        sleep_aggro_distance=1,
        memory_turns=10,
        vision_radius=6,
        min_depth=1,
        spawn_weight=3,
        loot_table=(("Med-kit", 0.3), ("Repair Kit", 0.3)),
        disguise="Crate",
    ),
    EnemyDef(
        char="m",
        color=(170, 170, 140),
        name="Hull Mite",
        kill_verb="Eaten alive",
        hp=1,
        defense=0,
        power=1,
        organic=True,
        gore_color=(110, 110, 70),
        description="A palm-sized mite that lives in vacuum. They drift in swarms and chew through thin plating.",
        aggro_distance=6,
        sleep_aggro_distance=2,
        memory_turns=8,
        vision_radius=6,
        move_speed=6,
        spawn_weight=4,
        group=(3, 5),
        hazard_immunities=("vacuum",),
        stowaway=Stowaway(chance=0.2, mischief="chew_hull"),
    ),
    # ---- Native life of caves and colonies ----
    EnemyDef(
        char="s",
        color=(150, 220, 60),
        name="Acid Spitter",
        kill_verb="Dissolved",
        hp=3,
        defense=0,
        power=1,
        organic=True,
        gore_color=(90, 160, 40),
        description="A long-necked cave lizard that spits caustic slime from a safe distance.",
        aggro_distance=7,
        flee_threshold=0.35,
        memory_turns=12,
        min_depth=1,
        spawn_weight=4,
        natural_weapon="Acid Spit",
    ),
    EnemyDef(
        char="h",
        color=(170, 120, 80),
        name="Feral Hound",
        kill_verb="Mauled",
        hp=3,
        defense=0,
        power=2,
        organic=True,
        gore_color=_ORGANIC_RED,
        description="A colony guard dog gone wild after the settlers left. Hounds hunt in pairs.",
        aggro_distance=9,
        flee_threshold=0.35,
        vision_radius=9,
        move_speed=6,
        spawn_weight=5,
        group=(2, 2),
    ),
    # ---- Neutral and harmless company ----
    EnemyDef(
        char="j",
        color=(130, 190, 170),
        name="Custodian",
        kill_verb="Tidied away",
        max_per_place=3,
        hp=4,
        defense=1,
        power=2,
        organic=False,
        gore_color=_MACHINE_OIL,
        description=(
            "A maintenance unit still running its rounds, closing doors and welding breaches. "
            "It minds its own business unless you damage it."
        ),
        temperament="territorial",
        aggro_distance=6,
        sleep_aggro_distance=2,
        can_open_doors=True,
        memory_turns=10,
        vision_radius=6,
        move_speed=3,
        spawn_weight=4,
        loot_table=(("Hull Patch", 0.4), ("Repair Kit", 0.3)),
        chores=("seal_breaches", "close_doors"),
    ),
    EnemyDef(
        char="@",  # a person, like you; the colour tells you apart
        color=(120, 200, 150),
        name="Colonist",
        kill_verb="Beaten to death",
        hp=4,
        defense=0,
        power=2,
        organic=True,
        gore_color=_ORGANIC_RED,
        description=(
            "A settler who stayed on after the evacuation. Wary of strangers, but no threat unless you start one."
        ),
        temperament="territorial",
        aggro_distance=6,
        can_open_doors=True,
        flee_threshold=0.4,
        spawn_weight=6,
        group=(1, 2),
        loot_table=(("Med-kit", 0.3), ("O2 Canister", 0.2)),
        defends=("Colonist", "Bloat Grazer", "Ship's Cat"),
    ),
    EnemyDef(
        char="∞",  # wings; the sun glyph reads as a light or reactor core
        color=(255, 230, 140),
        name="Glowmoth",
        hp=1,
        defense=0,
        power=0,
        organic=True,
        gore_color=(200, 180, 90),
        description="A moth the size of your hand, its abdomen glowing like a lamp. They gather in dark places.",
        temperament="docile",
        aggro_distance=5,
        sleep_aggro_distance=2,
        memory_turns=5,
        vision_radius=6,
        move_speed=3,
        spawn_weight=3,
        group=(1, 3),
        light=(4, (255, 210, 120)),
    ),
    EnemyDef(
        char="g",
        color=(150, 130, 110),
        name="Lithovore",
        hp=4,
        defense=1,
        power=1,
        organic=True,
        gore_color=(120, 80, 50),
        description=(
            "A slow rock-grazer that cracks ice for its oxygen. Its gut sacs are full of it, if you can catch one."
        ),
        temperament="skittish",
        aggro_distance=6,
        memory_turns=8,
        vision_radius=7,
        move_speed=3,
        spawn_weight=4,
        loot_table=(("O2 Canister", 0.6),),
    ),
    EnemyDef(
        char="o",
        color=(190, 140, 200),
        name="Spore Drifter",
        hp=2,
        defense=0,
        power=0,
        organic=True,
        gore_color=(150, 110, 170),
        description="A drifting puffball, harmless to look at. It bursts into a choking cloud when popped.",
        temperament="docile",
        aggro_distance=4,
        vision_radius=5,
        move_speed=2,
        spawn_weight=4,
        group=(1, 2),
        death_effect=DeathEffect(hazard="gas", message="The {name} bursts in a cloud of spores!"),
    ),
    EnemyDef(
        char="f",
        color=(230, 180, 90),
        name="Ship's Cat",
        max_per_place=2,
        hp=2,
        defense=0,
        power=1,
        organic=True,
        gore_color=_ORGANIC_RED,
        description="A ship's cat. It decides, after some consideration, that you are acceptable company.",
        temperament="friendly",
        aggro_distance=6,
        vision_radius=8,
        move_speed=5,
        hunts=("Rat", "Hull Mite"),
        timid=True,
        crew_limit=5,
        spawn_weight=2,
    ),
    # ---- Additions: the heavy, the harmless and the hard-shelled ----
    EnemyDef(
        char="W",
        color=(170, 170, 210),
        name="Warden",
        kill_verb="Gunned down",
        max_per_place=1,
        hp=12,
        defense=3,
        power=4,
        organic=False,
        gore_color=_MACHINE_OIL,
        description=(
            "A security mech built to hold a corridor on its own. Slow, armoured, and its stun cannon hits like a door."
        ),
        ai_initial_state="sleeping",
        sleep_aggro_distance=5,
        can_open_doors=True,
        memory_turns=25,
        move_speed=2,
        min_depth=2,
        spawn_weight=2,
        natural_weapon="Stun Cannon",
        loot_table=(("Repair Kit", 0.6), ("Hull Patch", 0.3)),
    ),
    EnemyDef(
        char="\u03b5",
        color=(170, 160, 210),
        name="Echo Flitter",
        hp=1,
        defense=0,
        power=0,
        organic=True,
        gore_color=(110, 90, 140),
        description="A flock of cave flyers that navigate by clicks. They scatter at the first sound of boots.",
        temperament="skittish",
        aggro_distance=6,
        memory_turns=5,
        move_speed=7,
        spawn_weight=3,
        group=(3, 5),
    ),
    EnemyDef(
        char="B",
        color=(150, 90, 50),
        name="Rust Beetle",
        kill_verb="Crushed",
        hp=6,
        defense=3,
        power=1,
        organic=True,
        gore_color=(110, 70, 40),
        description="A beetle with a shell of rust and oxidised plating. Hard to hurt, slow to hurt you.",
        aggro_distance=5,
        memory_turns=10,
        vision_radius=6,
        move_speed=2,
        spawn_weight=3,
        group=(1, 2),
    ),
    EnemyDef(
        char="q",
        color=(210, 170, 150),
        name="Bloat Grazer",
        max_per_place=4,
        hp=5,
        defense=0,
        power=0,
        organic=True,
        gore_color=_ORGANIC_RED,
        description=(
            "Colony livestock, round as a barrel and about as quick. Its meat would patch you up, "
            "but the settlers are fond of it."
        ),
        temperament="docile",
        aggro_distance=4,
        move_speed=2,
        spawn_weight=5,
        group=(2, 3),
        loot_table=(("Med-kit", 0.8),),
    ),
    EnemyDef(
        char="p",
        color=(255, 200, 60),
        name="Pirate Captain",
        kill_verb="Cut down",
        max_per_place=1,
        hp=10,
        defense=2,
        power=4,
        organic=True,
        gore_color=_ORGANIC_RED,
        description="The one the others answer to: a long coat, a short temper, and the crew's best shotgun.",
        sleep_aggro_distance=4,
        can_open_doors=True,
        flee_threshold=0.2,
        memory_turns=20,
        min_depth=2,
        spawn_weight=1,
        loot_table=(("Shotgun", 1.0), ("Med-kit", 0.5)),
        max_inventory=3,
        can_steal=True,
    ),
    # ---- Additions: things with tricks ----
    EnemyDef(
        char="S",
        color=(90, 90, 150),
        name="Shade",
        kill_verb="Killed in the dark",
        hp=5,
        defense=0,
        power=3,
        organic=True,
        gore_color=(40, 40, 60),
        description=(
            "Something that only exists at the edge of the light. You see it when it is lit, or when it touches you."
        ),
        aggro_distance=6,
        memory_turns=12,
        move_speed=5,
        spawn_weight=3,
        unseen_in_dark=True,
    ),
    EnemyDef(
        char="\u03a9",
        color=(200, 120, 160),
        name="Brood Mother",
        kill_verb="Devoured",
        max_per_place=1,
        hp=14,
        defense=1,
        power=2,
        organic=True,
        gore_color=_INSECT_GREEN,
        description=(
            "A bloated queen fused to the deck, birthing hull mites from a sac the size of a crate. Kill her first."
        ),
        ai_initial_state="sleeping",
        sleep_aggro_distance=7,
        memory_turns=10,
        move_speed=0,
        min_depth=2,
        spawn_weight=1,
        spawns=Brood(species="Hull Mite", every=4, max=6),
    ),
    EnemyDef(
        char="\u03b4",
        color=(230, 120, 80),
        name="Demolition Drone",
        hp=2,
        defense=0,
        power=0,
        organic=False,
        gore_color=_MACHINE_OIL,
        description="A mining charge with rotors. It flies at you and goes off. Shoot it before it gets close.",
        aggro_distance=9,
        vision_radius=9,
        move_speed=6,
        min_depth=1,
        spawn_weight=3,
        detonates=True,
        death_effect=DeathEffect(hazard="explosive", message="The {name} detonates!"),
    ),
    EnemyDef(
        char="J",
        color=(120, 220, 120),
        name="Acid Slime",
        kill_verb="Dissolved",
        max_per_place=8,
        hp=8,
        defense=0,
        power=2,
        organic=True,
        gore_color=(90, 160, 40),
        description="A sloshing mass of acid. Every blow just makes more of it.",
        aggro_distance=6,
        memory_turns=10,
        vision_radius=6,
        move_speed=3,
        min_depth=1,
        spawn_weight=3,
        splits=True,
    ),
    EnemyDef(
        char="\u00a7",
        color=(160, 70, 110),
        name="Hull Leech",
        kill_verb="Drained",
        hp=3,
        defense=0,
        power=2,
        organic=True,
        gore_color=(110, 40, 70),
        description="A leech that grazes on hull plating in hard vacuum. It never comes inside, but outside is its.",
        memory_turns=12,
        move_speed=4,
        spawn_weight=3,
        hazard_immunities=("vacuum",),
        realm="space",
    ),
    EnemyDef(
        char="@",
        color=(230, 150, 60),
        name="Rival Scavenger",
        kill_verb="Beaten to death",
        max_per_place=1,
        hp=6,
        defense=1,
        power=3,
        organic=True,
        gore_color=_ORGANIC_RED,
        description="Another salvager working the same wreck. They'll empty every crate before you if you let them.",
        temperament="territorial",
        can_open_doors=True,
        flee_threshold=0.4,
        spawn_weight=3,
        loot_table=(("Repair Kit", 0.4), ("Med-kit", 0.3)),
        max_inventory=6,
        chores=("scavenge",),
    ),
    # ---- Additions: the Dreadnought's own, and creatures you can deal with ----
    EnemyDef(
        char="\u03a6",  # an orb with a burning core
        color=(180, 255, 140),
        name="Reactor Wisp",
        kill_verb="Burned to death",
        hp=4,
        defense=0,
        power=3,
        organic=False,
        gore_color=(90, 140, 70),
        description="A mote of the Dreadnought's reactor that came loose and learned to hunt. It burns on the way out.",
        aggro_distance=9,
        vision_radius=9,
        move_speed=6,
        spawn_weight=4,
        hazard_immunities=("radiation", "electric"),
        death_effect=DeathEffect(hazard="radiation", message="The {name} bursts in a wash of radiation!"),
        light=(3, (180, 255, 140)),
    ),
    EnemyDef(
        char="\u2665",
        color=(255, 120, 130),
        name="Medic Drone",
        max_per_place=1,
        hp=4,
        defense=0,
        power=0,
        organic=False,
        gore_color=_MACHINE_OIL,
        description=(
            "A first-aid drone still making its rounds. It will patch up anyone who asks politely, while it lasts."
        ),
        temperament="docile",
        move_speed=3,
        spawn_weight=3,
        service=Service(kind="heal", uses=3, strength=5),
    ),
    EnemyDef(
        char="@",
        color=(180, 180, 230),
        name="Hermit",
        kill_verb="Beaten to death",
        max_per_place=1,
        hp=6,
        defense=0,
        power=2,
        organic=True,
        gore_color=_ORGANIC_RED,
        description="Someone who came out here to be left alone. Leave them alone and they might tell you something.",
        temperament="territorial",
        move_speed=3,
        spawn_weight=2,
        service=Service(kind="nav_hint"),
    ),
    EnemyDef(
        char="@",
        color=(255, 215, 0),
        name="Trader",
        max_per_place=1,
        hp=8,
        defense=2,
        power=0,
        organic=True,
        gore_color=_ORGANIC_RED,
        description="A travelling merchant with a heavy pack. Sell them what you don't need, buy what you do.",
        temperament="docile",
        can_open_doors=True,
        move_speed=3,
        spawn_weight=3,
        service=Service(kind="trade"),
        stock=("Med-kit", "Repair Kit", "O2 Canister", "Hull Patch", "Low-power Blaster", "Advanced Scanner"),
    ),
    # Only ever found in a sealed room (see data.seals), and with no air of their own.
    EnemyDef(
        char="@",
        color=(255, 170, 120),
        name="Captive",
        max_per_place=1,
        hp=4,
        defense=0,
        power=0,
        organic=True,
        gore_color=_ORGANIC_RED,
        description="Someone who was locked in and left behind. They have been waiting for that door to open.",
        temperament="docile",
        move_speed=3,
        service=Service(kind="reward"),
    ),
]

_ENEMIES_BY_NAME: dict[str, EnemyDef] = {e.name: e for e in ENEMIES}

assert len(_ENEMIES_BY_NAME) == len(ENEMIES), "Duplicate enemy name detected"


def enemy_by_name(name: str) -> EnemyDef:
    """Look up an EnemyDef by its name. Raises KeyError if not found."""
    return _ENEMIES_BY_NAME[name]


def description_of(species: str) -> str:
    """The field-guide description of *species*, or "" for anything not on the roster."""
    creature = _ENEMIES_BY_NAME.get(species)
    return creature.description if creature else ""


@dataclass(frozen=True, slots=True)
class Community:
    """Creatures that plausibly share a place, and how often a place is like that."""

    name: str
    report: str  # what a mission briefing says about the place
    members: tuple[str, ...]
    weight: int = 10
    min_depth: int = 0  # jumps from home at which places start to be like this
    # Two groups of members at each other's throats: they fight one another as readily as the player.
    sides: tuple[tuple[str, ...], tuple[str, ...]] | None = None

    @property
    def peaceful(self) -> bool:
        """True when nothing here attacks on sight."""
        return not any(TEMPERAMENTS[_ENEMIES_BY_NAME[name].temperament].attacks_on_sight for name in self.members)

    def creatures(self, depth: int) -> list[EnemyDef]:
        """Members that have come up as shallow as *depth*."""
        return [c for c in (_ENEMIES_BY_NAME[name] for name in self.members) if depth >= c.min_depth]


_PIRATE_CREWS = ("Pirate", "Xeno Pirate", "Vek Pirate")
_PIRATE_BAND = (*_PIRATE_CREWS, "Mech Pirate", "Pirate Captain")
_WRECK_MACHINES = ("Bot", "Security Drone", "Sentry Turret")
_STATION_SECURITY = ("Security Drone", "Sentry Turret", "Warden")
_BURROWERS = ("Hull Mite", "Acid Spitter", "Brood Mother")


def _fought_over(name: str, report: str, ours: tuple[str, ...], theirs: tuple[str, ...], weight: int) -> Community:
    """A place two sides want, found from the Contested Belt outward."""
    return Community(name, report, (*ours, *theirs), weight=weight, min_depth=2, sides=(ours, theirs))


COMMUNITIES: dict[str, tuple[Community, ...]] = {
    "derelict": (
        Community(
            "Silent wreck",
            "Power is out and nothing answers our hails. Readings from the corridors show only small life.",
            ("Glowmoth", "Custodian", "Ship's Cat", "Rival Scavenger", "Trader"),
            weight=15,
        ),
        Community(
            "Rogue systems",
            "Automated defences are still live, and something is running the machines.",
            ("Bot", "Security Drone", "Sentry Turret", "Custodian", "Arc Wraith", "Demolition Drone"),
            weight=25,
        ),
        Community(
            "Pirate hideout",
            "Pirate transponder codes. Someone is using this hulk as a hideout.",
            (*_PIRATE_CREWS, "Mech Pirate", "Pirate Captain", "Rat"),
            weight=25,
        ),
        Community(
            "Infested hulk",
            "Hull integrity is poor and bio-readings are high. Something has nested aboard.",
            (
                "Hull Mite",
                "Vent Lurker",
                "Scrap Mimic",
                "Rat",
                "Glowmoth",
                "Rust Beetle",
                "Shade",
                "Brood Mother",
                "Hull Leech",
            ),
            weight=35,
        ),
        _fought_over(
            "Contested salvage",
            "Weapons fire on the thermals. Pirates want this hulk, and its machines are fighting them for it.",
            _PIRATE_BAND,
            _WRECK_MACHINES,
            weight=45,
        ),
    ),
    "starbase": (
        Community(
            "Skeleton crew",
            "The station is quiet. A few maintenance systems are still running.",
            ("Custodian", "Ship's Cat", "Rival Scavenger", "Medic Drone", "Trader"),
            weight=30,
        ),
        Community(
            "Security lockdown",
            "The station is in lockdown and its security systems are armed.",
            ("Security Drone", "Sentry Turret", "Bot", "Custodian", "Warden"),
            weight=25,
        ),
        Community(
            "Raided",
            "A distress beacon went silent here. Pirates boarded the station.",
            (*_PIRATE_CREWS, "Mech Pirate", "Pirate Captain", "Rat"),
            weight=25,
        ),
        Community(
            "Overgrown vents",
            "Life support failed months ago. Something lives in the ducts.",
            ("Vent Lurker", "Rat", "Scrap Mimic", "Arc Wraith"),
            weight=20,
        ),
        _fought_over(
            "Under siege",
            "Pirates have the station under siege from the inside. Its security is still fighting back.",
            _PIRATE_BAND,
            _STATION_SECURITY,
            weight=45,
        ),
    ),
    "colony": (
        Community(
            "Holdouts",
            "Settlers still live here. They are wary of strangers, but not hostile.",
            ("Colonist", "Bloat Grazer", "Ship's Cat", "Spore Drifter", "Medic Drone", "Trader"),
            weight=35,
        ),
        Community(
            "Gone wild",
            "The settlers are gone. Their animals stayed.",
            ("Feral Hound", "Rat", "Ship's Cat", "Spore Drifter"),
            weight=35,
        ),
        Community(
            "Overrun",
            "Cave fauna have moved into the settlement.",
            ("Acid Spitter", "Feral Hound", "Rat", "Spore Drifter", "Acid Slime"),
            weight=30,
        ),
        _fought_over(
            "Pirate raid",
            "A distress call, on a loop: a pirate raid. The settlers are holding out, and would welcome help.",
            _PIRATE_CREWS,
            ("Colonist",),
            weight=40,
        ),
    ),
    "asteroid": (
        Community(
            "Quiet rock",
            "Mineral readings only. Native grazers, nothing larger.",
            ("Lithovore", "Glowmoth", "Spore Drifter", "Echo Flitter", "Hermit"),
            weight=30,
        ),
        Community(
            "Pirate den",
            "Pirate traffic logged here. The tunnels make a good hideout.",
            (*_PIRATE_CREWS, "Pirate Captain", "Hull Mite"),
            weight=30,
        ),
        Community(
            "Mite nest",
            "The rock is riddled with tunnels, and something is chewing.",
            ("Hull Mite", "Acid Spitter", "Lithovore", "Glowmoth"),
            weight=40,
        ),
        _fought_over(
            "Broken nest",
            "Pirates dug their hideout into a nest. By the sound of it, the fight for the tunnels isn't over.",
            _PIRATE_BAND,
            _BURROWERS,
            weight=40,
        ),
    ),
    BOARDING: (
        Community("Boarding crew", "", (*_PIRATE_CREWS, "Breacher")),
        Community("Veteran crew", "", (*_PIRATE_BAND, "Breacher"), weight=15, min_depth=2),
    ),
    WRECK_LOC_TYPE: (
        Community(
            "Mite colony",
            "Mites have found the breach scars. The hull is crawling.",
            ("Hull Mite", "Rust Beetle", "Hull Leech", "Glowmoth"),
            weight=40,
        ),
        Community(
            "Scavenger camp",
            "Someone else has found your wreck and is stripping it.",
            ("Rival Scavenger", "Ship's Cat", "Glowmoth", "Trader"),
            weight=30,
        ),
        Community(
            "Glowmoth roost",
            "The wreck glows faintly. Moths have moved into the dark.",
            ("Glowmoth", "Echo Flitter", "Trader"),
            weight=30,
        ),
    ),
    DREADNOUGHT: (
        Community(
            "Dreadnought guardians",
            "Its defences are awake, and its reactor has bred things that should not exist. "
            "What you destroy is not replaced.",
            ("Warden", "Sentry Turret", "Security Drone", "Reactor Wisp"),
        ),
    ),
}


def community_named(name: str) -> Community:
    """The community called *name* (names are unique). Raises KeyError if there is none."""
    for communities in COMMUNITIES.values():
        for community in communities:
            if community.name == name:
                return community
    raise KeyError(f"no community {name!r}")


def pick_community(
    loc_type: str,
    key: str | random.Random,
    *,
    allow_peaceful: bool = True,
    depth: int = 0,
) -> Community | None:
    """The community living at a place of *loc_type*, *depth* jumps from home, or None if nothing lives there.

    *key* is either a place's stable name, so a place is always the same kind
    of place, or a random stream to draw from.
    """
    communities = [
        c for c in COMMUNITIES.get(loc_type, ()) if c.min_depth <= depth and (allow_peaceful or not c.peaceful)
    ]
    if not communities:
        return None
    rng = key if isinstance(key, random.Random) else random.Random(f"community:{loc_type}:{key}")
    return rng.choices(communities, weights=[c.weight for c in communities])[0]


def creatures_for(loc_type: str, depth: int) -> list[EnemyDef]:
    """Every creature any community of *loc_type* holds at *depth*."""
    communities = [c for c in COMMUNITIES.get(loc_type, ()) if c.min_depth <= depth]
    names = {name for community in communities for name in community.members}
    return [c for c in ENEMIES if c.name in names and depth >= c.min_depth]


def _validate_loot_tables() -> None:
    """Verify all loot table entries reference valid items at import time."""
    from data.items import item_by_name

    for defn in ENEMIES:
        for item_name, prob in defn.loot_table:
            item_by_name(item_name)  # raises KeyError on typo


_validate_loot_tables()
