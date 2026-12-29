"""The menagerie as data: every creature is well formed, and the roster fits its worlds."""

from __future__ import annotations

import pytest

from data.enemies import BOARDING, CHORES, COMMUNITIES, ENEMIES, TEMPERAMENTS, creatures_for, enemy_by_name
from data.hazards import HAZARD_BY_TYPE
from data.interactables import FLOOR_INTERACTABLES
from data.items import ITEMS, NATURAL_WEAPONS, SCANNERS, natural_weapon_by_name
from data.names import WRECK_LOC_TYPE
from data.seals import STORIES
from world.loc_profiles import PROFILES

LOCATION_TYPES = tuple(PROFILES)


def _ids(defs):
    return [d.name for d in defs]


@pytest.mark.parametrize("creature", ENEMIES, ids=_ids(ENEMIES))
class TestEveryCreatureIsWellFormed:
    def test_draws_as_a_single_glyph(self, creature):
        assert len(creature.char) == 1

    def test_has_a_description_for_look_mode(self, creature):
        assert creature.description.strip()

    def test_a_creature_that_can_lose_its_nerve_lives_to_do_so(self, creature):
        """Health is whole points: a threshold below its last one would never be reached alive."""
        if creature.flee_threshold > 0:
            assert 1 / creature.hp <= creature.flee_threshold < 1

    def test_temperament_is_known(self, creature):
        assert creature.temperament in TEMPERAMENTS

    def test_belongs_to_some_community_or_sealed_room(self, creature):
        members = {name for communities in COMMUNITIES.values() for c in communities for name in c.members}
        sealed_in = {name for story in STORIES for _, species in story.occupants for name in species}
        assert creature.name in members | sealed_in, "a creature found in neither never appears"

    def test_spawn_settings_are_sane(self, creature):
        low, high = creature.group
        assert 1 <= low <= high
        assert creature.spawn_weight > 0
        assert creature.min_depth >= 0

    def test_natural_weapon_exists(self, creature):
        if creature.natural_weapon is not None:
            assert natural_weapon_by_name(creature.natural_weapon)

    def test_disguise_is_a_floor_furnishing(self, creature):
        if creature.disguise is not None:
            assert creature.disguise in {i.name for i in FLOOR_INTERACTABLES}

    def test_death_effect_is_a_known_hazard(self, creature):
        if creature.death_effect is not None:
            assert creature.death_effect.hazard in HAZARD_BY_TYPE
            assert creature.death_effect.message.strip()

    def test_immunities_are_known_hazards(self, creature):
        assert set(creature.hazard_immunities) <= {*HAZARD_BY_TYPE, "vacuum"}

    def test_chores_are_known(self, creature):
        assert set(creature.chores) <= CHORES


def test_every_chore_has_an_implementation():
    from game.creatures import _CHORES

    assert set(_CHORES) == CHORES


class TestPeopleLookLikePeople:
    @pytest.mark.parametrize("name", ["Colonist", "Trader"])
    def test_settlers_and_traders_are_drawn_as_people(self, name):
        assert enemy_by_name(name).char == "@"

    @pytest.mark.parametrize("name", ["Colonist", "Trader"])
    def test_but_never_in_the_player_s_colour(self, name):
        from game.player_state import new_player

        player = new_player(0, 0)
        person = enemy_by_name(name)
        # Clearly apart, not a near-white the eye would mistake for you.
        assert sum(abs(a - b) for a, b in zip(person.color, player.color, strict=True)) >= 150

    def test_only_people_share_the_player_s_glyph(self):
        assert {c.name for c in ENEMIES if c.char == "@"} <= {
            "Captive",
            "Colonist",
            "Hermit",
            "Rival Scavenger",
            "Trader",
        }


def test_no_creature_looks_like_a_light_or_reactor_core():
    """The sun glyph and the asterisk both read as the reactor cores and lights drawn on maps."""
    look_alikes = {"*", chr(0x263C)}
    assert not [c.name for c in ENEMIES if c.char in look_alikes]


class TestRosterShape:
    def test_both_flesh_and_machine(self):
        assert any(c.organic for c in ENEMIES)
        assert any(not c.organic for c in ENEMIES)

    def test_threats_and_harmless_life(self):
        hostile = [c for c in ENEMIES if TEMPERAMENTS[c.temperament].attacks_on_sight]
        harmless = [c for c in ENEMIES if not TEMPERAMENTS[c.temperament].attacks]
        assert len(hostile) >= 8
        assert len(harmless) >= 3

    def test_something_will_follow_the_player(self):
        assert any(TEMPERAMENTS[c.temperament].on_sight == "follow" for c in ENEMIES)

    def test_something_only_fights_back(self):
        territorial = TEMPERAMENTS["territorial"]
        assert territorial.attacks and not territorial.attacks_on_sight
        assert any(c.temperament == "territorial" for c in ENEMIES)

    @pytest.mark.parametrize("loc_type", LOCATION_TYPES)
    def test_every_location_has_a_threat_from_the_start(self, loc_type):
        assert [c for c in creatures_for(loc_type, depth=0) if TEMPERAMENTS[c.temperament].attacks_on_sight]

    @pytest.mark.parametrize("loc_type", LOCATION_TYPES)
    def test_every_location_has_harmless_life(self, loc_type):
        assert [c for c in creatures_for(loc_type, depth=5) if not TEMPERAMENTS[c.temperament].attacks_on_sight]

    @pytest.mark.parametrize("loc_type", LOCATION_TYPES)
    def test_going_deeper_adds_new_threats(self, loc_type):
        shallow = set(_ids(creatures_for(loc_type, depth=0)))
        deep = set(_ids(creatures_for(loc_type, depth=5)))
        assert deep > shallow

    def test_a_fresh_wreck_is_empty(self):
        from types import SimpleNamespace

        from game.creatures import community_of
        from game.wreck import WreckRecord

        wreck = SimpleNamespace(name="Raider 1", loc_type=WRECK_LOC_TYPE, wreck=WreckRecord(ship_seed=1))
        assert community_of(wreck) is None


class TestCreaturesFor:
    def test_only_creatures_of_that_location_type(self):
        asteroid_life = {name for c in COMMUNITIES["asteroid"] for name in c.members}
        assert {c.name for c in creatures_for("asteroid", depth=5)} <= asteroid_life

    def test_respects_minimum_depth(self):
        shallow = creatures_for("starbase", depth=0)
        assert all(c.min_depth == 0 for c in shallow)
        assert enemy_by_name("Sentry Turret") not in shallow
        assert enemy_by_name("Sentry Turret") in creatures_for(
            "starbase", depth=enemy_by_name("Sentry Turret").min_depth
        )

    def test_boarding_crews_are_pirates_and_their_heavy(self):
        crew = set(_ids(creatures_for(BOARDING, depth=5)))
        assert {"Pirate", "Xeno Pirate", "Vek Pirate", "Breacher"} <= crew
        assert all("Pirate" in name or name == "Breacher" for name in crew)

    def test_unknown_habitat_is_empty(self):
        assert creatures_for("nowhere", depth=9) == []


class TestTemperaments:
    def test_hostile_hunts_on_sight(self):
        assert TEMPERAMENTS["hostile"].on_sight == "hunt"

    def test_harmless_temperaments_never_attack(self):
        for name in ("skittish", "docile", "friendly"):
            assert not TEMPERAMENTS[name].attacks

    def test_being_hurt_changes_a_temperament_into_a_known_one(self):
        for temperament in TEMPERAMENTS.values():
            assert temperament.when_hurt is None or temperament.when_hurt in TEMPERAMENTS

    def test_territorial_turns_hostile_when_hurt(self):
        assert TEMPERAMENTS["territorial"].when_hurt == "hostile"


class TestNaturalWeapons:
    def test_are_never_found_as_loot(self):
        natural = {w.name for w in NATURAL_WEAPONS}
        assert not natural & {i.name for i in ITEMS}
        assert not natural & {d.name for d in [*ITEMS, *SCANNERS]}

    def test_are_weapons(self):
        for weapon in NATURAL_WEAPONS:
            assert weapon.type == "weapon"
            assert weapon.weapon_class == "ranged"
            assert weapon.range and weapon.range > 1


class TestAiConfigCarriesBehaviour:
    def test_temperament_and_traits_reach_the_entity_config(self):
        cfg = enemy_by_name("Hull Mite").to_ai_config()
        assert cfg["temperament"] == "hostile"
        assert "vacuum" in cfg["hazard_immunities"]

    def test_light_and_chores_and_death_effects_are_carried(self):
        assert enemy_by_name("Glowmoth").to_ai_config()["light"]
        assert enemy_by_name("Custodian").to_ai_config()["chores"]
        assert enemy_by_name("Spore Drifter").to_ai_config()["death_effect"]["hazard"] == "gas"

    def test_plain_creatures_carry_no_optional_traits(self):
        cfg = enemy_by_name("Rat").to_ai_config()
        for key in ("light", "chores", "death_effect", "disguise", "hazard_immunities"):
            assert not cfg.get(key)
