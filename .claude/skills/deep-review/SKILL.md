---
name: deep-review
description: Read-only bug hunt through a Dreadnought subsystem, a set of paths, or the whole game, with every finding independently verified. For reviewing existing code by area; use /code-review for a diff or PR.
argument-hint: "[subsystem | paths | all]"
disable-model-invocation: true
---

# Deep review

Scope requested: $ARGUMENTS

Find real defects in existing code and report them. This is a review: do not edit, stage or commit anything in the repo. Fixes come later, once the user has triaged the findings.

## 1. Set the scope

Match the request to one or more areas. The paths are starting points, not limits: follow calls wherever the behaviour depends on them.

| Area | Start from |
|---|---|
| `combat` | `game/actions.py`, `game/ai.py`, `game/creatures.py`, `game/turn.py`, `game/loadout.py`, `data/enemies.py` |
| `hazards` | `game/environment.py`, `game/hazards.py`, `game/suit.py`, `game/turn.py`, `world/grid.py`, `data/hazards.py` |
| `items` | `game/consumables.py`, `game/helpers.py`, `game/factories.py`, `game/salvage.py`, `ui/inventory_state.py`, `ui/cargo_state.py`, `ui/trade_state.py`, `data/items.py` |
| `persistence` | `web/save_load.py`, `game/player_state.py`, `engine/game_state.py`, `ui/tactical_state.py` |
| `boarding` | `game/interdiction.py`, `game/shipboard.py`, `game/ship.py`, `game/wreck.py`, `world/boarding_craft.py`, `world/boarding_ship.py` |
| `worldgen` | `world/dungeon_gen/`, `world/galaxy.py`, `world/loc_profiles.py`, `world/game_map.py` |
| `ui` | `ui/`, `engine/keys.py` |
| `web` | `web/`, `engine/console_serializer.py` |

- Paths given: review those files and the code that calls them.
- `all`, or nothing given: review every area.
- No clear match: choose the closest area, and say in the report how you read the request.

## 2. Learn what is intended

Before judging the code, read the relevant tests, data definitions, docstrings and README sections. Run `git log` on the files too: commit messages here explain why things are the way they are, and earlier reviews have already settled some questions. Behaviour that a test or commit message deliberately establishes is not a bug, though you may question it as a design concern if it hurts the player.

Run the existing tests for the area so you know the baseline.

## 3. Hunt

Look for these, most important first:

1. Crashes, softlocks, runs that can't be won, lost or corrupted saves
2. Wrong game state: turn order, stale references, effects applied twice or never
3. Exploits, and rules that differ from what the game tells the player
4. Design problems likely to cause the next bug: a rule written in several places, values hardcoded that belong in `data/`
5. Important behaviour with no test, or a test that would still pass if the code were broken

These patterns have caused real bugs in this project. Check each one that applies:

- **Reload differs from live play.** Maps are not saved; they are rebuilt from the seed and saved changes are replayed. For any state that can change, ask whether it is saved, restored, and replayed onto the right thing. Look for loot or reactor cores that come back, and for removed entities that return.
- **Generation order is part of the save format.** Adding, removing or reordering an `rng` draw changes maps in existing saves. A place's seed must not depend on anything that changes as the galaxy grows.
- **Randomness that isn't random, or isn't repeatable.** Per-turn rolls should use `engine.rng(salt)`, which depends on `turn_counter`. Look for reused salts and for unseeded randomness that affects game state.
- **Several ways to die or leave.** Creatures die in combat, by suffocation, by decompression and by drifting away. Each route must drop belongings, protect mission items, and leave the creature dead by HP, since rosters outlive the map. Missions likewise end by exit, death, abandonment and disconnect.
- **State carried across a boundary.** Check what survives new run, mission end, briefing cancelled, docking and undocking, and pushing or popping a state. Look for items that end up in two places or none.
- **Saving changes the live game.** A disconnect save must leave the session untouched, because a reconnect resumes it.
- **Turn cost.** Successful actions should take a turn, failed ones should not, and UI routes to an action should cost the same as direct ones.
- **Placement without checks.** Items, creatures and mission objectives must land on reachable, walkable tiles, including in cramped or unusual layouts.
- **Previous fixes.** Fixes from an earlier review introduced four new bugs, so read recent `fix:` commits in the area closely.

Trace whole sequences across systems, such as a creature that stole an item being sucked through a breach just before a save. Bugs here tend to sit between modules.

### When to use subagents

- **One or two areas:** do the reading yourself, so one context sees all the interactions.
- **Three or more areas:** launch up to four reviewers in parallel with related areas grouped together (for example `combat` + `hazards`, `items` + `persistence` + `boarding`, `worldgen`, `ui` + `web`). Give each one its scope, sections 2 to 4 of this file, and the finding format below. Then look for problems that span two groups yourself.

## 4. Try to prove each finding wrong

For each candidate, look for the guard, caller or test that makes it impossible. Reproduce it whenever that is practical, and always attempt it for critical and high findings.

- Put reproduction scripts in the session scratchpad, never in the repo.
- Run them from the repo root with `PYTHONPATH=. .venv/Scripts/python.exe <script>`. `tests/conftest.py` has `make_engine` and `make_arena` for quick setups.
- **Turn the debug flags off first.** `debug.py` ships with cheats on, including `GOD_MODE`, which hides all damage to the player. Only pytest resets them, so scripts must set them the way `_reset_debug_flags` in `tests/conftest.py` does. The committed values are the user's choice and not a finding.
- For seed-dependent problems, run many seeds and report the failure rate.
- Never open the real `dreadnought.db`; point anything that needs a database at a temporary file.

Then give the surviving critical, high and medium findings to one fresh agent whose job is to refute them. Give it each claim, its location and the trigger, but not your reasoning or your confidence. Settle any disagreement by reading the code or running it, not by picking a side. Drop whatever is refuted.

## 5. Report

Start with a one-paragraph verdict on the health of the area. Then list findings by impact on the player:

```
### 1. [critical|high|medium|low] Short statement of the defect
Where: path/to/file.py:123
Trigger: the exact steps or state that cause it
Result: what happens, and what should happen instead
Evidence: reproduced (how, and failure rate if seeded) | traced by reading only
Fix: the approach, and the failing test to write first
```

- **critical**: crash, softlock, unwinnable run or lost save in normal play
- **high**: wrong outcome that players will meet or can exploit
- **medium**: wrong outcome in unusual circumstances
- **low**: design or test weakness worth fixing

Group findings that share a root cause. Leave out style, anything ruff reports, and speculation you couldn't support. A short list is a good result: if an area is sound, say so.

End with what you did not review and any suspicions you could not settle, then ask which findings to fix.
