"""Tests for BriefingState."""

import pytest
import tcod.event

from data.enemies import COMMUNITIES, community_named
from data.names import LOCATION_TYPES
from data.regions import region_at
from engine.game_state import Engine, State
from game.creatures import temperament_of, threat_level
from game.ship import Ship
from game.suit import EVA_SUIT
from ui.briefing_state import BriefingState
from world.dungeon_gen import generate_dungeon
from world.galaxy import Location


class FakeEvent:
    def __init__(self, sym):
        self.sym = sym


def _make_engine():
    engine = Engine()
    engine.ship = Ship()
    engine.suit = EVA_SUIT.copy()
    return engine


class TestThreat:
    """The rating is about who is there and how far out it is, not about routine conditions."""

    @staticmethod
    def _rating(community: str | None, depth: int) -> str:
        return threat_level(community_named(community) if community else None, depth)

    @pytest.mark.parametrize("name", ["Silent wreck", "Skeleton crew", "Quiet rock", "Holdouts"])
    def test_a_peaceful_place_is_low_however_far_out(self, name):
        assert self._rating(name, 0) == self._rating(name, 9) == "LOW"

    def test_an_empty_place_is_low(self):
        assert self._rating(None, 9) == "LOW"

    def test_the_same_kind_of_place_is_worse_further_out(self):
        order = ["LOW", "MODERATE", "HIGH", "EXTREME"]
        for name in ("Pirate hideout", "Rogue systems", "Raided", "Infested hulk"):
            ratings = [order.index(self._rating(name, depth)) for depth in range(8)]
            assert ratings == sorted(ratings) and ratings[-1] > ratings[0], name

    def test_two_places_equally_far_out_can_differ(self):
        assert self._rating("Mite nest", 4) != self._rating("Pirate den", 4)

    def test_nothing_near_home_is_extreme_and_something_far_out_is(self):
        everyone = [c.name for t in LOCATION_TYPES for c in COMMUNITIES[t]]
        assert "EXTREME" not in {self._rating(name, 0) for name in everyone}
        assert "EXTREME" in {self._rating(name, 8) for name in everyone}

    def test_it_agrees_with_what_is_really_there(self):
        """Places rated higher hold more to fight, on average."""
        order = ["LOW", "MODERATE", "HIGH", "EXTREME"]
        held: dict[str, list[int]] = {rating: [] for rating in order}
        for loc_type in LOCATION_TYPES:
            for community in COMMUNITIES[loc_type]:
                for depth in (0, 2, 6):
                    region = region_at(depth)
                    for seed in range(4):
                        game_map, _, _ = generate_dungeon(
                            seed=seed,
                            loc_type=loc_type,
                            depth=depth,
                            community=community.name,
                            max_enemies=region.per_room,
                            max_total_enemies=region.per_place,
                        )
                        hostile = [e for e in game_map.entities if e.ai and temperament_of(e).attacks_on_sight]
                        danger = sum(e.fighter.max_hp * e.fighter.power for e in hostile)
                        held[self._rating(community.name, depth)].append(danger)
        averages = [sum(held[rating]) / len(held[rating]) for rating in order]
        assert averages == sorted(averages)
        assert averages[1] > 2 * averages[0] and averages[3] > 1.3 * averages[2]


def test_briefing_esc_pops():
    import tcod.event

    engine = _make_engine()
    engine.push_state(State())  # base state
    loc = Location("Test Station", "derelict")
    briefing = BriefingState(loc, depth=0)
    engine.push_state(briefing)
    briefing.ev_key(engine, FakeEvent(tcod.event.KeySym.ESCAPE))
    assert engine.current_state is not briefing


def test_briefing_enter_switches_to_tactical():
    import tcod.event

    engine = _make_engine()
    loc = Location("Test Station", "derelict")
    briefing = BriefingState(loc, depth=1)
    engine.push_state(briefing)
    briefing.ev_key(engine, FakeEvent(tcod.event.KeySym.RETURN))
    from ui.tactical_state import TacticalState

    assert isinstance(engine.current_state, TacticalState)


def test_briefing_suit_navigation():
    import tcod.event

    engine = _make_engine()
    loc = Location("Test Station", "derelict")
    briefing = BriefingState(loc, depth=0)
    engine.push_state(briefing)
    assert briefing._suit_index == 0
    briefing.ev_key(engine, FakeEvent(tcod.event.KeySym.DOWN))
    assert briefing._suit_index == 1
    briefing.ev_key(engine, FakeEvent(tcod.event.KeySym.UP))
    assert briefing._suit_index == 0


def test_briefing_confirm_sets_suit():
    import tcod.event

    engine = _make_engine()
    loc = Location("Test Station", "derelict")
    briefing = BriefingState(loc, depth=0)
    engine.push_state(briefing)
    briefing.ev_key(engine, FakeEvent(tcod.event.KeySym.DOWN))
    briefing.ev_key(engine, FakeEvent(tcod.event.KeySym.RETURN))
    assert engine.suit.name == "Hazard Suit"


def test_briefing_stores_location():
    loc = Location("Alpha Station", "starbase", environment={"radiation": 2})
    briefing = BriefingState(loc, depth=2)
    assert briefing.location is loc
    assert briefing.depth == 2


def test_briefing_c_opens_cargo():
    import tcod.event

    engine = _make_engine()
    loc = Location("Test Station", "derelict")
    briefing = BriefingState(loc, depth=0)
    engine.push_state(briefing)
    briefing.ev_key(engine, FakeEvent(tcod.event.KeySym.c))
    from ui.cargo_state import CargoState

    assert isinstance(engine.current_state, CargoState)


def test_briefing_on_enter_remembers_suit():
    """on_enter restores suit_index when engine already has a matching suit."""
    engine = _make_engine()
    from game.suit import HAZARD_SUIT

    engine.suit = HAZARD_SUIT.copy()
    loc = Location("Test Station", "derelict")
    briefing = BriefingState(loc, depth=0)
    engine.push_state(briefing)
    assert briefing._suit_index == 1


def test_briefing_suit_navigation_clamps():
    """UP at 0 stays at 0; DOWN at max stays at max."""
    import tcod.event

    engine = _make_engine()
    loc = Location("Test Station", "derelict")
    briefing = BriefingState(loc, depth=0)
    engine.push_state(briefing)
    # Already at 0, pressing UP should stay at 0
    briefing.ev_key(engine, FakeEvent(tcod.event.KeySym.UP))
    assert briefing._suit_index == 0
    # Move to last suit
    briefing.ev_key(engine, FakeEvent(tcod.event.KeySym.DOWN))
    assert briefing._suit_index == 1
    # DOWN again should stay clamped
    briefing.ev_key(engine, FakeEvent(tcod.event.KeySym.DOWN))
    assert briefing._suit_index == 1


def test_briefing_on_enter_resets_mission_loadout():
    """on_enter clears mission_loadout."""
    engine = _make_engine()
    engine.mission_loadout = ["dummy"]
    loc = Location("Test Station", "derelict")
    briefing = BriefingState(loc, depth=0)
    engine.push_state(briefing)
    assert engine.mission_loadout == []


class TestVisited:
    """A place counts as visited once the player has been aboard, not for reading its briefing."""

    @staticmethod
    def _briefed(loc_type="starbase"):
        from tests.conftest import find_location, new_game

        engine, strategic = new_game(1)
        location = find_location(engine, loc_type)
        strategic.galaxy.current_system = location.system_name
        strategic.selected = strategic.galaxy.systems[location.system_name].locations.index(location)
        strategic.ev_key(engine, FakeEvent(tcod.event.KeySym.RETURN))
        assert isinstance(engine.current_state, BriefingState)
        return engine, location

    def test_backing_out_of_the_briefing_leaves_the_place_unvisited(self):
        engine, location = self._briefed()
        engine.current_state.ev_key(engine, FakeEvent(tcod.event.KeySym.ESCAPE))
        assert location.visited is False

    def test_going_aboard_marks_the_place_visited(self):
        engine, location = self._briefed()
        engine.current_state.ev_key(engine, FakeEvent(tcod.event.KeySym.RETURN))
        assert location.visited is True

    def test_the_hermit_still_points_to_a_nav_unit_the_player_only_read_about(self):
        import random

        from data.enemies import enemy_by_name
        from game.creatures import offer_service
        from game.factories import build_enemy

        engine, location = self._briefed()
        for system in engine.galaxy.systems.values():
            for other in system.locations:
                other.has_nav_unit = other.nav_signal = other is location
        engine.current_state.ev_key(engine, FakeEvent(tcod.event.KeySym.ESCAPE))
        offer_service(engine, build_enemy(enemy_by_name("Hermit"), 1, 1, random.Random(0)))
        assert location.name in engine.message_log.messages[-1][0]
