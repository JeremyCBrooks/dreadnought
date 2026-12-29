## Dreadnought Roguelike

Python + `python-tcod` sci-fi roguelike. ASCII visuals, FOV shadowcast, procedural dungeons, turn-based combat, environmental hazards, and a strategic galaxy layer.

### Setup (uv + venv + pyproject.toml)

```powershell
uv venv .venv
.\.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"
```

### Run the game

```powershell
.\.venv\Scripts\python.exe main.py
```

This runs the `dev` profile, with debug cheats on. Set `DREADNOUGHT_ENV=prod` to play the real game, as the Docker image does; the profiles are in `debug.py`.

### Run tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v
```

### Game flow

**Title** → **Strategic** (star system - pick locations, navigate between systems) → **Briefing** (choose suit) → **Tactical** (dungeon: explore, fight, loot) → reach exit `>` → back to **Strategic**.

Collect 3 navigation units, each somewhere deep inside a derelict, to reveal the Dreadnought's location. Board the Dreadnought, extract its reactor core, and return it to your home system to win. Your ship always knows the direction and distance of the nearest one. Once you are in its system the place is marked in the location list, and the system with a `!` on the galaxy map.

### What to expect out there

You set out with a Bent Pipe, a Med-kit and an O2 Canister. You will die, but the game should always have told you why, and usually beforehand.

| Region | Jumps from home | What changes |
|---|---|---|
| The Home Reaches | 0-1 | Small groups, and pirates seldom board your ship |
| The Contested Belt | 2-3 | Two sides fighting over the same place, Pirate Captains, Wardens and Breachers; better weapons, the Armoured Suit, Nanite Injectors (+2 maximum HP for good) |
| The Deep | 4+ | The same, in greater numbers |

- **Threat rating** - the briefing rates a place by who lives there and how far out it is
- **Taking aim** - a creature with a gun spends a turn aiming before every shot. Get out of its sight, close in, or fire first
- **Feuds** - where two sides are fighting, each goes for whichever foe is nearer, you or the other side
- **Pressure lights** - a red light on a door means vacuum on one side of it. The game asks before you do anything that would kill you outright
- **Sealed rooms** - an `H` is a door someone bolted from your side, with the best things aboard behind it and perhaps something else. Marks on the deck and the door say why it was shut: look (`x`), investigate or listen (`e`, 3 turns), or scan (`s`). Clues never lie, and the door lists what you have found. If it's a person, they need air: patch the corridor before you open the door
- **Rest** - every jump heals 2 HP
- **The Dreadnought** - a different ship every game. What you destroy aboard it is not replaced, so you can fall back, recover and return
- **Fuel** - a Fuel Cell is worth 2 and a reactor core 5, once back aboard. What the tank has no room for waits in the hold. With an empty tank and nothing in the hold you can only drift, and the game asks first
- **Item notes** - the inventory, cargo and trade screens say what the selected item is for
- **The death screen** names what killed you

The whole curve is in `data/regions.py`.

![In your shoip.](docs/image.png)
![Exploring an abandoned starbase.](docs/image-1.png)
![Visiting a colony.](docs/image-2.png)

### Controls

#### Dungeon exploration

| Key | Action |
|---|---|
| Arrows / vi keys (hjklyubn) / numpad | Move (8-directional) |
| `.` or numpad 5 | Wait |
| `g` or `,` | Pick up item |
| `f` | Aim your ranged weapon: up/down to change target, `f` or Enter to fire, Esc to stop |
| `e` | Interact (containers, doors, switches, reactor cores, clues) |
| `s` | Scan area |
| `x` | Look mode (cursor inspect tiles/entities) |
| `i` | Open inventory |
| `Shift+Q` | Quit to title |
| `PgUp` / `PgDn` | Scroll message log |

#### Star system navigation

| Key | Action |
|---|---|
| `Tab` | Toggle focus: locations ↔ star map |
| Arrows / vi keys | Select location or navigate to adjacent system |
| `Enter` | Dock at selected location |
| `s` | Go aboard your own ship |
| `m` | Open galaxy map |
| `c` | Open cargo management |
| `Esc` | Quit confirmation |

#### Galaxy map

| Key | Action |
|---|---|
| Arrows | Pan camera |
| `c` | Center on current system |
| `Shift+H` | Center on home system |
| `Esc` | Close |

#### Inventory

| Key | Action |
|---|---|
| Up / Down | Navigate items |
| `e` | Use consumable / equip / unequip |
| `d` | Drop item |
| `Esc` | Close |

#### Cargo

| Key | Action |
|---|---|
| Up / Down | Navigate items |
| Left / Right | Switch sections (personal / ship) |
| `Enter` | Transfer item between personal and ship |
| `e` | Equip / unequip (personal section) |
| `Esc` | Close |

### Features

- **Turn-based combat** - melee bump attacks and ranged weapons with ammo and line-of-sight
- **Enemy AI** - 4-state machine (sleeping → wandering → hunting → fleeing) with configurable vision, aggro, pathfinding, door interaction, variable move speed, and item usage
- **Environmental hazards** - vacuum, electric, radiation, explosive, gas, structural, explosive decompression, low gravity
- **Suit system** - EVA Suit (oxygen) and Hazard Suit (armour, and shielding from radiation leaks, but no oxygen), and an Armoured Suit to be found
- **Equipment** - 2-slot loadout (weapon + scanner/tool), durability, 3-tier scanners
- **Ship systems** - fuel, hull integrity, cargo hold, nav unit tracker
- **Procedural galaxy** - on-demand star system generation, multiple locations per system, deterministic seeding
- **Drift** - when fuel runs out, the ship drifts to a random neighbor, jettisoning cargo
- **Break-away** - navigating while a pirate ship is hard-docked offers to tear free under power, at the cost of hull damage and possibly cargo
- **Hull breaches** - every hull point lost opens a real breach in the ship's outer hull, venting the compartment behind it; Hull Patches seal them by hand, one charge per breach
- **Reactor cores** - extractable tile fixtures that convert to fuel; the Dreadnought's core triggers victory
- **Gore & debris** - blood splatter (organic) and oil/debris (inorganic) on death, scales with enemy HP

### Project structure

```
main.py                          Entry point
build_info.py                    Which commit this copy was built from
debug.py                         Dev flags (god mode, visible all, etc.), by DREADNOUGHT_ENV profile
data/
  enemies.py                     Enemy definitions (dataclasses + loot tables)
  items.py                       Item and scanner definitions (dataclasses)
  interactables.py               Interactable object definitions
  hazards.py                     Hazard type definitions
  seals.py                       Why rooms were sealed: stories, occupants and clues
  regions.py                     How danger grows with distance from home
  hull_templates.py              Hull layout templates
  names.py                       Name generation tables
  star_types.py                  Star type definitions and weighted selection
  colors.py                      Shared color constants
engine/
  game_state.py                  State machine (push/pop/switch) + Engine
  message_log.py                 Scrollable message log
  font.py                        Tileset loading
  keys.py                        Key binding definitions
  console_serializer.py          Console-to-JSON frame serialization
game/
  entity.py                      Entity + Fighter component
  actions.py                     All action classes (move, melee, ranged, interact, scan, etc.)
  ai.py                          CreatureAI (4-state FSM)
  scanner.py                     Area scanning + NEARBY HUD
  environment.py                 Hazard propagation, decompression
  hazards.py                     Hazard effects, DoT, equipment damage
  consumables.py                 Consumable use (heal, repair, O2)
  item_notes.py                  What each kind of item is for, in a sentence
  creatures.py                   Communities, temperaments, feuds and threat ratings
  caution.py                     Which actions need a warning first
  epitaph.py                     How the player dies, and what the death screen says
  loadout.py                     2-slot equipment system
  suit.py                        Suit stats and resistance pools
  seals.py                       Sealed rooms: clues, scans and whoever is inside
  death.py                       What a dying creature leaves behind, whatever killed it
  gore.py                        Death gore placement
  helpers.py                     Shared helpers (distance, LOS, doors, drop, melee power)
  ship.py                        Ship data (fuel, hull, cargo, nav units)
  turn.py                        One world tick after a player action (hazards, decompression, drift, enemies)
  player_state.py                Player build, snapshot and restore between missions
  factories.py                   Build item and enemy entities from data definitions
  salvage.py                     Hand mission salvage over to the ship on return
world/
  galaxy.py                      Procedural galaxy, star systems, locations
  game_map.py                    GameMap with FOV, lighting, entity tracking
  grid.py                        Shared BFS, flood fill and neighbour masks
  dungeon_gen/                   Procedural map generation package (ships, asteroids, starbases, colonies)
  tile_types.py                  Tile definitions, flavor text, and describe_tile
  lighting.py                    Light source propagation
  loc_profiles.py                Location type templates
  noise.py                       Fractal value noise and box-blur noise
  palettes.py                    Colony biome palettes, flora scattering, ground noise
ui/
  title_state.py                 Title screen
  briefing_state.py              Pre-mission briefing + suit selection
  tactical_state.py              Dungeon exploration (core gameplay)
  tactical_hud.py                Tactical stats panel (vitals, suit, loadout, ground text)
  strategic_state.py             Star system navigation + compass rose
  inventory_state.py             Inventory overlay
  cargo_state.py                 Cargo transfer (personal ↔ ship)
  galaxy_map_state.py            Full-screen galaxy map
  game_over_state.py             Death / victory screen
  confirm_quit_state.py          Quit confirmation dialog
  viewport_renderer.py           Starfield, nebula, star disc & flare rendering
tests/                           pytest suite (3300+ tests)
```
