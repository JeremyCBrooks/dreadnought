# Sealed rooms: first version

Status: steps 1 to 4 of the build order are built. The playtest (step 5) is next.

Some derelicts have a side room bolted shut from the corridor side. No key is needed. The player has to
work out why somebody shut it, then decide whether to open it, prepare first, or walk away.

This version exists to answer one question: **does the player's choice change with the clues and with
their own condition?** If it does not, no later kind of lock will help.

## What changes for the player

1. Navigation units move from beside the exit to somewhere deeper in the ship.
2. Most derelicts have one sealed room, holding the best things aboard.
3. Traces around the door, such as a blood trail or a body, hint at why it was sealed. The player can look,
   investigate by hand, or scan to learn more.

Not in this version: power locks, key cards, sirens, clamps, sealed rooms aboard the Dreadnought, and
setting an occupant on other creatures.

## 1. Navigation units

Today the unit is 1-3 tiles from the exit, in a room that never holds creatures (100 of 100 derelicts
checked). There is no need to explore.

**Change:** put it in a Nav Terminal in a random room at least 20 steps from the exit, never the sealed
one. All 200 derelicts measured had such a room, 6.6 on average. On a map too small to have one, use the
farthest room: the unit must never fail to appear.

This makes the game harder: a run needs three units, and each now costs a walk through the ship. Ship it
on its own first, so its effect is not confused with that of sealed rooms.

## 2. The sealed room

**Which room.** A crew or cargo room that a single door cuts off from the exit. 85% of derelicts have
one (170 of 200, at the size the game uses). Never the bridge or engine room, and never a room with an airlock or
a hole in its hull, so a sealed room always has air. Nor one beside an airlock's way out, which the plating would
wall up.

**Windows.** Every window and gap in the plating around the room is covered, also those onto open space: a
player can look out of one window and in through another. Otherwise the room is seen to look empty, whoever is
in it.

**The prize.** The three most valuable container items aboard (by `TRADE_VALUES`) are swapped into the
room's containers. Nothing is added, so total loot does not grow. Hull Patches are never moved in, and a room
that holds the only ones aboard is never sealed: a captive may need one on this side of the door. Across everything aboard, the best
three items are about 36% of the value.

**The door.** A new tile, drawn as `H` so it does not rely on colour. It blocks sight, air and every
creature. `e` offers three choices: listen, draw the bolt, or leave it, so nobody opens it by accident.
The menu also lists everything found out so far.
Drawing the bolt opens the door in one turn. From then on it is an ordinary door.

### The four stories

| Story | Inside | Chance |
|---|---|---|
| Quarantine | Something living and hostile | 30% |
| Malfunction | A hostile machine | 20% |
| Captive | A person, harmless | 25% |
| Hoard | Nobody | 25% |

The prize is the same in all four. Occupants by distance from home:

- **Quarantine:** Vent Lurker or Feral Hound; Vent Lurker or Acid Slime from depth 1; Acid Slime, Brood Mother
  or Shade from depth 2.
- **Malfunction:** Bot or Security Drone; Security or Demolition Drone from depth 1; Warden, Security
  Drone or Demolition Drone from depth 2. Not an Arc Wraith: living current has nothing to hit a door with.
- **Captive:** they give one item from up to two jumps deeper, once, if they live.
  Never a ship's cat, as first planned: a cat does not strike a door three times or set off a call light, and clues
  never lie.

## 3. Clues

Clues never lie, but most fit more than one story. The player goes from noticing to investigating, and
each step costs more.

| Step | How | Cost | What it gives |
|---|---|---|---|
| Notice | Automatic, once, when it comes into view | Free | A log line: "A trail of dried blood runs aft." |
| Examine | `x`, on anything in view | Free | The door clue, and what the trace means |
| Investigate | `e`, standing next to it | 3 turns | One more clue, from a body, a terminal or listening at the door |
| Scan | `s`, from anywhere in range | 1 turn and a scanner charge | Investigates every trace in view at once, and reports what is behind the door |

- **No hunting.** Every trace announces itself when seen. Nobody has to sweep the cursor over the floor.
- **The door remembers.** `x` on the door lists every clue found so far.
- **Investigating stops** if a hostile creature comes into view, or before it would kill the player. The clue is
  not lost.
- **In view, a scan sees everything; through walls, only a little.** It does the work of `e` on each trace in
  view, listening at the door included. What it reports from inside the room depends on the scanner.

### What each clue says

| Source | Example | Fits |
|---|---|---|
| Door (`x`) | "KEEP OUT, in the captain's hand." | Quarantine, Hoard |
| | "Dented from within, all at one height." | Malfunction, Captive |
| Trace (`x`) or investigation (`e`) | Empty ration packs | all but Malfunction |
| | Thick dust, no footprints | all but Captive |
| | A blood trail dragged to the door | all but Hoard |
| | No sign of a struggle | all but Quarantine |
| Basic scan, through the door | "Something is in there." | all but Hoard |
| | "Nothing in there." | Hoard |
| Advanced or Military scan | "Something alive." | Quarantine, Captive |
| | "Something moving. No life signs." | Malfunction |
| | "Nothing in there." | Hoard |

The door clue always leaves **one dangerous story and one harmless one**. Every seal then has one trace to
see and one thing to investigate, each ruling out a different wrong story. So the matter is settled:

- one time in three from what can be seen for free
- two times in three after investigating by hand
- about five times in six with a Basic scan
- always with an Advanced or Military scan

These all count the door clue, which is free. What comes through the wall never tells a quarantine from a
captive by itself, so clues still matter to a player with plenty of scanners. By hand costs air and time; a scan costs one of a
scanner's 1-3 charges.

No scanner tier names the occupant. Scans still list container contents as they do now, so an Advanced
Scanner also shows what the risk is worth.

Each clue needs several forms, as a thing on the map where possible: a trail, a body, dropped tools, a
terminal entry. A test checks every form against the stories it claims to fit.

### Example

1. Log: "A trail of dried blood runs aft." It ends at a bolted door, beside a body. Not a hoard.
2. `x` on the door: "Dented from within, all at one height." A malfunction or a captive.
3. `e` on the body, three turns: "Ration packs in every pocket, all empty. He was feeding someone."
   Not a machine, so a captive.
4. The corridor has no air. Patch it, then open the door.

## 4. Air

Of the rooms measured, 88% (149 of 170) open onto an airless corridor. Opening the door vents the room.

- **Hostile occupants never need air, and brace against the rush of it.** Otherwise the best play is always to
  open the door and wait: a slam costs up to 3 HP, and most of them have 3-5.
- **Captives do.** They have 4 HP, and vacuum costs 1 HP a turn. Saving them means patching the corridor
  first, which takes 1-3 charges. A Hull Patch has 3. (Of 54 captives measured, 10 had air outside the door
  already and none needed more than 3.) One left behind without air is not there on the next visit.
- **A quiet ship may still hide something.** The briefing on a peaceful wreck speaks only of its corridors.

Before venting any sealed room the game asks, in the same words whatever is inside, so the prompt gives
nothing away:

```
OPEN THE SEALED ROOM?
The corridor has no air. The room will lose what it has.
Anyone in there who needs to breathe will not last long.
```

## 5. How it fits the code

**The occupant is created when the bolt is drawn, not when the map is generated.** Until then the room is
a record: door, room, story, clues. This prevents "The Bot wakes up!" being logged through a wall, the
occupant being replaced on a revisit, and a dead one returning after a reload.

One exploit needs closing: open the door, leave the ship, and come back to find the occupant replaced and
the prize unguarded. So `respawn_creatures` keeps a living occupant, and the location saves one flag,
`seal_settled`, set once the occupant is dead, thanked or adopted. After a reload, an opened room that is
not settled gets its occupant back.

| File | Change |
|---|---|
| `data/seals.py` (new) | Stories, occupants by depth, clue wordings |
| `world/dungeon_gen/seals.py` (new) | Pick the room, plate windows, swap loot, choose story and clues, lay the traces |
| `world/dungeon_gen/generator.py` | `sealed` argument, off by default; keep residents out of the sealed room |
| `world/dungeon_gen/nav_unit.py` | Built. Must skip the sealed room, so place the seal first |
| `world/tile_types.py` | Sealed door, added last so existing tile ids do not shift |
| `world/game_map.py` | Hold the seal and the clues found; pressure light; look text for the door, blood and decorations, which `x` ignores today |
| `game/helpers.py` | One "is this door shut?" check for the diagonal rule and pressure light |
| `game/actions.py`, `ui/tactical_state.py` | Investigate, listen and unseal; announce traces on sight; pass `sealed` for all derelicts but the Dreadnought |
| `game/scanner.py` | Investigate traces in view; report what is in the sealed room, by scanner tier |
| `data/enemies.py`, `game/creatures.py` | The Captive, and a one-time "gift" service |
| `world/galaxy.py`, `web/save_load.py` | Save `seal_settled` and the clues found; raise `SAVE_VERSION` |

- The seal draws from its own random stream, as creatures do, so ship layouts stay the same.
- The player's ship, pirate craft and wrecks never have one, because `sealed` is off by default.
- Golden digests that change must be regenerated on purpose.

## 6. Tests to write first

**Should**
- Nav unit: reachable, at least 20 steps out, never behind the seal, over many seeds.
- Everything except the sealed room stays reachable with the door shut.
- The best three container items are in the sealed room, and the ship's total loot is unchanged.
- Every clue fits its story, the trace and the investigation rule out different stories, and an Advanced
  scan plus the door clue leaves exactly one.
- Every trace is reachable, is announced once when seen, and is described by `x`.
- A scan finds the same clues as `e` for every trace in view, in one turn, and none out of view.
- Clues found are listed on the door, and survive a save and reload.
- The same seed gives the same room, story and clues, including after a save and reload.
- A living occupant survives leaving and returning, with and without a reload.
- A captive lives if the corridor is patched first, and dies if the room is vented.

**Should not**
- No creature opens, paths through or spawns behind a sealed door.
- Nothing is logged about the occupant before the door opens.
- The prompt never differs by story.
- A thanked captive never gives a second item, nor a dead one any.
- No seal appears on the player's ship, a wreck, a pirate craft or the Dreadnought.

## 7. Build order

1. Move the nav unit. **Built** (`world/dungeon_gen/nav_unit.py`); still to be played.
2. Sealed door and prize, with the Hoard story only. **Built** (`world/dungeon_gen/seals.py`): placement,
   saving and revisits work.
3. Quarantine and Malfunction, with traces, look text, investigating and the scan. **Built** (`data/seals.py`,
   `game/seals.py`). Trading blows in the doorway costs 2-6 HP near home. From depth 2 a Warden wins such a
   fight, but is slow enough to run from.
4. Captives, air and the prompt. **Built**.
5. Playtest.

## 8. Did it work?

Record for each sealed room seen: story, clues found, HP, whether it was scanned, whether the corridor had air,
the choice, and what it cost. About ten runs each from a few experienced players is enough to start.

- **Working:** the choice shifts with the clues and with HP.
- **Not working:** the door is opened more than 90% or less than 10% of the time regardless. Change the
  prize or the occupants first. If that does not move it, stop before building more locks.

## Open questions

0. **Is the prize good enough near home?** At depth 0 it is mostly scanners and a Shotgun, since that is the best
   there is. From depth 2 it is Pulse Rifles, Nanite Injectors and Armoured Suits.

1. **How much harder may nav units make the game?** Start at 20 steps and lower it if early runs suffer.
2. **Should an Advanced scan plus a clue give certainty?** This design says yes, because it costs a scanner
   charge and the player must still win the fight. If scanning becomes automatic, let the scan fail sometimes.

The story chances, the 20 steps and the captive's gift are starting guesses. The map figures come from
200 generated derelicts, half at depth 0 and half at depth 3, unless stated otherwise.
