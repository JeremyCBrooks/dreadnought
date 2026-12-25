"""Which debug profile the game runs with: cheats for development, none for a deployment."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import debug
from engine.game_state import Engine
from game.new_run import start_run

ROOT = Path(__file__).resolve().parent.parent
FLAGS = (
    "GOD_MODE",
    "DISABLE_OXYGEN",
    "DISABLE_HAZARDS",
    "DISABLE_ENEMY_AI",
    "ONE_HIT_KILL",
    "VISIBLE_ALL",
)


def _fresh_process(profile: str | None) -> subprocess.CompletedProcess[str]:
    """Report the flags of a newly started game with DREADNOUGHT_ENV set to *profile* (None: unset)."""
    env = {name: value for name, value in os.environ.items() if name != "DREADNOUGHT_ENV"}
    if profile is not None:
        env["DREADNOUGHT_ENV"] = profile
    names = (*FLAGS, "MAX_NAV_UNITS", "START_INVENTORY")
    code = f"import json, debug; print(json.dumps({{n: getattr(debug, n) for n in {names!r}}}))"
    return subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, check=False
    )


def test_prod_has_no_cheats():
    flags = json.loads(_fresh_process("prod").stdout)
    assert not any(flags[name] for name in FLAGS)
    assert flags["START_INVENTORY"] == []


def test_prod_asks_for_three_navigation_units():
    assert json.loads(_fresh_process("prod").stdout)["MAX_NAV_UNITS"] == 3


def test_development_is_the_default():
    unset, dev = _fresh_process(None), _fresh_process("dev")
    assert unset.returncode == 0, unset.stderr
    assert unset.stdout == dev.stdout
    assert json.loads(dev.stdout)["GOD_MODE"] is True


def test_an_unknown_profile_stops_the_game_rather_than_guessing():
    result = _fresh_process("production")
    assert result.returncode != 0
    assert "DREADNOUGHT_ENV" in result.stderr


def test_the_deployed_image_runs_the_prod_profile():
    runtime_stage = (ROOT / "Dockerfile").read_text(encoding="utf-8").split(" AS runtime")[1]
    assert "ENV DREADNOUGHT_ENV=prod" in runtime_stage.splitlines()
    assert "DREADNOUGHT_ENV" not in (ROOT / "fly.toml").read_text(encoding="utf-8")  # nothing overrides it


@pytest.mark.parametrize("profile", debug.PROFILES.values(), ids=debug.PROFILES.keys())
def test_every_item_a_profile_starts_with_exists(profile, monkeypatch):
    monkeypatch.setattr(debug, "START_INVENTORY", list(profile.start_inventory))
    assert len(debug.build_debug_inventory()) == len(profile.start_inventory)


def test_a_run_starts_with_the_kit_and_its_gear_in_hand():
    engine = Engine()
    start_run(engine, 1)
    pack = engine.saved_player["inventory"]
    assert [item.name for item in pack] == ["Bent Pipe", "Basic Scanner", "Med-kit", "O2 Canister"]
    assert {item.name for item in engine.saved_player["loadout"].all_items()} == {"Bent Pipe", "Basic Scanner"}
    assert engine.ship.cargo == []


def test_the_same_seed_starts_with_the_same_kit():
    def scanner_uses(seed: int) -> int:
        engine = Engine()
        start_run(engine, seed)
        return next(item.item["uses"] for item in engine.saved_player["inventory"] if item.name == "Basic Scanner")

    first = [scanner_uses(seed) for seed in range(12)]
    assert first == [scanner_uses(seed) for seed in range(12)]
    assert len(set(first)) > 1  # as worn as any other scanner found, not all alike
