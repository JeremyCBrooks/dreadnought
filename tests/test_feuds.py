"""Further out, places are fought over: two sides who will go for each other as readily as for the player."""

from __future__ import annotations

import random

import pytest

from data.enemies import BOARDING, COMMUNITIES, community_named, enemy_by_name, pick_community
from data.names import LOCATION_TYPES
from game.creatures import community_of, split, take_sides
from game.factories import build_enemy
from game.turn import advance_turn
from tests.conftest import glass_in, make_engine, new_game
from ui.tactical_state import TacticalState
from world import tile_types
from world.dungeon_gen import generate_dungeon
from world.galaxy import Location
from world.game_map import GameMap

_FOUGHT_OVER = [c for t in LOCATION_TYPES for c in COMMUNITIES[t] if c.sides]


def _field(width: int = 30, height: int = 9, player=(27, 4)):
    engine = make_engine()
    gm = GameMap(width, height)
    gm.tiles[1:-1, 1:-1] = tile_types.floor
    engine.game_map = gm
    engine.player.x, engine.player.y = player
    gm.entities.append(engine.player)
    gm.update_fov(*player)
    return engine


def _add(engine, name: str, x: int, y: int, *, rivals=(), state: str = "wandering"):
    creature = build_enemy(enemy_by_name(name), x, y, random.Random(0))
    creature.inventory = [i for i in creature.inventory if i.item.get("natural")]
    creature.fighter.power = creature.fighter.base_power
    creature.ai_state = state
    if rivals:
        creature.ai_config["rivals"] = list(rivals)
    engine.game_map.entities.append(creature)
    engine.game_map.invalidate_entity_index()
    return creature


class TestCommunities:
    @pytest.mark.parametrize("loc_type", LOCATION_TYPES)
    def test_every_kind_of_place_can_be_fought_over_but_never_near_home(self, loc_type):
        def found(depth: int) -> bool:
            return any(pick_community(loc_type, f"Place {i}", depth=depth).sides for i in range(80))

        assert not found(0) and not found(1)
        assert found(2) and found(6)

    @pytest.mark.parametrize("community", _FOUGHT_OVER, ids=lambda c: c.name)
    def test_both_sides_live_there_and_nobody_is_on_both(self, community):
        ours, theirs = map(set, community.sides)
        assert ours and theirs and not ours & theirs
        assert ours | theirs <= set(community.members)

    def test_a_place_is_the_same_kind_of_place_every_time(self):
        for i in range(30):
            location = Location(f"Hulk {i}", "derelict", depth=3)
            assert community_of(location) is community_of(location)

    def test_the_galaxy_tells_a_place_how_far_out_it_is(self):
        engine, _ = new_game(1)
        for system in engine.galaxy.systems.values():
            assert all(location.depth == system.depth for location in system.locations)

    def test_the_mission_holds_the_community_that_was_briefed(self):
        location = next(
            loc for i in range(200) if community_of(loc := Location(f"Hulk {i}", "derelict", depth=4)).sides
        )
        engine, _ = new_game(1)
        engine.push_state(TacticalState(location=location, depth=4))
        species = {e.ai_config["species"] for e in engine.game_map.entities if e.ai}
        assert species <= set(community_of(location).members)
        assert any(e.ai_config.get("rivals") for e in engine.game_map.entities if e.ai)

    def test_boarding_crews_are_veterans_only_further_out(self):
        near = {pick_community(BOARDING, random.Random(i), depth=1).name for i in range(60)}
        far = {pick_community(BOARDING, random.Random(i), depth=4).name for i in range(60)}
        assert len(near) == 1 and far > near


class TestTakingSides:
    def test_each_side_is_the_others_rival(self):
        community = _FOUGHT_OVER[0]
        ours, theirs = community.sides
        game_map, _, _ = generate_dungeon(120, 42, seed=3, loc_type="derelict", depth=4, max_enemies=3)
        game_map.entities = [e for e in game_map.entities if not e.ai]
        for x, name in ((1, ours[0]), (2, theirs[0])):
            game_map.entities.append(build_enemy(enemy_by_name(name), x, 1, random.Random(0)))
        game_map.community = community
        take_sides(game_map)
        one, other = [e for e in game_map.entities if e.ai]
        assert other.ai_config["species"] in one.ai_config["rivals"]
        assert one.ai_config["species"] in other.ai_config["rivals"]

    def test_nobody_has_rivals_where_there_is_no_feud(self):
        game_map, _, _ = generate_dungeon(seed=3, loc_type="derelict", depth=4, community="Pirate hideout")
        assert not any(e.ai_config.get("rivals") for e in game_map.entities if e.ai)

    def test_young_are_born_to_the_feud(self):
        engine = _field()
        slime = _add(engine, "Acid Slime", 5, 4, rivals=["Pirate"])
        split(engine, slime)
        (offspring,) = [e for e in engine.game_map.entities if e.ai and e is not slime]
        assert offspring.ai_config["rivals"] == ["Pirate"]


class TestFighting:
    def test_rivals_close_in_and_fight(self):
        engine = _field()
        pirate = _add(engine, "Pirate", 4, 4, rivals=["Bot"])
        bot = _add(engine, "Bot", 8, 4, rivals=["Pirate"])
        for _ in range(12):
            advance_turn(engine)
        assert pirate.fighter.hp < pirate.fighter.max_hp or bot.fighter.hp < bot.fighter.max_hp

    def test_one_of_them_wins_and_the_loser_drops_what_it_had(self):
        from tests.conftest import make_heal_item

        engine = _field()
        _add(engine, "Warden", 4, 4, rivals=["Pirate"])
        pirate = _add(engine, "Pirate", 7, 4, rivals=["Warden"])
        pirate.inventory.append(make_heal_item(name="Lucky Med-kit"))
        for _ in range(60):
            advance_turn(engine)
        assert pirate not in engine.game_map.entities
        assert any(e.name == "Lucky Med-kit" for e in engine.game_map.entities)

    def test_creatures_without_a_quarrel_leave_each_other_alone(self):
        engine = _field()
        pirate, bot = _add(engine, "Pirate", 4, 4), _add(engine, "Bot", 5, 4)
        for _ in range(12):
            advance_turn(engine)
        assert pirate.fighter.hp == pirate.fighter.max_hp and bot.fighter.hp == bot.fighter.max_hp

    def test_whoever_is_nearer_is_dealt_with_first(self):
        engine = _field(player=(6, 4))
        pirate = _add(engine, "Pirate", 5, 4, rivals=["Bot"], state="hunting")
        bot = _add(engine, "Bot", 1, 4)
        pirate.ai_target = (6, 4)
        advance_turn(engine)
        assert engine.player.fighter.hp < 10 and bot.fighter.hp == bot.fighter.max_hp

        engine = _field(player=(12, 4))
        pirate = _add(engine, "Pirate", 5, 4, rivals=["Bot"], state="hunting")
        bot = _add(engine, "Bot", 4, 4)
        pirate.ai_target = (12, 4)
        advance_turn(engine)
        assert bot.fighter.hp < bot.fighter.max_hp

    def test_settlers_fight_raiders_and_still_mean_the_player_no_harm(self):
        engine = _field(player=(6, 4))
        colonist = _add(engine, "Colonist", 5, 4, rivals=["Pirate"])
        pirate = _add(engine, "Pirate", 4, 4, rivals=["Colonist"])
        for _ in range(3):
            pirate.fighter.hp = pirate.fighter.max_hp
            colonist.fighter.hp = colonist.fighter.max_hp
            colonist.ai.perform(colonist, engine)
        assert pirate.fighter.hp < pirate.fighter.max_hp
        assert engine.player.fighter.hp == 10

    def test_a_wall_between_them_keeps_the_peace(self):
        engine = _field()
        engine.game_map.tiles[6, :] = tile_types.wall
        pirate = _add(engine, "Pirate", 4, 4, rivals=["Bot"])
        bot = _add(engine, "Bot", 8, 4, rivals=["Pirate"])
        for _ in range(15):
            advance_turn(engine)
        assert pirate.fighter.hp == pirate.fighter.max_hp and bot.fighter.hp == bot.fighter.max_hp

    def test_a_turret_shoots_its_rivals(self):
        engine = _field()
        _add(engine, "Sentry Turret", 4, 4, rivals=["Pirate"])
        pirate = _add(engine, "Pirate", 8, 4)
        for _ in range(2):  # one turn to aim, one to fire
            advance_turn(engine)
        assert pirate.fighter.hp < pirate.fighter.max_hp

    def test_a_rival_behind_glass_does_not_shield_the_others(self):
        engine = _field()
        glass_in(engine.game_map, 6, 4)
        pirate = _add(engine, "Pirate", 4, 4, rivals=["Bot"])
        behind_glass, in_the_open = _add(engine, "Bot", 6, 4), _add(engine, "Bot", 9, 7)
        seen = engine.game_map.fov_from(pirate.x, pirate.y, 8)
        assert seen[6, 4] and seen[9, 7]
        for _ in range(12):
            pirate.ai.perform(pirate, engine)
            engine.turn_counter += 1
        assert in_the_open.fighter.hp < in_the_open.fighter.max_hp
        assert behind_glass.fighter.hp == behind_glass.fighter.max_hp

    def test_a_turret_shoots_past_a_rival_behind_glass(self):
        engine = _field()
        glass_in(engine.game_map, 6, 4)
        turret = _add(engine, "Sentry Turret", 4, 4, rivals=["Pirate"])
        behind_glass, in_the_open = _add(engine, "Pirate", 6, 4), _add(engine, "Pirate", 4, 7)
        for _ in range(2):  # one turn to aim, one to fire
            turret.ai.perform(turret, engine)
            engine.turn_counter += 1
        assert in_the_open.fighter.hp < in_the_open.fighter.max_hp
        assert behind_glass.fighter.hp == behind_glass.fighter.max_hp

    def test_a_player_nearer_than_the_rival_it_can_reach_comes_first(self):
        engine = _field(player=(4, 7))
        glass_in(engine.game_map, 6, 4)
        pirate = _add(engine, "Pirate", 4, 4, rivals=["Bot"], state="hunting")
        pirate.ai_target = (4, 7)
        _add(engine, "Bot", 6, 4)
        in_the_open = _add(engine, "Bot", 9, 7)
        for _ in range(4):
            pirate.ai.perform(pirate, engine)
            engine.turn_counter += 1
        assert engine.player.fighter.hp < 10
        assert in_the_open.fighter.hp == in_the_open.fighter.max_hp


class TestWhatThePlayerIsTold:
    def test_a_fight_in_view_is_described_as_theirs(self):
        engine = _field(player=(8, 4))
        engine.game_map.visible[:] = True
        pirate = _add(engine, "Pirate", 4, 4, rivals=["Bot"])
        _add(engine, "Bot", 5, 4).fighter.hp = 30
        pirate.ai.perform(pirate, engine)
        text = engine.message_log.messages[-1][0]
        assert text.startswith("The Pirate hits the Bot for")
        assert "you" not in text

    def test_a_fight_out_of_sight_is_not_reported(self):
        engine = _field()
        engine.game_map.visible[:] = False
        warden = _add(engine, "Warden", 4, 4, rivals=["Rat"])
        rat = _add(engine, "Rat", 5, 4)
        warden.ai.perform(warden, engine)
        assert rat not in engine.game_map.entities
        assert engine.message_log.messages == [] or not list(engine.message_log.messages)

    def test_the_briefing_gives_it_away(self):
        for community in _FOUGHT_OVER:
            assert any(word in community.report.lower() for word in ("fight", "fire", "holding", "raid", "siege"))


def test_a_community_can_still_be_asked_for_by_name():
    assert community_named(_FOUGHT_OVER[0].name) is _FOUGHT_OVER[0]


class TestCaughtAsleep:
    def test_a_sleeper_wakes_for_a_rival(self):
        engine = _field()
        turret = _add(engine, "Sentry Turret", 4, 4, rivals=["Pirate"], state="sleeping")
        pirate = _add(engine, "Pirate", 9, 4)
        for _ in range(2):
            turret.ai.perform(turret, engine)
            engine.turn_counter += 1
        assert turret.ai_state != "sleeping"
        assert pirate.fighter.hp < pirate.fighter.max_hp

    def test_but_sleeps_on_through_everything_else(self):
        engine = _field()
        engine.game_map.tiles[6, :] = tile_types.wall
        turret = _add(engine, "Sentry Turret", 4, 4, rivals=["Pirate"], state="sleeping")
        _add(engine, "Pirate", 8, 4)
        _add(engine, "Rat", 3, 4)
        for _ in range(5):
            turret.ai.perform(turret, engine)
            engine.turn_counter += 1
        assert turret.ai_state == "sleeping"

    def test_a_siege_is_not_a_massacre(self):
        """Left to themselves, both sides lose some: the station really is still fighting back."""
        lost = {True: 0, False: 0}
        for seed in range(6):
            game_map, _, _ = generate_dungeon(
                120, 42, seed=seed, loc_type="starbase", depth=4, community="Under siege", max_enemies=3
            )
            engine = make_engine()
            engine.game_map = game_map
            engine.player.x = engine.player.y = 0  # nowhere anyone can see
            fighters = [e for e in game_map.entities if e.ai]
            for _ in range(80):
                for creature in fighters:
                    if creature in game_map.entities:
                        creature.ai.perform(creature, engine)
                engine.turn_counter += 1
            for creature in fighters:
                lost["Pirate" in creature.ai_config["species"]] += creature not in game_map.entities
        assert lost[True] > 0 and lost[False] > 0
        assert max(lost.values()) < 5 * min(lost.values())
