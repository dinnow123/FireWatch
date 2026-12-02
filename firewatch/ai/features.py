"""Encode (floor plan, sprinkler layout, ignition) as CNN input channels (numpy only).

All arrays follow the engine's ``[x, y]`` convention and are padded (or
cropped) to a fixed ``SHAPE`` so samples from slightly different scans batch
together. The padding is outside the building, which the model learns is inert.
"""
from __future__ import annotations

import numpy as np

from firewatch.domain import MULTIPLIER_BY_CODE, Building, Material
from firewatch.engine.ca_engine import head_coverage
from firewatch.importers.pointcloud import ScanGrid

SHAPE = (64, 40)          # (nx, ny) after padding; divisible by 8 for the U-Net
CHANNELS = (
    "room",               # passable interior (incl. contents)
    "wall",               # structural walls
    "fuel",               # material multiplier / max, on room cells
    "coverage",           # union of sprinkler coverage disks
    "heads",              # head positions
    "ignition",           # ignition cell
    "distance",           # walking distance from the ignition through the interior
)
_MAX_MULT = float(MULTIPLIER_BY_CODE.max())
_FAR = 1.5                # "distance" value for unreachable / non-room cells


def fit(a: np.ndarray, fill=0) -> np.ndarray:
    """Pad with ``fill`` / crop a 2D array to ``SHAPE`` (anchored at [0, 0])."""
    out = np.full(SHAPE, fill, dtype=a.dtype)
    nx, ny = min(a.shape[0], SHAPE[0]), min(a.shape[1], SHAPE[1])
    out[:nx, :ny] = a[:nx, :ny]
    return out


def walking_distance(room: np.ndarray, start: tuple[int, int], scale: float = 100.0) -> np.ndarray:
    """8-neighbour step distance from ``start`` through ``room`` cells, / ``scale``.

    Unreachable and non-room cells get ``_FAR``. This is the hop count fire needs
    to reach a cell around walls — cheap to compute, hard for a small CNN to
    discover on its own.
    """
    dist = np.full(room.shape, np.inf)
    frontier = np.zeros_like(room)
    frontier[start] = True
    seen = frontier.copy()
    step = 0
    while frontier.any():
        dist[frontier] = step
        grown = frontier.copy()
        grown[1:, :] |= frontier[:-1, :]
        grown[:-1, :] |= frontier[1:, :]
        grown[:, 1:] |= frontier[:, :-1]
        grown[:, :-1] |= frontier[:, 1:]
        grown[1:, 1:] |= frontier[:-1, :-1]
        grown[:-1, :-1] |= frontier[1:, 1:]
        grown[1:, :-1] |= frontier[:-1, 1:]
        grown[:-1, 1:] |= frontier[1:, :-1]
        frontier = grown & room & ~seen
        seen |= frontier
        step += 1
    out = np.where(np.isfinite(dist), dist / scale, _FAR)
    return np.minimum(out, _FAR).astype(np.float32)


def coverage_mask(building: Building, heads, radius_cells: float, floor: int = 0) -> np.ndarray:
    """Union of the coverage of every head on ``floor`` (same rule as the engine)."""
    passable = ~building.floors[floor].wall
    cov = np.zeros(passable.shape, dtype=bool)
    for f, x, y in heads:
        if f == floor:
            xs, ys = head_coverage(passable, x, y, radius_cells)
            cov[xs, ys] = True
    return cov


def encode(building: Building, grid: ScanGrid, heads, ignition, radius_cells: float,
           distance: np.ndarray | None = None) -> np.ndarray:
    """Input tensor ``(len(CHANNELS), *SHAPE)`` float32 for one floor-0 scenario.

    ``distance`` may be passed in when many layouts share one ignition (it does
    not depend on the heads).
    """
    floor = building.floors[0]
    room = grid.rooms[0]
    walls = floor.wall & (floor.material == int(Material.CONCRETE))
    fuel = np.where(room, MULTIPLIER_BY_CODE[floor.material] / _MAX_MULT, 0.0)
    head_map = np.zeros(room.shape, dtype=bool)
    for f, x, y in heads:
        if f == 0:
            head_map[x, y] = True
    ign = np.zeros(room.shape, dtype=bool)
    ign[ignition[1], ignition[2]] = True
    if distance is None:
        distance = walking_distance(room, (ignition[1], ignition[2]))
    chans = [room, walls, fuel, coverage_mask(building, heads, radius_cells), head_map, ign]
    stack = [fit(c.astype(np.float32)) for c in chans]
    stack.append(fit(distance, fill=_FAR))
    return np.stack(stack)
