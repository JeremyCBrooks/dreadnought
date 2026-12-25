"""Further out is more dangerous and better stocked, step by step, and the game says which stretch you are in."""

from __future__ import annotations

import random
from collections import Counter

import pytest

from data.enemies import enemy_by_name
from data.items import ITEMS, SCANNERS, item_by_name, pick_loot
from data.regions import REGIONS, region_at
from game.factories import build_enemy, build_item_entity
from game.helpers import recalc_melee_power_ai
from game.player_state import REST_PER_JUMP
from game.salvage import unload_mission_salvage
from game.suit import STANDARD_SUITS, SUITS, suit_by_name
from tests.conftest import new_game, render_collecting
from ui.briefing_state import BriefingState
from ui.tactical_state import TacticalState
from world.dungeon_gen import generate_dungeon
from world.galaxy import Galaxy, Location

_DEEP = 8


def _explored(seed: int, systems: int = 40) -> Galaxy:
    galaxy = Galaxy(seed=seed)
    while len(galaxy.systems) < systems:
        galaxy.arrive_at(min(galaxy._unexplored_frontier))
    return galaxy


class TestDistance:
    def test_depth_is_the_fewest_jumps_the_place_could_be_from_home(self):
        for seed in range(5):
            for system in _explored(seed).systems.values():
                assert system.depth == max(abs(system.gx), abs(system.gy))

    def test_it_never_changes_as_the_galaxy_grows(self):
        galaxy = _explored(3, systems=10)
        before = {name: system.depth for name, system in galaxy.systems.items()}
        while len(galaxy.systems) < 60:
            galaxy.arrive_at(min(galaxy._unexplored_frontier))
        galaxy.spawn_dreadnought()
        assert {name: galaxy.systems[name].depth for name in before} == before

    def test_the_dreadnought_lies_furthest_out(self):
        for seed in range(8):
            galaxy = _explored(seed)
            deepest = max(system.depth for system in galaxy.systems.values())
            assert galaxy.systems[galaxy.spawn_dreadnought()].depth > deepest


class TestRegions:
    def test_every_depth_is_somewhere(self):
        assert region_at(0) is REGIONS[0]
        for depth in range(30):
            assert region_at(depth).from_depth <= depth

    def test_each_is_at_least_as_dangerous_as_the_one_before(self):
        for nearer, further in zip(REGIONS, REGIONS[1:], strict=False):
            assert further.from_depth > nearer.from_depth
            assert further.per_room >= nearer.per_room
            assert further.per_place > nearer.per_place
            assert further.boarders[1] >= nearer.boarders[1]

    def test_danger_keeps_rising_well_past_two_jumps(self):
        assert region_at(5).per_place > region_at(3).per_place > region_at(1).per_place

    def test_a_mission_holds_no_more_than_its_region_allows(self):
        for depth in (0, 2, 5):
            for name in ("A", "B", "C", "D", "E"):
                engine, _ = new_game(1)
                engine.push_state(TacticalState(location=Location(name, "derelict"), depth=depth))
                creatures = sum(e.ai is not None for e in engine.game_map.entities)
                assert creatures <= region_at(depth).per_place

    def test_the_briefing_names_the_region(self):
        engine, _ = new_game(1)
        for depth in (0, 3, 7):
            briefing = BriefingState(Location("X", "derelict"), depth=depth)
            engine.push_state(briefing)
            assert region_at(depth).name in "\n".join(t for _, _, t, *_ in render_collecting(briefing, engine))

    def test_crossing_into_a_new_one_is_announced_once(self):
        engine, strategic = new_game(1)
        galaxy = engine.galaxy
        named = [r for r in REGIONS if r.name != REGIONS[0].name]
        outward = max(galaxy.systems.values(), key=lambda s: s.depth)
        while region_at(outward.depth).name == REGIONS[0].name:
            galaxy.arrive_at(outward.name)
            outward = max(galaxy.systems.values(), key=lambda s: s.depth)

        def heard() -> int:
            return sum(named[0].arrival in text for text, _ in engine.message_log.messages)

        strategic._arrive(engine, outward.name, interdictable=False)
        assert heard() == 1
        strategic._arrive(engine, outward.name, interdictable=False)
        assert heard() == 1


class TestLoot:
    @staticmethod
    def _names(depth: int, draws: int = 3000) -> Counter:
        rng = random.Random(1)
        return Counter(pick_loot(rng, depth)["name"] for _ in range(draws))

    def test_better_gear_only_turns_up_further_out(self):
        better = {d.name for d in [*ITEMS, *SCANNERS] if d.min_depth > 0}
        assert better
        near, far = self._names(0), self._names(_DEEP)
        assert not better & set(near)
        assert better <= set(far)

    def test_the_basics_never_stop_turning_up(self):
        assert {d.name for d in ITEMS if d.min_depth == 0} <= set(self._names(_DEEP))

    def test_there_is_a_better_weapon_of_each_class_out_there(self):
        for weapon_class in ("melee", "ranged"):
            of_class = [d for d in ITEMS if d.weapon_class == weapon_class]
            near = max(d.value * (d.range or 1) for d in of_class if d.min_depth == 0)
            assert max(d.value * (d.range or 1) for d in of_class if d.min_depth > 0) > near

    def test_how_rare_something_is_does_not_end_up_in_the_item(self):
        rng = random.Random(1)
        for _ in range(200):
            assert not {"min_depth", "weight"} & set(pick_loot(rng, _DEEP))

    def test_places_far_out_hold_the_better_gear(self):
        better = {d.name for d in ITEMS if d.min_depth > 0}

        def found(depth: int) -> int:
            total = 0
            for seed in range(25):
                game_map, _, _ = generate_dungeon(seed=seed, loc_type="derelict", depth=depth, max_enemies=0)
                names = [e.name for e in game_map.entities if e.item]
                names += [(e.interactable.get("loot") or {}).get("name") for e in game_map.entities if e.interactable]
                total += sum(name in better for name in names)
            return total

        assert found(0) == 0
        assert found(_DEEP) > 20

    def test_a_colony_is_not_a_free_warehouse(self):
        def floor_items(loc_type: str) -> float:
            maps = [generate_dungeon(120, 42, seed=s, loc_type=loc_type, max_enemies=0)[0] for s in range(25)]
            return sum(sum(e.item is not None for e in m.entities) for m in maps) / len(maps)

        assert 4 < floor_items("colony") < 12


class TestFuel:
    def test_a_fuel_cell_tops_up_the_tank(self):
        engine, _ = new_game(1)
        engine.ship.fuel = 1
        pack = [build_item_entity(item_by_name("Fuel Cell"))]
        unload_mission_salvage(engine, pack)
        assert pack == [] and engine.ship.fuel == 1 + item_by_name("Fuel Cell").value

    def test_one_that_does_not_fit_is_kept_for_later(self):
        engine, _ = new_game(1)
        engine.ship.fuel = engine.ship.max_fuel
        pack = [build_item_entity(item_by_name("Fuel Cell"))]
        unload_mission_salvage(engine, pack)
        assert engine.ship.fuel == engine.ship.max_fuel
        assert [item.name for item in engine.ship.cargo] == ["Fuel Cell"]

    def test_the_next_mission_home_uses_the_ones_in_the_hold(self):
        engine, _ = new_game(1)
        engine.ship.cargo.append(build_item_entity(item_by_name("Fuel Cell")))
        engine.ship.fuel = 0
        unload_mission_salvage(engine, [])
        assert engine.ship.fuel == item_by_name("Fuel Cell").value and engine.ship.cargo == []


class TestSuits:
    @staticmethod
    def _bring_home(engine, name="Armoured Suit"):
        unload_mission_salvage(engine, [build_item_entity(item_by_name(name))])

    @staticmethod
    def _offered(engine) -> list[str]:
        briefing = BriefingState(Location("X", "derelict"), depth=0)
        engine.push_state(briefing)
        names = [suit.name for suit in briefing._suits]
        engine.pop_state()
        return names

    def test_a_suit_found_and_brought_home_can_be_worn(self):
        engine, _ = new_game(1)
        assert self._offered(engine) == [suit.name for suit in STANDARD_SUITS]
        self._bring_home(engine)
        assert self._offered(engine) == [*(suit.name for suit in STANDARD_SUITS), "Armoured Suit"]
        assert engine.ship.cargo == []

    def test_a_second_one_is_only_cargo(self):
        engine, _ = new_game(1)
        self._bring_home(engine)
        self._bring_home(engine)
        assert engine.ship.suits == ["Armoured Suit"]
        assert [item.name for item in engine.ship.cargo] == ["Armoured Suit"]

    def test_it_survives_a_save(self):
        from engine.game_state import Engine
        from web.save_load import dict_to_engine, engine_to_dict

        engine, _ = new_game(1)
        self._bring_home(engine)
        loaded = Engine()
        dict_to_engine(engine_to_dict(engine), loaded)
        assert loaded.ship.suits == ["Armoured Suit"]

    def test_armour_costs_air(self):
        """It is the only suit with both, and has less air than the suit made for it."""
        armoured, eva = suit_by_name("Armoured Suit"), suit_by_name("EVA Suit")
        assert armoured.defense_bonus >= max(suit.defense_bonus for suit in STANDARD_SUITS)
        assert not any(suit.defense_bonus and suit.has_protection("vacuum") for suit in STANDARD_SUITS)
        assert 0 < armoured.turns_left("vacuum") < eva.turns_left("vacuum")

    def test_every_suit_that_can_be_found_can_be_worn(self):
        assert {d.name for d in ITEMS if d.type == "suit"} == set(SUITS) - {suit.name for suit in STANDARD_SUITS}

    @pytest.mark.parametrize("name", ["Armoured Suit", "Fuel Cell"])
    def test_trying_to_use_one_in_the_field_says_what_it_is_for(self, name):
        from game.consumables import use_consumable

        engine, _ = new_game(1)
        engine.push_state(TacticalState(location=Location("X", "colony"), depth=0))
        assert use_consumable(engine, engine.player, build_item_entity(item_by_name(name))) is False
        assert "back to your ship" in engine.message_log.messages[-1][0]


class TestAttrition:
    def test_a_jump_gives_time_to_heal(self):
        engine, strategic = new_game(1)
        engine.saved_player = {"hp": 3, "max_hp": 10}
        strategic._arrive(engine, engine.galaxy.home_system, interdictable=False)
        assert engine.saved_player["hp"] == 3 + REST_PER_JUMP
        assert any("patch yourself up" in text for text, _ in engine.message_log.messages)

    def test_never_beyond_full_health_and_never_with_a_word_about_nothing(self):
        engine, strategic = new_game(1)
        engine.saved_player = {"hp": 10, "max_hp": 10}
        strategic._arrive(engine, engine.galaxy.home_system, interdictable=False)
        assert engine.saved_player["hp"] == 10
        assert not any("patch yourself up" in text for text, _ in engine.message_log.messages)

    def test_an_armed_creature_hits_like_an_armed_player(self):
        """Its weapon adds to bare hands, not to blows that already reckon with one."""
        pirate = build_enemy(enemy_by_name("Pirate"), 1, 1, random.Random(0))
        base = pirate.fighter.base_power
        for name, expected in (("Bent Pipe", max(base, 1 + 2)), ("Stun Baton", max(base, 1 + 3))):
            pirate.inventory = [build_item_entity(item_by_name(name))]
            recalc_melee_power_ai(pirate)
            assert pirate.fighter.power == expected

    def test_there_is_air_enough_to_reach_a_reactor_and_look_around(self):
        """In low gravity, with every step taking two turns, and a third of the air to spare."""
        from world import tile_types
        from world.grid import bfs

        core = int(tile_types.reactor_core["tile_id"])
        far = []
        for seed in range(30):
            game_map, _, exit_pos = generate_dungeon(120, 42, seed=seed, loc_type="derelict", max_enemies=0)
            walk = game_map.tiles["walkable"] | (game_map.tiles["tile_id"] == int(tile_types.door_closed["tile_id"]))
            distance, _ = bfs([exit_pos], lambda x, y, w=walk, m=game_map: m.in_bounds(x, y) and bool(w[x, y]))
            cores = [(int(x), int(y)) for x, y in zip(*(game_map.tiles["tile_id"] == core).nonzero(), strict=True)]
            far.append(min(distance[x + dx, y] for x, y in cores for dx in (-1, 1) if (x + dx, y) in distance))
        round_trip = 2 * 2 * max(far)
        assert suit_by_name("EVA Suit").turns_left("vacuum") > round_trip * 4 / 3


class TestStartingKit:
    @staticmethod
    def _started():
        from engine.game_state import Engine
        from game.new_run import start_run
        from ui.strategic_state import StrategicState

        engine = Engine()
        start_run(engine, seed=1)
        engine.push_state(StrategicState(engine.galaxy))
        return engine

    def test_nobody_sets_out_empty_handed(self):
        engine = self._started()
        engine.push_state(TacticalState(location=Location("X", "colony"), depth=0))
        player = engine.player
        assert player.loadout.slot1 is not None
        assert player.fighter.power > player.fighter.base_power
        assert any(item.item["type"] == "heal" for item in player.inventory)
        assert player.fighter.hp == player.fighter.max_hp

    def test_a_first_fight_with_a_pirate_favours_the_player(self):
        """Blow for blow, whoever strikes first: the opening must not be a coin toss."""
        engine = self._started()
        engine.push_state(TacticalState(location=Location("X", "colony"), depth=0))
        player, pirate = engine.player.fighter, enemy_by_name("Pirate")
        to_win = -(-pirate.hp // max(1, player.power - pirate.defense))
        to_lose = -(-player.max_hp // max(1, pirate.power - player.defense))
        assert to_win < to_lose

    def test_the_kit_is_the_players_to_lose(self):
        first, second = self._started(), self._started()
        first.saved_player["inventory"].clear()
        assert second.saved_player["inventory"]

    def test_it_is_nothing_that_can_only_be_found_further_out(self):
        from data.items import STARTING_KIT, item_definition

        assert all(item_definition(name).min_depth == 0 for name in STARTING_KIT)


class TestBoardingCrews:
    @staticmethod
    def _crews(depth: int, tries: int = 40) -> list[list[str]]:
        from game.interdiction import Interdiction, start_interdiction

        crews = []
        for seed in range(tries):
            engine, _ = new_game(1)
            interdiction = Interdiction()
            start_interdiction(interdiction, engine.ship, random.Random(seed), depth=depth)
            if interdiction.started:
                crews.append([pirate.name for pirate in interdiction.pirate_entities])
        assert len(crews) > tries / 2
        return crews

    @pytest.mark.parametrize("depth", [0, 1, 2, 5, 8])
    def test_their_numbers_are_the_regions(self, depth):
        fewest, most = region_at(depth).boarders
        assert {len(crew) for crew in self._crews(depth)} <= set(range(fewest, most + 1))

    def test_a_crew_near_home_can_be_fought_off_with_what_you_start_with(self):
        assert not any("Breacher" in crew for crew in self._crews(1))

    def test_heavies_come_along_further_out(self):
        assert any("Breacher" in crew for crew in self._crews(3))

    def test_the_galaxy_sends_the_crew_for_the_system(self, pirates_never_miss):
        system = max(_explored(1).systems.values(), key=lambda s: s.depth)
        fewest, most = region_at(system.depth).boarders
        assert fewest > region_at(0).boarders[0]
        sizes = []
        for seed in range(12):
            engine, _ = new_game(1)
            engine.ship.cargo.append(build_item_entity(item_by_name("Med-kit")))
            docked = _explored(1).arrive_at(system.name, ship=engine.ship, rng=random.Random(seed))
            sizes += [len(docked.pirate_entities)] if docked else []
        assert sizes and all(fewest <= size <= most for size in sizes)

    def test_pirates_are_a_risk_and_never_a_certainty(self):
        chances = [region.boarding_chance for region in REGIONS]
        assert chances == sorted(chances)
        assert 0 < chances[0] < chances[-1] < 1

    @pytest.mark.parametrize("depth", [1, 5])
    def test_the_chance_is_the_regions(self, depth):
        from types import SimpleNamespace

        from game.interdiction import should_attempt_interdiction

        system = SimpleNamespace(name="There", interdiction=None, depth=depth)
        ship, galaxy = SimpleNamespace(cargo=["scrap"]), SimpleNamespace(home_system="Home")
        chance = region_at(depth).boarding_chance
        for roll, expected in ((chance - 0.01, True), (chance, False)):
            rng = SimpleNamespace(random=lambda roll=roll: roll)
            assert should_attempt_interdiction(system, ship, galaxy, rng) is expected


class TestGrowingStronger:
    @staticmethod
    def _inject(engine) -> bool:
        from game.consumables import use_consumable

        item = build_item_entity(item_by_name("Nanite Injector"))
        engine.player.inventory.append(item)
        used = use_consumable(engine, engine.player, item)
        assert used is (item not in engine.player.inventory)
        return used

    def test_an_injector_raises_health_for_the_rest_of_the_run(self):
        engine, _ = new_game(1)
        engine.push_state(TacticalState(location=Location("X", "colony"), depth=0))
        fighter = engine.player.fighter
        fighter.hp, before = 4, fighter.max_hp
        gain = item_by_name("Nanite Injector").value
        assert self._inject(engine)
        assert (fighter.hp, fighter.max_hp) == (4 + gain, before + gain)
        assert str(before + gain) in engine.message_log.messages[-1][0]
        engine.pop_state()
        assert engine.saved_player["max_hp"] == before + gain

    def test_it_helps_even_in_perfect_health(self):
        engine, _ = new_game(1)
        engine.push_state(TacticalState(location=Location("X", "colony"), depth=0))
        assert self._inject(engine)
        assert engine.player.fighter.hp == engine.player.fighter.max_hp

    def test_it_is_a_rare_find_far_from_home(self):
        injector = item_by_name("Nanite Injector")
        assert injector.min_depth >= 2
        assert injector.weight < min(d.weight for d in ITEMS if d.min_depth == 0)

    def test_the_worst_of_the_pirates_keep_away_from_home(self):
        assert all(enemy_by_name(name).min_depth >= 2 for name in ("Pirate Captain", "Breacher", "Warden"))


class TestDangerKeepsUpWithThePlayer:
    """Gear and maximum HP grow over a run, so places have to get worse at every step out."""

    def test_every_step_out_holds_more_than_the_last(self):
        sizes = [region.per_place for region in REGIONS]
        assert sizes == sorted(set(sizes))
        assert sizes[-1] >= 3 * sizes[0]

    def test_the_first_mission_is_the_smallest(self):
        assert region_at(0).per_place <= 4
        assert region_at(0).per_room == 1

    def test_the_best_suit_softens_a_blow_without_shrugging_it_off(self):
        from game.suit import ARMOURED_SUIT, EVA_SUIT

        assert ARMOURED_SUIT.defense_bonus > EVA_SUIT.defense_bonus
        for name in ("Pirate", "Mech Pirate", "Pirate Captain", "Warden", "Sentry Turret"):
            foe = enemy_by_name(name)
            assert foe.power - ARMOURED_SUIT.defense_bonus >= foe.power / 2, name
