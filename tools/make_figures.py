"""Explainer figures: 3D scan -> CA, fire progression (PNG + GIF), science checks.

    python tools/make_figures.py --out docs/figures

Uses the synthetic demo workshop, so it runs without a scanner. Labels are
Korean when a Hangul font is installed, English otherwise.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from firewatch.domain import Building, CellState, Floor, Material, SimParameters  # noqa: E402
from firewatch.engine.ca_engine import CAEngine  # noqa: E402
from firewatch.importers.pointcloud import points_to_building  # noqa: E402
from firewatch.importers.synthetic_scan import demo_factory_scan  # noqa: E402
from firewatch.optimize.report import _pick_font  # noqa: E402
from firewatch.optimize.sprinkler import with_layout  # noqa: E402

KO = {
    "f1": "① 3D 스캔 점군 → CA 격자 변환", "cloud": "3D 스캔 점군 (지붕 제외, 색 = 높이)",
    "vox": "변환된 CA 격자 (3D, 0.5 m 칸)", "cut": "1.5 m 단면: 벽 + 높은 적재물",
    "ceil": "3.4 m 단면 (천장 아래): 벽만 남음", "plan": "CA 격자 평면: 벽 / 실내 / 적재물(가연물)",
    "f2": "② 화재 진행 — 같은 발화점(사무실)·같은 난수, 스프링클러 배치만 다름",
    "none": "스프링클러 없음", "uni": "균등 배치 8개", "opt": "최적 배치 8개", "tick": "tick",
    "f3": "③ 과학적 점검 — 모델 거동 vs 화재공학 기준",
    "iso": "(a) 등방성: 열린 공간에서 원형 확산?", "iso_x": "m", "t2": "(b) 성장 형태: 면적 ∝ $t^2$ (설계화재)?",
    "t2_x": "tick", "t2_y": "연소 면적 (m$^2$)", "mat": "(c) 재질별 확산 순서",
    "mat_y": "연소 면적 (m$^2$, 30 tick)", "fit": "기울기",
    "legend": ["실내", "적재물", "벽", "연소 중", "전소", "스프링클러 작동 범위"],
}
EN = {
    "f1": "① 3D scan point cloud → CA grid", "cloud": "3D scan point cloud (roof hidden, colour = height)",
    "vox": "Resulting CA grid (3D view, 0.5 m cells)", "cut": "Slice at 1.5 m: walls + tall contents",
    "ceil": "Slice at 3.4 m (below ceiling): walls only", "plan": "CA grid plan: walls / interior / contents (fuel)",
    "f2": "② Fire progression — same ignition (office) and seed, only the sprinkler layout differs",
    "none": "No sprinklers", "uni": "Uniform 8 heads", "opt": "Optimized 8 heads", "tick": "tick",
    "f3": "③ Science checks — model behaviour vs fire-engineering references",
    "iso": "(a) Isotropy: circular spread in open space?", "iso_x": "m",
    "t2": "(b) Growth shape: area ∝ $t^2$ (design fire)?", "t2_x": "tick", "t2_y": "burning area (m$^2$)",
    "mat": "(c) Spread order by material", "mat_y": "burned area (m$^2$, 30 ticks)", "fit": "slope",
    "legend": ["interior", "contents", "wall", "burning", "burned", "sprinkler spray"],
}

C_OUT, C_WALL, C_ROOM, C_CONT = "#ffffff", "#3a3a3a", "#ece8df", "#cdb08a"
C_FIRE, C_BURNT, C_SPRAY = "#ff5a00", "#2b1a12", "#8fc4ff"


def _rgb(h):
    return np.array([int(h[i:i + 2], 16) for i in (1, 3, 5)]) / 255.0


def _setup():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    font = _pick_font()
    if font:
        plt.rcParams["font.family"] = font
    plt.rcParams["axes.unicode_minus"] = False
    return plt, (KO if font else EN)


def _plan_rgb(building, grid, engine=None):
    f = building.floors[0]
    img = np.ones((*f.wall.shape, 3))
    img[grid.rooms[0]] = _rgb(C_ROOM)
    img[grid.contents[0]] = _rgb(C_CONT)
    img[f.wall & (f.material == int(Material.CONCRETE))] = _rgb(C_WALL)
    if engine is not None:
        cov = engine._covered[0] & grid.rooms[0]
        img[cov] = 0.55 * img[cov] + 0.45 * _rgb(C_SPRAY)
        st = engine.states[0]
        img[st == int(CellState.BURNED)] = _rgb(C_BURNT)
        img[st == int(CellState.BURNING)] = _rgb(C_FIRE)
    return img.transpose(1, 0, 2)


def _extent(building, grid):
    f = building.floors[0]
    ox, oy = grid.origin
    return [ox, ox + f.nx * grid.cell_size, oy, oy + f.ny * grid.cell_size]


# ------------------------------------------------------------------ figure 1
def fig_environment(out, plt, t, pts, building, grid):
    fig = plt.figure(figsize=(17, 9.5), facecolor="white")
    gs = fig.add_gridspec(2, 3, height_ratios=[1.25, 1], hspace=0.12, wspace=0.08)
    rng = np.random.default_rng(0)
    show = pts[(pts[:, 2] > 0.05) & (pts[:, 2] < 3.95)]
    show = show[rng.choice(len(show), size=min(30000, len(show)), replace=False)]
    ax = fig.add_subplot(gs[0, :2], projection="3d")
    ax.scatter(show[:, 0], show[:, 1], show[:, 2], c=show[:, 2], cmap="viridis", s=0.4, alpha=0.6)
    ax.set_box_aspect((30, 16, 6))
    ax.set_zticks([0, 2, 4])
    ax.view_init(elev=32, azim=-60)
    ax.set_title(t["cloud"], fontsize=12)
    ax.set_xlabel("x (m)"), ax.set_ylabel("y (m)"), ax.set_zlabel("z (m)")

    f = building.floors[0]
    walls = f.wall & (f.material == int(Material.CONCRETE))
    inside = np.zeros_like(walls)
    rx, ry = np.nonzero(grid.rooms[0])
    inside[rx.min() - 2:rx.max() + 3, ry.min() - 2:ry.max() + 3] = True
    walls &= inside
    vox = np.zeros((*walls.shape, 8), dtype=bool)
    colors = np.empty(vox.shape, dtype=object)
    vox[walls, :] = True
    colors[walls, :] = "#6b6b6b"
    vox[grid.contents[0], :5] = True
    colors[grid.contents[0], :5] = C_CONT
    ax = fig.add_subplot(gs[0, 2], projection="3d")
    ax.voxels(vox, facecolors=colors, edgecolor="none", alpha=0.95)
    ax.set_box_aspect((f.nx, f.ny, 16))
    ax.view_init(elev=38, azim=-60)
    ax.set_axis_off()
    ax.set_title(t["vox"], fontsize=12)

    for col, (lo, hi, title) in enumerate(((1.3, 1.7, t["cut"]), (3.2, 3.6, t["ceil"]))):
        ax = fig.add_subplot(gs[1, col])
        band = pts[(pts[:, 2] >= lo) & (pts[:, 2] < hi)]
        ax.scatter(band[:, 0], band[:, 1], s=0.3, c="#1f4e9c")
        ax.set_aspect("equal"), ax.set_title(title, fontsize=12)
        ax.set_xlim(-0.5, 30.5), ax.set_ylim(-0.5, 16.5)
    ax = fig.add_subplot(gs[1, 2])
    ax.imshow(_plan_rgb(building, grid), origin="lower", extent=_extent(building, grid),
              interpolation="nearest")
    ax.set_xlim(-0.5, 30.5), ax.set_ylim(-0.5, 16.5)
    ax.set_title(t["plan"], fontsize=12)
    fig.suptitle(t["f1"], fontsize=16, weight="bold", y=0.98)
    fig.savefig(out / "1_scan_to_ca.png", dpi=130, bbox_inches="tight")
    plt.close(fig)


# ------------------------------------------------------------------ figure 2
def _run_frames(building, heads, ignition, ticks, seed, params):
    layout = with_layout(building, heads)
    layout.ignition_points = [ignition]
    eng = CAEngine(layout, params, seed)
    frames = {0: None}
    yield 0, eng
    for k in range(1, max(ticks) + 1):
        eng.step()
        yield k, eng


def fig_progression(out, plt, t, building, grid, heads, uniform, ignition, params, seed=4):
    from matplotlib.animation import PillowWriter
    from matplotlib.patches import Patch

    snaps = [0, 15, 40, 80, 140, 200]
    fig, axes = plt.subplots(3, len(snaps), figsize=(19, 8.2), facecolor="white")
    ext = _extent(building, grid)
    for row, (hs, label) in enumerate((([], t["none"]), (uniform, t["uni"]), (heads, t["opt"]))):
        for k, eng in _run_frames(building, hs, ignition, snaps, seed, params):
            if k in snaps:
                ax = axes[row, snaps.index(k)]
                ax.imshow(_plan_rgb(building, grid, eng), origin="lower", extent=ext,
                          interpolation="nearest")
                for _, x, y in hs:
                    ax.plot(*grid.to_world(x, y), "o", ms=3.5, mfc="#1f77ff", mec="white", mew=0.6)
                ax.plot(*grid.to_world(ignition[1], ignition[2]), "*", ms=10, mfc="#ffdd00", mec="k")
                burnt = ((eng.states[0] == int(CellState.BURNING)) |
                         (eng.states[0] == int(CellState.BURNED))).sum() * grid.cell_size ** 2
                ax.set_title(f"{t['tick']} {k}  ·  {burnt:.0f} m$^2$", fontsize=10)
                ax.set_xlim(0, 30), ax.set_ylim(0, 16), ax.set_xticks([]), ax.set_yticks([])
                if k == 0:
                    ax.set_ylabel(label, fontsize=12)
    handles = [Patch(color=c, label=l) for c, l in
               zip([C_ROOM, C_CONT, C_WALL, C_FIRE, C_BURNT, C_SPRAY], t["legend"])]
    fig.legend(handles=handles, loc="lower center", ncol=6, frameon=False, fontsize=10)
    fig.suptitle(t["f2"], fontsize=15, weight="bold")
    fig.savefig(out / "2_fire_progression.png", dpi=130, bbox_inches="tight")
    plt.close(fig)

    # Animated GIF, both scenarios side by side.
    fig, axes = plt.subplots(1, 3, figsize=(16, 3.6), facecolor="white")
    layouts = ([], uniform, heads)
    runs = [_run_frames(building, hs, ignition, [200], seed, params) for hs in layouts]
    ims, titles = [], []
    for ax, label, hs in zip(axes, (t["none"], t["uni"], t["opt"]), layouts):
        ims.append(ax.imshow(np.zeros((building.floors[0].ny, building.floors[0].nx, 3)),
                             origin="lower", extent=ext, interpolation="nearest"))
        for _, x, y in hs:
            ax.plot(*grid.to_world(x, y), "o", ms=4, mfc="#1f77ff", mec="white", mew=0.6)
        ax.plot(*grid.to_world(ignition[1], ignition[2]), "*", ms=11, mfc="#ffdd00", mec="k")
        ax.set_xlim(0, 30), ax.set_ylim(0, 16), ax.set_xticks([]), ax.set_yticks([])
        titles.append((ax, label))
    writer = PillowWriter(fps=12)
    with writer.saving(fig, str(out / "2_fire_progression.gif"), dpi=72):
        for frames in zip(*runs):
            k = frames[0][0]
            if k % 3:
                continue
            for im, (_, eng), (ax, label) in zip(ims, frames, titles):
                im.set_data(_plan_rgb(building, grid, eng))
                burnt = ((eng.states[0] == int(CellState.BURNING)) |
                         (eng.states[0] == int(CellState.BURNED))).sum() * grid.cell_size ** 2
                ax.set_title(f"{label} — {t['tick']} {k}, {burnt:.0f} m$^2$", fontsize=11)
            writer.grab_frame()
    plt.close(fig)


# ------------------------------------------------------------------ figure 3
def _open_room(n, material=Material.WOOD):
    b = Building("open")
    b.add_floor(Floor("1F", n, n, default_material=material))
    b.add_ignition(0, n // 2, n // 2)
    return b


def fig_science(out, plt, t, runs=150):
    off = SimParameters(sprinkler_active=False, shutter_active=False)
    n, ticks = 61, 40
    prob = np.zeros((n, n))
    area_t = np.zeros(ticks + 1)
    for s in range(runs):
        e = CAEngine(_open_room(n), off, s)
        for k in range(1, ticks + 1):
            e.step()
            area_t[k] += e.get_fire_map(0).sum()
        prob += e.get_fire_map(0)
    prob /= runs
    area_t /= runs
    area_t[0] = 1.0

    fig, axes = plt.subplots(1, 3, figsize=(17, 5.2), facecolor="white")
    ax = axes[0]
    c = np.arange(n) - n // 2
    ax.imshow(prob.T, origin="lower", extent=[c[0] - .5, c[-1] + .5, c[0] - .5, c[-1] + .5],
              cmap="inferno", vmin=0, vmax=1)
    cs = ax.contour(c, c, prob.T, levels=[0.5], colors="#00e5ff", linewidths=1.5)
    yy, xx = np.meshgrid(c, c)
    r_axis = np.mean([np.abs(c[prob[:, n // 2] >= 0.5]).max(), np.abs(c[prob[n // 2] >= 0.5]).max()])
    diag = np.array([prob[n // 2 + i, n // 2 + i] for i in range(n // 2 + 1)])
    r_diag = np.sqrt(2) * np.nonzero(diag >= 0.5)[0].max()
    th = np.linspace(0, 2 * np.pi, 200)
    ax.plot(r_axis * np.cos(th), r_axis * np.sin(th), "--", color="white", lw=1)
    ax.set_title(t["iso"], fontsize=11)
    ax.set_xlabel(t["iso_x"])
    ax.text(0.03, 0.04, f"r(axis) {r_axis:.1f} m / r(diagonal) {r_diag:.1f} m\n"
            f"ratio {r_diag / r_axis:.2f}", transform=ax.transAxes, color="white", fontsize=10)

    ax = axes[1]
    k = np.arange(ticks + 1)
    ax.loglog(k[1:], area_t[1:], "o-", ms=3, color="#e23030", label="CA")
    sel = (k >= 10)
    slope, icpt = np.polyfit(np.log(k[sel]), np.log(area_t[sel]), 1)
    ax.loglog(k[sel], np.exp(icpt) * k[sel] ** slope, "k--", lw=1,
              label=f"{t['fit']} {slope:.2f} ($t^2$ → 2.00)")
    ax.set_title(t["t2"], fontsize=11)
    v = np.sqrt(area_t[ticks] / np.pi) / ticks              # front speed, m/tick at 1 m cells
    tick_s = {name: v / np.sqrt(alpha / (np.pi * 250.0))    # t² fire, HRRPUA 250 kW/m²
              for name, alpha in (("fast", 0.0469), ("medium", 0.01172))}
    msg = (f"확산 속도 {v:.2f} m/tick\n→ t² 설계화재와 맞추면\n   1 tick ≈ {tick_s['fast']:.0f} s (빠른 성장)"
           f" ~ {tick_s['medium']:.0f} s (중간 성장)" if t is KO else
           f"front speed {v:.2f} m/tick\n→ matching a t² design fire:\n   1 tick ≈ {tick_s['fast']:.0f} s (fast)"
           f" – {tick_s['medium']:.0f} s (medium)")
    ax.text(0.97, 0.05, msg, transform=ax.transAxes, ha="right", va="bottom", fontsize=9.5,
            bbox=dict(boxstyle="round", fc="#fff8e6", ec="#f0871f"))
    ax.set_xlabel(t["t2_x"]), ax.set_ylabel(t["t2_y"])
    ax.legend()
    ax.grid(alpha=0.3, which="both")

    ax = axes[2]
    mats = [Material.PAPER, Material.TEXTILE, Material.PLASTIC, Material.WOOD,
            Material.GYPSUM, Material.CONCRETE]
    areas = []
    for m in mats:
        tot = 0
        for s in range(60):
            e = CAEngine(_open_room(41, m), off, 1000 + s)
            for _ in range(30):
                e.step()
            tot += e.get_fire_map(0).sum()
        areas.append(tot / 60)
    names = (["종이", "섬유", "플라스틱", "목재", "석고보드", "콘크리트"] if t is KO
             else [m.name.title() for m in mats])
    ax.bar(names, areas,
           color=["#e23030", "#f0871f", "#f2d43d", "#178a8f", "#8c8c8c", "#3a3a3a"])
    for i, ar in enumerate(areas):
        ax.text(i, ar, f"{ar:.0f}", ha="center", va="bottom")
    ax.set_title(t["mat"], fontsize=11)
    ax.set_ylabel(t["mat_y"])
    fig.suptitle(t["f3"], fontsize=15, weight="bold")
    fig.savefig(out / "3_science_checks.png", dpi=130, bbox_inches="tight")
    plt.close(fig)
    return dict(r_axis=r_axis, r_diag=r_diag, slope=slope, areas=dict(zip([m.name for m in mats], areas)),
                v_cells_per_tick=float(v), tick_seconds=tick_s)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="docs/figures")
    p.add_argument("--heads-csv", help="optimized head CSV from python -m firewatch.optimize")
    a = p.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    plt, t = _setup()
    pts = demo_factory_scan()
    building, grid = points_to_building(pts, [0.0])
    params = SimParameters(shutter_active=False, sprinkler_radius=2.3 / grid.cell_size)
    heads = []
    if a.heads_csv:
        with open(a.heads_csv, encoding="utf-8") as fh:
            heads = [(0, *grid.to_cell(float(r["x_m"]), float(r["y_m"]))) for r in csv.DictReader(fh)]
    ignition = (0, *grid.to_cell(3.5, 4.0))
    fig_environment(out, plt, t, pts, building, grid)
    print("1_scan_to_ca.png")
    from firewatch.optimize.sprinkler import uniform_layout
    fig_progression(out, plt, t, building, grid, heads, uniform_layout(building, len(heads) or 8),
                    ignition, params)
    print("2_fire_progression.png / .gif")
    stats = fig_science(out, plt, t)
    print("3_science_checks.png", stats)


if __name__ == "__main__":
    main()
