"""A creature with a gun takes aim first, in plain sight, so the player has a turn to do something about it."""

from __future__ import annotations

import random

import pytest

from data.enemies import enemy_by_name
from game.factories import build_enemy
from game.turn import advance_turn
from tests.conftest import make_engine, make_weapon
from world import tile_types
from world.game_map import GameMap


def _facing(name: str = "Pirate", distance: int = 3, gun: bool = True):
    engine = make_engine()
    gm = GameMap(24, 7)
    gm.tiles[1:-1, 1:-1] = tile_types.floor
    engine.game_map = gm
    engine.player.x, engine.player.y = 12, 3
    engine.player.fighter.hp = engine.player.fighter.max_hp = 100
    gm.entities.append(engine.player)
    shooter = build_enemy(enemy_by_name(name), 12 - distance, 3, random.Random(0))
    shooter.inventory = [i for i in shooter.inventory if i.item.get("natural")]
    if gun:
        shooter.inventory.append(make_weapon(name="Blaster", value=3, range_=5))
    shooter.ai_state, shooter.ai_target = "hunting", (12, 3)
    gm.entities.append(shooter)
    gm.update_fov(12, 3)
    return engine, shooter


def _said(engine, words: str) -> int:
    return sum(words in text for text, _ in engine.message_log.messages)


@pytest.mark.parametrize(("name", "gun"), [("Pirate", True), ("Sentry Turret", False), ("Acid Spitter", False)])
def test_the_first_turn_is_spent_aiming_and_the_next_firing(name, gun):
    engine, _ = _facing(name, gun=gun)
    advance_turn(engine)
    assert engine.player.fighter.hp == 100
    assert _said(engine, f"The {name} takes aim at you!") == 1
    advance_turn(engine)
    assert engine.player.fighter.hp < 100


def test_every_shot_is_aimed():
    engine, _ = _facing("Sentry Turret", gun=False)
    losses = []
    for _ in range(6):
        before = engine.player.fighter.hp
        advance_turn(engine)
        losses.append(before - engine.player.fighter.hp)
    assert [bool(loss) for loss in losses] == [False, True] * 3


def test_getting_out_of_sight_spoils_the_shot():
    engine, shooter = _facing("Sentry Turret", gun=False)
    advance_turn(engine)
    engine.game_map.tiles[11, 1:-1] = tile_types.wall
    advance_turn(engine)
    advance_turn(engine)
    assert engine.player.fighter.hp == 100
    engine.game_map.tiles[11, 1:-1] = tile_types.floor
    shooter.ai_state, shooter.ai_target = "hunting", (12, 3)
    advance_turn(engine)
    assert engine.player.fighter.hp == 100  # it has to aim all over again
    assert _said(engine, "takes aim at you") == 2


def test_a_blow_up_close_needs_no_aim():
    engine, _ = _facing(distance=1)
    advance_turn(engine)
    assert engine.player.fighter.hp < 100
    assert _said(engine, "takes aim") == 0


def test_being_hit_does_not_stop_it_but_being_killed_does():
    from game.actions import RangedAction
    from game.loadout import Loadout

    engine, shooter = _facing()
    gun = make_weapon(name="Pistol", value=1, range_=9)
    engine.player.inventory.append(gun)
    engine.player.loadout = Loadout(gun)
    advance_turn(engine)
    assert RangedAction(shooter).perform(engine, engine.player)
    advance_turn(engine)
    assert engine.player.fighter.hp < 100


def test_creatures_aim_at_each_other_too_but_only_what_the_player_sees_is_told():
    engine, shooter = _facing("Sentry Turret", gun=False)
    engine.player.x = 22
    engine.game_map.tiles[20, :] = tile_types.wall
    shooter.ai_config["rivals"] = ["Bot"]
    bot = build_enemy(enemy_by_name("Bot"), 13, 3, random.Random(0))
    engine.game_map.entities.append(bot)
    engine.game_map.invalidate_entity_index()
    engine.game_map.visible[:] = False
    shooter.ai.perform(shooter, engine)
    assert bot.fighter.hp == bot.fighter.max_hp
    engine.turn_counter += 1
    shooter.ai.perform(shooter, engine)
    assert bot.fighter.hp < bot.fighter.max_hp
    assert not list(engine.message_log.messages)


def test_a_step_that_takes_two_turns_is_never_aimed_at_and_shot_in_one():
    """In low gravity the player still gets to act between the warning and the shot."""
    from ui.tactical_state import TacticalState

    engine, _ = _facing("Sentry Turret", gun=False)
    state = TacticalState()
    engine.push_state = None
    engine._state_stack.append(state)
    aimed, losses = [], []
    for _ in range(4):
        before, heard = engine.player.fighter.hp, _said(engine, "takes aim at you")
        state._resolve_player_action(engine, 2)
        losses.append(before - engine.player.fighter.hp)
        aimed.append(_said(engine, "takes aim at you") - heard)
    assert losses[0] == 0 and aimed[0] == 1
    assert all(loss == losses[1] > 0 for loss in losses[1:])  # one shot an action, each aimed in the last
    assert aimed == [1, 1, 1, 1]


def test_aim_taken_at_a_rival_is_not_aim_at_the_player():
    engine, turret = _facing("Sentry Turret", gun=False, distance=5)
    turret.ai_config["rivals"] = ["Bot"]
    bot = build_enemy(enemy_by_name("Bot"), 7, 1, random.Random(0))
    bot.fighter.hp = bot.fighter.max_hp = 50
    engine.game_map.entities.append(bot)
    engine.game_map.invalidate_entity_index()
    turret.ai.perform(turret, engine)
    assert _said(engine, "takes aim at the Bot") == 1
    engine.game_map.entities.remove(bot)
    engine.game_map.invalidate_entity_index()
    engine.turn_counter += 1
    turret.ai.perform(turret, engine)
    assert engine.player.fighter.hp == 100
    assert _said(engine, "takes aim at you") == 1
    engine.turn_counter += 1
    turret.ai.perform(turret, engine)
    assert engine.player.fighter.hp < 100
