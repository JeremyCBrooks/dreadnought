"""Creature AI: a small state machine with pathfinding, steered by each creature's temperament."""

from __future__ import annotations

from typing import TYPE_CHECKING

from data.colors import PROMPT, WARNING

if TYPE_CHECKING:
    import numpy as np

    from engine.game_state import Engine
    from game.entity import Entity

# How close a companion likes to stay to the player.
_FOLLOW_DISTANCE = 2

# AI config field defaults (used when ai_config is empty/missing fields)
_DEFAULTS = {
    "ai_initial_state": "wandering",
    "aggro_distance": 8,
    "sleep_aggro_distance": 3,
    "can_open_doors": False,
    "flee_threshold": 0.0,
    "memory_turns": 15,
    "vision_radius": 8,
    "move_speed": 4,
    "can_steal": False,
}

ACTION_COST = 4  # energy needed per movement action
_AIMING = "aimed_on"  # ai_config key: the turn a creature with a gun took aim, and whether at the player
_UNREACHABLE = 0x7FFF_FFFF  # what tcod gives as the distance to a tile there is no way to
_STOLEN_LOOT_FLEE_BOOST = 0.2  # extra flee threshold when carrying stolen items


def _clean_stolen_loot(owner: Entity, item: Entity) -> None:
    """Remove item from stolen_loot tracking if present."""
    stolen = getattr(owner, "stolen_loot", None)
    if stolen and item in stolen:
        stolen.remove(item)


class CreatureAI:
    """States: sleeping, wandering, hunting, fleeing, and lurking (disguised, waiting).

    What a creature does on seeing the player, and whether it ever fights,
    comes from its temperament (see data.enemies.TEMPERAMENTS).
    """

    def __init__(self) -> None:
        self._cached_cost: np.ndarray | None = None

    # ---- energy-based movement speed ----

    def _accumulate_energy(self, owner: Entity, engine: Engine) -> None:
        """Grant energy for this turn based on move_speed and environment."""
        from game.environment import has_low_gravity

        speed = self._cfg(owner, "move_speed")
        if speed <= 0:
            return  # rooted in place: a turret never banks a step
        if owner.organic and has_low_gravity(engine):
            speed = max(1, speed // 2)
        owner.ai_energy = min(owner.ai_energy + speed, ACTION_COST * 2)

    def _can_spend_move(self, owner: Entity, engine: Engine) -> bool:
        """Check if the creature has enough energy to move. Spend it if so."""
        if owner.ai_energy >= ACTION_COST:
            owner.ai_energy -= ACTION_COST
            return True
        return False

    # ---- config helper ----

    def _cfg(self, owner: Entity, key: str):
        return owner.ai_config.get(key, _DEFAULTS[key])

    # ---- vision ----

    def _can_see_player(self, owner: Entity, engine: Engine) -> bool:
        from game.helpers import chebyshev

        target = engine.player
        vision_radius = self._cfg(owner, "vision_radius")
        if chebyshev(owner.x, owner.y, target.x, target.y) > vision_radius:
            return False
        return bool(engine.game_map.fov_from(owner.x, owner.y, vision_radius)[target.x, target.y])

    # ---- pathfinding ----

    def _compute_path(
        self,
        owner: Entity,
        engine: Engine,
        goal: tuple[int, int],
        cost: np.ndarray | None = None,
    ) -> list[tuple[int, int]]:
        """The steps from *owner* to *goal*, over *cost* (by default, everywhere it can go)."""
        import tcod.path

        from game.helpers import is_diagonal_blocked

        if cost is None:
            cost = self._build_cost(owner, engine)
        # Ensure goal tile is passable in the cost array
        cost[goal[0], goal[1]] = max(cost[goal[0], goal[1]], 1)

        graph = tcod.path.SimpleGraph(cost=cost, cardinal=2, diagonal=3)
        pf = tcod.path.Pathfinder(graph)
        pf.add_root((owner.x, owner.y))
        path = pf.path_to(goal).tolist()
        # Remove the starting position
        if path and tuple(path[0]) == (owner.x, owner.y):
            path = path[1:]
        result = [tuple(p) for p in path]

        # Detect bogus paths: if first step is not adjacent, goal is unreachable
        if result and (abs(result[0][0] - owner.x) > 1 or abs(result[0][1] - owner.y) > 1):
            return []

        # If first step is a door-blocked diagonal, recompute cardinal-only
        if result:
            nx, ny = result[0]
            dx, dy = nx - owner.x, ny - owner.y
            if is_diagonal_blocked(engine.game_map, owner.x, owner.y, dx, dy):
                graph2 = tcod.path.SimpleGraph(cost=cost, cardinal=2, diagonal=0)
                pf2 = tcod.path.Pathfinder(graph2)
                pf2.add_root((owner.x, owner.y))
                path2 = pf2.path_to(goal).tolist()
                if path2 and tuple(path2[0]) == (owner.x, owner.y):
                    path2 = path2[1:]
                result = [tuple(p) for p in path2]
                # Validate adjacency for the cardinal-only fallback too
                if result and (abs(result[0][0] - owner.x) > 1 or abs(result[0][1] - owner.y) > 1):
                    return []

        return result

    def _move_along_path(
        self,
        owner: Entity,
        engine: Engine,
        path: list[tuple[int, int]],
    ) -> bool:
        if not path:
            return False
        nx, ny = path[0]
        # Sanity check: step must be adjacent (1 tile max)
        if abs(nx - owner.x) > 1 or abs(ny - owner.y) > 1:
            return False
        gm = engine.game_map

        # Check for closed door
        from game.creatures import announce
        from game.helpers import is_door_closed
        from world import tile_types

        if is_door_closed(gm, nx, ny):
            if self._cfg(owner, "can_open_doors"):
                gm.tiles[nx, ny] = tile_types.door_open
                gm.invalidate_hazards()
                gm.clear_fov_cache()
                announce(engine, nx, ny, f"The {owner.name} opens a door.")
                return True  # consumed turn opening door
            return False  # can't open

        from game.helpers import is_diagonal_blocked

        if is_diagonal_blocked(gm, owner.x, owner.y, nx - owner.x, ny - owner.y):
            return False

        if self._can_enter(owner, engine, nx, ny):
            owner.x = nx
            owner.y = ny
            gm.invalidate_entity_index()
            return True
        return False

    # ---- cost array (shared between hunting and fleeing) ----

    def _build_cost(self, owner: Entity, engine: Engine) -> np.ndarray:
        if self._cached_cost is not None:
            return self._cached_cost.copy()
        import numpy as np

        gm = engine.game_map
        if self._in_space(owner):
            from world import tile_types

            cost = (gm.tiles["tile_id"] == int(tile_types.space["tile_id"])).astype(np.int8)
        else:
            cost = np.array(gm.tiles["walkable"], dtype=np.int8)
        if self._cfg(owner, "can_open_doors") and not self._in_space(owner):
            from game.helpers import get_door_tile_ids

            closed_id, _ = get_door_tile_ids()
            door_mask = gm.tiles["tile_id"] == closed_id
            cost[door_mask] = 2
        for e in gm.entities:
            if e is owner or e is engine.player:
                continue
            if e.blocks_movement:
                cost[e.x, e.y] = 0
        self._cached_cost = cost
        return cost.copy()

    def _cost_around_player(self, owner: Entity, engine: Engine) -> np.ndarray:
        """Where *owner* can go when it is not the player it is after: they are in the way like anyone else."""
        cost = self._build_cost(owner, engine)
        cost[engine.player.x, engine.player.y] = 0
        return cost

    def _wander_cost(self, owner: Entity, engine: Engine) -> np.ndarray:
        """Where *owner* goes when it is in no hurry: anywhere but through a door that holds the air in.

        Opening one would vent the room, and whoever lives there with it. A
        creature that is hunting or fleeing doesn't stop to think of that.
        """
        cost = self._build_cost(owner, engine)
        cost[engine.game_map.airtight_doors()] = 0
        return cost

    # ---- fleeing movement ----

    def _compute_flee_goal(
        self,
        owner: Entity,
        engine: Engine,
    ) -> tuple[int, int] | None:
        """Pick the best reachable tile that maximises pathfinding distance from player."""
        import tcod.path

        cost = self._build_cost(owner, engine)
        gm = engine.game_map
        player = engine.player

        # Dijkstra from player - dist[x,y] = travel cost from player to (x,y)
        graph = tcod.path.SimpleGraph(cost=cost, cardinal=2, diagonal=3)
        pf = tcod.path.Pathfinder(graph)
        pf.add_root((player.x, player.y))
        pf.resolve()
        dist = pf.distance

        # Search within a radius around the creature for the farthest reachable tile
        search_radius = max(10, self._cfg(owner, "aggro_distance") * 2)
        best_cost = dist[owner.x, owner.y]
        best_tiles: list[tuple[int, int]] = []

        x_lo = max(1, owner.x - search_radius)
        x_hi = min(gm.width - 1, owner.x + search_radius + 1)
        y_lo = max(1, owner.y - search_radius)
        y_hi = min(gm.height - 1, owner.y + search_radius + 1)

        for x in range(x_lo, x_hi):
            for y in range(y_lo, y_hi):
                d = dist[x, y]
                # Skip unreachable tiles (max int = unreachable in tcod)
                if d >= _UNREACHABLE:
                    continue
                if d > best_cost:
                    best_cost = d
                    best_tiles = [(x, y)]
                elif d == best_cost and (x, y) != (owner.x, owner.y):
                    best_tiles.append((x, y))

        if best_tiles:
            return engine.rng(f"flee:{owner.x},{owner.y}").choice(best_tiles)
        return None

    def _flee_pathfind(self, owner: Entity, engine: Engine) -> bool:
        """Pathfind toward the flee goal. Returns True if an action was taken."""
        goal = self._compute_flee_goal(owner, engine)
        if goal is None:
            return False
        path = self._compute_path(owner, engine, goal)
        return self._move_along_path(owner, engine, path)

    # ---- wander (patrol) ----

    def _pick_wander_goal(
        self,
        owner: Entity,
        engine: Engine,
    ) -> tuple[int, int] | None:
        """Pick a random walkable, reachable tile as a patrol goal.

        Prefers hazard-free tiles, but falls back to hazardous tiles so
        that enemies in fully-hazardous areas don't freeze.
        """
        import numpy as np
        import tcod.path

        cost = self._wander_cost(owner, engine)
        graph = tcod.path.SimpleGraph(cost=cost, cardinal=2, diagonal=3)
        pf = tcod.path.Pathfinder(graph)
        pf.add_root((owner.x, owner.y))
        pf.resolve()
        dist = pf.distance

        # Reachable tiles: finite distance
        reachable = dist < 0x7FFF_FFFF
        reachable[owner.x, owner.y] = False

        # A scavenger heads for the nearest loot it can reach.
        from game.creatures import scavenging_targets

        loot = [p for p in scavenging_targets(engine, owner) if dist[p] < 0x7FFF_FFFF and p != (owner.x, owner.y)]
        if loot:
            return min(loot, key=lambda p: dist[p])

        # Prefer non-hazardous tiles
        gm = engine.game_map
        safe = reachable.copy()
        for overlay in gm.hazard_overlays.values():
            safe &= ~overlay

        candidates = np.argwhere(safe)
        if len(candidates) == 0:
            # Fall back to any reachable tile (including hazardous)
            candidates = np.argwhere(reachable)
        if len(candidates) == 0:
            return None
        rng = engine.rng(f"wander:{owner.x},{owner.y}")
        chosen = candidates[rng.randint(0, len(candidates) - 1)]
        return (int(chosen[0]), int(chosen[1]))

    def planned_route(self, owner: Entity, engine: Engine) -> list[tuple[int, int]]:
        """The tiles between *owner* and where it is wandering to; empty if it has no plans."""
        if owner.ai_wander_goal is None or owner.ai_wander_goal == (owner.x, owner.y):
            return []
        return self._compute_path(owner, engine, owner.ai_wander_goal, self._wander_cost(owner, engine))

    def _wander(self, owner: Entity, engine: Engine) -> None:
        if not self._can_spend_move(owner, engine):
            return
        # Pick a patrol goal if we don't have one
        if owner.ai_wander_goal is None:
            owner.ai_wander_goal = self._pick_wander_goal(owner, engine)
        if owner.ai_wander_goal is None:
            return  # no reachable goal found
        # Already at goal - pick a new one
        if (owner.x, owner.y) == owner.ai_wander_goal:
            owner.ai_wander_goal = self._pick_wander_goal(owner, engine)
            if owner.ai_wander_goal is None:
                return
        # Pathfind toward the goal
        path = self.planned_route(owner, engine)
        if not path or not self._move_along_path(owner, engine, path):
            # Stuck - pick a new goal next turn
            owner.ai_wander_goal = None

    # ---- item usage ----

    def _try_use_item(self, owner: Entity, engine: Engine) -> bool:
        """Try to use a consumable. Returns True if used (consumes turn)."""
        if not owner.fighter:
            return False

        # 1. Heal: organic, low HP, has heal item
        if owner.organic and owner.fighter.hp < owner.fighter.max_hp * 0.5:
            for item in owner.inventory:
                if item.item and item.item.get("type") == "heal":
                    if engine.rng(f"heal:{owner.x},{owner.y}").random() < 0.4:
                        heal = item.item.get("value", 0)
                        owner.fighter.hp = min(owner.fighter.max_hp, owner.fighter.hp + heal)
                        owner.inventory.remove(item)
                        _clean_stolen_loot(owner, item)
                        engine.message_log.add_message(f"The {owner.name} uses a {item.name} and heals.", PROMPT)
                        return True
                    return False  # RNG said no, skip this turn

        # 2. Repair: non-organic, has damaged weapon + repair kit
        if not owner.organic:
            damaged_weapon = None
            for item in owner.inventory:
                if item.item and item.item.get("type") == "weapon" and item.item.get("damaged"):
                    damaged_weapon = item
                    break
            if damaged_weapon:
                for item in owner.inventory:
                    if item.item and item.item.get("type") == "repair":
                        if engine.rng(f"repair:{owner.x},{owner.y}").random() < 0.4:
                            damaged_weapon.item["damaged"] = False
                            max_dur = damaged_weapon.item.get("max_durability", 5)
                            damaged_weapon.item["durability"] = max_dur
                            owner.inventory.remove(item)
                            _clean_stolen_loot(owner, item)
                            from game.helpers import recalc_melee_power_ai

                            recalc_melee_power_ai(owner)
                            engine.message_log.add_message(
                                f"The {owner.name} repairs its {damaged_weapon.name}.", PROMPT
                            )
                            return True
                        return False

        return False

    # ---- attack ----

    def _attack(self, owner: Entity, engine: Engine, target: Entity | None = None) -> None:
        """Strike, shoot or blow up at *target* (by default the player), whichever *owner* can do from here.

        Temperament only holds it back from the player: a cat is no less friendly for killing rats.
        """
        from game.creatures import temperament_of
        from game.helpers import chebyshev

        target = target or engine.player
        if target is engine.player and not temperament_of(owner).attacks:
            return
        if owner.ai_config.get("detonates") and chebyshev(owner.x, owner.y, target.x, target.y) <= 1:
            from game.creatures import detonate

            detonate(engine, owner)
            return
        distance = chebyshev(owner.x, owner.y, target.x, target.y)

        if distance <= 1:
            from game.actions import MeleeAction

            MeleeAction(target).perform(engine, owner)
            owner.ai_energy = 0
            return

        if self._can_shoot(owner, engine, target):
            from game.actions import RangedAction

            if not self._has_aimed(owner, engine, target):
                return
            RangedAction(target).perform(engine, owner)
            owner.ai_energy = 0

    @staticmethod
    def _has_aimed(owner: Entity, engine: Engine, target: Entity) -> bool:
        """True if *owner* took aim last turn and may fire now. Otherwise it takes aim, and that is its turn.

        So nobody is ever shot without warning: the player always gets to act
        in between, to duck out of sight, close in, or fire first. While they
        are caught up in something that takes several turns, it holds its aim.
        """
        from game.creatures import announce

        at_player = target is engine.player
        has_aim = owner.ai_config.pop(_AIMING, None) == [engine.turn_counter - 1, at_player]
        if has_aim and not engine.player_committed:
            return True
        owner.ai_config[_AIMING] = [engine.turn_counter, at_player]
        owner.ai_energy = 0
        if has_aim:
            return False
        if at_player:
            engine.message_log.add_message(f"The {owner.name} takes aim at you!", WARNING)
        else:
            announce(engine, owner.x, owner.y, f"The {owner.name} takes aim at the {target.name}.")
        return False

    def _can_shoot(self, owner: Entity, engine: Engine, target: Entity) -> bool:
        """True if the creature has a loaded ranged weapon, the range and a clear line to *target*."""
        from game.helpers import chebyshev, get_equipped_ranged_weapon, has_clear_shot

        weapon = get_equipped_ranged_weapon(owner)
        if not weapon:
            return False
        if chebyshev(owner.x, owner.y, target.x, target.y) > weapon.item.get("range", 5):
            return False
        return has_clear_shot(engine.game_map, owner.x, owner.y, target.x, target.y)

    # ---- fear ----

    def _run_from_threats(self, owner: Entity, engine: Engine) -> bool:
        """Get a timid *owner* away from whatever frightens it. Returns True if that was its turn."""
        from game.creatures import threats_in_sight

        threats = threats_in_sight(engine, owner)
        if not threats:
            return False
        away = self._steps_from(engine.game_map.tiles["walkable"].astype("int8"), threats)
        if away[owner.x, owner.y] >= _UNREACHABLE:
            return False  # behind glass: it can look all it likes
        while owner.ai_energy >= ACTION_COST:
            cost = self._cost_around_player(owner, engine)
            goal = self._refuge(owner, cost, away)
            if goal is None or not self._move_along_path(owner, engine, self._compute_path(owner, engine, goal, cost)):
                break  # cornered: it can only cower
            owner.ai_energy -= ACTION_COST
        return True

    def _refuge(self, owner: Entity, cost: np.ndarray, away: np.ndarray) -> tuple[int, int] | None:
        """The tile furthest from danger (by *away*) that *owner* gets to, over *cost*, before the danger could."""
        import numpy as np

        reach = self._steps_from(cost, [owner])
        safe = (reach < away) & (away < _UNREACHABLE) & (away > away[owner.x, owner.y])
        if not safe.any():
            return None
        x, y = np.unravel_index(np.where(safe, away, -1).argmax(), away.shape)
        return int(x), int(y)

    @staticmethod
    def _steps_from(cost: np.ndarray, sources: list[Entity]) -> np.ndarray:
        """The travel cost over *cost* to every tile from the nearest of *sources*."""
        import tcod.path

        pf = tcod.path.Pathfinder(tcod.path.SimpleGraph(cost=cost, cardinal=2, diagonal=3))
        for source in sources:
            pf.add_root((source.x, source.y))
        pf.resolve()
        return pf.distance

    # ---- feuds and vermin ----

    def _fight_rival(self, owner: Entity, engine: Engine) -> bool:
        """Go for the nearest rival in sight it can get at, unless the player is a nearer foe.

        Returns True if that was its turn.
        """
        from game.creatures import rivals_in_sight, temperament_of
        from game.helpers import chebyshev

        temperament = temperament_of(owner)
        if not owner.ai_config.get("rivals") or not temperament.attacks:
            return False
        if owner.fighter.hp <= owner.fighter.max_hp * self._cfg(owner, "flee_threshold"):
            return False  # in no state to pick a fight
        player = engine.player
        for rival in rivals_in_sight(engine, owner):
            distance = chebyshev(owner.x, owner.y, rival.x, rival.y)
            if (
                temperament.attacks_on_sight
                and chebyshev(owner.x, owner.y, player.x, player.y) <= distance
                and self._can_see_player(owner, engine)
            ):
                return False
            if distance <= 1 or self._can_shoot(owner, engine, rival):
                self._attack(owner, engine, rival)
                return True
            if self._close_in(owner, engine, rival):
                return True
        return False

    def _hunt_prey(self, owner: Entity, engine: Engine) -> bool:
        """Go for the nearest vermin in sight it can get at, if *owner* is crew that hunts them.

        Returns True if that was its turn.
        It pounces as it arrives: vermin never stand still long enough to be caught otherwise.
        """
        from game.creatures import prey_in_sight
        from game.helpers import chebyshev

        for prey in prey_in_sight(engine, owner):
            moved = self._close_in(owner, engine, prey)
            if chebyshev(owner.x, owner.y, prey.x, prey.y) <= 1:
                self._attack(owner, engine, prey)
                return True
            if moved:
                return True
        return False

    def _close_in(self, owner: Entity, engine: Engine, foe: Entity) -> bool:
        """Move up beside *foe*. Returns False, with no energy spent, if it could not get any nearer."""
        moved = False
        while owner.ai_energy >= ACTION_COST:
            path = self._compute_path(owner, engine, (foe.x, foe.y), self._cost_around_player(owner, engine))
            if len(path) < 2 or not self._move_along_path(owner, engine, path):
                break
            owner.ai_energy -= ACTION_COST
            moved = True
        return moved

    # ---- main perform ----

    def perform(self, owner: Entity, engine: Engine) -> None:
        from game.creatures import tend_brood, update_concealment

        self._accumulate_energy(owner, engine)
        self._cached_cost = None  # clear per-turn cost cache

        handler = self._STATE_HANDLERS.get(owner.ai_state)
        if owner.ai_state in ("sleeping", "wandering", "hunting") and (
            self._run_from_threats(owner, engine) or self._fight_rival(owner, engine) or self._hunt_prey(owner, engine)
        ):
            owner.ai_wander_goal = None
            if owner.ai_state == "sleeping":  # not with a foe or a fright in sight
                owner.ai_state = "wandering"
        elif handler is not None:
            handler(self, owner, engine)
        if owner.fighter and owner.fighter.hp > 0 and owner in engine.game_map.entities:
            tend_brood(engine, owner)
            update_concealment(engine, owner)

    # ---- realm: where a creature can stand ----

    def _in_space(self, owner: Entity) -> bool:
        return owner.ai_config.get("realm") == "space"

    def _can_enter(self, owner: Entity, engine: Engine, x: int, y: int) -> bool:
        gm = engine.game_map
        if not gm.in_bounds(x, y) or gm.get_blocking_entity(x, y):
            return False
        if self._in_space(owner):
            from world import tile_types

            return int(gm.tiles["tile_id"][x, y]) == int(tile_types.space["tile_id"])
        return gm.is_walkable(x, y)

    def _do_sleeping(self, owner: Entity, engine: Engine) -> None:
        from game.creatures import temperament_of

        if self._can_see_player(owner, engine):
            from game.helpers import chebyshev

            dist = chebyshev(owner.x, owner.y, engine.player.x, engine.player.y)
            if dist <= self._cfg(owner, "sleep_aggro_distance"):
                if not temperament_of(owner).attacks_on_sight:
                    owner.ai_state = "wandering"
                    return
                owner.ai_state = "hunting"
                owner.ai_target = (engine.player.x, engine.player.y)
                owner.ai_turns_since_seen = 0
                owner.ai_stuck_turns = 0
                # Reset banked energy so the creature doesn't get
                # extra moves from energy accumulated while sleeping.
                owner.ai_energy = 0
                engine.message_log.add_message(f"The {owner.name} wakes up!", WARNING)
                self._do_hunting(owner, engine)

    def _do_wandering(self, owner: Entity, engine: Engine) -> None:
        from game.creatures import perform_chores, temperament_of

        if owner.ai_energy >= ACTION_COST and perform_chores(engine, owner):
            owner.ai_energy -= ACTION_COST
            return
        if self._can_see_player(owner, engine):
            from game.helpers import chebyshev

            dist = chebyshev(owner.x, owner.y, engine.player.x, engine.player.y)
            on_sight = temperament_of(owner).on_sight
            if on_sight == "hunt" and dist <= self._cfg(owner, "aggro_distance"):
                owner.ai_state = "hunting"
                owner.ai_target = (engine.player.x, engine.player.y)
                owner.ai_turns_since_seen = 0
                owner.ai_wander_goal = None
                self._do_hunting(owner, engine)
                return
            if on_sight == "flee" and dist <= self._cfg(owner, "aggro_distance"):
                owner.ai_state = "fleeing"
                owner.ai_wander_goal = None
                self._do_fleeing(owner, engine)
                return
            if on_sight == "follow":
                self._follow(owner, engine, dist)
                return
        if self._try_use_item(owner, engine):
            return
        self._wander(owner, engine)

    def _follow(self, owner: Entity, engine: Engine, dist: int) -> None:
        """Keep close to the player: step after them when they get ahead, otherwise settle."""
        owner.ai_wander_goal = None
        if dist <= _FOLLOW_DISTANCE or not self._can_spend_move(owner, engine):
            return
        path = self._compute_path(owner, engine, (engine.player.x, engine.player.y))
        self._move_along_path(owner, engine, path)

    def _do_lurking(self, owner: Entity, engine: Engine) -> None:
        """Hold still, disguised or not, until the player is within reach; then strike."""
        from game.creatures import spring_ambush
        from game.helpers import chebyshev

        if chebyshev(owner.x, owner.y, engine.player.x, engine.player.y) <= 1:
            spring_ambush(engine, owner)

    def _do_hunting(self, owner: Entity, engine: Engine) -> None:
        from game.helpers import chebyshev

        target = engine.player

        # Check flee threshold (boosted when carrying stolen loot)
        flee_threshold = self._cfg(owner, "flee_threshold")
        if getattr(owner, "stolen_loot", None):
            flee_threshold = min(1.0, flee_threshold + _STOLEN_LOOT_FLEE_BOOST)
        if flee_threshold > 0 and owner.fighter:
            hp_ratio = owner.fighter.hp / max(1, owner.fighter.max_hp)
            if hp_ratio <= flee_threshold:
                owner.ai_state = "fleeing"
                self._do_fleeing(owner, engine)
                return

        if self._try_use_item(owner, engine):
            return

        # Update vision
        can_see = self._can_see_player(owner, engine)
        if can_see:
            owner.ai_target = (target.x, target.y)
            owner.ai_turns_since_seen = 0
        else:
            owner.ai_turns_since_seen += 1
            if owner.ai_turns_since_seen > self._cfg(owner, "memory_turns"):
                owner.ai_state = self._cfg(owner, "ai_initial_state")
                owner.ai_target = None
                return

        if owner.ai_target is None:
            self._wander(owner, engine)
            return

        # Use real player pos only when we have current LOS
        if can_see:
            goal_x, goal_y = target.x, target.y
        else:
            goal_x, goal_y = owner.ai_target
        distance = chebyshev(owner.x, owner.y, goal_x, goal_y)

        # Adjacent to real player: melee attack (not gated by energy)
        real_dist = chebyshev(owner.x, owner.y, target.x, target.y)
        if real_dist <= 1:
            self._attack(owner, engine)
            return

        # Ranged attack if we can see the player (not gated by energy). Seeing
        # is not enough: glass is transparent but stops a shot, and then the
        # creature has to walk round rather than stand there.
        if can_see and self._can_shoot(owner, engine, target):
            self._attack(owner, engine)
            return

        # At last-known position but player not here - give up target
        if not can_see and distance == 0:
            owner.ai_target = None
            return

        # Movement - spend energy, possibly multiple steps for fast creatures
        moved = False
        while self._can_spend_move(owner, engine):
            path = self._compute_path(owner, engine, owner.ai_target)
            if not self._move_along_path(owner, engine, path):
                old_pos = (owner.x, owner.y)
                self._simple_chase(owner, engine, owner.ai_target)
                if (owner.x, owner.y) != old_pos:
                    moved = True
                break
            moved = True
            # After moving, check if now adjacent → attack and stop
            real_dist = chebyshev(owner.x, owner.y, target.x, target.y)
            if real_dist <= 1:
                self._attack(owner, engine)
                break

        # Track consecutive turns where we couldn't move toward the target.
        # Handles enemies that can see the player (e.g. through a window)
        # but have no walkable path - without this they'd freeze in hunting.
        # One that never moves isn't stuck: it gives up only on losing sight.
        rooted = self._cfg(owner, "move_speed") <= 0
        if moved or rooted or real_dist <= 1:
            owner.ai_stuck_turns = 0
        else:
            owner.ai_stuck_turns += 1
            if owner.ai_stuck_turns > self._cfg(owner, "memory_turns"):
                owner.ai_state = self._cfg(owner, "ai_initial_state")
                owner.ai_target = None

    def _simple_chase(
        self,
        owner: Entity,
        engine: Engine,
        goal: tuple[int, int],
    ) -> None:
        from game.helpers import is_diagonal_blocked

        dx = goal[0] - owner.x
        dy = goal[1] - owner.y
        step_x = (1 if dx > 0 else -1) if dx != 0 else 0
        step_y = (1 if dy > 0 else -1) if dy != 0 else 0
        gm = engine.game_map
        for sx, sy in [(step_x, step_y), (step_x, 0), (0, step_y)]:
            if sx == 0 and sy == 0:
                continue
            if is_diagonal_blocked(gm, owner.x, owner.y, sx, sy):
                continue
            nx, ny = owner.x + sx, owner.y + sy
            if self._can_enter(owner, engine, nx, ny):
                owner.x = nx
                owner.y = ny
                gm.invalidate_entity_index()
                return

    def _do_fleeing(self, owner: Entity, engine: Engine) -> None:
        from game.helpers import chebyshev

        target = engine.player
        dist = chebyshev(owner.x, owner.y, target.x, target.y)
        aggro = self._cfg(owner, "aggro_distance")

        if dist > 2 * aggro:
            owner.ai_state = "wandering"
            owner.ai_target = None
            owner.ai_turns_since_seen = 0
            return

        if self._try_use_item(owner, engine):
            return

        # Movement - spend energy, possibly multiple steps for fast creatures
        while self._can_spend_move(owner, engine):
            if not self._flee_pathfind(owner, engine):
                # No escape route - fight if adjacent (recompute after movement);
                # a creature that never fights just cowers (_attack declines).
                current_dist = chebyshev(owner.x, owner.y, target.x, target.y)
                if current_dist <= 1:
                    self._attack(owner, engine)
                break

    _STATE_HANDLERS = {
        "sleeping": _do_sleeping,
        "wandering": _do_wandering,
        "hunting": _do_hunting,
        "fleeing": _do_fleeing,
        "lurking": _do_lurking,
    }
