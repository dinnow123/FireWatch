"""Sprinkler placement from a 3D scan: ``python -m firewatch.optimize``.

Examples::

    # Built-in synthetic workshop scan (no scanner needed)
    python -m firewatch.optimize --demo --budget 8

    # Your own scan (PLY / XYZ / CSV / NPY, metres); storey floors at 0 m and 3.5 m
    python -m firewatch.optimize --scan it_building.ply --floors 0,3.5 --budget 10

    # Phone scan apps often export with y as the vertical axis
    python -m firewatch.optimize --scan room.ply --up y --budget 6

Writes a PNG report and a CSV of head positions (scan coordinates, metres).
"""
from __future__ import annotations

import argparse
import csv
import time
from pathlib import Path

import numpy as np

from firewatch.domain import SimParameters
from firewatch.importers.pointcloud import load_points, points_to_building
from firewatch.importers.synthetic_scan import demo_factory_scan
from firewatch.optimize.report import render_report
from firewatch.optimize.sprinkler import (
    Scenarios,
    candidate_heads,
    optimize_sprinklers,
    sample_ignitions,
    score_layout,
)


def _args(argv=None):
    p = argparse.ArgumentParser(prog="python -m firewatch.optimize", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--scan", help="point cloud file (.ply/.xyz/.txt/.csv/.npy), metres, z up")
    src.add_argument("--demo", action="store_true", help="use the built-in synthetic workshop scan")
    p.add_argument("--floors", help="storey floor heights in metres, e.g. 0,3.5 (default: estimate)")
    p.add_argument("--up", choices=("z", "y"), default="z",
                   help="vertical axis of the scan file (many phone apps export y-up)")
    p.add_argument("--cell", type=float, default=0.5, help="CA cell size in metres (default 0.5)")
    p.add_argument("--budget", type=int, default=8, help="number of sprinkler heads to place")
    p.add_argument("--radius", type=float, default=2.3,
                   help="head coverage radius in metres (NFTC 103: 2.3 fire-resistant, 2.1 otherwise)")
    p.add_argument("--ignitions", type=int, default=12, help="ignition scenarios to optimize on")
    p.add_argument("--holdout", type=int, default=24, help="unseen ignition scenarios to validate on")
    p.add_argument("--runs", type=int, default=3, help="stochastic runs per ignition")
    p.add_argument("--ticks", type=int, default=200, help="horizon in ticks (response window)")
    p.add_argument("--prescreen", type=int, default=10, help="candidates simulated per step")
    p.add_argument("--workers", type=int, default=None, help="worker processes (default: up to 4)")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--out", default="sprinkler_report.png", help="report PNG path")
    p.add_argument("--ai", nargs="?", const="default", metavar="MODEL",
                   help="search with the AI surrogate (single storey, 0.5 m cells, needs torch); "
                        "the result is still validated with the simulation")
    return p.parse_args(argv)


def _ai_search(a, building, grid, train, params, off):
    """Greedy search scored by the surrogate; maps and scores re-computed with the CA."""
    from firewatch.ai.surrogate import DEFAULT_MODEL, Surrogate, optimize_with_surrogate
    from firewatch.optimize.sprinkler import OptimizationResult, uniform_layout

    surr = Surrogate(DEFAULT_MODEL if a.ai == "default" else a.ai)
    if building.num_floors != 1 or abs(surr.meta["cell"] - a.cell) > 1e-9 or abs(a.radius - 2.3) > 1e-9:
        raise SystemExit(f"--ai needs a single-storey scan, --cell {surr.meta['cell']} and --radius 2.3 "
                         "(what the model was trained on)")
    heads, curve = optimize_with_surrogate(surr, building, grid, a.budget, train.ignitions,
                                           progress=lambda m: print("  " + m))
    cands = candidate_heads(building)
    uniform_curve = list(surr.expected_burned(
        building, grid, [uniform_layout(building, k, cands) for k in range(1, a.budget + 1)],
        train.ignitions))
    return OptimizationResult(
        optimized=score_layout(building, heads, train, params, keep_maps=True),
        uniform=score_layout(building, uniform_layout(building, a.budget, cands), train, params,
                             keep_maps=True),
        no_sprinklers=score_layout(building, [], train, off, keep_maps=True),
        greedy_curve=curve, uniform_curve=uniform_curve, candidates=cands,
    )


def main(argv=None) -> int:
    a = _args(argv)
    t0 = time.perf_counter()
    points = demo_factory_scan() if a.demo else load_points(a.scan)
    if a.up == "y":                       # y-up (x, y, z) -> z-up (x, -z, y), right-handed
        points = np.stack([points[:, 0], -points[:, 2], points[:, 1]], axis=1)
    floors = [float(v) for v in a.floors.split(",")] if a.floors else ([0.0] if a.demo else None)
    building, grid = points_to_building(points, floor_z=floors, cell_size=a.cell)
    area = a.cell ** 2
    rooms = sum(int(r.sum()) for r in grid.rooms)
    print(f"스캔 점 {len(points):,}개 → 층 {building.num_floors}개 "
          f"(바닥 높이 {', '.join(f'{z:.2f}' for z in grid.floor_z)} m), "
          f"격자 {building.get_floor(0).nx}×{building.get_floor(0).ny} ({a.cell} m), "
          f"실내 {rooms * area:.0f} m², 계단 연결 {len(building.get_connections())}칸")

    params = SimParameters(shutter_active=False, sprinkler_radius=a.radius / a.cell)
    off = SimParameters(**{**params.__dict__, "sprinkler_active": False})
    train = Scenarios(sample_ignitions(building, a.ignitions, seed=a.seed), n_runs=a.runs,
                      ticks=a.ticks, base_seed=a.seed * 100_000)
    hold = Scenarios(sample_ignitions(building, a.holdout, seed=a.seed + 7_777),
                     n_runs=a.runs, ticks=a.ticks, base_seed=a.seed * 100_000 + 50_000)
    print(f"후보 위치 {len(candidate_heads(building))}곳, 학습 시나리오 {a.ignitions}×{a.runs}, "
          f"검증 시나리오 {a.holdout}×{a.runs}")

    t_search = time.perf_counter()
    if a.ai:
        result = _ai_search(a, building, grid, train, params, off)
    else:
        result = optimize_sprinklers(building, a.budget, train, params, prescreen=a.prescreen,
                                     workers=a.workers, progress=lambda m: print("  " + m))
    print(f"  탐색 {'(AI) ' if a.ai else ''}{time.perf_counter() - t_search:.0f}초")
    holdout = {
        "none": score_layout(building, [], hold, off).expected_burned * area,
        "uniform": score_layout(building, result.uniform.heads, hold, params).expected_burned * area,
        "optimized": score_layout(building, result.optimized.heads, hold, params).expected_burned * area,
    }

    out = Path(a.out)
    render_report(str(out), building, grid, result, holdout, a.radius, ai_curves=bool(a.ai))
    with open(out.with_suffix(".csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["head", "floor", "x_m", "y_m"])
        for i, (f, x, y) in enumerate(result.optimized.heads, 1):
            wx, wy = grid.to_world(x, y)
            w.writerow([i, building.get_floor(f).floor_id, f"{wx:.2f}", f"{wy:.2f}"])

    cut = 1 - holdout["optimized"] / holdout["uniform"] if holdout["uniform"] else 0.0
    print(f"\n[검증: 처음 보는 화재 {a.holdout}곳] 예상 피해 면적")
    print(f"  설비 없음   {holdout['none']:7.1f} m²")
    print(f"  균등 배치   {holdout['uniform']:7.1f} m²  ({a.budget}개)")
    print(f"  최적 배치   {holdout['optimized']:7.1f} m²  ({a.budget}개, 균등 대비 -{cut:.0%})")
    print(f"\n리포트 {out}  /  헤드 좌표 {out.with_suffix('.csv')}  ({time.perf_counter() - t0:.0f}초)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
