"""Synthetic LiDAR-like point clouds for demos and tests (numpy only).

Real scans are what ``pointcloud.points_to_building`` is for. These boxes let the
whole scan → CA → optimizer pipeline run without a scanner, and give tests a
ground truth to check against.
"""
from __future__ import annotations

import numpy as np

Box = tuple[float, float, float, float, float, float]  # x0, y0, z0, x1, y1, z1


def sample_boxes(
    boxes: list[Box], density: float = 50.0, noise: float = 0.02, seed: int = 0
) -> np.ndarray:
    """Sample points on the surfaces of axis-aligned boxes, plus Gaussian noise.

    Args:
        boxes: boxes as ``(x0, y0, z0, x1, y1, z1)`` in metres.
        density: points per square metre of surface.
        noise: standard deviation of the positional noise in metres.
        seed: RNG seed.
    """
    rng = np.random.default_rng(seed)
    chunks = []
    for x0, y0, z0, x1, y1, z1 in boxes:
        lo, hi = np.array([x0, y0, z0]), np.array([x1, y1, z1])
        size = hi - lo
        for axis in range(3):                 # the two faces normal to ``axis``
            u, v = [a for a in range(3) if a != axis]
            n = int(round(density * size[u] * size[v]))
            if n == 0:
                continue
            for side in (lo[axis], hi[axis]):
                pts = lo + rng.random((n, 3)) * size
                pts[:, axis] = side
                chunks.append(pts)
    pts = np.concatenate(chunks)
    return pts + rng.normal(0.0, noise, pts.shape)


def _wall_x(x: float, y0: float, y1: float, doors=(), t=0.25, h=4.0, lintel=2.1) -> list[Box]:
    """Wall along y at x, with door openings ``(ya, yb)`` and lintels above them."""
    out, start = [], y0
    for ya, yb in sorted(doors):
        out.append((x, start, 0.0, x + t, ya, h))
        out.append((x, ya, lintel, x + t, yb, h))
        start = yb
    out.append((x, start, 0.0, x + t, y1, h))
    return out


def _wall_y(y: float, x0: float, x1: float, doors=(), t=0.25, h=4.0, lintel=2.1) -> list[Box]:
    """Wall along x at y, with door openings ``(xa, xb)`` and lintels above them."""
    out, start = [], x0
    for xa, xb in sorted(doors):
        out.append((start, y, 0.0, xa, y + t, h))
        out.append((xa, y, lintel, xb, y + t, h))
        start = xb
    out.append((start, y, 0.0, x1, y + t, h))
    return out


def demo_factory_boxes() -> list[Box]:
    """A 30 m × 16 m single-storey workshop of the kind found in local industrial parks.

    * West: two offices (x 0–8) with 1.5 m doors to each other and to the hall.
    * Centre: production hall (x 8–19) with 1 m-high machines (below the cut
      slice, so they stay open floor).
    * East: storage (x 19–30) behind a partition with a 6 m-wide opening; four
      2.5 m-high rack rows of stored goods (tall contents → PAPER fuel).
    * Ceiling at 4 m.
    """
    w, d, h = 30.0, 16.0, 4.0
    boxes: list[Box] = [
        (0, 0, -0.2, w, d, 0.0),          # floor slab
        (0, 0, h, w, d, h + 0.2),         # roof slab
        (0, 0, 0, w, 0.25, h), (0, d - 0.25, 0, w, d, h),     # south / north
        (0, 0, 0, 0.25, d, h), (w - 0.25, 0, 0, w, d, h),     # west / east
    ]
    boxes += _wall_x(8.0, 0.25, d - 0.25, doors=[(3.0, 4.5), (11.0, 12.5)])
    boxes += _wall_y(8.0, 0.25, 8.0, doors=[(3.0, 4.5)])
    boxes += _wall_x(19.0, 0.25, 10.0)                        # partition, open y 10–16
    for ya in (1.5, 5.0, 8.5, 12.0):                           # rack rows, 2.5 m high
        boxes.append((21.0, ya, 0.0, 29.0, ya + 1.0, 2.5))
    for xa, ya in ((10, 2), (14, 2), (10, 6), (14, 6)):        # machines, 1 m high
        boxes.append((xa, ya, 0.0, xa + 2.0, ya + 2.0, 1.0))
    for xa, ya in ((1.5, 1.5), (4.5, 1.5), (1.5, 10.5), (4.5, 10.5)):  # desks
        boxes.append((xa, ya, 0.0, xa + 1.6, ya + 0.8, 0.75))
    return boxes


def random_factory_boxes(rng: np.random.Generator, w: float = 30.0, d: float = 16.0,
                         h: float = 4.0) -> list[Box]:
    """A random single-storey workshop on a fixed ``w`` × ``d`` footprint.

    Same vocabulary as ``demo_factory_boxes`` (offices, partitions with doors,
    rack rows, low machines) but with random positions, sizes and door
    placements. Used to train AI surrogates on many layouts the demo building
    is *not* one of.
    """
    def door(lo: float, hi: float) -> tuple[float, float]:
        width = rng.uniform(1.2, 2.5)
        start = rng.uniform(lo + 0.5, max(lo + 0.6, hi - width - 0.5))
        return (start, start + width)

    boxes: list[Box] = [
        (0, 0, -0.2, w, d, 0.0), (0, 0, h, w, d, h + 0.2),
        (0, 0, 0, w, 0.25, h), (0, d - 0.25, 0, w, d, h),
        (0, 0, 0, 0.25, d, h), (w - 0.25, 0, 0, w, d, h),
    ]
    # Office block on the west side (sometimes absent), split into 1-3 rooms.
    office = rng.uniform(5.0, 10.0) if rng.random() < 0.85 else 0.0
    if office:
        boxes += _wall_x(office, 0.25, d - 0.25,
                         doors=[door(0.25, d / 2), door(d / 2, d - 0.25)][: rng.integers(1, 3)])
        cuts = sorted(rng.uniform(3.0, d - 3.0, size=rng.integers(0, 3)))
        for y in cuts:
            boxes += _wall_y(float(y), 0.25, office, doors=[door(0.25, office)])
    # One or two hall partitions with a door or a wide opening.
    x = office + 0.25
    for _ in range(rng.integers(1, 3)):
        x = rng.uniform(x + 5.0, x + 12.0)
        if x > w - 5.0:
            break
        if rng.random() < 0.5:
            boxes += _wall_x(float(x), 0.25, d - 0.25, doors=[door(0.25, d - 0.25)])
        else:                                   # partial wall: wide opening at one end
            gap = rng.uniform(3.0, 7.0)
            y0, y1 = (0.25, d - 0.25 - gap) if rng.random() < 0.5 else (0.25 + gap, d - 0.25)
            boxes += _wall_x(float(x), y0, y1)
    # Rack rows (tall contents) and machines (low) in the hall.
    for _ in range(rng.integers(0, 6)):
        rx = rng.uniform(office + 1.0, w - 4.0)
        ry = rng.uniform(1.0, d - 2.0)
        length = rng.uniform(3.0, min(10.0, w - 1.0 - rx))
        if rng.random() < 0.5:
            boxes.append((rx, ry, 0.0, rx + length, ry + 1.0, rng.uniform(2.0, 3.0)))
        else:
            boxes.append((rx, ry, 0.0, rx + 1.0, min(d - 0.5, ry + length / 2), rng.uniform(2.0, 3.0)))
    for _ in range(rng.integers(0, 6)):
        mx, my = rng.uniform(office + 1.0, w - 3.0), rng.uniform(1.0, d - 3.0)
        boxes.append((mx, my, 0.0, mx + rng.uniform(1.0, 2.5), my + rng.uniform(1.0, 2.5), 1.0))
    return boxes


def demo_factory_scan(density: float = 50.0, noise: float = 0.02, seed: int = 0) -> np.ndarray:
    """Point cloud of ``demo_factory_boxes`` (single storey, floor at z = 0)."""
    return sample_boxes(demo_factory_boxes(), density=density, noise=noise, seed=seed)
