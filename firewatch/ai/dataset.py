"""Generate (input, target) pairs by running the CA ensemble on random workshops.

Each sample is a fresh random building (``random_factory_boxes``) scanned to a
point cloud and imported, a random sprinkler layout and a random ignition. The
target is the per-cell burn frequency over ``n_runs`` CA runs of ``ticks``
ticks — exactly what ``optimize.sprinkler.score_layout`` averages. numpy only.

    python -m firewatch.ai.dataset --samples 4000 --out data/train.npz
"""
from __future__ import annotations

import argparse
import os
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from firewatch.ai.features import SHAPE, encode, fit
from firewatch.domain import SimParameters
from firewatch.engine.ca_engine import CAEngine
from firewatch.importers.pointcloud import points_to_building
from firewatch.importers.synthetic_scan import random_factory_boxes, sample_boxes
from firewatch.optimize.sprinkler import candidate_heads, uniform_layout, with_layout

CELL = 0.5
RADIUS_CELLS = 2.3 / CELL
TICKS = 200
N_RUNS = 8


def random_layout(building, rng: np.random.Generator, max_heads: int = 14):
    """Random head layouts of the kinds the optimizer explores."""
    cands = candidate_heads(building)
    k = int(rng.integers(0, max_heads + 1))
    if k == 0:
        return []
    style = rng.random()
    if style < 0.25:
        return uniform_layout(building, k, cands)
    if style < 0.6:                                   # clustered around a hotspot
        c = cands[int(rng.integers(len(cands)))]
        d = np.array([(x - c[1]) ** 2 + (y - c[2]) ** 2 for _, x, y in cands], dtype=float)
        pool = np.argsort(d)[: max(k * 6, 12)]
        return [cands[i] for i in rng.choice(pool, size=min(k, len(pool)), replace=False)]
    return [cands[i] for i in rng.choice(len(cands), size=min(k, len(cands)), replace=False)]


def make_sample(seed: int, n_runs: int = N_RUNS, ticks: int = TICKS):
    for attempt in range(20):
        # A sparse sample can leave a gap in an outer wall; the flood fill then
        # marks the whole interior as outside. Such scans are redrawn.
        rng = np.random.default_rng([seed, attempt])
        pts = sample_boxes(random_factory_boxes(rng), density=50, seed=seed * 31 + attempt)
        building, grid = points_to_building(pts, [0.0], cell_size=CELL)
        if grid.rooms[0].sum() >= 500:
            break
    else:
        raise RuntimeError(f"no valid building for seed {seed}")
    heads = random_layout(building, rng)
    rooms = np.argwhere(grid.rooms[0])
    ix, iy = rooms[int(rng.integers(len(rooms)))]
    ignition = (0, int(ix), int(iy))
    params = SimParameters(shutter_active=False, sprinkler_radius=RADIUS_CELLS)
    layout = with_layout(building, heads)
    layout.ignition_points = [ignition]
    freq = np.zeros(building.get_floor(0).get_grid_size())
    for r in range(n_runs):
        engine = CAEngine(layout, params, seed * 1000 + r)
        for _ in range(ticks):
            engine.step()
        freq += engine.get_fire_map(0)
    x = encode(building, grid, heads, ignition, RADIUS_CELLS)
    y = fit((freq / n_runs).astype(np.float32))
    return x.astype(np.float16), y.astype(np.float16)


def generate(n: int, seed0: int = 0, workers: int | None = None, progress=print):
    workers = workers or min(4, os.cpu_count() or 1)
    xs, ys = [], []
    t0 = time.perf_counter()
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for i, (x, y) in enumerate(pool.map(make_sample, range(seed0, seed0 + n), chunksize=8)):
            xs.append(x)
            ys.append(y)
            if progress and (i + 1) % 500 == 0:
                progress(f"  {i + 1}/{n} samples ({time.perf_counter() - t0:.0f}s)")
    return np.stack(xs), np.stack(ys)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m firewatch.ai.dataset")
    p.add_argument("--samples", type=int, default=4000)
    p.add_argument("--seed", type=int, default=0, help="first building seed")
    p.add_argument("--workers", type=int, default=None)
    p.add_argument("--out", required=True)
    a = p.parse_args(argv)
    x, y = generate(a.samples, a.seed, a.workers)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    np.savez_compressed(a.out, x=x, y=y, shape=np.array(SHAPE))
    print(f"saved {a.out}: x{tuple(x.shape)} y{tuple(y.shape)}")


if __name__ == "__main__":
    main()
