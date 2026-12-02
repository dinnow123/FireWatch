"""AI vs simulation on the demo workshop, a building the AI never trained on.

Measures three things and renders them on one page:

1. **Accuracy.** AI-predicted burn-probability maps vs CA ensembles of 32 runs
   on random layouts and ignitions.
2. **Speed.** Time to score one (layout, ignition) pair.
3. **Placement.** Greedy search scored by the AI vs scored by the CA. Both
   final layouts are validated with the CA on fires neither search saw.

    python -m firewatch.ai.compare --budget 8 --out ai_vs_ca.png
"""
from __future__ import annotations

import argparse
import time

import numpy as np

from firewatch.ai.dataset import random_layout
from firewatch.ai.features import encode
from firewatch.ai.surrogate import DEFAULT_MODEL, Surrogate, optimize_with_surrogate
from firewatch.domain import Material, SimParameters
from firewatch.importers.pointcloud import points_to_building
from firewatch.importers.synthetic_scan import demo_factory_scan
from firewatch.optimize.sprinkler import Scenarios, optimize_sprinklers, sample_ignitions, score_layout

_T = {
    "en": dict(ca="Simulation (CA, 32 runs)", ai="AI prediction", diff="|AI - simulation|",
               none="no sprinklers", u="uniform", co="optimized\n(simulation)",
               ao="optimized\n(AI)", hold="Validation on unseen fires ({k} heads)",
               area="expected burned area (m$^2$)", speed="Time to score one scenario",
               sec="time per scenario (log scale)", sim="simulation\n(3 runs)", aim="AI",
               title="FireWatch AI surrogate vs simulation — unseen building",
               prob="burn probability"),
    "ko": dict(ca="시뮬레이션 정답 (CA 32회)", ai="AI 예측", diff="|AI - 시뮬레이션|",
               none="설비 없음", u="균등 배치", co="최적 배치\n(시뮬레이션 탐색)",
               ao="최적 배치\n(AI 탐색)", hold="처음 보는 화재로 검증 (헤드 {k}개)",
               area="예상 피해 면적 (m$^2$)", speed="시나리오 1건 평가 시간",
               sec="1건 평가 시간 (로그 눈금)", sim="시뮬레이션\n(3회)", aim="AI",
               title="FireWatch AI 대리모델 vs 시뮬레이션 — 학습에 없던 건물",
               prob="연소 확률"),
}


def _accuracy(surr, building, grid, params, n=12, runs=32, seed=3):
    rng = np.random.default_rng(seed)
    rooms = np.argwhere(grid.rooms[0])
    nx, ny = building.floors[0].get_grid_size()
    maes, area_err, example = [], [], None
    for i in range(n):
        heads = random_layout(building, rng)
        ign = (0, *map(int, rooms[int(rng.integers(len(rooms)))]))
        ca = score_layout(building, heads, Scenarios([ign], n_runs=runs, ticks=200, base_seed=900 + i),
                          params, keep_maps=True).burn_frequency[0]
        ai = surr.predict(encode(building, grid, heads, ign, surr.radius_cells)[None])[0][:nx, :ny]
        room = grid.rooms[0]
        maes.append(np.abs(ai - ca)[room].mean())
        area_err.append(abs(ai[room].sum() - ca[room].sum()) / room.sum())
        if example is None and 3 <= len(heads) and 0.2 < ca[room].mean() < 0.8:
            example = (heads, ign, ca, ai)
    return float(np.mean(maes)), float(np.mean(area_err)), example


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m firewatch.ai.compare")
    p.add_argument("--model", default=str(DEFAULT_MODEL))
    p.add_argument("--budget", type=int, default=8)
    p.add_argument("--out", default="ai_vs_ca.png")
    p.add_argument("--seed", type=int, default=1)
    a = p.parse_args(argv)

    surr = Surrogate(a.model)
    building, grid = points_to_building(demo_factory_scan(), [0.0])
    area = grid.cell_size ** 2
    params = SimParameters(shutter_active=False, sprinkler_radius=surr.radius_cells)
    off = SimParameters(**{**params.__dict__, "sprinkler_active": False})
    train = Scenarios(sample_ignitions(building, 12, seed=a.seed), n_runs=3, ticks=200,
                      base_seed=a.seed * 100_000)
    hold = Scenarios(sample_ignitions(building, 24, seed=a.seed + 7_777), n_runs=3, ticks=200,
                     base_seed=a.seed * 100_000 + 50_000)

    print("1) 정확도: AI 예측 vs 시뮬레이션(32회), 학습에 없던 데모 공장 ...")
    mae, area_err, example = _accuracy(surr, building, grid, params)
    print(f"   칸별 평균 오차 {mae:.3f},  피해 면적 오차 {area_err:.1%} (실내 면적 대비)")

    print("2) 속도 ...")
    ign = train.ignitions[0]
    t = time.perf_counter()
    score_layout(building, [], Scenarios([ign], n_runs=3, ticks=200), params)
    t_ca = time.perf_counter() - t
    x = np.stack([encode(building, grid, [], ig, surr.radius_cells) for ig in train.ignitions] * 20)
    surr.predict(x[:8])
    t = time.perf_counter()
    surr.predict(x)
    t_ai = (time.perf_counter() - t) / len(x)
    print(f"   시나리오 1건: 시뮬레이션 3회 {t_ca:.3f}s  vs  AI {t_ai * 1000:.1f}ms  "
          f"({t_ca / t_ai:.0f}배)")

    print(f"3) 배치 탐색 (헤드 {a.budget}개) ...")
    marks = {}
    t = time.perf_counter()
    ca_res = optimize_sprinklers(building, a.budget, train, params, prescreen=10, progress=lambda m:
                                 marks.setdefault("greedy_end", time.perf_counter())
                                 if m.startswith("uniform") else None)
    t_ca_search = marks["greedy_end"] - t
    t = time.perf_counter()
    ai_heads, _ = optimize_with_surrogate(surr, building, grid, a.budget, train.ignitions,
                                          prescreen=60)
    t_ai_search = time.perf_counter() - t
    hold_m2 = {
        "none": score_layout(building, [], hold, off).expected_burned * area,
        "u": score_layout(building, ca_res.uniform.heads, hold, params).expected_burned * area,
        "co": score_layout(building, ca_res.optimized.heads, hold, params).expected_burned * area,
        "ao": score_layout(building, ai_heads, hold, params).expected_burned * area,
    }
    print(f"   탐색 시간: 시뮬레이션 {t_ca_search:.0f}s (후보 10개/단계)  vs  "
          f"AI {t_ai_search:.0f}s (후보 60개/단계)")
    print("   처음 보는 화재 검증 (시뮬레이션으로 채점):")
    for k, label in (("none", "설비 없음"), ("u", "균등 배치"), ("co", "시뮬레이션 탐색"),
                     ("ao", "AI 탐색")):
        print(f"     {label:10s} {hold_m2[k]:7.1f} m²")

    _render(a.out, building, grid, surr, example, hold_m2, t_ca, t_ai, a.budget)
    print(f"\n그림 {a.out}")


def _render(path, building, grid, surr, example, hold_m2, t_ca, t_ai, k):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from firewatch.optimize.report import _pick_font
    from firewatch.viz.colormap import risk_colormap

    font = _pick_font()
    t = _T["ko" if font else "en"]
    if font:
        plt.rcParams["font.family"] = font
    plt.rcParams["axes.unicode_minus"] = False
    fig = plt.figure(figsize=(16, 8.6), facecolor="white")
    gs = fig.add_gridspec(2, 3, hspace=0.42, wspace=0.2)
    cs, (ox, oy) = grid.cell_size, grid.origin
    floor = building.floors[0]
    ext = [ox, ox + floor.nx * cs, oy, oy + floor.ny * cs]
    room = grid.rooms[0]
    walls = floor.wall & (floor.material == int(Material.CONCRETE))
    heads, ign, ca, ai = example
    cmap = risk_colormap()
    for col, (img, title, cm, vmax) in enumerate(((ca, t["ca"], cmap, 1), (ai, t["ai"], cmap, 1),
                                                  (np.abs(ai - ca), t["diff"], "Greys", 0.5))):
        ax = fig.add_subplot(gs[0, col])
        im = ax.imshow(np.ma.masked_where(~room, img).T, origin="lower", extent=ext, cmap=cm,
                       vmin=0, vmax=vmax, interpolation="nearest")
        ax.imshow(np.ma.masked_where(~walls, walls.astype(float)).T, origin="lower", extent=ext,
                  cmap="Greys", vmin=0, vmax=1.2, interpolation="nearest")
        for _, x, y in heads:
            ax.plot(*grid.to_world(x, y), "o", ms=5, mfc="#1f77ff", mec="white")
        ax.plot(*grid.to_world(ign[1], ign[2]), "*", ms=14, mfc="#ffdd00", mec="black")
        ax.set_title(title, fontsize=11)
        ax.set_aspect("equal")
        ax.set_xlim(ox + cs, ox + (floor.nx - 3) * cs)
        ax.set_ylim(oy + cs, oy + (floor.ny - 1) * cs)
        if col < 2:
            fig.colorbar(im, ax=ax, fraction=0.03, pad=0.02)

    ax = fig.add_subplot(gs[1, :2])
    keys = ["none", "u", "co", "ao"]
    vals = [hold_m2[k_] for k_ in keys]
    bars = ax.bar([t[k_] for k_ in keys], vals, color=["#e23030", "#8c8c8c", "#5b8def", "#1f77ff"])
    for bar, v in zip(bars, vals):
        ax.text(bar.get_x() + bar.get_width() / 2, v, f"{v:.0f}", ha="center", va="bottom")
    ax.set_title(t["hold"].format(k=k), fontsize=11)
    ax.set_ylabel(t["area"])
    ax.set_ylim(0, max(vals) * 1.15)
    ax.grid(axis="y", alpha=0.3)

    ax = fig.add_subplot(gs[1, 2])
    bars = ax.bar([t["sim"], t["aim"]], [t_ca, t_ai], color=["#8c8c8c", "#1f77ff"])
    ax.set_yscale("log")
    from matplotlib.ticker import FuncFormatter, NullFormatter
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v * 1000:g} ms"))
    ax.yaxis.set_minor_formatter(NullFormatter())
    for bar, v in zip(bars, [t_ca, t_ai]):
        ax.text(bar.get_x() + bar.get_width() / 2, v, f"{v * 1000:.1f} ms", ha="center", va="bottom")
    ax.text(0.97, 0.95, f"×{t_ca / t_ai:.0f}", transform=ax.transAxes, ha="right", va="top",
            fontsize=16, weight="bold", color="#1f4e9c")
    ax.set_title(t["speed"], fontsize=11)
    ax.set_ylabel(t["sec"])
    fig.suptitle(t["title"], fontsize=15, weight="bold", y=0.99)
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    main()
