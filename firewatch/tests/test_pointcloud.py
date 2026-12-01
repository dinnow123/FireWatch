"""Point-cloud importer tests: file loading, floor levels, walls/doors/contents, stairs."""

import numpy as np
import pytest

from firewatch.domain import Material, SimParameters
from firewatch.engine.ca_engine import CAEngine
from firewatch.importers.pointcloud import (
    estimate_floor_levels,
    load_points,
    points_to_building,
)
from firewatch.importers.synthetic_scan import demo_factory_scan, sample_boxes


@pytest.fixture(scope="module")
def factory():
    building, grid = points_to_building(demo_factory_scan(), floor_z=[0.0])
    return building, grid


def _cell(grid, wx, wy):
    return grid.to_cell(wx, wy)


def test_factory_walls_doors_and_open_floor(factory):
    building, grid = factory
    floor = building.get_floor(0)
    assert building.num_floors == 1
    # The office/hall wall at x = 8 m is BLOCKED away from its doors ...
    assert floor.wall[_cell(grid, 8.1, 7.0)]
    # ... and each 1.5 m door through it is open.
    assert not floor.wall[_cell(grid, 8.1, 3.75)]
    assert not floor.wall[_cell(grid, 8.1, 11.75)]
    # The 6 m opening in the storage partition is open; the partition is not.
    assert floor.wall[_cell(grid, 19.1, 5.0)]
    assert not floor.wall[_cell(grid, 19.1, 13.0)]
    # Outside the footprint is BLOCKED, and walls are CONCRETE.
    assert floor.wall[0, 0]
    assert floor.material[_cell(grid, 8.1, 7.0)] == int(Material.CONCRETE)


def test_factory_contents_vs_low_furniture(factory):
    building, grid = factory
    floor = building.get_floor(0)
    # 2.5 m racks (below the 4 m ceiling) become passable PAPER contents.
    rack = _cell(grid, 25.0, 2.0)
    assert grid.contents[0][rack] and not floor.wall[rack]
    assert floor.material[rack] == int(Material.PAPER)
    # 1 m machines and 0.75 m desks are below the cut slice: plain open floor.
    for wx, wy in ((11.0, 3.0), (2.3, 1.9)):
        c = _cell(grid, wx, wy)
        assert grid.rooms[0][c] and not grid.contents[0][c]
        assert floor.material[c] == int(Material.WOOD)


def test_fire_can_cross_from_office_to_storage(factory):
    # Doors and openings found in the scan must actually let fire through.
    building, grid = factory
    building.ignition_points = [(0, *_cell(grid, 2.0, 5.0))]
    engine = CAEngine(building, SimParameters(sprinkler_active=False, shutter_active=False),
                      seed=0)
    for _ in range(600):
        engine.step()
    assert engine.get_fire_map(0)[_cell(grid, 25.0, 14.5)]


def _two_storey_boxes():
    boxes = []
    for z0 in (0.0, 3.0):
        boxes += [(0, 0, z0, 12, 0.2, z0 + 3), (0, 7.8, z0, 12, 8, z0 + 3),
                  (0, 0, z0, 0.2, 8, z0 + 3), (11.8, 0, z0, 12, 8, z0 + 3)]
    boxes += [(0, 0, -0.2, 12, 8, 0.0)]                          # ground slab
    boxes += [(0, 0, 2.8, 8, 8, 3.0), (10, 0, 2.8, 12, 8, 3.0),  # mid slab with a
              (8, 0, 2.8, 10, 2, 3.0), (8, 4, 2.8, 10, 8, 3.0)]  # 2x2 m stair hole
    boxes += [(0, 0, 6.0, 12, 8, 6.2)]                           # roof
    return boxes


def test_two_storey_levels_and_stairwell():
    pts = sample_boxes(_two_storey_boxes(), density=80, seed=3)
    levels = estimate_floor_levels(pts)
    assert len(levels) == 2
    assert levels[0] == pytest.approx(0.0, abs=0.15)
    assert levels[1] == pytest.approx(3.0, abs=0.15)

    building, grid = points_to_building(pts, floor_z=[0.0, 3.0])
    assert building.num_floors == 2
    conns = building.get_connections()
    assert conns, "the slab hole must become a stairwell connection"
    for c in conns:
        wx, wy = grid.to_world(c.x_a, c.y_a)
        assert 7.5 <= wx <= 10.5 and 1.5 <= wy <= 4.5
        assert (c.floor_a, c.floor_b) == (0, 1)


def test_load_points_formats_roundtrip(tmp_path):
    pts = np.array([[0.0, 1.0, 2.0], [3.5, -1.25, 0.5], [10.0, 20.0, 30.0]])
    np.save(tmp_path / "a.npy", pts)
    np.savetxt(tmp_path / "a.xyz", pts)
    np.savetxt(tmp_path / "a.csv", pts, delimiter=",")
    header = ("ply\nformat {fmt} 1.0\nelement vertex 3\nproperty float x\n"
              "property float y\nproperty float z\nproperty uchar red\nend_header\n")
    with open(tmp_path / "ascii.ply", "w") as fh:
        fh.write(header.format(fmt="ascii"))
        for p in pts:
            fh.write(f"{p[0]} {p[1]} {p[2]} 255\n")
    rec = np.zeros(3, dtype=[("x", "<f4"), ("y", "<f4"), ("z", "<f4"), ("red", "u1")])
    rec["x"], rec["y"], rec["z"] = pts[:, 0], pts[:, 1], pts[:, 2]
    with open(tmp_path / "bin.ply", "wb") as fh:
        fh.write(header.format(fmt="binary_little_endian").encode("ascii"))
        fh.write(rec.tobytes())
    for name in ("a.npy", "a.xyz", "a.csv", "ascii.ply", "bin.ply"):
        assert np.allclose(load_points(tmp_path / name), pts), name
