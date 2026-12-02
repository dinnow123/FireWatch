"""One-page PNG report for a sprinkler optimization (matplotlib).

Labels are Korean when a Hangul-capable font is installed (Malgun Gothic on
Windows, AppleGothic on macOS, Nanum or Noto CJK on Linux), English otherwise.
"""
from __future__ import annotations

import numpy as np

from firewatch.domain import Building, Material
from firewatch.importers.pointcloud import ScanGrid
from firewatch.optimize.sprinkler import Head, OptimizationResult
from firewatch.viz.colormap import risk_colormap

_KO_FONTS = ("Malgun Gothic", "AppleGothic", "NanumGothic", "NanumBarunGothic",
             "Noto Sans CJK KR", "Noto Sans KR", "UnDotum")

_TEXT = {
    "en": dict(
        risk="Fire risk without sprinklers", uniform="Uniform layout ({k} heads)",
        optimized="Optimized layout ({k} heads)", prob="burn probability",
        curve="Expected burned area vs number of heads (optimization scenarios)", heads="number of heads",
        area="expected burned area (m$^2$)", none="no sprinklers", u="uniform", o="optimized",
        holdout="Validation on unseen fires", suptitle="FireWatch sprinkler placement report",
        note="Relative comparison under one consistent model; not a code-compliant design.",
        contents="stored goods", m="m",
    ),
    "ko": dict(
        risk="스프링클러 없을 때 화재 위험", uniform="균등 배치 ({k}개)",
        optimized="최적 배치 ({k}개)", prob="연소 확률",
        curve="헤드 수에 따른 예상 피해 면적 (학습 시나리오)", heads="헤드 수",
        area="예상 피해 면적 (m$^2$)", none="설비 없음", u="균등 배치", o="최적 배치",
        holdout="처음 보는 화재로 검증", suptitle="FireWatch 스프링클러 배치 리포트",
        note="같은 모델 안에서의 상대 비교이며, 법정 설계(NFTC 103)를 대체하지 않습니다.",
        contents="적재물", m="m",
    ),
}


def _pick_font() -> str | None:
    from matplotlib import font_manager

    names = {f.name for f in font_manager.fontManager.ttflist}
    return next((n for n in _KO_FONTS if n in names), None)


def _plan(ax, building: Building, grid: ScanGrid, floor_idx: int, freq: np.ndarray,
          heads: list[Head], radius_m: float, title: str, cmap, t):
    import matplotlib.patches as mpatches

    floor = building.floors[floor_idx]
    cs = grid.cell_size
    ox, oy = grid.origin
    ext = [ox, ox + floor.nx * cs, oy, oy + floor.ny * cs]
    room = grid.rooms[floor_idx]
    walls = floor.wall & (floor.material == int(Material.CONCRETE))
    ax.set_facecolor("white")
    im = ax.imshow(np.ma.masked_where(~room, freq).T, origin="lower", extent=ext,
                   cmap=cmap, vmin=0.0, vmax=1.0, interpolation="nearest")
    ax.imshow(np.ma.masked_where(~walls, walls.astype(float)).T, origin="lower", extent=ext,
              cmap="Greys", vmin=0.0, vmax=1.2, interpolation="nearest")
    if grid.contents[floor_idx].any():
        gx = ox + (np.arange(floor.nx) + 0.5) * cs
        gy = oy + (np.arange(floor.ny) + 0.5) * cs
        ax.contour(gx, gy, grid.contents[floor_idx].T.astype(float), levels=[0.5],
                   colors="#5b4636", linewidths=1.0, linestyles="dotted")
    for f, x, y in heads:
        if f != floor_idx:
            continue
        wx, wy = grid.to_world(x, y)
        ax.add_patch(mpatches.Circle((wx, wy), radius_m, fill=False, ls="--", lw=0.9,
                                     ec="#1f4e9c", alpha=0.8))
        ax.plot(wx, wy, marker="o", ms=6, mfc="#1f77ff", mec="white", mew=1.2)
    ax.set_title(title, fontsize=11)
    ax.set_xlabel(t["m"])
    ax.set_aspect("equal")
    room_x = np.nonzero(room.any(axis=1))[0]
    room_y = np.nonzero(room.any(axis=0))[0]
    if len(room_x) and len(room_y):
        ax.set_xlim(ox + (room_x[0] - 1) * cs, ox + (room_x[-1] + 2) * cs)
        ax.set_ylim(oy + (room_y[0] - 1) * cs, oy + (room_y[-1] + 2) * cs)
    return im


def render_report(
    path: str,
    building: Building,
    grid: ScanGrid,
    result: OptimizationResult,
    holdout_m2: dict[str, float],
    radius_m: float,
    floor_idx: int = 0,
    ai_curves: bool = False,
) -> None:
    """Write the report PNG to ``path``.

    ``holdout_m2`` maps ``"none"``, ``"uniform"`` and ``"optimized"`` to expected
    burned area (m²) on scenarios the optimizer never saw.
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    font = _pick_font()
    t = _TEXT["ko" if font else "en"]
    if font:
        plt.rcParams["font.family"] = font
    plt.rcParams["axes.unicode_minus"] = False
    cmap = risk_colormap()
    area = grid.cell_size ** 2
    k = len(result.optimized.heads)

    fig = plt.figure(figsize=(16, 8.6), facecolor="white")
    gs = fig.add_gridspec(2, 3, height_ratios=[1.0, 1.0], hspace=0.38, wspace=0.18)
    plans = [
        (result.no_sprinklers, [], t["risk"]),
        (result.uniform, result.uniform.heads, t["uniform"].format(k=k)),
        (result.optimized, result.optimized.heads, t["optimized"].format(k=k)),
    ]
    im = None
    for col, (score, heads, title) in enumerate(plans):
        ax = fig.add_subplot(gs[0, col])
        im = _plan(ax, building, grid, floor_idx, score.burn_frequency[floor_idx], heads,
                   radius_m, title, cmap, t)
    cbar = fig.colorbar(im, ax=fig.axes[:3], fraction=0.015, pad=0.01)
    cbar.set_label(t["prob"])

    ax = fig.add_subplot(gs[1, :2])
    ks = np.arange(1, k + 1)
    ax.plot(ks, np.array(result.uniform_curve) * area, "o-", color="#8c8c8c", label=t["u"])
    ax.plot(ks, np.array(result.greedy_curve) * area, "o-", color="#1f77ff", label=t["o"])
    ax.axhline(result.no_sprinklers.expected_burned * area, ls="--", color="#e23030",
               label=t["none"])
    ax.set_title(t["curve"] + (" — AI" if ai_curves else ""), fontsize=11)
    ax.set_xlabel(t["heads"])
    ax.set_ylabel(t["area"])
    ax.set_xticks(ks)
    ax.set_ylim(bottom=0)
    ax.grid(alpha=0.3)
    ax.legend()

    ax = fig.add_subplot(gs[1, 2])
    names = [t["none"], t["u"], t["o"]]
    vals = [holdout_m2["none"], holdout_m2["uniform"], holdout_m2["optimized"]]
    bars = ax.bar(names, vals, color=["#e23030", "#8c8c8c", "#1f77ff"])
    for bar, v in zip(bars, vals):
        ax.text(bar.get_x() + bar.get_width() / 2, v, f"{v:.0f} m$^2$", ha="center", va="bottom")
    if holdout_m2["uniform"] > 0:
        cut = 1 - holdout_m2["optimized"] / holdout_m2["uniform"]
        ax.text(0.98, 0.95, f"{t['o']} vs {t['u']}: -{cut:.0%}", transform=ax.transAxes,
                ha="right", va="top", fontsize=11, color="#1f4e9c", weight="bold")
    ax.set_title(t["holdout"], fontsize=11)
    ax.set_ylabel(t["area"])
    ax.set_ylim(0, max(vals) * 1.18 if max(vals) > 0 else 1)
    ax.grid(axis="y", alpha=0.3)

    fig.suptitle(t["suptitle"], fontsize=15, weight="bold", y=0.985)
    fig.text(0.5, 0.01, t["note"], ha="center", fontsize=9, color="#555555")
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
