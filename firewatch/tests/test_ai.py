"""AI surrogate tests: features (numpy) always; model/surrogate only with torch."""

import numpy as np
import pytest

from firewatch.ai.features import CHANNELS, SHAPE, encode, fit, walking_distance
from firewatch.importers.pointcloud import points_to_building
from firewatch.importers.synthetic_scan import demo_factory_scan


@pytest.fixture(scope="module")
def factory():
    return points_to_building(demo_factory_scan(), floor_z=[0.0])


def test_walking_distance_goes_around_walls():
    room = np.ones((7, 7), dtype=bool)
    room[3, :6] = False                     # wall with a gap at y = 6
    d = walking_distance(room, (1, 1), scale=100.0)
    assert d[1, 1] == 0 and d[2, 2] == pytest.approx(0.01)
    # (5, 1) is 4 cells away in a straight line, but the wall forces a detour
    # through the gap at y = 6: 5 steps there and 5 steps back down.
    assert d[5, 1] == pytest.approx(0.10)
    assert d[3, 0] == 1.5                   # wall cells are "far"


def test_fit_pads_and_crops():
    a = np.ones((3, 2))
    out = fit(a, fill=7)
    assert out.shape == SHAPE and out[0, 0] == 1 and out[5, 5] == 7
    assert fit(np.ones((100, 100))).shape == SHAPE


def test_encode_channels(factory):
    building, grid = factory
    ign = (0, *grid.to_cell(12.0, 12.0))
    head = (0, *grid.to_cell(12.0, 8.0))
    x = encode(building, grid, [head], ign, radius_cells=4.6)
    assert x.shape == (len(CHANNELS), *SHAPE)
    c = {name: x[i] for i, name in enumerate(CHANNELS)}
    assert c["ignition"].sum() == 1 and c["ignition"][ign[1], ign[2]] == 1
    assert c["heads"].sum() == 1 and c["coverage"].sum() > 50
    assert (c["coverage"] <= c["room"]).all()
    assert c["distance"][ign[1], ign[2]] == 0
    assert c["fuel"].max() <= 1.0 and c["fuel"][~c["room"].astype(bool)].max() == 0


torch = pytest.importorskip("torch")


def test_model_forward_shape():
    from firewatch.ai.model import UNet

    out = UNet(len(CHANNELS), base=8)(torch.zeros(2, len(CHANNELS), *SHAPE))
    assert out.shape == (2, *SHAPE)


def test_surrogate_roundtrip_and_search(tmp_path, factory):
    from firewatch.ai import dataset
    from firewatch.ai.model import UNet
    from firewatch.ai.surrogate import Surrogate, optimize_with_surrogate

    model = UNet(len(CHANNELS), base=8)
    meta = dict(channels=list(CHANNELS), shape=list(SHAPE), base=8, cell=0.5,
                radius_cells=dataset.RADIUS_CELLS, ticks=200, n_runs=8)
    torch.save({"state_dict": model.state_dict(), "meta": meta}, tmp_path / "m.pt")
    surr = Surrogate(tmp_path / "m.pt")

    building, grid = factory
    igns = [(0, *grid.to_cell(5.0, 5.0)), (0, *grid.to_cell(25.0, 12.0))]
    layouts = [[], [(0, *grid.to_cell(12.0, 8.0))]]
    scores = surr.expected_burned(building, grid, layouts, igns)
    assert scores.shape == (2,) and (scores >= 0).all()
    # Batched scoring equals scoring each (layout, ignition) separately.
    one = np.mean([surr.predict(encode(building, grid, layouts[1], ig, surr.radius_cells)[None])
                   .sum() for ig in igns])
    assert scores[1] == pytest.approx(one, rel=1e-4)

    heads, curve = optimize_with_surrogate(surr, building, grid, 2, igns, prescreen=5)
    assert len(set(heads)) == 2 and len(curve) == 2
