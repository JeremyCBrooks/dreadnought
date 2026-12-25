"""The death screen says what killed the player, and what state they were in at the time."""

from __future__ import annotations

import json
import random

import pytest

import debug
from data.enemies import ENEMIES, TEMPERAMENTS, enemy_by_name
from data.hazards import HAZARD_BY_TYPE, HAZARD_EPITAPHS
from data.interactables import FLOOR_INTERACTABLES
from engine.game_state import Engine
from game.actions import MeleeAction, RangedAction
from game.epitaph import epitaph, hurt_player
from game.factories import build_enemy
from game.hazards import trigger_hazard
from game.helpers import with_article
from game.new_run import start_run
from game.suit import EVA_SUIT, HAZARD_SUIT
from game.turn import advance_turn
from tests.conftest import make_creature, make_engine, make_weapon
from world import tile_types


def _dying(env=None, suit=None):
    engine = make_engine(env=env, suit=suit.copy() if suit else None)
    engine.player.fighter.hp = 1
    return engine


def _beside(engine, name: str):
    creature = build_enemy(enemy_by_name(name), 6, 5, random.Random(0))
    creature.inventory = [item for item in creature.inventory if item.item.get("natural")]
    creature.fighter.power = 9
    engine.game_map.entities.append(creature)
    engine.game_map.invalidate_entity_index()
    engine.game_map.visible[:] = True
    return creature


def _in_vacuum(suit):
    engine = _dying(env={"vacuum": 1}, suit=suit)
    engine.game_map.tiles[0, 5] = tile_types.hull_breach
    engine.game_map.hull_breaches.append((0, 5))
    engine.game_map.has_space = True
    engine.game_map.invalidate_hazards()
    return engine


class TestCreatures:
    @pytest.mark.parametrize(
        ("name", "expected"),
        [("Feral Hound", "Mauled by a Feral Hound."), ("Arc Wraith", "Electrocuted by an Arc Wraith.")],
    )
    def test_a_melee_death_names_the_killer_its_own_way(self, name, expected):
        engine = _dying()
        MeleeAction(engine.player).perform(engine, _beside(engine, name))
        assert epitaph(engine) == expected

    def test_a_death_on_the_creatures_turn_says_the_same(self):
        engine = _dying()
        hound = _beside(engine, "Feral Hound")
        hound.ai_state, hound.ai_target = "hunting", (5, 5)
        assert advance_turn(engine) == "Mauled by a Feral Hound."

    def test_a_shot_names_the_gun(self):
        engine = _dying()
        pirate = _beside(engine, "Vek Pirate")
        pirate.inventory.append(make_weapon(name="Shotgun"))
        assert RangedAction(engine.player).perform(engine, pirate)
        assert epitaph(engine) == "Shot by a Vek Pirate with a Shotgun."

    def test_a_built_in_weapon_is_not_named(self):
        engine = _dying()
        assert RangedAction(engine.player).perform(engine, _beside(engine, "Acid Spitter"))
        assert epitaph(engine) == "Dissolved by an Acid Spitter."

    def test_a_creature_that_blows_up_is_named(self):
        engine = _dying()
        from game.creatures import detonate

        detonate(engine, _beside(engine, "Demolition Drone"))
        assert epitaph(engine) == "Blown up by a Demolition Drone."

    def test_the_killing_blow_counts_not_an_earlier_or_later_one(self):
        engine = _dying()
        engine.player.fighter.hp = 3
        hurt_player(engine, 1, "Scratched")
        hurt_player(engine, 2, "Finished")
        hurt_player(engine, 5, "Kicked while down")
        assert epitaph(engine) == "Finished."
        assert engine.player.fighter.hp == 0

    def test_every_creature_that_can_kill_has_its_own_word_for_it(self):
        def fights(name: str | None) -> bool:
            temperament = TEMPERAMENTS.get(name)
            return temperament is not None and (temperament.attacks or fights(temperament.when_hurt))

        plain = [e.name for e in ENEMIES if fights(e.temperament) and not e.detonates and e.kill_verb == "Killed"]
        assert plain == []

    def test_a_creature_from_nowhere_still_gets_a_sentence(self):
        engine = _dying()
        MeleeAction(engine.player).perform(engine, make_creature(x=6, y=5, power=9, name="Drone"))
        assert epitaph(engine) == "Killed by a Drone."


class TestHazards:
    def test_every_hazard_has_an_epitaph(self):
        assert set(HAZARD_EPITAPHS) == set(HAZARD_BY_TYPE)

    def test_a_booby_trap_names_what_was_searched(self):
        engine = _dying()
        trigger_hazard(engine, {"type": "electric", "damage": 2}, "Console")
        assert epitaph(engine) == "Electrocuted by a Console."

    def test_radiation_sickness_remembers_where_it_was_caught(self):
        engine = make_engine()
        engine.player.fighter.hp = 2
        trigger_hazard(engine, {"type": "radiation", "damage": 1, "dot": 1, "duration": 3}, "Crate")
        assert advance_turn(engine) == "Died of radiation sickness, caught from a Crate."

    def test_an_unknown_hazard_still_gets_a_sentence(self):
        engine = _dying()
        trigger_hazard(engine, {"type": "plasma", "damage": 2}, "Console")
        assert epitaph(engine) == "Killed by a Console."


class TestSpace:
    def test_running_out_of_oxygen(self):
        engine = _in_vacuum(EVA_SUIT)
        engine.suit.current_pools["vacuum"] = 0
        assert advance_turn(engine) == "Suffocated in the vacuum, out of oxygen."

    def test_going_out_in_a_suit_with_no_oxygen_says_so(self):
        assert advance_turn(_in_vacuum(HAZARD_SUIT)) == (
            "Suffocated in the vacuum in a Hazard Suit, which carries no oxygen."
        )

    def test_drifting_away(self):
        engine = _dying()
        engine.game_map.tiles[:] = tile_types.space
        engine.player.x = 9
        engine.player.drifting, engine.player.drift_direction = True, (1, 0)
        assert advance_turn(engine) == "Lost to the void."

    def test_decompression(self):
        engine = _dying()
        engine.game_map.pull_directions = {(5, 5): (1, 0)}
        engine.game_map.tiles[6, 5] = engine.game_map.tiles[5, 4] = engine.game_map.tiles[5, 6] = tile_types.wall
        engine.player.decompression_moves, engine.player.decompression_direction = 5, (1, 0)
        assert advance_turn(engine) == "Crushed by explosive decompression."


class TestCondition:
    """What else was going wrong, when it was part of the story."""

    @pytest.mark.parametrize(
        ("pool", "ticks", "expected"),
        [
            (0, 0, "Finished, out of oxygen."),
            (1, 3, "Finished, with 1 turn of oxygen left."),
            (3, 1, "Finished, with 11 turns of oxygen left."),
            (50, 0, "Finished."),
        ],
    )
    def test_low_oxygen_is_mentioned_and_plenty_is_not(self, pool, ticks, expected):
        engine = _dying(env={"vacuum": 1}, suit=EVA_SUIT)
        engine.suit.current_pools["vacuum"] = pool
        engine.suit._drain_ticks["vacuum"] = ticks
        hurt_player(engine, 1, "Finished")
        assert epitaph(engine) == expected

    def test_oxygen_does_not_matter_where_there_is_air(self):
        engine = _dying(env={}, suit=EVA_SUIT)
        engine.suit.current_pools["vacuum"] = 0
        hurt_player(engine, 1, "Finished")
        assert epitaph(engine) == "Finished."

    def test_the_turns_left_are_the_turns_the_suit_really_lasts(self):
        suit = EVA_SUIT.copy()
        suit.current_pools["vacuum"], suit._drain_ticks["vacuum"] = 3, 1
        promised = suit.turns_left("vacuum")
        lasted = 0
        while suit.drain_pool("vacuum"):
            lasted += 1
        assert lasted == promised

    def test_being_sick_is_mentioned_when_something_else_did_it(self):
        engine = _dying()
        engine.active_effects.append({"type": "radiation", "dot": 1, "remaining": 2, "source": "Crate"})
        hurt_player(engine, 1, "Finished")
        assert epitaph(engine) == "Finished, sick with radiation."


def test_god_mode_leaves_nothing_to_write():
    engine = _dying()
    debug.GOD_MODE = True
    MeleeAction(engine.player).perform(engine, _beside(engine, "Feral Hound"))
    trigger_hazard(engine, {"type": "electric", "damage": 9}, "Console")
    assert engine.killed_by is None and engine.player.fighter.hp == 1


def test_a_new_run_forgets_how_the_last_one_ended():
    engine = Engine()
    engine.killed_by = "Mauled by a Feral Hound"
    start_run(engine, seed=1)
    assert engine.killed_by is None


def test_a_death_nobody_accounted_for_still_gets_a_sentence():
    engine = _dying()
    engine.player.fighter.hp = 0
    assert epitaph(engine) == "Killed in action."


@pytest.mark.parametrize(
    ("name", "expected"), [("Rat", "a Rat"), ("Arc Wraith", "an Arc Wraith"), ("Echo Flitter", "an Echo Flitter")]
)
def test_articles(name, expected):
    assert with_article(name) == expected


def test_the_longest_epitaph_fits_on_the_death_screen():
    from data.items import ITEMS

    gun = max((item.name for item in ITEMS), key=len)
    creature = max((e.name for e in ENEMIES), key=len)
    source = max((f.name for f in FLOOR_INTERACTABLES), key=len)
    engine = _dying(env={"vacuum": 1}, suit=EVA_SUIT)
    engine.suit.current_pools["vacuum"] = 5
    engine.active_effects.append({"type": "radiation", "dot": 1, "remaining": 2, "source": source})
    hurt_player(engine, 1, f"Shot by {with_article(creature)} with {with_article(gun)}")
    assert len(epitaph(engine)) < Engine.CONSOLE_WIDTH


def test_the_epitaph_reaches_the_death_screen_and_the_save():
    from tests.conftest import FakeEvent, enter_mission, new_game
    from ui.game_over_state import GameOverState
    from web.save_load import dict_to_engine, engine_to_dict

    engine, _ = new_game()
    state = enter_mission(engine)
    hurt_player(engine, 99, "Mauled by a Feral Hound")
    state._resolve_player_action(engine, 1)
    assert state._death_cause.startswith("Mauled by a Feral Hound")

    loaded = Engine()
    dict_to_engine(json.loads(json.dumps(engine_to_dict(engine))), loaded)
    assert isinstance(loaded.current_state, GameOverState)
    assert loaded.current_state.cause == state._death_cause
    assert loaded.current_state.ev_key(loaded, FakeEvent(0))
