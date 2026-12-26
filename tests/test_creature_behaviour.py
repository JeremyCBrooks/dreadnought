"""Creatures behave as their data says: temperaments, built-in weapons, immunities, death throes, glow,
disguises and chores."""

from __future__ import annotations

import random

import pytest

from data.enemies import enemy_by_name
from game.actions import BumpAction, InteractAction, MeleeAction
from game.creatures import is_disguised
from game.entity import Entity, Fighter
from game.factories import build_enemy, build_item_entity
from game.helpers import chebyshev
from game.turn import advance_turn
from tests.conftest import MockEngine, make_arena
from world import tile_types


def _arena(w: int = 24, h: int = 16, player_at: tuple[int, int] = (2, 2), hp: int = 30):
    gm = make_arena(w, h)
    gm.visible[:] = True
    gm.explored[:] = True
    player = Entity(x=player_at[0], y=player_at[1], name="Player", fighter=Fighter(hp, hp, 0, 1))
    gm.entities.append(player)
    return MockEngine(gm, player), player


def _spawn(engine, species: str, x: int, y: int) -> Entity:
    creature = build_enemy(enemy_by_name(species), x, y, random.Random(0))
    engine.game_map.entities.append(creature)
    return creature


def _run(engine, creature, turns: int) -> None:
    for _ in range(turns):
        if creature.fighter.hp <= 0 or creature not in engine.game_map.entities:
            return
        engine.game_map.clear_fov_cache()
        engine.game_map.invalidate_entity_index()
        creature.ai.perform(creature, engine)
        engine.turn_counter += 1


def _messages(engine) -> str:
    return " ".join(text for text, *_ in engine.message_log.messages)


# ---------------------------------------------------------------------------
# Temperaments
# ---------------------------------------------------------------------------


class TestHostile:
    def test_attacks_the_player_on_sight(self):
        engine, player = _arena()
        _run(engine, _spawn(engine, "Rat", 3, 2), turns=4)
        assert player.fighter.hp < player.fighter.max_hp


class TestTerritorial:
    def test_leaves_a_peaceful_player_alone(self):
        engine, player = _arena()
        colonist = _spawn(engine, "Colonist", 3, 2)
        _run(engine, colonist, turns=10)
        assert player.fighter.hp == player.fighter.max_hp
        assert colonist.ai_state != "hunting"

    def test_fights_back_once_struck(self):
        engine, player = _arena()
        colonist = _spawn(engine, "Colonist", 3, 2)
        colonist.fighter.hp = colonist.fighter.max_hp = 30
        MeleeAction(colonist).perform(engine, player)
        assert colonist.ai_config["temperament"] == "hostile"
        assert colonist.ai_state == "hunting"
        _run(engine, colonist, turns=4)
        assert player.fighter.hp < player.fighter.max_hp

    def test_a_ranged_shot_provokes_it_too(self):
        from game.actions import RangedAction

        engine, player = _arena()
        colonist = _spawn(engine, "Colonist", 6, 2)
        colonist.fighter.hp = colonist.fighter.max_hp = 30
        blaster = build_item_entity(
            {"char": "}", "color": (1, 1, 1), "name": "Blaster", "type": "weapon", "value": 1}
            | {"weapon_class": "ranged", "range": 8, "ammo": 3, "max_ammo": 3}
        )
        player.inventory.append(blaster)
        shot = RangedAction(colonist)
        shot.confirmed = True
        shot.perform(engine, player)
        assert colonist.ai_state == "hunting"


class TestSkittish:
    def test_flees_from_an_approaching_player(self):
        engine, player = _arena(player_at=(6, 7))
        grazer = _spawn(engine, "Lithovore", 9, 7)
        before = chebyshev(player.x, player.y, grazer.x, grazer.y)
        _run(engine, grazer, turns=8)
        assert grazer.ai_state == "fleeing"
        assert chebyshev(player.x, player.y, grazer.x, grazer.y) > before

    def test_never_bites_even_when_cornered(self):
        engine, player = _arena(w=5, h=5, player_at=(2, 2))
        grazer = _spawn(engine, "Lithovore", 1, 1)
        _run(engine, grazer, turns=10)
        assert player.fighter.hp == player.fighter.max_hp


class TestDocile:
    def test_ignores_the_player(self):
        engine, player = _arena()
        drifter = _spawn(engine, "Spore Drifter", 3, 2)
        _run(engine, drifter, turns=10)
        assert player.fighter.hp == player.fighter.max_hp
        assert drifter.ai_state == "wandering"

    def test_turns_skittish_when_hurt(self):
        engine, player = _arena()
        moth = _spawn(engine, "Glowmoth", 3, 2)
        moth.fighter.hp = moth.fighter.max_hp = 30
        MeleeAction(moth).perform(engine, player)
        assert moth.ai_config["temperament"] == "skittish"
        assert moth.ai_state == "fleeing"


class TestFriendly:
    def test_follows_the_player(self):
        engine, player = _arena(player_at=(2, 7))
        cat = _spawn(engine, "Ship's Cat", 14, 7)
        _run(engine, cat, turns=12)
        assert chebyshev(player.x, player.y, cat.x, cat.y) <= 2

    def test_never_attacks(self):
        engine, player = _arena()
        cat = _spawn(engine, "Ship's Cat", 3, 2)
        _run(engine, cat, turns=10)
        assert player.fighter.hp == player.fighter.max_hp

    def test_bumping_it_swaps_places_instead_of_attacking(self):
        engine, player = _arena()
        cat = _spawn(engine, "Ship's Cat", 3, 2)
        BumpAction(1, 0).perform(engine, player)
        assert (player.x, player.y) == (3, 2)
        assert (cat.x, cat.y) == (2, 2)
        assert cat.fighter.hp == cat.fighter.max_hp

    def test_turns_wary_when_hurt(self):
        engine, player = _arena()
        cat = _spawn(engine, "Ship's Cat", 3, 2)
        cat.fighter.hp = cat.fighter.max_hp = 30
        MeleeAction(cat).perform(engine, player)
        assert cat.ai_config["temperament"] == "skittish"


class TestProvokingAHostile:
    def test_wakes_a_sleeper(self):
        engine, player = _arena()
        drone = _spawn(engine, "Security Drone", 12, 12)
        drone.fighter.hp = drone.fighter.max_hp = 30
        assert drone.ai_state == "sleeping"
        MeleeAction(drone).perform(engine, player)
        assert drone.ai_state == "hunting"


# ---------------------------------------------------------------------------
# Built-in weapons and immobility
# ---------------------------------------------------------------------------


class TestSentryTurret:
    def test_never_moves(self):
        engine, player = _arena(player_at=(2, 7))
        turret = _spawn(engine, "Sentry Turret", 12, 7)
        _run(engine, turret, turns=12)
        assert (turret.x, turret.y) == (12, 7)

    def test_shoots_a_player_in_range(self):
        engine, player = _arena(player_at=(7, 7))
        turret = _spawn(engine, "Sentry Turret", 12, 7)
        _run(engine, turret, turns=3)
        assert player.fighter.hp < player.fighter.max_hp

    def test_never_runs_out_of_ammo(self):
        engine, player = _arena(player_at=(7, 7), hp=200)
        turret = _spawn(engine, "Sentry Turret", 12, 7)
        _run(engine, turret, turns=10)
        hp_after_ten = player.fighter.hp
        _run(engine, turret, turns=5)
        assert player.fighter.hp < hp_after_ten

    def test_is_harmless_beyond_its_range(self):
        engine, player = _arena(w=30, player_at=(2, 7))
        _run(engine, _spawn(engine, "Sentry Turret", 20, 7), turns=6)
        assert player.fighter.hp == player.fighter.max_hp

    def test_leaves_no_gun_behind(self):
        engine, player = _arena()
        turret = _spawn(engine, "Sentry Turret", 3, 2)
        turret.fighter.hp = 1
        player.fighter.power = 50
        MeleeAction(turret).perform(engine, player)
        assert turret not in engine.game_map.entities
        assert not [e for e in engine.game_map.entities if e.item and e.item.get("natural")]


@pytest.mark.parametrize("species", ["Sentry Turret", "Brood Mother"])
class TestRootedCreatures:
    """One that cannot move is not stuck: it stays alert for as long as it can see the player."""

    @staticmethod
    def _awake_in_sight(species):
        """*species* hunting a player it can see but not reach: 8 tiles off, with glass between them."""
        engine, player = _arena(w=30, player_at=(2, 7))
        for y in range(1, 15):
            engine.game_map.tiles[6, y] = tile_types.structure_window
        creature = _spawn(engine, species, 10, 7)
        creature.ai_state, creature.ai_target = "hunting", (player.x, player.y)
        assert creature.ai._can_see_player(creature, engine)
        return engine, player, creature

    def test_does_not_doze_off_while_watching_the_player(self, species):
        engine, _, creature = self._awake_in_sight(species)
        _run(engine, creature, turns=60)
        assert creature.ai_state == "hunting"

    def test_goes_back_to_sleep_once_the_player_has_been_gone_a_while(self, species):
        engine, player, creature = self._awake_in_sight(species)
        player.x = 1
        engine.game_map.tiles[6, 1:15] = tile_types.wall
        _run(engine, creature, turns=creature.ai_config["memory_turns"] + 2)
        assert creature.ai_state == "sleeping"


def test_a_creature_that_can_move_still_gives_up_on_a_player_behind_glass():
    engine, player = _arena(w=30, player_at=(2, 7))
    engine.game_map.tiles[6, 1:15] = tile_types.structure_window
    bot = _spawn(engine, "Bot", 8, 7)
    bot.ai_state, bot.ai_target = "hunting", (player.x, player.y)
    seen = set()
    for _ in range(60):
        _run(engine, bot, turns=1)
        seen.add(bot.ai_state)
    assert "wandering" in seen


class TestLosingItsNerve:
    @pytest.mark.parametrize("species", ["Acid Spitter", "Feral Hound"])
    def test_flees_when_nearly_dead_but_not_before(self, species):
        engine, player = _arena(player_at=(5, 7))
        creature = _spawn(engine, species, 8, 7)
        creature.ai_state, creature.ai_target = "hunting", (player.x, player.y)
        creature.fighter.hp = 2
        _run(engine, creature, turns=1)
        assert creature.ai_state == "hunting"
        creature.fighter.hp = 1
        _run(engine, creature, turns=1)
        assert creature.ai_state == "fleeing"


class TestAcidSpitter:
    def test_spits_from_a_distance(self):
        engine, player = _arena(player_at=(5, 7))
        _run(engine, _spawn(engine, "Acid Spitter", 8, 7), turns=3)
        assert player.fighter.hp < player.fighter.max_hp
        assert "Acid Spit" in _messages(engine) or "shoots" in _messages(engine)


# ---------------------------------------------------------------------------
# Hazard immunities
# ---------------------------------------------------------------------------


def _environment_ticks(engine, creature, turns: int) -> None:
    from game.environment import apply_environment_tick_entity

    for _ in range(turns):
        if creature in engine.game_map.entities:
            apply_environment_tick_entity(engine, creature)


class TestImmunities:
    def test_vent_lurker_breathes_gas(self):
        engine, _ = _arena()
        engine.environment = {"gas": 1}
        lurker = _spawn(engine, "Vent Lurker", 10, 10)
        _environment_ticks(engine, lurker, 6)
        assert lurker.fighter.hp == lurker.fighter.max_hp

    def test_rats_do_not(self):
        engine, _ = _arena()
        engine.environment = {"gas": 1}
        rat = _spawn(engine, "Rat", 10, 10)
        _environment_ticks(engine, rat, 3)
        assert rat.fighter.hp < rat.fighter.max_hp or rat not in engine.game_map.entities

    def test_hull_mites_live_in_vacuum(self):
        engine, _ = _arena()
        engine.environment = {"vacuum": 1}
        engine.game_map.hazard_overlays["vacuum"] = engine.game_map.tiles["walkable"].copy()
        engine.game_map._hazards_dirty = False
        mite = _spawn(engine, "Hull Mite", 10, 10)
        _environment_ticks(engine, mite, 6)
        assert mite in engine.game_map.entities


# ---------------------------------------------------------------------------
# Death throes
# ---------------------------------------------------------------------------


def _kill(engine, player, creature) -> None:
    creature.fighter.hp = 1
    player.fighter.power = 50
    MeleeAction(creature).perform(engine, player)


class TestDeathEffects:
    def test_spore_drifter_bursts_on_whoever_is_next_to_it(self):
        engine, player = _arena()
        _kill(engine, player, _spawn(engine, "Spore Drifter", 3, 2))
        assert player.fighter.hp < player.fighter.max_hp
        assert "bursts in a cloud of spores" in _messages(engine)

    def test_a_drifter_shot_from_afar_hurts_nobody(self):
        engine, player = _arena()
        drifter = _spawn(engine, "Spore Drifter", 8, 8)
        drifter.fighter.hp = 0
        from game.actions import _apply_damage_and_death

        _apply_damage_and_death(engine, player, drifter, 0)
        assert player.fighter.hp == player.fighter.max_hp

    def test_breacher_charge_hits_everything_beside_it(self):
        engine, player = _arena()
        breacher = _spawn(engine, "Breacher", 3, 2)
        rat = _spawn(engine, "Rat", 4, 2)
        _kill(engine, player, breacher)
        assert player.fighter.hp <= player.fighter.max_hp - 3
        assert rat not in engine.game_map.entities
        assert "demolition charge detonates" in _messages(engine)

    def test_plain_creatures_just_die(self):
        engine, player = _arena()
        _kill(engine, player, _spawn(engine, "Rat", 3, 2))
        assert player.fighter.hp == player.fighter.max_hp


# ---------------------------------------------------------------------------
# Glow
# ---------------------------------------------------------------------------


class TestGlowmoth:
    def _dark_arena(self):
        engine, player = _arena(player_at=(1, 1))
        engine.game_map.fully_lit = False
        return engine, player

    def test_lights_up_the_dark_around_it(self):
        engine, _ = self._dark_arena()
        dark = engine.game_map.get_light_map()[10, 8].sum()
        _spawn(engine, "Glowmoth", 10, 8)
        assert engine.game_map.get_light_map()[10, 8].sum() > dark

    def test_its_light_moves_with_it(self):
        engine, _ = self._dark_arena()
        moth = _spawn(engine, "Glowmoth", 4, 8)
        engine.game_map.get_light_map()
        moth.x = 18
        light = engine.game_map.get_light_map()
        assert light[18, 8].sum() > light[4, 8].sum()

    def test_a_dead_moth_goes_dark(self):
        engine, player = self._dark_arena()
        moth = _spawn(engine, "Glowmoth", 10, 8)
        _kill(engine, player, moth)
        assert engine.game_map.get_light_map()[10, 8].sum() == 0


# ---------------------------------------------------------------------------
# Disguise
# ---------------------------------------------------------------------------


class TestScrapMimic:
    def test_passes_for_a_crate(self):
        engine, _ = _arena()
        mimic = _spawn(engine, "Scrap Mimic", 10, 8)
        assert (mimic.char, mimic.name) == ("=", "Crate")
        assert mimic.interactable
        assert is_disguised(mimic)

    def test_reads_as_a_crate_on_the_hud_and_in_look_mode(self):
        from game.scanner import build_nearby_entries

        engine, _ = _arena()
        _spawn(engine, "Scrap Mimic", 4, 2)
        (entry,) = [e for e in build_nearby_entries(engine) if e.x == 4]
        assert entry.category == "container"
        assert "[e] to interact" in " ".join(text for text, _ in engine.game_map.describe_at(4, 2))

    def test_waits_until_someone_comes_close(self):
        engine, _ = _arena()
        mimic = _spawn(engine, "Scrap Mimic", 12, 8)
        _run(engine, mimic, turns=8)
        assert (mimic.x, mimic.y) == (12, 8)
        assert is_disguised(mimic)

    def test_reaching_inside_springs_the_ambush(self):
        engine, player = _arena()
        mimic = _spawn(engine, "Scrap Mimic", 3, 2)
        InteractAction(1, 0).perform(engine, player)
        assert not is_disguised(mimic)
        assert mimic.name == "Scrap Mimic"
        assert mimic.ai_state == "hunting"
        assert player.fighter.hp < player.fighter.max_hp
        assert "Crate was a Scrap Mimic" in _messages(engine)

    def test_lunges_at_a_player_who_stands_beside_it(self):
        engine, player = _arena()
        mimic = _spawn(engine, "Scrap Mimic", 3, 2)
        _run(engine, mimic, turns=1)
        assert not is_disguised(mimic)
        assert player.fighter.hp < player.fighter.max_hp

    def test_striking_it_gives_it_away(self):
        engine, player = _arena()
        mimic = _spawn(engine, "Scrap Mimic", 3, 2)
        mimic.fighter.hp = mimic.fighter.max_hp = 30
        BumpAction(1, 0).perform(engine, player)
        assert not is_disguised(mimic)
        assert mimic.ai_state == "hunting"

    def test_a_scan_finds_the_heartbeat(self):
        from game.scanner import perform_area_scan

        engine, player = _arena()
        mimic = _spawn(engine, "Scrap Mimic", 9, 2)
        scanner = build_item_entity(
            {"char": "]", "color": (1, 1, 1), "name": "Scanner", "type": "scanner", "value": 1}
            | {"scanner_tier": 2, "range": 10, "uses": 3}
        )
        results = perform_area_scan(engine, player, scanner=scanner)
        assert not is_disguised(mimic)
        assert any(entry.category == "creature" for entry in results.entries)
        assert player.fighter.hp == player.fighter.max_hp

    def test_is_not_offered_as_a_ranged_target_while_disguised(self):
        from game.creatures import is_target

        engine, _ = _arena()
        assert not is_target(_spawn(engine, "Scrap Mimic", 9, 2))
        assert is_target(_spawn(engine, "Rat", 9, 4))

    def test_disguise_survives_a_save(self):
        from web.save_load import _entity_from_dict, _entity_to_dict

        engine, _ = _arena()
        restored = _entity_from_dict(_entity_to_dict(_spawn(engine, "Scrap Mimic", 9, 2)))
        assert is_disguised(restored)
        assert restored.name == "Crate"
        assert restored.ai_state == "lurking"


# ---------------------------------------------------------------------------
# Chores
# ---------------------------------------------------------------------------


class TestCustodian:
    def test_welds_a_neighbouring_breach_shut(self):
        engine, _ = _arena()
        gm = engine.game_map
        gm.open_hull_breach(10, 0)
        custodian = _spawn(engine, "Custodian", 10, 1)
        _run(engine, custodian, turns=2)
        assert (10, 0) not in gm.hull_breaches
        assert int(gm.tiles["tile_id"][10, 0]) != int(tile_types.hull_breach["tile_id"])
        assert not gm.tiles["walkable"][10, 0]

    def test_closes_a_door_left_open(self):
        engine, _ = _arena()
        gm = engine.game_map
        gm.tiles[10, 9] = tile_types.door_open
        custodian = _spawn(engine, "Custodian", 10, 8)
        _run(engine, custodian, turns=2)
        assert int(gm.tiles["tile_id"][10, 9]) == int(tile_types.door_closed["tile_id"])

    def _walled_off(self, visible: bool = True):
        """A custodian with somewhere to be on the far side of a wall with one closed door at (12, 8)."""
        engine, _ = _arena()
        gm = engine.game_map
        gm.tiles[12, 1:15] = tile_types.wall
        gm.tiles[12, 8] = tile_types.door_closed
        gm.visible[:] = visible
        custodian = _spawn(engine, "Custodian", 9, 8)
        custodian.ai_wander_goal = (18, 8)
        return engine, custodian

    def test_gets_through_a_closed_door_on_its_way(self):
        engine, custodian = self._walled_off()
        _run(engine, custodian, turns=12)
        assert custodian.x > 12
        assert _messages(engine).count("opens a door") == 1

    def test_closes_the_door_behind_it(self):
        engine, custodian = self._walled_off()
        _run(engine, custodian, turns=12)
        assert int(engine.game_map.tiles["tile_id"][12, 8]) == int(tile_types.door_closed["tile_id"])

    def test_two_meeting_at_a_door_do_not_fight_over_it(self):
        """Each stands where the other wants to go: one must not shut what the other opens."""
        engine, left = self._walled_off()
        left.x = 11
        right = _spawn(engine, "Custodian", 13, 8)
        right.ai_wander_goal = (6, 8)
        for _ in range(40):
            _run(engine, left, turns=1)
            _run(engine, right, turns=1)
        assert _messages(engine).count("opens a door") <= 4

    def test_a_door_opened_out_of_sight_is_not_reported(self):
        engine, custodian = self._walled_off(visible=False)
        _run(engine, custodian, turns=12)
        assert custodian.x > 12
        assert "door" not in _messages(engine)

    def test_leaves_a_breach_with_something_lying_in_it(self):
        engine, _ = _arena()
        gm = engine.game_map
        gm.open_hull_breach(10, 0)
        gm.entities.append(Entity(x=10, y=0, name="Navigation Unit", item={"type": "nav_unit", "value": 1}))
        gm.entities[-1].blocks_movement = False
        _run(engine, _spawn(engine, "Custodian", 10, 1), turns=2)
        assert gm.hull_breaches == [(10, 0)]

    def test_leaves_a_door_someone_is_standing_in(self):
        engine, player = _arena(player_at=(10, 9))
        gm = engine.game_map
        gm.tiles[10, 9] = tile_types.door_open
        custodian = _spawn(engine, "Custodian", 10, 8)
        _run(engine, custodian, turns=3)
        assert int(gm.tiles["tile_id"][10, 9]) == int(tile_types.door_open["tile_id"])

    def test_works_around_a_peaceful_player(self):
        engine, player = _arena()
        _run(engine, _spawn(engine, "Custodian", 3, 2), turns=10)
        assert player.fighter.hp == player.fighter.max_hp


# ---------------------------------------------------------------------------
# Doors that hold the air in
# ---------------------------------------------------------------------------


class TestAirtightDoors:
    def _beside_a_vented_room(self, vented: bool = True):
        """A pirate in the left room; the right one, past a closed door at (12, 8), may be open to space."""
        engine, player = _arena()
        gm = engine.game_map
        gm.tiles[12, 1:15] = tile_types.wall
        gm.tiles[12, 8] = tile_types.door_closed
        engine.environment = {"vacuum": 1}
        if vented:
            gm.open_hull_breach(23, 8)
        gm.recalculate_hazards()
        gm.entities.remove(player)
        player.x, player.y = 22, 1
        return engine, _spawn(engine, "Pirate", 9, 8)

    def _door(self, engine) -> int:
        return int(engine.game_map.tiles["tile_id"][12, 8])

    def _keep_going_for(self, engine, creature, goal: tuple[int, int], turns: int) -> None:
        for _ in range(turns):
            creature.ai_wander_goal = goal
            _run(engine, creature, turns=1)

    @pytest.mark.parametrize("start", [(9, 8), (15, 8)], ids=["from the air", "from the vacuum"])
    def test_a_wanderer_does_not_let_the_air_out(self, start):
        engine, pirate = self._beside_a_vented_room()
        pirate.x, pirate.y = start
        pirate.ai_config["vision_radius"] = 1
        self._keep_going_for(engine, pirate, (24 - start[0], 8), turns=20)
        _run(engine, pirate, turns=100)
        assert self._door(engine) == int(tile_types.door_closed["tile_id"])

    def test_a_wanderer_opens_a_door_with_air_on_both_sides(self):
        engine, pirate = self._beside_a_vented_room(vented=False)
        self._keep_going_for(engine, pirate, (18, 8), turns=8)
        assert self._door(engine) == int(tile_types.door_open["tile_id"])

    def test_a_hunter_opens_it_anyway(self):
        """Luring something into vacuum still works."""
        engine, pirate = self._beside_a_vented_room()
        pirate.ai_state, pirate.ai_target = "hunting", (18, 8)
        _run(engine, pirate, turns=6)
        assert self._door(engine) == int(tile_types.door_open["tile_id"])


# ---------------------------------------------------------------------------
# Look mode
# ---------------------------------------------------------------------------


def test_look_mode_describes_the_creature():
    engine, _ = _arena()
    _spawn(engine, "Lithovore", 6, 6)
    text = " ".join(line for line, _ in engine.game_map.describe_at(6, 6))
    assert "cracks ice for its oxygen" in text


def test_harmless_creatures_are_marked_apart_on_the_hud():
    from game.scanner import build_nearby_entries

    engine, _ = _arena()
    _spawn(engine, "Rat", 6, 2)
    _spawn(engine, "Glowmoth", 2, 6)
    categories = {entry.x: entry.category for entry in build_nearby_entries(engine)}
    assert categories[6] == "creature"
    assert categories[2] == "neutral"


def test_a_full_turn_runs_the_menagerie_without_error():
    engine, player = _arena(w=30, h=20, hp=500)
    for i, species in enumerate(
        ["Rat", "Sentry Turret", "Scrap Mimic", "Custodian", "Glowmoth", "Lithovore", "Ship's Cat", "Spore Drifter"]
    ):
        _spawn(engine, species, 4 + 3 * i, 10)
    for _ in range(15):
        advance_turn(engine)
    assert player.fighter.hp > 0
