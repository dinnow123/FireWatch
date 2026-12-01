"""Sprinkler optimizer tests: layout helpers, scoring, and the greedy search."""

import numpy as np

from firewatch.domain import Building, Floor, Material, SimParameters
from firewatch.optimize.sprinkler import (
    Scenarios,
    candidate_heads,
    optimize_sprinklers,
    sample_ignitions,
    score_layout,
    uniform_layout,
    with_layout,
)


def _open_building(nx=16, ny=10, floors=1, material=Material.WOOD):
    b = Building("opt")
    for i in range(floors):
        f = Floor(f"{i + 1}F", nx, ny, default_material=material)
        f.wall[0, :] = f.wall[-1, :] = f.wall[:, 0] = f.wall[:, -1] = True
        b.add_floor(f)
    return b


def test_with_layout_replaces_heads_without_touching_the_original():
    b = _open_building()
    b.get_floor(0).set_sprinkler(3, 3)
    out = with_layout(b, [(0, 5, 5)])
    assert out.get_floor(0).sprinkler[5, 5] and not out.get_floor(0).sprinkler[3, 3]
    assert b.get_floor(0).sprinkler[3, 3] and not b.get_floor(0).sprinkler[5, 5]
    assert out.get_floor(0).wall is b.get_floor(0).wall  # static arrays are shared


def test_uniform_layout_spreads_heads_over_the_floor():
    b = _open_building(nx=22, ny=22)
    heads = uniform_layout(b, 4, candidate_heads(b, step=1))
    assert len(set(heads)) == 4
    quadrants = {(x >= 11, y >= 11) for _, x, y in heads}
    assert len(quadrants) == 4  # one head per quadrant of a square room


def test_uniform_layout_shares_heads_by_floor_area():
    b = _open_building(floors=2)
    heads = uniform_layout(b, 4)
    assert sorted(f for f, _, _ in heads) == [0, 0, 1, 1]


def test_score_layout_is_reproducible_and_heads_reduce_damage():
    b = _open_building()
    sc = Scenarios(sample_ignitions(b, 3, seed=0), n_runs=2, ticks=40)
    on = SimParameters(shutter_active=False)
    off = SimParameters(sprinkler_active=False, shutter_active=False)
    heads = uniform_layout(b, 3)
    s1 = score_layout(b, heads, sc, on).expected_burned
    s2 = score_layout(b, heads, sc, on).expected_burned
    assert s1 == s2
    assert s1 < score_layout(b, [], sc, off).expected_burned


def test_optimizer_is_deterministic_and_beats_no_sprinklers():
    b = _open_building()
    sc = Scenarios(sample_ignitions(b, 4, seed=1), n_runs=2, ticks=40)
    kwargs = dict(params=SimParameters(shutter_active=False), prescreen=4, workers=1)
    r1 = optimize_sprinklers(b, 2, sc, **kwargs)
    r2 = optimize_sprinklers(b, 2, sc, **kwargs)
    assert r1.optimized.heads == r2.optimized.heads
    assert len(r1.optimized.heads) == 2 and len(r1.greedy_curve) == 2
    assert r1.optimized.expected_burned < r1.no_sprinklers.expected_burned
    # Greedy steps never make things worse on the scenarios they optimise.
    assert r1.greedy_curve[1] <= r1.greedy_curve[0]
    # The no-sprinkler run supplies a per-cell risk map in [0, 1].
    risk = r1.no_sprinklers.burn_frequency[0]
    assert risk.shape == (16, 10) and 0.0 <= risk.min() and risk.max() <= 1.0
    assert np.isclose(risk.sum(), r1.no_sprinklers.expected_burned)
