"""GameMap: tile grid, FOV, entity management, and rendering."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import numpy as np

from world import tile_types

if TYPE_CHECKING:
    from collections.abc import Iterable

    from data.enemies import Community
    from game.entity import Entity
    from world.dungeon_gen.seals import Seal

# How much of its colour, and of the light on it, a thing keeps once it is only remembered.
_REMEMBERED_BRIGHTNESS = 0.5


class GameMap:
    def __init__(self, width: int, height: int, fill_tile: np.ndarray | None = None) -> None:
        self.width = width
        self.height = height
        fv = fill_tile if fill_tile is not None else tile_types.wall
        self.tiles = np.full((width, height), fill_value=fv, order="F")
        self.visible = np.full((width, height), fill_value=False, order="F")
        # What the player has a line of sight to: unlike visible, never through walls by the glow of a scan.
        self.in_sight = np.full((width, height), fill_value=False, order="F")
        self.lit = np.full((width, height), fill_value=False, order="F")
        self.explored = np.full((width, height), fill_value=False, order="F")
        # How each explored tile looked when it was last seen; drawn while it is out of sight.
        self.memory = np.full((width, height), fill_value=tile_types.SHROUD, order="F")
        self.fully_lit = False
        self.fov_radius = 8
        self.has_space = False
        self.airlocks: list = []
        # The room here that was found sealed, if any. It stays on record once it has been opened.
        self.seal: Seal | None = None
        # What the player has found out about it (see game.seals).
        self.seal_findings: set[str] = set()
        self.entities: list[Entity] = []
        self._entity_index: dict | None = None
        self._entity_index_len: int = 0
        # Per-tile hazard propagation
        self.hazard_overlays: dict[str, np.ndarray] = {}
        self._hazards_dirty: bool = True
        self.hull_breaches: list[tuple[int, int]] = []
        # What the hull is built from (and patched with); None where there is no hull.
        self.hull_tile: np.ndarray | None = None
        self.space_seed: int = 0
        self.pending_decompression: dict | None = None
        self.pull_directions: dict[tuple[int, int], tuple[int, int]] | None = None
        self._vacuum_baseline_set: bool = False
        self.biome: str | None = None
        # What lives here: whoever turns up later takes the same side in its quarrels (see game.creatures.take_sides).
        self.community: Community | None = None
        self.debug_visible_all: bool = False
        # Species -> what that service creature has left to give here (see game.creatures.update_account)
        self.accounts: dict[str, dict[str, int]] = {}
        # Turn-scoped FOV cache for AI vision (cleared each turn)
        self._fov_cache: dict[tuple[int, int, int], np.ndarray] = {}
        # Lighting
        self.light_sources: list = []
        self._light_map: np.ndarray | None = None
        self._light_dirty: bool = True
        self._carried_light_key: tuple = ()

    def _empty_bool_grid(self) -> np.ndarray:
        """Create a False-filled bool array matching map dimensions."""
        return np.full((self.width, self.height), fill_value=False, order="F")

    def in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def is_walkable(self, x: int, y: int) -> bool:
        if not self.in_bounds(x, y):
            return False
        return bool(self.tiles["walkable"][x, y])

    def _build_entity_index(self) -> dict:
        """Build a position-indexed lookup: {(x, y): [entities]}."""
        idx: dict[tuple[int, int], list] = {}
        for e in self.entities:
            key = (e.x, e.y)
            if key in idx:
                idx[key].append(e)
            else:
                idx[key] = [e]
        return idx

    def _get_entities_at(self, x: int, y: int) -> list:
        """Return all entities at (x, y) using a per-frame spatial index."""
        if self._entity_index is None or self._entity_index_len != len(self.entities):
            self._entity_index = self._build_entity_index()
            self._entity_index_len = len(self.entities)
        return self._entity_index.get((x, y), [])

    def invalidate_entity_index(self) -> None:
        """Clear the spatial index (call when entities move or are added/removed)."""
        self._entity_index = None

    def get_blocking_entity(self, x: int, y: int) -> Entity | None:
        for entity in self._get_entities_at(x, y):
            if entity.blocks_movement:
                return entity
        return None

    def get_items_at(self, x: int, y: int) -> list[Entity]:
        return [e for e in self._get_entities_at(x, y) if not e.blocks_movement and e.item is not None]

    def get_interactable_at(self, x: int, y: int) -> Entity | None:
        """What [e] works on at (x, y): somebody standing there, before any furnishing they stand on."""
        here = [e for e in self._get_entities_at(x, y) if getattr(e, "interactable", None)]
        return next((e for e in here if e.blocks_movement), here[0] if here else None)

    def get_non_blocking_entity_at(self, x: int, y: int) -> Entity | None:
        """Return any non-blocking entity (item or interactable) at (x, y)."""
        for e in self._get_entities_at(x, y):
            if not e.blocks_movement:
                return e
        return None

    def is_sealed_off(self, x: int, y: int) -> bool:
        """True for a tile inside a sealed room nobody has opened yet."""
        from game.seals import is_shut

        return self.seal is not None and (x, y) in self.seal.inside and is_shut(self)

    @property
    def can_lose_air(self) -> bool:
        """True if there is, or could be, a way out for the air here: a hole in the hull or an airlock."""
        return bool(self.hull_breaches or self.airlocks)

    def vacuum_sources(self) -> list[tuple[int, int]]:
        """Where air is escaping: hull breaches and open exterior airlock doors."""
        ext_open = self.tiles["tile_id"] == int(tile_types.airlock_ext_open["tile_id"])
        return [*self.hull_breaches, *((int(x), int(y)) for x, y in np.argwhere(ext_open))]

    def airless_tiles(self) -> np.ndarray:
        """Tiles with no air as the map stands now: open space and whatever is vented to it.

        Only looks. The hazard overlays and the pressure baseline that
        decompression is measured against are left alone.
        """
        from world.grid import flood_fill_walkable

        space = self.tiles["tile_id"] == int(tile_types.space["tile_id"])
        return space | flood_fill_walkable(self, self.vacuum_sources())

    def airtight_doors(self) -> np.ndarray:
        """Closed doors with air on one side and none on the other."""
        from world.grid import neighbour_any

        vacuum = self.hazard_overlays.get("vacuum")
        if vacuum is None:
            return self._empty_bool_grid()
        closed = np.isin(self.tiles["tile_id"], tile_types.SHUT_DOOR_IDS)
        return closed & neighbour_any(vacuum) & neighbour_any(self.tiles["walkable"] & ~vacuum)

    def recalculate_hazards(self) -> None:
        """Recompute per-tile hazard overlays if dirty."""
        if not self._hazards_dirty:
            return
        self._hazards_dirty = False

        # Snapshot old vacuum overlay for decompression detection
        old_vacuum = self.hazard_overlays.get("vacuum")

        vacuum_sources = self.vacuum_sources()
        if vacuum_sources:
            from world.grid import flood_fill_walkable

            new_vacuum = flood_fill_walkable(self, vacuum_sources)
            self.hazard_overlays["vacuum"] = new_vacuum

            # Detect newly-exposed tiles for explosive decompression
            if self._vacuum_baseline_set:
                if old_vacuum is None:
                    old_vacuum = self._empty_bool_grid()
                newly_exposed = new_vacuum & ~old_vacuum
                if self.pending_decompression is not None:
                    # Another room was opened before the turn could deal with it: both lose their air.
                    newly_exposed |= self.pending_decompression["newly_exposed"] & new_vacuum
                # None if whatever was opened has been closed again before the turn could deal with it.
                self.pending_decompression = (
                    {"newly_exposed": newly_exposed, "breach_sources": vacuum_sources}
                    if np.any(newly_exposed)
                    else None
                )
            self._vacuum_baseline_set = True
        else:
            # No vacuum sources: nothing rushes out any more, and any flood-fill overlay is stale
            self.pending_decompression = None
            if "vacuum" in self.hazard_overlays:
                self.hazard_overlays["vacuum"] = self._empty_bool_grid()
            self._vacuum_baseline_set = True

        # Space tiles always have vacuum - mark them unconditionally
        if self.has_space:
            space_tid = int(tile_types.space["tile_id"])
            space_mask = self.tiles["tile_id"] == space_tid
            if space_mask.any():
                if "vacuum" not in self.hazard_overlays:
                    self.hazard_overlays["vacuum"] = self._empty_bool_grid()
                self.hazard_overlays["vacuum"] |= space_mask

        # Update light colors based on new hazard state
        self.update_hazard_lights()

    def open_hull_breach(self, x: int, y: int) -> None:
        """Hole the hull at (x, y) while nobody is aboard to see it go.

        The compartment behind it has vented by the time anyone looks, so the
        pressure baseline is dropped: boarding finds the vacuum already there
        rather than an explosive decompression at the hatch.
        """
        self.tiles[x, y] = tile_types.hull_breach
        self.hull_breaches.append((x, y))
        self._vacuum_baseline_set = False
        self.invalidate_hazards()

    def seal_hull_breach(self, x: int, y: int, hull_tile: np.ndarray) -> None:
        """Close the breach at (x, y) with *hull_tile*; the air returns once no breach feeds the room."""
        self.tiles[x, y] = hull_tile
        self.hull_breaches.remove((x, y))
        self.invalidate_hazards()

    def forget_sealed_hull_breaches(self) -> None:
        """Drop breaches whose tile is no longer a hole, after tiles were rewritten directly."""
        breach_tid = int(tile_types.hull_breach["tile_id"])
        # Mutate in place: a composite shares this list with the maps it was built from.
        self.hull_breaches[:] = [pos for pos in self.hull_breaches if int(self.tiles["tile_id"][pos]) == breach_tid]
        self.invalidate_hazards()

    def get_hazards_at(self, x: int, y: int) -> set[str]:
        """Return set of active hazard names at (x, y)."""
        result: set[str] = set()
        for name, overlay in self.hazard_overlays.items():
            if overlay[x, y]:
                result.add(name)
        return result

    def add_light_source(
        self,
        x: int,
        y: int,
        radius: int,
        color: tuple[int, int, int],
        intensity: float = 1.0,
        flicker: bool = False,
    ) -> None:
        from world.lighting import LightSource

        self.light_sources.append(
            LightSource(x=x, y=y, radius=radius, color=color, intensity=intensity, flicker=flicker)
        )
        self._light_dirty = True

    @property
    def has_lights(self) -> bool:
        """True if anything here gives off light: a fixed source or a glowing creature."""
        from world.lighting import entity_lights

        return bool(self.light_sources) or bool(entity_lights(self.entities))

    @property
    def has_flickering_lights(self) -> bool:
        return any(ls.flicker for ls in self.light_sources)

    def invalidate_hazards(self) -> None:
        """Mark hazard overlays and lighting as stale after tile changes."""
        self._hazards_dirty = True
        self.invalidate_lights()

    def invalidate_lights(self) -> None:
        self._light_dirty = True
        self._light_map = None

    def fov_from(self, x: int, y: int, radius: int) -> np.ndarray:
        """Field of view from (x, y), cached until ``clear_fov_cache`` (once per turn)."""
        import tcod.map

        key = (x, y, radius)
        fov = self._fov_cache.get(key)
        if fov is None:
            fov = tcod.map.compute_fov(self.tiles["transparent"], (x, y), radius=radius)
            self._fov_cache[key] = fov
        return fov

    def clear_fov_cache(self) -> None:
        """Clear the turn-scoped AI vision cache."""
        self._fov_cache.clear()

    def update_hazard_lights(self) -> None:
        """Set light colors to red if adjacent interior floors are under hazard.

        Only walkable (floor) tiles are checked - space and wall tiles are
        ignored so that hull-boundary lights don't false-positive from
        adjacent space vacuum.  Restores base_color when hazard clears.
        """
        from world.lighting import HAZARD_LIGHT_COLOR

        if not self.light_sources:
            return
        if not self.hazard_overlays:
            # No hazards at all - restore everything
            for ls in self.light_sources:
                if ls.color != ls.base_color:
                    ls.color = ls.base_color
                    self._light_dirty = True
            return

        for ls in self.light_sources:
            in_hazard = False
            # Check the light's own tile + cardinal neighbors
            for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = ls.x + dx, ls.y + dy
                if not self.in_bounds(nx, ny):
                    continue
                # Only consider walkable interior tiles (floors, not space/walls)
                if not self.tiles["walkable"][nx, ny]:
                    continue
                for overlay in self.hazard_overlays.values():
                    if overlay[nx, ny]:
                        in_hazard = True
                        break
                if in_hazard:
                    break

            new_color = HAZARD_LIGHT_COLOR if in_hazard else ls.base_color
            if ls.color != new_color:
                ls.color = new_color
                self._light_dirty = True

    def get_light_map(self) -> np.ndarray:
        from world.lighting import compute_light_map, entity_lights

        # Glowing creatures carry their light with them; recompute when one moves.
        carried = entity_lights(self.entities)
        carried_key = tuple((ls.x, ls.y, ls.radius, ls.color) for ls in carried)
        stale = self._light_dirty or self.has_flickering_lights or carried_key != self._carried_light_key
        if self._light_map is None or stale:
            self._light_map = compute_light_map(self.width, self.height, self.tiles, [*self.light_sources, *carried])
            self._light_dirty = False
            self._carried_light_key = carried_key
        return self._light_map

    def describe_at(
        self,
        x: int,
        y: int,
        *,
        visible_only: bool = False,
    ) -> list[tuple[str, tuple[int, int, int]]]:
        """Return [(text, color), ...] describing a map position."""
        if not self.in_bounds(x, y):
            return [("Nothing there.", (100, 100, 100))]
        if not self.explored[x, y]:
            return [("Unexplored.", (80, 80, 80))]
        if visible_only and not self.visible[x, y]:
            return [("You recall this area dimly.", (90, 90, 110))]

        from game.item_notes import item_note

        tid = int(self.tiles["tile_id"][x, y])
        name, flavor = tile_types.describe_tile(tid, biome=self.biome)
        lines: list[tuple[str, tuple[int, int, int]]] = [
            (f"{name} - {flavor}", (170, 170, 190)),
        ]

        if self.airtight_doors()[x, y]:
            lines.append(("Its pressure light is red: vacuum on one side.", tile_types.PRESSURE_LIGHT))

        if tid == int(tile_types.door_sealed["tile_id"]):
            from game.seals import can_listen, door_findings

            if self.seal is not None and (x, y) == self.seal.door and self.in_sight[x, y]:
                lines += [(line, (210, 200, 170)) for line in door_findings(self)]
            offer = "[e] to listen, or to draw the bolt." if can_listen(self) else "[e] to draw the bolt."
            lines.append((offer, (200, 220, 150)))
        if self.seal is not None and self.in_sight[x, y]:
            from game.seals import look_at_clue

            lines += [(line, (210, 200, 170)) for line in look_at_clue(self, x, y)]

        for entity in self._get_entities_at(x, y):
            if not self.visible[entity.x, entity.y] and visible_only:
                continue
            if (entity.ai_config or {}).get("hidden"):
                continue  # a dark-dweller nobody can see
            # A disguised creature carries an interactable and reads as the furnishing it mimics;
            # a creature that offers a service is still plainly a creature.
            offers = bool((entity.interactable or {}).get("kind") == "service")
            if entity.fighter and entity.blocks_movement and (not entity.interactable or offers):
                lines.append((f"{entity.name} ({entity.char}) is here.", (255, 180, 180)))
                description = _creature_description(entity)
                if description:
                    lines.append((description, (190, 170, 170)))
                if offers:
                    lines.append(("[e] to interact.", (200, 220, 150)))
            elif entity.item:
                lines.append((f"You see {entity.name} ({entity.char}) lying here.", (180, 200, 255)))
                if note := item_note(entity.item):
                    lines.append((note, (160, 170, 200)))
            elif getattr(entity, "interactable", None):
                lines.append((f"{entity.name} ({entity.char}) - [e] to interact.", (200, 220, 150)))
            elif entity.fighter is None:
                lines.append((f"{entity.name} ({entity.char}).", (170, 170, 190)))
        return lines

    def apply_scan_glow(self, cx: int, cy: int, radius: int) -> None:
        """Mark tiles within Euclidean radius as visible and explored."""
        ix = np.arange(self.width)[:, np.newaxis]
        iy = np.arange(self.height)[np.newaxis, :]
        mask = (ix - cx) ** 2 + (iy - cy) ** 2 <= radius * radius
        self.visible |= mask
        self._see(mask)

    def reveal_layout(self, tiles: Iterable[tuple[int, int]]) -> None:
        """Put *tiles* on the player's map, unseen: the lie of the place, but not what is lying in it."""
        mask = self._mask_of(tiles)
        self.explored |= mask
        self.remember(mask, objects=False)

    def update_memory(self, tiles: Iterable[tuple[int, int]]) -> None:
        """Bring the player's memory of *tiles* up to date, leaving out any they have never seen."""
        self.remember(self._mask_of(tiles) & self.explored)

    def _mask_of(self, tiles: Iterable[tuple[int, int]]) -> np.ndarray:
        mask = self._empty_bool_grid()
        for x, y in tiles:
            if self.in_bounds(x, y):
                mask[x, y] = True
        return mask

    def _see(self, mask: np.ndarray) -> None:
        """Explore the tiles in *mask* and remember them as they are now."""
        self.explored |= mask
        self.remember(mask)

    def remember(self, mask: np.ndarray, *, objects: bool = True) -> None:
        """Make the present look of the tiles in *mask* the one drawn while they are out of sight."""
        look = self.tiles["lit" if self.fully_lit else "dark"].copy()
        if objects:
            for entity in self._in_drawing_order():
                if self.in_bounds(entity.x, entity.y) and mask[entity.x, entity.y] and _stays_put(entity):
                    look["ch"][entity.x, entity.y] = ord(entity.char)
                    look["fg"][entity.x, entity.y] = _dimmed(entity.color)
        if self.has_lights:
            light = self.get_light_map() * _REMEMBERED_BRIGHTNESS
            _add_light(look["fg"], look["bg"], light, mask & self._takes_light())
        look["fg"][mask & self.airtight_doors()] = _dimmed(tile_types.PRESSURE_LIGHT)
        self.memory[mask] = look[mask]

    def _takes_light(self) -> np.ndarray:
        """Tiles that light falls on: all but open space."""
        return self.tiles["tile_id"] != int(tile_types.space["tile_id"])

    def _in_drawing_order(self) -> list[Entity]:
        """Entities from the bottom up: whatever blocks movement is drawn over what lies on the floor."""
        return sorted(self.entities, key=lambda entity: entity.blocks_movement)

    def update_fov(self, x: int, y: int, radius: int | None = None) -> None:
        if self.debug_visible_all:
            self.visible[:] = True
            self.in_sight[:] = True
            self.lit[:] = True
            self._see(self.visible)
            return

        import tcod.map

        if radius is None:
            radius = self.fov_radius

        # Infinite-range LOS for visibility (radius=0 means unlimited)
        self.visible[:] = tcod.map.compute_fov(
            self.tiles["transparent"],
            (x, y),
            radius=0,
        )
        self.in_sight[:] = self.visible

        # Lit mask: only tiles within fov_radius get bright appearance
        ix = np.arange(self.width)[:, np.newaxis]
        iy = np.arange(self.height)[np.newaxis, :]
        dist_sq = (ix - x) ** 2 + (iy - y) ** 2
        self.lit[:] = self.visible & (dist_sq <= radius * radius)

        self._see(self.visible)

    SCAN_GLOW_DURATION = 3.0

    def render(
        self,
        console,
        cam_x: int,
        cam_y: int,
        vp_x: int,
        vp_y: int,
        vp_w: int,
        vp_h: int,
        scan_glow: dict | None = None,
    ) -> None:
        self._entity_index = None  # rebuild spatial index for this frame
        cam_x = max(0, min(cam_x, max(0, self.width - vp_w)))
        cam_y = max(0, min(cam_y, max(0, self.height - vp_h)))

        rw = min(vp_w, self.width - cam_x)
        rh = min(vp_h, self.height - cam_y)
        if rw <= 0 or rh <= 0:
            return

        ms = (slice(cam_x, cam_x + rw), slice(cam_y, cam_y + rh))
        cs = (slice(vp_x, vp_x + rw), slice(vp_y, vp_y + rh))

        # Compute scan glow fade alpha and Euclidean mask
        glow_mask = None
        glow_alpha = 0.0
        if scan_glow:
            elapsed = time.time() - scan_glow["start_time"]
            if elapsed < self.SCAN_GLOW_DURATION:
                glow_alpha = 1.0 - elapsed / self.SCAN_GLOW_DURATION
                cx, cy = scan_glow["cx"], scan_glow["cy"]
                radius = scan_glow["radius"]
                ix = np.arange(cam_x, cam_x + rw)[:, np.newaxis]
                iy = np.arange(cam_y, cam_y + rh)[np.newaxis, :]
                glow_mask = (ix - cx) ** 2 + (iy - cy) ** 2 <= radius * radius

        # Tile appearance: lit=bright, visible-but-not-lit=dark, explored=as last seen, else=shroud
        lit_slice = self.lit[ms]
        vis_slice = self.visible[ms]
        exp_slice = self.explored[ms]
        console.rgb[cs] = np.select(
            condlist=[lit_slice, vis_slice, exp_slice],
            choicelist=[self.tiles["light"][ms], self.tiles["dark"][ms], self.memory[ms]],
            default=tile_types.SHROUD,
        )

        # Apply fading green tint to tiles within scan glow radius
        if glow_mask is not None and glow_alpha > 0:
            fg = console.rgb["fg"][cs]
            bg = console.rgb["bg"][cs]
            dim = 1.0 - 0.5 * glow_alpha
            fg_boost = int(60 * glow_alpha)
            bg_boost = int(25 * glow_alpha)
            fg[glow_mask, 0] = (fg[glow_mask, 0] * dim).astype(np.uint8)
            fg[glow_mask, 1] = np.minimum(fg[glow_mask, 1].astype(np.int16) + fg_boost, 255).astype(np.uint8)
            fg[glow_mask, 2] = (fg[glow_mask, 2] * dim).astype(np.uint8)
            bg[glow_mask, 0] = (bg[glow_mask, 0] * dim).astype(np.uint8)
            bg[glow_mask, 1] = np.minimum(bg[glow_mask, 1].astype(np.int16) + bg_boost, 255).astype(np.uint8)
            bg[glow_mask, 2] = (bg[glow_mask, 2] * dim).astype(np.uint8)

        # Apply colored light source tinting (fixed lights and glowing creatures).
        # Remembered tiles already carry the light they were last seen in.
        if self.has_lights:
            mask = (self.visible & self._takes_light())[ms]
            _add_light(console.rgb["fg"][cs], console.rgb["bg"][cs], self.get_light_map()[ms], mask)

        # The light on a door that is holding the air in shows even in the dark.
        console.rgb["fg"][cs][vis_slice & self.airtight_doors()[ms]] = tile_types.PRESSURE_LIGHT

        def _draw_entity(entity):
            if not self.in_bounds(entity.x, entity.y):
                return
            if not self.visible[entity.x, entity.y] or (entity.ai_config or {}).get("hidden"):
                return
            sx = vp_x + entity.x - cam_x
            sy = vp_y + entity.y - cam_y
            if vp_x <= sx < vp_x + rw and vp_y <= sy < vp_y + rh:
                color = self._glow_tint_color(entity.color, entity.x, entity.y, glow_mask, glow_alpha, cam_x, cam_y)
                color = self._light_tint_color(color, entity.x, entity.y)
                console.print(x=sx, y=sy, string=entity.char, fg=color)

        for entity in self._in_drawing_order():
            _draw_entity(entity)

    @staticmethod
    def _glow_tint_color(
        color: tuple[int, int, int],
        ex: int,
        ey: int,
        glow_mask: np.ndarray | None,
        glow_alpha: float,
        cam_x: int,
        cam_y: int,
    ) -> tuple[int, int, int]:
        """If entity is within scan glow radius, apply fading green tint."""
        if glow_mask is None or glow_alpha <= 0:
            return color
        lx, ly = ex - cam_x, ey - cam_y
        if 0 <= lx < glow_mask.shape[0] and 0 <= ly < glow_mask.shape[1] and glow_mask[lx, ly]:
            dim = 1.0 - 0.5 * glow_alpha
            r = int(color[0] * dim)
            g = min(int(color[1] + 60 * glow_alpha), 255)
            b = int(color[2] * dim)
            return (r, g, b)
        return color

    def _light_tint_color(
        self,
        color: tuple[int, int, int],
        ex: int,
        ey: int,
    ) -> tuple[int, int, int]:
        """Apply light source tint to an entity's foreground color."""
        if not self.has_lights:
            return color
        lm = self.get_light_map()
        tint = lm[ex, ey]
        if tint[0] == 0 and tint[1] == 0 and tint[2] == 0:
            return color
        r = min(int(color[0] + tint[0] * 255), 255)
        g = min(int(color[1] + tint[1] * 255), 255)
        b = min(int(color[2] + tint[2] * 255), 255)
        return (r, g, b)


def _dimmed(color: tuple[int, int, int]) -> tuple[int, ...]:
    return tuple(int(channel * _REMEMBERED_BRIGHTNESS) for channel in color)


def _add_light(fg: np.ndarray, bg: np.ndarray, light: np.ndarray, mask: np.ndarray) -> None:
    """Tint *fg* and *bg* in place with *light* (0-1 per channel) where *mask* is set."""
    tint = (light[mask] * 255).astype(np.int16)
    fg[mask] = np.clip(fg[mask].astype(np.int16) + tint, 0, 255).astype(np.uint8)
    bg[mask] = np.clip(bg[mask].astype(np.int16) + tint // 3, 0, 255).astype(np.uint8)


def _stays_put(entity: Entity) -> bool:
    """True for a thing that can be expected where it was last seen, or a creature posing as one."""
    from game.creatures import is_disguised

    if entity.drifting or entity.decompression_moves > 0:
        return False
    return entity.fighter is None or is_disguised(entity)


def _creature_description(entity) -> str:
    """The field-guide line for a creature, looked up by species."""
    from data.enemies import description_of

    species = (entity.ai_config or {}).get("species")
    return description_of(species) if species else ""
