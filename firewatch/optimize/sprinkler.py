"""Sprinkler placement: where should K heads go to minimise expected fire damage?

The objective is the **expected burned area**. It is averaged over a fixed set
of ignition scenarios (fire can start anywhere) and several stochastic CA runs
each, all within a fixed horizon of ticks: the response window before
firefighters arrive. Every layout is scored on the *same* scenarios and seeds
(common random numbers), so differences between layouts are not noise from
different dice rolls.

Search is greedy with a risk pre-screen:

1. Run the scenarios with no sprinklers and record how often each cell burns
   (the **risk map**).
2. Each step, rank candidate head positions by the risk they would newly cover.
3. Simulate the top ``prescreen`` of them, and add the one that lowers expected
   damage most.

The baseline for comparison is a **uniform** layout with the same number of
heads: an even, code-style spread (k-means centres of the floor area, i.e. the
layout that minimises the distance from any point to its nearest head). It is
deliberately a strong baseline: the optimizer must win by knowing *where fire
goes*, not by beating a careless layout.

Like the rest of the engine, results are *relative*: they compare layouts under
one consistent model, not absolute fire-engineering predictions. This is not a
substitute for code-compliant sprinkler design (NFTC 103). It suits deciding
where a limited retrofit budget does the most good, and checking a design for
weak spots.
"""
from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field

import numpy as np

from firewatch.domain import Building, CellState, Floor, SimParameters
from firewatch.engine.ca_engine import CAEngine, head_coverage

Head = tuple[int, int, int]  # (floor, x, y)


@dataclass
class Scenarios:
    """The fixed set of fires every layout is scored against."""

    ignitions: list[Head]
    n_runs: int = 3
    ticks: int = 200
    base_seed: int = 0

    def seed(self, ignition_idx: int, run: int) -> int:
        return self.base_seed + 1000 * ignition_idx + run


@dataclass
class LayoutScore:
    heads: list[Head]
    expected_burned: float          # cells
    burn_frequency: list[np.ndarray] = field(default_factory=list)  # per floor, in [0, 1]


@dataclass
class OptimizationResult:
    optimized: LayoutScore
    uniform: LayoutScore
    no_sprinklers: LayoutScore
    greedy_curve: list[float]       # expected burned cells after 1..K optimized heads
    uniform_curve: list[float]      # expected burned cells for uniform layouts of 1..K heads
    candidates: list[Head]


# ----------------------------------------------------------------- helpers
def passable_cells(building: Building) -> list[Head]:
    """All non-BLOCKED cells (rooms, corridors, contents) as ``(floor, x, y)``."""
    out = []
    for f, floor in enumerate(building.floors):
        out += [(f, int(x), int(y)) for x, y in zip(*np.nonzero(~floor.wall))]
    return out


def sample_ignitions(building: Building, n: int, seed: int = 0) -> list[Head]:
    """``n`` distinct ignition cells drawn uniformly over the passable floor area."""
    cells = passable_cells(building)
    rng = np.random.default_rng(seed)
    idx = rng.choice(len(cells), size=min(n, len(cells)), replace=False)
    return [cells[i] for i in sorted(idx)]


def candidate_heads(building: Building, step: int = 2) -> list[Head]:
    """Passable cells on a regular lattice (every ``step`` cells) as head candidates."""
    return [(f, x, y) for f, x, y in passable_cells(building) if x % step == 0 and y % step == 0]


def with_layout(building: Building, heads: list[Head]) -> Building:
    """A copy of ``building`` whose sprinklers are exactly ``heads`` (others removed).

    Static arrays other than ``sprinkler`` are shared, not copied: the engine
    never mutates them.
    """
    out = Building(building.id, building.name)
    for f, src in enumerate(building.floors):
        floor = Floor(src.floor_id, src.nx, src.ny)
        floor.material, floor.wall, floor.shutter = src.material, src.wall, src.shutter
        floor.sprinkler = np.zeros_like(src.sprinkler)
        out.add_floor(floor)
    for f, x, y in heads:
        out.floors[f].sprinkler[x, y] = True
    out.connections = building.connections
    return out


def _kmeans_centres(xy: np.ndarray, k: int, iters: int = 50) -> np.ndarray:
    """Lloyd's k-means on 2D points with a deterministic farthest-point start."""
    centres = [xy[int(np.argmin(((xy - xy.mean(axis=0)) ** 2).sum(axis=1)))]]
    dist = ((xy - centres[0]) ** 2).sum(axis=1)
    while len(centres) < k:
        centres.append(xy[int(np.argmax(dist))])
        dist = np.minimum(dist, ((xy - centres[-1]) ** 2).sum(axis=1))
    c = np.array(centres, dtype=np.float64)
    for _ in range(iters):
        label = np.argmin(((xy[:, None, :] - c[None, :, :]) ** 2).sum(axis=2), axis=1)
        new = np.array([xy[label == j].mean(axis=0) if (label == j).any() else c[j]
                        for j in range(k)])
        if np.allclose(new, c):
            break
        c = new
    return c


def uniform_layout(building: Building, k: int, candidates: list[Head] | None = None) -> list[Head]:
    """``k`` heads spread evenly over the floor area — the fair, risk-blind baseline.

    Heads go to the k-means centres of the passable floor area, snapped to the
    nearest free candidate. That minimises the average distance from any point
    of the floor to its nearest head, the even coverage a code-style grid aims
    for. Heads are shared between floors in proportion to their floor area.
    """
    cands = candidates or candidate_heads(building)
    if k <= 0 or not cands:
        return []
    floors = sorted({c[0] for c in cands})
    sizes = {f: int((~building.floors[f].wall).sum()) for f in floors}
    total = sum(sizes.values())
    shares = {f: int(k * sizes[f] / total) for f in floors}
    for f in sorted(floors, key=lambda f: -(k * sizes[f] / total - shares[f])):
        if sum(shares.values()) >= k:
            break
        shares[f] += 1
    chosen: list[Head] = []
    for f in floors:
        if shares[f] == 0:
            continue
        xy = np.argwhere(~building.floors[f].wall).astype(np.float64)
        pool = [c for c in cands if c[0] == f]
        pool_xy = np.array([c[1:] for c in pool], dtype=np.float64)
        for cx, cy in _kmeans_centres(xy, min(shares[f], len(pool))):
            d = ((pool_xy - (cx, cy)) ** 2).sum(axis=1)
            for i in np.argsort(d):
                if pool[i] not in chosen:
                    chosen.append(pool[i])
                    break
    return chosen


# ----------------------------------------------------------------- scoring
def score_layout(
    building: Building, heads: list[Head], scenarios: Scenarios, params: SimParameters,
    keep_maps: bool = False,
) -> LayoutScore:
    """Expected burned cells of ``heads`` over ``scenarios`` (and optional burn maps)."""
    layout = with_layout(building, heads)
    total = 0.0
    freq = [np.zeros(fl.get_grid_size()) for fl in building.floors] if keep_maps else []
    for i, ign in enumerate(scenarios.ignitions):
        layout.ignition_points = [ign]
        for r in range(scenarios.n_runs):
            engine = CAEngine(layout, params, scenarios.seed(i, r))
            for _ in range(scenarios.ticks):
                engine.step()
            for f in range(layout.num_floors):
                burned = engine.get_fire_map(f)
                total += burned.sum()
                if keep_maps:
                    freq[f] += burned
    n = len(scenarios.ignitions) * scenarios.n_runs
    return LayoutScore(list(heads), total / n, [m / n for m in freq])


# Worker-process state so each task ships only a head list, not the building.
_W: dict = {}


def _init_worker(building, scenarios, params):
    _W.update(building=building, scenarios=scenarios, params=params)


def _score_heads(heads):
    return score_layout(_W["building"], heads, _W["scenarios"], _W["params"]).expected_burned


class _Scorer:
    """Scores many layouts, in parallel worker processes when ``workers > 1``."""

    def __init__(self, building, scenarios, params, workers):
        self.workers = workers
        self.pool = None
        if workers > 1:
            self.pool = ProcessPoolExecutor(
                max_workers=workers, initializer=_init_worker,
                initargs=(building, scenarios, params),
            )
        else:
            _init_worker(building, scenarios, params)

    def __call__(self, layouts: list[list[Head]]) -> list[float]:
        if self.pool is None:
            return [_score_heads(h) for h in layouts]
        return list(self.pool.map(_score_heads, layouts))

    def close(self):
        if self.pool is not None:
            self.pool.shutdown()


# ----------------------------------------------------------------- search
def optimize_sprinklers(
    building: Building,
    budget: int,
    scenarios: Scenarios,
    params: SimParameters | None = None,
    candidates: list[Head] | None = None,
    prescreen: int = 10,
    workers: int | None = None,
    progress=None,
) -> OptimizationResult:
    """Greedy, simulation-scored placement of ``budget`` heads.

    Args:
        building: the building, with any existing sprinklers ignored.
        budget: number of heads to place.
        scenarios: fires to score against (see ``sample_ignitions``).
        params: simulation parameters; ``sprinkler_radius`` must be in cells of
            this building's grid. Defaults to ``SimParameters(shutter_active=False)``.
        candidates: allowed head positions (default: ``candidate_heads``).
        prescreen: how many risk-ranked candidates to simulate per step.
        workers: worker processes (default: up to 4 CPUs; 1 = in-process).
        progress: optional ``callable(str)`` for status lines.
    """
    params = params or SimParameters(shutter_active=False)
    on = SimParameters(**{**params.__dict__, "sprinkler_active": True})
    off = SimParameters(**{**params.__dict__, "sprinkler_active": False})
    cands = candidates or candidate_heads(building)
    workers = workers or min(4, os.cpu_count() or 1)
    say = progress or (lambda _msg: None)

    say("risk map (no sprinklers)...")
    base = score_layout(building, [], scenarios, off, keep_maps=True)
    risk = base.burn_frequency
    passable = [~fl.wall for fl in building.floors]
    cover = {c: head_coverage(passable[c[0]], c[1], c[2], on.sprinkler_radius) for c in cands}

    scorer = _Scorer(building, scenarios, on, workers)
    try:
        chosen: list[Head] = []
        covered = [np.zeros_like(m, dtype=bool) for m in risk]
        curve: list[float] = []
        for k in range(budget):
            gain = []
            for c in cands:
                if c in chosen:
                    gain.append(-1.0)
                    continue
                xs, ys = cover[c]
                f = c[0]
                gain.append(float((risk[f][xs, ys] * ~covered[f][xs, ys]).sum()))
            top = [cands[i] for i in np.argsort(gain)[::-1][:prescreen] if gain[i] >= 0]
            scores = scorer([chosen + [c] for c in top])
            best = int(np.argmin(scores))
            chosen.append(top[best])
            f, xs_ys = top[best][0], cover[top[best]]
            covered[f][xs_ys] = True
            curve.append(scores[best])
            say(f"head {k + 1}/{budget} at {top[best]} -> expected burned {scores[best]:.1f} cells")

        say("uniform baselines...")
        uniform_curve = scorer([uniform_layout(building, k, cands) for k in range(1, budget + 1)])
    finally:
        scorer.close()

    optimized = score_layout(building, chosen, scenarios, on, keep_maps=True)
    uniform = score_layout(building, uniform_layout(building, budget, cands), scenarios, on,
                           keep_maps=True)
    return OptimizationResult(optimized, uniform, base, curve, uniform_curve, cands)
