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


def demo_factory_scan(density: float = 50.0, noise: float = 0.02, seed: int = 0) -> np.ndarray:
    """Point cloud of ``demo_factory_boxes`` (single storey, floor at z = 0)."""
    return sample_boxes(demo_factory_boxes(), density=density, noise=noise, seed=seed)
