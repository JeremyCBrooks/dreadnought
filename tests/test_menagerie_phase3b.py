"""Life aboard and life after: stowaways, the ship's cat, and wrecks that don't stay empty."""

from __future__ import annotations

import random

import pytest

from data.enemies import COMMUNITIES, MISCHIEF, enemy_by_name
from data.names import WRECK_LOC_TYPE
from game.entity import Entity, Fighter
from game.factories import build_enemy, build_item_entity
from game.shipboard import (
    adopt_companions,
    life_between_jumps,
    next_stowaway,
    settle_ship_life,
    take_on_stowaway,
    welcome_aboard,
)
from tests.conftest import enter_ship, new_game


class _Always:
    """An rng whose every roll succeeds; everything else is a seeded stream."""

    def __init__(self, value: float = 0.0) -> None:
        self._value = value
        self._real = random.Random(0)

    def random(self) -> float:
        return self._value

    def __getattr__(self, name):
        return getattr(self._real, name)


def _game():
    engine, strategic = new_game(1)
    engine.ship.max_fuel = engine.ship.fuel = 50
    return engine, strategic


def _mission_map(engine, *species: str):
    """A bare map holding the player and the given creatures beside them."""
    from tests.conftest import make_arena

    game_map = make_arena(20, 12)
    player = Entity(x=5, y=5, name="Player")
    game_map.entities.append(player)
    engine.player = player
    for i, name in enumerate(species):
        game_map.entities.append(build_enemy(enemy_by_name(name), 6 + i, 5, random.Random(i)))
    return game_map


def _messages(engine) -> str:
    return " ".join(text for text, *_ in engine.message_log.messages)


class TestStowawayData:
    def test_vermin_stow_away(self):
        assert enemy_by_name("Rat").stowaway.mischief == "eat_cargo"
        assert enemy_by_name("Hull Mite").stowaway.mischief == "chew_hull"

    def test_mischief_is_known(self):
        from data.enemies import ENEMIES

        for creature in ENEMIES:
            if creature.stowaway:
                assert creature.stowaway.mischief in MISCHIEF
                assert 0 < creature.stowaway.chance <= 1

    def test_the_cat_hunts_vermin(self):
        cat = enemy_by_name("Ship's Cat")
        assert {"Rat", "Hull Mite"} <= set(cat.hunts)
        assert cat.crew_limit == 5
        assert cat.timid


class TestTakingOnStowaways:
    def test_vermin_can_slip_aboard(self):
        engine, _ = _game()
        take_on_stowaway(engine, next_stowaway(_mission_map(engine, "Rat"), _Always(0.0)))
        assert engine.ship.stowaways == ["Rat"]
        assert "cargo hold" in _messages(engine)

    def test_lucky_rolls_keep_them_off(self):
        engine, _ = _game()
        take_on_stowaway(engine, next_stowaway(_mission_map(engine, "Rat"), _Always(0.99)))
        assert engine.ship.stowaways == []

    def test_only_vermin_stow_away(self):
        engine, _ = _game()
        take_on_stowaway(engine, next_stowaway(_mission_map(engine, "Pirate", "Glowmoth"), _Always(0.0)))
        assert engine.ship.stowaways == []

    def test_one_stowaway_per_trip_at_most(self):
        engine, _ = _game()
        take_on_stowaway(engine, next_stowaway(_mission_map(engine, "Rat", "Rat", "Hull Mite"), _Always(0.0)))
        assert len(engine.ship.stowaways) == 1


class TestMischief:
    def test_mites_chew_the_hull(self):
        engine, _ = _game()
        engine.ship.stowaways = ["Hull Mite"]
        hull = engine.ship.hull
        assert life_between_jumps(engine, random.Random(0)) == 1
        engine.ship.damage_hull(1, rng=random.Random(0))  # the caller applies the damage
        assert engine.ship.hull == hull - 1

    def test_rats_eat_supplies_but_not_the_mission(self):
        engine, _ = _game()
        engine.ship.stowaways = ["Rat"]
        medkit = build_item_entity({"char": "!", "color": (1, 1, 1), "name": "Med-kit", "type": "heal", "value": 5})
        nav = Entity(name="Nav Unit", item={"type": "nav_unit", "value": 1})
        engine.ship.cargo = [medkit, nav]
        life_between_jumps(engine, random.Random(0))
        assert engine.ship.cargo == [nav]
        assert "Med-kit" in _messages(engine)

    def test_nothing_aboard_nothing_happens(self):
        engine, _ = _game()
        assert life_between_jumps(engine, random.Random(0)) == 0

    def test_the_cat_catches_them_first(self):
        engine, _ = _game()
        engine.ship.stowaways = ["Rat"]
        engine.ship.crew = ["Ship's Cat"]
        medkit = build_item_entity({"char": "!", "color": (1, 1, 1), "name": "Med-kit", "type": "heal", "value": 5})
        engine.ship.cargo = [medkit]
        life_between_jumps(engine, random.Random(0))
        assert engine.ship.stowaways == []
        assert engine.ship.cargo == [medkit]
        assert "catches" in _messages(engine)

    def test_each_cat_catches_one(self):
        engine, _ = _game()
        engine.ship.stowaways = ["Hull Mite", "Rat", "Hull Mite"]
        engine.ship.crew = ["Ship's Cat"] * 2
        assert life_between_jumps(engine, random.Random(0)) == 1  # only the one that got away chews
        assert engine.ship.stowaways == ["Hull Mite"]


class TestAdoption:
    def test_a_cat_at_your_heels_comes_aboard(self):
        engine, _ = _game()
        game_map = _mission_map(engine, "Ship's Cat")
        adopt_companions(engine, game_map)
        assert engine.ship.crew == ["Ship's Cat"]
        assert not [e for e in game_map.entities if e.ai]

    def test_a_distant_cat_stays(self):
        engine, _ = _game()
        game_map = _mission_map(engine)
        game_map.entities.append(build_enemy(enemy_by_name("Ship's Cat"), 15, 9, random.Random(0)))
        adopt_companions(engine, game_map)
        assert engine.ship.crew == []

    def test_a_cat_you_hurt_will_not_follow(self):
        engine, _ = _game()
        game_map = _mission_map(engine, "Ship's Cat")
        next(e for e in game_map.entities if e.ai).ai_config["wronged"] = True
        adopt_companions(engine, game_map)
        assert engine.ship.crew == []

    def test_more_cats_can_join_the_first(self):
        engine, _ = _game()
        engine.ship.crew = ["Ship's Cat"]
        game_map = _mission_map(engine, "Ship's Cat", "Ship's Cat")
        adopt_companions(engine, game_map)
        assert engine.ship.crew == ["Ship's Cat"] * 3
        assert not [e for e in game_map.entities if e.ai]

    def test_there_is_only_room_for_so_many(self):
        limit = enemy_by_name("Ship's Cat").crew_limit
        engine, _ = _game()
        engine.ship.crew = ["Ship's Cat"] * (limit - 1)
        game_map = _mission_map(engine, "Ship's Cat", "Ship's Cat")
        adopt_companions(engine, game_map)
        assert engine.ship.crew == ["Ship's Cat"] * limit
        assert len([e for e in game_map.entities if e.ai]) == 1


def _reloaded(engine):
    """The game as it comes back from a save of *engine* made right now."""
    import json

    from engine.game_state import Engine
    from web.save_load import dict_to_engine, engine_to_dict

    loaded = Engine()
    dict_to_engine(json.loads(json.dumps(engine_to_dict(engine))), loaded)
    return loaded


class TestCompanionsInAMissionSave:
    """A save made mid-mission puts the player at the helm, with whoever walking out would have brought."""

    @staticmethod
    def _on_mission(*, distance: int = 1, **ai_config):
        from tests.conftest import enter_mission

        engine, _ = _game()
        enter_mission(engine, "colony")
        engine.game_map.entities[:] = [e for e in engine.game_map.entities if e.ai is None]
        player = engine.player
        cat = build_enemy(enemy_by_name("Ship's Cat"), player.x + distance, player.y, random.Random(0))
        cat.ai_config.update(ai_config)
        engine.game_map.entities.append(cat)
        return engine, cat

    def test_a_cat_at_your_heels_is_aboard_after_a_reload(self):
        engine, _ = self._on_mission()
        assert _reloaded(engine).ship.crew == ["Ship's Cat"]

    def test_saving_does_not_move_the_cat_in_the_live_game(self):
        engine, cat = self._on_mission()
        _reloaded(engine)
        assert cat in engine.game_map.entities
        assert engine.ship.crew == []

    def test_a_cat_that_walking_out_would_leave_behind_stays_behind(self):
        for engine, _ in (self._on_mission(distance=6), self._on_mission(wronged=True)):
            assert _reloaded(engine).ship.crew == []

    def test_a_dead_cat_stays_behind(self):
        engine, cat = self._on_mission()
        cat.fighter.hp = 0
        assert _reloaded(engine).ship.crew == []

    def test_a_full_ship_takes_no_more(self):
        full = ["Ship's Cat"] * enemy_by_name("Ship's Cat").crew_limit
        engine, _ = self._on_mission()
        engine.ship.crew = list(full)
        assert _reloaded(engine).ship.crew == full


class TestLifeAboard:
    def test_stowaways_are_waiting_when_you_board(self):
        engine, _ = _game()
        engine.ship.stowaways = ["Rat", "Hull Mite"]
        enter_ship(engine)
        aboard = {e.ai_config.get("species") for e in engine.game_map.entities if e.ai}
        assert {"Rat", "Hull Mite"} <= aboard
        assert engine.ship.stowaways == []

    def test_your_cat_greets_you(self):
        engine, _ = _game()
        engine.ship.crew = ["Ship's Cat"]
        enter_ship(engine)
        cats = [e for e in engine.game_map.entities if e.ai and e.ai_config.get("species") == "Ship's Cat"]
        assert len(cats) == 1
        from game.helpers import chebyshev

        assert chebyshev(cats[0].x, cats[0].y, engine.player.x, engine.player.y) <= 3

    def test_survivors_go_back_into_hiding_and_the_dead_stay_dead(self):
        engine, _ = _game()
        engine.ship.stowaways = ["Rat", "Rat"]
        engine.ship.crew = ["Ship's Cat"]
        enter_ship(engine)
        rats = [e for e in engine.game_map.entities if e.ai and e.ai_config.get("species") == "Rat"]
        rats[0].fighter.hp = 0
        engine.game_map.entities.remove(rats[0])
        engine.pop_state()
        assert engine.ship.stowaways == ["Rat"]
        assert engine.ship.crew == ["Ship's Cat"]

    def test_a_cat_killed_aboard_does_not_come_back(self):
        engine, _ = _game()
        engine.ship.crew = ["Ship's Cat"]
        enter_ship(engine)
        cat = next(e for e in engine.game_map.entities if e.ai)
        cat.fighter.hp = 0
        engine.game_map.entities.remove(cat)
        assert _reloaded(engine).ship.crew == []
        engine.pop_state()
        assert engine.ship.crew == []

    def test_crew_the_ship_has_no_room_to_show_are_still_crew(self, monkeypatch):
        engine, _ = _game()
        engine.ship.crew = ["Ship's Cat"]
        engine.ship.stowaways = ["Rat"]
        monkeypatch.setattr("game.shipboard._free_spot", lambda *args: None)
        enter_ship(engine)
        engine.pop_state()
        assert (engine.ship.crew, engine.ship.stowaways) == (["Ship's Cat"], ["Rat"])

    def test_a_save_made_aboard_keeps_the_cat_once(self):
        engine, _ = _game()
        engine.ship.crew = ["Ship's Cat"]
        enter_ship(engine)
        before = list(engine.game_map.entities)
        assert _reloaded(engine).ship.crew == ["Ship's Cat"]
        assert engine.game_map.entities == before  # the live session plays on untouched
        engine.pop_state()
        assert engine.ship.crew == ["Ship's Cat"]

    def test_a_full_crew_of_cats_comes_out_and_goes_back(self):
        full = ["Ship's Cat"] * enemy_by_name("Ship's Cat").crew_limit
        engine, _ = _game()
        engine.ship.crew = list(full)
        enter_ship(engine)
        assert len([e for e in engine.game_map.entities if e.ai]) == len(full)
        assert _reloaded(engine).ship.crew == full
        engine.pop_state()
        assert engine.ship.crew == full

    def test_settling_clears_the_ship_map(self):
        engine, _ = _game()
        engine.ship.stowaways = ["Rat"]
        welcome_aboard(engine, engine.ship.game_map)
        settle_ship_life(engine, engine.ship.game_map)
        assert not [e for e in engine.ship.game_map.entities if e.ai]

    def test_stowaways_and_crew_survive_a_save(self):
        from web.save_load import _ship_from_dict, _ship_to_dict

        engine, _ = _game()
        engine.ship.stowaways = ["Hull Mite"]
        engine.ship.crew = ["Ship's Cat"]
        loaded = _ship_from_dict(_ship_to_dict(engine.ship))
        assert (loaded.stowaways, loaded.crew) == (["Hull Mite"], ["Ship's Cat"])


class TestAHoledShip:
    """Crew live aboard a breached ship between jumps, so walking about in it must not kill them either."""

    @staticmethod
    def _board(*, crew=(), stowaways=()):
        engine, _ = _game()
        ship = engine.ship
        ship.crew, ship.stowaways = list(crew), list(stowaways)
        ship.damage_hull(1, rng=random.Random(0), near=ship.exit_pos)
        enter_ship(engine)
        assert engine.game_map.airless_tiles()[ship.exit_pos], "the breach should have vented the hatch"
        return engine

    @staticmethod
    def _pass_time(engine, turns: int = 10) -> None:
        from game.turn import advance_turn

        for _ in range(turns):
            advance_turn(engine)

    def test_a_full_crew_survives_a_vented_hatch(self):
        full = ["Ship's Cat"] * enemy_by_name("Ship's Cat").crew_limit
        engine = self._board(crew=full)
        self._pass_time(engine)
        assert "succumbs" not in _messages(engine)
        engine.pop_state()
        assert engine.ship.crew == full

    def test_crew_are_ready_for_a_breach_that_opens_later(self):
        from game.creatures import is_immune

        engine, _ = _game()
        engine.ship.crew = ["Ship's Cat"]
        enter_ship(engine)
        cat = next(e for e in engine.game_map.entities if e.ai)
        assert is_immune(cat, "vacuum")
        assert not is_immune(cat, "gas")

    def test_stowaways_get_no_such_help(self):
        """Venting the hold is a fair way to be rid of rats."""
        engine = self._board(stowaways=["Rat"])
        rat = next(e for e in engine.game_map.entities if e.ai)
        rat.x, rat.y = next(
            (x, y)
            for x, y in zip(*engine.game_map.airless_tiles().nonzero(), strict=True)
            if engine.game_map.is_walkable(x, y) and not engine.game_map.get_blocking_entity(x, y)
        )
        engine.game_map.invalidate_entity_index()
        self._pass_time(engine, turns=1)
        assert rat not in engine.game_map.entities


class TestTheCatOnTheProwl:
    """While the player walks about the ship, the cat goes for any vermin it sees."""

    @staticmethod
    def _aboard(*, cat_at=(6, 5), role: str | None = "crew"):
        engine, _ = _game()
        engine.game_map = _mission_map(engine)
        engine.game_map.visible[:] = True
        engine.player.fighter = Fighter(10, 10, 0, 1)
        cat = build_enemy(enemy_by_name("Ship's Cat"), *cat_at, random.Random(0))
        if role:
            cat.ai_config["aboard"] = role
        engine.game_map.entities.append(cat)
        return engine, cat

    @staticmethod
    def _add(engine, species: str, x: int, y: int):
        creature = build_enemy(enemy_by_name(species), x, y, random.Random(0))
        engine.game_map.entities.append(creature)
        engine.game_map.invalidate_entity_index()
        return creature

    @staticmethod
    def _prowl(engine, cat, turns: int = 12) -> None:
        for _ in range(turns):
            cat.ai.perform(cat, engine)
            engine.turn_counter += 1

    @pytest.mark.parametrize("vermin", ["Rat", "Hull Mite"])
    def test_it_runs_vermin_down_and_kills_them(self, vermin):
        engine, cat = self._aboard()
        prey = self._add(engine, vermin, 12, 5)
        self._prowl(engine, cat)
        assert prey not in engine.game_map.entities
        assert f"The Ship's Cat hits the {vermin}" in _messages(engine)

    def test_it_catches_vermin_on_the_run(self):
        """It pounces as it arrives: striking only from a standing start, it would trail them for ever."""
        engine, cat = self._aboard()
        rat = self._add(engine, "Rat", 8, 5)
        for _ in range(8):
            self._prowl(engine, cat, turns=1)
            if rat not in engine.game_map.entities:
                break
            rat.x += 1
            engine.game_map.invalidate_entity_index()
        assert rat not in engine.game_map.entities

    def test_it_goes_round_you_to_get_at_vermin(self):
        engine, cat = self._aboard(cat_at=(4, 5))
        rat = self._add(engine, "Rat", 9, 5)
        self._prowl(engine, cat)
        assert rat not in engine.game_map.entities
        assert (engine.player.x, engine.player.y) == (5, 5)

    def test_it_waits_by_you_when_you_fill_the_only_way_through(self):
        from world import tile_types

        engine, cat = self._aboard(cat_at=(4, 5))
        engine.game_map.tiles[5, :] = tile_types.wall
        engine.game_map.tiles[5, 5] = tile_types.floor
        engine.game_map.clear_fov_cache()
        rat = self._add(engine, "Rat", 9, 5)
        self._prowl(engine, cat, turns=5)
        assert rat in engine.game_map.entities
        assert (cat.x, cat.y) == (4, 5)

    def test_it_strikes_once_a_turn(self):
        engine, cat = self._aboard()
        rat = self._add(engine, "Rat", 8, 5)
        rat.fighter.hp = rat.fighter.max_hp = 10
        self._prowl(engine, cat, turns=1)
        assert rat.fighter.hp == 9
        self._prowl(engine, cat, turns=1)
        assert rat.fighter.hp == 8

    def test_it_clears_them_all_then_comes_back_to_you(self):
        from game.helpers import chebyshev

        engine, cat = self._aboard()
        prey = [self._add(engine, "Rat", 11, 4), self._add(engine, "Hull Mite", 11, 8)]
        self._prowl(engine, cat, turns=30)
        assert not [p for p in prey if p in engine.game_map.entities]
        assert chebyshev(cat.x, cat.y, engine.player.x, engine.player.y) <= 2

    def test_it_leaves_everything_else_alone(self):
        engine, cat = self._aboard()
        others = [self._add(engine, "Pirate", 7, 5), self._add(engine, "Glowmoth", 7, 6)]
        hp = [o.fighter.hp for o in others]
        self._prowl(engine, cat)
        assert [o.fighter.hp for o in others] == hp

    def test_it_never_turns_on_you(self):
        engine, cat = self._aboard()
        cat.ai._attack(cat, engine)
        self._prowl(engine, cat)
        assert engine.player.fighter.hp == engine.player.fighter.max_hp
        assert "hits you" not in _messages(engine)

    def test_a_cat_that_is_not_your_crew_does_not_hunt(self):
        engine, cat = self._aboard(role=None)
        rat = self._add(engine, "Rat", 7, 5)
        self._prowl(engine, cat)
        assert rat in engine.game_map.entities

    def test_it_does_not_know_about_vermin_it_cannot_see(self):
        from world import tile_types

        engine, cat = self._aboard()
        engine.game_map.tiles[9, :] = tile_types.wall
        rat = self._add(engine, "Rat", 11, 5)
        self._prowl(engine, cat)
        assert rat in engine.game_map.entities
        assert (cat.x, cat.y) == (6, 5)

    def test_vermin_it_can_see_but_not_reach_do_not_keep_it_from_you(self):
        from game.helpers import chebyshev
        from world import tile_types

        engine, cat = self._aboard(cat_at=(11, 5))
        engine.game_map.tiles[13, :] = tile_types.structure_window
        rat = self._add(engine, "Rat", 15, 5)
        assert engine.game_map.fov_from(cat.x, cat.y, 8)[rat.x, rat.y]
        self._prowl(engine, cat)
        assert rat in engine.game_map.entities
        assert chebyshev(cat.x, cat.y, engine.player.x, engine.player.y) <= 2

    def test_vermin_behind_glass_do_not_distract_it_from_vermin_it_can_catch(self):
        from tests.conftest import glass_in

        engine, cat = self._aboard()
        glass_in(engine.game_map, 8, 5)
        behind_glass, in_the_open = self._add(engine, "Rat", 8, 5), self._add(engine, "Rat", 6, 10)
        seen = engine.game_map.fov_from(cat.x, cat.y, 8)
        assert seen[behind_glass.x, behind_glass.y] and seen[in_the_open.x, in_the_open.y]
        self._prowl(engine, cat)
        assert in_the_open not in engine.game_map.entities
        assert behind_glass in engine.game_map.entities

    def test_every_cat_aboard_hunts(self):
        engine, cat = self._aboard()
        other = self._add(engine, "Ship's Cat", 6, 6)
        other.ai_config["aboard"] = "crew"
        near, far = self._add(engine, "Rat", 8, 2), self._add(engine, "Rat", 8, 9)
        for _ in range(3):
            self._prowl(engine, cat, turns=1)
            self._prowl(engine, other, turns=1)
        assert near not in engine.game_map.entities and far not in engine.game_map.entities

    def test_a_cat_you_hurt_is_too_busy_running(self):
        from game.creatures import provoke

        engine, cat = self._aboard()
        cat.fighter.hp = 1
        provoke(engine, cat)
        rat = self._add(engine, "Rat", 7, 5)
        self._prowl(engine, cat, turns=1)
        assert rat in engine.game_map.entities

    def test_what_it_kills_aboard_is_gone_for_good(self):
        from game.turn import advance_turn

        engine, _ = _game()
        engine.ship.stowaways = ["Rat"]
        engine.ship.crew = ["Ship's Cat"]
        enter_ship(engine)
        rat = next(e for e in engine.game_map.entities if e.ai and e.ai_config["species"] == "Rat")
        cat = next(e for e in engine.game_map.entities if e.ai and e.ai_config["species"] == "Ship's Cat")
        spot = next(
            (cat.x + dx, cat.y + dy)
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
            if engine.game_map.is_walkable(cat.x + dx, cat.y + dy)
            and not engine.game_map.get_blocking_entity(cat.x + dx, cat.y + dy)
        )
        rat.x, rat.y = spot
        engine.game_map.invalidate_entity_index()
        for _ in range(10):
            advance_turn(engine)
        engine.pop_state()
        assert (engine.ship.stowaways, engine.ship.crew) == ([], ["Ship's Cat"])


class TestAFrightenedCat:
    """A cat knows what it cannot kill, and runs from it."""

    _aboard = staticmethod(TestTheCatOnTheProwl._aboard)
    _add = staticmethod(TestTheCatOnTheProwl._add)
    _prowl = staticmethod(TestTheCatOnTheProwl._prowl)

    @pytest.mark.parametrize("role", ["crew", None])
    @pytest.mark.parametrize("threat", ["Pirate", "Feral Hound", "Bot"])
    def test_it_runs_from_what_it_cannot_kill(self, threat, role):
        from game.helpers import chebyshev

        engine, cat = self._aboard(cat_at=(10, 5), role=role)
        foe = self._add(engine, threat, 13, 5)
        distance = 3
        for _ in range(5):
            self._prowl(engine, cat, turns=1)
            now = chebyshev(cat.x, cat.y, foe.x, foe.y)
            assert now >= distance, "it ran towards the danger"
            distance = now
        assert distance >= 7

    def test_it_runs_round_you_when_you_are_in_its_way(self):
        from game.helpers import chebyshev

        engine, cat = self._aboard(cat_at=(8, 5))
        engine.player.x = 7
        engine.game_map.invalidate_entity_index()
        pirate = self._add(engine, "Pirate", 11, 5)
        self._prowl(engine, cat, turns=5)
        assert chebyshev(cat.x, cat.y, pirate.x, pirate.y) >= 7
        assert cat.x < engine.player.x

    @pytest.mark.parametrize("species", ["Colonist", "Glowmoth", "Trader", "Ship's Cat", "Rat"])
    def test_it_is_not_afraid_of_everyone(self, species):
        engine, cat = self._aboard(role=None)
        self._add(engine, species, 8, 5)
        self._prowl(engine, cat, turns=5)
        assert (cat.x, cat.y) == (6, 5)

    def test_it_lets_sleeping_pirates_lie(self):
        engine, cat = self._aboard()
        self._add(engine, "Pirate", 8, 5).ai_state = "sleeping"
        self._prowl(engine, cat, turns=5)
        assert (cat.x, cat.y) == (6, 5)

    def test_someone_who_turns_on_you_scares_it_too(self):
        from game.creatures import provoke

        engine, cat = self._aboard()
        colonist = self._add(engine, "Colonist", 8, 5)
        provoke(engine, colonist)
        self._prowl(engine, cat, turns=3)
        assert cat.x < 6

    def test_fear_comes_before_the_hunt(self):
        engine, cat = self._aboard(cat_at=(10, 5))
        rat = self._add(engine, "Rat", 11, 6)
        self._add(engine, "Pirate", 13, 5)
        self._prowl(engine, cat, turns=4)
        assert rat in engine.game_map.entities

    def test_it_comes_back_when_the_danger_is_dead(self):
        from game.helpers import chebyshev

        engine, cat = self._aboard()
        pirate = self._add(engine, "Pirate", 4, 5)
        self._prowl(engine, cat, turns=6)
        assert chebyshev(cat.x, cat.y, engine.player.x, engine.player.y) > 2
        engine.game_map.entities.remove(pirate)
        engine.game_map.invalidate_entity_index()
        self._prowl(engine, cat, turns=12)
        assert chebyshev(cat.x, cat.y, engine.player.x, engine.player.y) <= 2

    def test_cornered_it_cowers(self):
        from world import tile_types

        engine, cat = self._aboard(cat_at=(1, 1))
        engine.game_map.tiles[1:-1, 2] = tile_types.wall  # a dead-end corridor
        pirate = self._add(engine, "Pirate", 3, 1)
        self._prowl(engine, cat, turns=4)
        assert (cat.x, cat.y) == (1, 1)
        assert pirate.fighter.hp == pirate.fighter.max_hp

    def test_danger_behind_glass_does_not_bother_it(self):
        from world import tile_types

        engine, cat = self._aboard()
        engine.game_map.tiles[9, :] = tile_types.structure_window
        pirate = self._add(engine, "Pirate", 11, 5)
        assert engine.game_map.fov_from(cat.x, cat.y, 8)[pirate.x, pirate.y]
        self._prowl(engine, cat, turns=5)
        assert (cat.x, cat.y) == (6, 5)


class TestWiring:
    def test_leaving_a_mission_can_bring_vermin_home(self):
        from tests.conftest import enter_mission

        engine, _ = _game()
        enter_mission(engine, "colony")
        player = engine.player
        rat = build_enemy(enemy_by_name("Rat"), player.x, player.y, random.Random(0))
        rat.ai_config["stowaway"]["chance"] = 1.0
        engine.game_map.entities.append(rat)
        engine.pop_state()
        assert engine.ship.stowaways == ["Rat"]

    def test_jumping_lets_them_loose(self):
        from tests.conftest import FakeEvent, key_for
        from ui.strategic_state import _direction

        engine, strategic = _game()
        engine.ship.stowaways = ["Hull Mite"]
        hull = engine.ship.hull
        galaxy = engine.galaxy
        here = galaxy.systems[galaxy.current_system]
        dest = next(iter(here.connections))
        strategic.focus = "navigation"
        strategic.ev_key(engine, FakeEvent(key_for(_direction(here, galaxy.systems[dest]))))
        assert engine.ship.hull == hull - 1
        assert "chew" in _messages(engine)


# ---------------------------------------------------------------------------
# Wrecks that don't stay empty
# ---------------------------------------------------------------------------


class TestWreckColonisation:
    def _wreck(self):
        from game.wreck import WreckRecord
        from world.galaxy import Location

        location = Location("Raider 500", WRECK_LOC_TYPE, system_name="Somewhere")
        location.visited = True
        location.wreck = WreckRecord(ship_seed=7)
        return location

    def test_wrecks_have_settlers_in_waiting(self):
        communities = COMMUNITIES[WRECK_LOC_TYPE]
        assert len(communities) >= 2
        assert all(c.report.strip() for c in communities)

    def test_a_fresh_wreck_is_empty(self):
        from game.creatures import community_of

        assert community_of(self._wreck()) is None

    def test_time_brings_settlers(self):
        from game.creatures import community_of
        from game.shipboard import colonise_wrecks

        location = self._wreck()
        galaxy = type("G", (), {"systems": {"Somewhere": type("S", (), {"locations": [location]})()}})()
        colonise_wrecks(galaxy, _Always(0.0))
        assert location.wreck.community in {c.name for c in COMMUNITIES[WRECK_LOC_TYPE]}
        assert community_of(location).name == location.wreck.community

    def test_settlers_stay_settled(self):
        from game.shipboard import colonise_wrecks

        location = self._wreck()
        location.wreck.community = "Glowmoth roost"
        galaxy = type("G", (), {"systems": {"Somewhere": type("S", (), {"locations": [location]})()}})()
        colonise_wrecks(galaxy, _Always(0.0))
        assert location.wreck.community == "Glowmoth roost"

    def test_settlers_live_aboard_the_same_ship(self):
        import numpy as np

        from ui.tactical_state import TacticalState
        from world.boarding_ship import generate_pirate_ship

        engine, _ = _game()
        location = self._wreck()
        location.wreck.community = "Mite colony"
        members = set(next(c for c in COMMUNITIES[WRECK_LOC_TYPE] if c.name == "Mite colony").members)
        engine.push_state(TacticalState(location=location, depth=3))
        species = {e.ai_config.get("species") for e in engine.game_map.entities if e.ai}
        assert species and species <= members
        pristine, _, _ = generate_pirate_ship(7)
        assert np.array_equal(engine.game_map.tiles["tile_id"], pristine.tiles["tile_id"])

    def test_the_community_is_saved_with_the_wreck(self):
        from web.save_load import _wreck_from_dict, _wreck_to_dict

        location = self._wreck()
        location.wreck.community = "Scavenger camp"
        assert _wreck_from_dict(_wreck_to_dict(location.wreck)).community == "Scavenger camp"

    @pytest.mark.parametrize("jumps", [30])
    def test_jumping_around_eventually_settles_a_wreck(self, jumps):
        from tests.conftest import FakeEvent, key_for
        from ui.strategic_state import _direction

        engine, strategic = _game()
        location = self._wreck()
        galaxy = engine.galaxy
        galaxy.systems[galaxy.current_system].locations.append(location)
        strategic.focus = "navigation"
        for _ in range(jumps):
            here = galaxy.systems[galaxy.current_system]
            dest = next(iter(here.connections))
            engine.ship.fuel = engine.ship.max_fuel
            strategic.ev_key(engine, FakeEvent(key_for(_direction(here, galaxy.systems[dest]))))
            if location.wreck.community:
                break
        assert location.wreck.community


def test_the_jump_count_survives_a_save():
    from web.save_load import _galaxy_from_dict, _galaxy_to_dict
    from world.galaxy import Galaxy

    galaxy = Galaxy(seed=2)
    galaxy.jumps = 7
    assert _galaxy_from_dict(_galaxy_to_dict(galaxy)).jumps == 7
