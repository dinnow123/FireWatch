"""3D scan (point cloud) -> ``firewatch.domain.Building`` (per-floor CA grid).

No mesh reconstruction is needed: each storey is cut by two horizontal slices
and the points in each slice are binned onto the CA grid.

* **Cut slice** (``cut_height`` above the floor, default 1.5 m) is above desks
  and machines, so anything there is either a wall or tall contents (racks,
  stacked goods).
* **Ceiling slice** (just below the storey's ceiling) separates the two.
  Walls reach the ceiling. Racks and stacked goods usually don't.
* Cells occupied in both slices become **walls** (BLOCKED, CONCRETE).
* Cells occupied only in the cut slice become **contents**: passable fuel,
  ``contents_material`` (default PAPER — cardboard and stored goods).
* Cells not reachable from outside without crossing a wall are **rooms**.
  The flood fill from the grid border marks the outside.
* Room cells on consecutive storeys with no slab points between them become
  **stairwells** (``ConnectionCell``s).

Doors only survive when they are open in the scan and wider than about two
cells. Scan with doors open, or fix the grid by hand. Glass reflects poorly,
so glass walls may show up as openings.

Only numpy is required. Supported inputs: ``.npy`` (N×3), ``.ply`` (ASCII or
binary vertex x/y/z) and whitespace/comma-separated ``.xyz``/``.txt``/``.csv``/``.pts``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from firewatch.domain import Building, ConnectionCell, Floor, Material

_PLY_TYPES = {
    "char": "i1", "int8": "i1", "uchar": "u1", "uint8": "u1",
    "short": "i2", "int16": "i2", "ushort": "u2", "uint16": "u2",
    "int": "i4", "int32": "i4", "uint": "u4", "uint32": "u4",
    "float": "f4", "float32": "f4", "double": "f8", "float64": "f8",
}


# ------------------------------------------------------------------ loading
def load_points(path: str | Path) -> np.ndarray:
    """Load a point cloud as an ``(N, 3)`` float64 array of x, y, z in metres."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".npy":
        pts = np.load(path, allow_pickle=False)
    elif suffix == ".ply":
        pts = _read_ply(path)
    else:
        text = path.read_text(encoding="utf-8", errors="replace").replace(",", " ")
        pts = np.loadtxt(text.splitlines(), usecols=(0, 1, 2), ndmin=2)
    pts = np.asarray(pts, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] < 3:
        raise ValueError(f"expected an (N, 3) point array, got shape {pts.shape}")
    return pts[:, :3]


def _read_ply(path: Path) -> np.ndarray:
    """Minimal PLY reader: x, y, z of the first ``vertex`` element (ascii/binary)."""
    with open(path, "rb") as fh:
        if fh.readline().strip() != b"ply":
            raise ValueError(f"{path} is not a PLY file")
        fmt, n_vertex, props, in_vertex, first_element = None, 0, [], False, True
        while True:
            line = fh.readline()
            if not line:
                raise ValueError("PLY header has no end_header")
            tok = line.decode("ascii", errors="replace").split()
            if not tok:
                continue
            if tok[0] == "format":
                fmt = tok[1]
            elif tok[0] == "element":
                in_vertex = tok[1] == "vertex"
                if in_vertex:
                    if not first_element:
                        raise ValueError("PLY 'vertex' must be the first element")
                    n_vertex = int(tok[2])
                first_element = False
            elif tok[0] == "property" and in_vertex:
                if tok[1] == "list":
                    raise ValueError("list properties on vertices are not supported")
                props.append((tok[2], _PLY_TYPES[tok[1]]))
            elif tok[0] == "end_header":
                break
        names = [n for n, _ in props]
        if not {"x", "y", "z"} <= set(names):
            raise ValueError("PLY vertices need x, y and z properties")
        if fmt == "ascii":
            rows = [fh.readline().split() for _ in range(n_vertex)]
            data = np.array(rows, dtype=np.float64)
            return data[:, [names.index("x"), names.index("y"), names.index("z")]]
        endian = {"binary_little_endian": "<", "binary_big_endian": ">"}.get(fmt)
        if endian is None:
            raise ValueError(f"unsupported PLY format {fmt!r}")
        dtype = np.dtype([(n, endian + t) for n, t in props])
        data = np.frombuffer(fh.read(dtype.itemsize * n_vertex), dtype=dtype, count=n_vertex)
        return np.stack([data["x"], data["y"], data["z"]], axis=1).astype(np.float64)


# ------------------------------------------------------------------ levels
def estimate_floor_levels(
    points: np.ndarray, bin_size: float = 0.05, slab_gap: float = 0.6, min_storey: float = 2.0
) -> list[float]:
    """Guess storey floor heights from horizontal surfaces (z-histogram peaks).

    Floors, ceilings and slabs are large horizontal surfaces, so they show up as
    spikes in the z histogram. Spikes closer than ``slab_gap`` are one slab
    (ceiling below + floor above). The top of every slab except the highest
    (the roof) is a floor level. A heuristic — pass ``floor_z`` explicitly when
    the storey heights are known.
    """
    z = points[:, 2]
    edges = np.arange(z.min(), z.max() + bin_size, bin_size)
    counts, edges = np.histogram(z, bins=edges)
    nonzero = counts[counts > 0]
    peaks = np.nonzero(counts > 5 * np.median(nonzero))[0]
    if len(peaks) == 0:
        return [float(z.min())]
    slabs, current = [], [peaks[0]]
    for b in peaks[1:]:
        if (b - current[-1]) * bin_size <= slab_gap:
            current.append(b)
        else:
            slabs.append(current)
            current = [b]
    slabs.append(current)
    tops = [float(edges[s[-1] + 1]) for s in slabs]
    levels = [tops[0]] if len(tops) == 1 else tops[:-1]
    out = [levels[0]]
    for lv in levels[1:]:
        if lv - out[-1] >= min_storey:
            out.append(lv)
    return out


# ------------------------------------------------------------------ grid
@dataclass
class ScanGrid:
    """How CA cells map back to scan coordinates (metres)."""

    origin: tuple[float, float]   # world (x, y) of the lower-left corner of cell (0, 0)
    cell_size: float
    floor_z: list[float]
    rooms: list[np.ndarray] = field(default_factory=list)     # per floor: passable interior
    contents: list[np.ndarray] = field(default_factory=list)  # per floor: tall fuel loads

    def to_world(self, x: int, y: int) -> tuple[float, float]:
        """Centre of cell ``(x, y)`` in scan coordinates."""
        return (self.origin[0] + (x + 0.5) * self.cell_size,
                self.origin[1] + (y + 0.5) * self.cell_size)

    def to_cell(self, wx: float, wy: float) -> tuple[int, int]:
        """Cell containing scan point ``(wx, wy)``."""
        return (int((wx - self.origin[0]) // self.cell_size),
                int((wy - self.origin[1]) // self.cell_size))


def _flood_outside(wall: np.ndarray) -> np.ndarray:
    """Cells reachable from the grid border without crossing ``wall`` (4-neighbour)."""
    free = ~wall
    out = np.zeros_like(wall)
    out[0, :], out[-1, :] = free[0, :], free[-1, :]
    out[:, 0], out[:, -1] = free[:, 0], free[:, -1]
    while True:
        grow = out.copy()
        grow[1:, :] |= out[:-1, :]
        grow[:-1, :] |= out[1:, :]
        grow[:, 1:] |= out[:, :-1]
        grow[:, :-1] |= out[:, 1:]
        grow &= free
        if np.array_equal(grow, out):
            return out
        out = grow


def _close(mask: np.ndarray) -> np.ndarray:
    """Morphological closing (8-neighbour dilate, then erode). A scan only sees the
    faces of a rack or a stack of goods, so this fills in their hollow footprint."""
    def dilate(m: np.ndarray) -> np.ndarray:
        out = m.copy()
        out[1:, :] |= m[:-1, :]
        out[:-1, :] |= m[1:, :]
        out[:, 1:] |= m[:, :-1]
        out[:, :-1] |= m[:, 1:]
        out[1:, 1:] |= m[:-1, :-1]
        out[:-1, :-1] |= m[1:, 1:]
        out[1:, :-1] |= m[:-1, 1:]
        out[:-1, 1:] |= m[1:, :-1]
        return out
    return ~dilate(~dilate(mask))


def points_to_building(
    points: np.ndarray,
    floor_z: list[float] | None = None,
    cell_size: float = 0.5,
    cut_height: float = 1.5,
    band: float = 0.2,
    min_points: int = 3,
    contents_material: Material = Material.PAPER,
    room_material: Material = Material.WOOD,
    building_id: str = "SCAN",
    name: str = "",
    stair_weights: tuple[float, float] = (0.9, 0.3),
) -> tuple[Building, ScanGrid]:
    """Convert a point cloud into a multi-storey ``Building`` plus its ``ScanGrid``.

    Args:
        points: ``(N, 3)`` scan points in metres (z up).
        floor_z: floor height of each storey, lowest first. Estimated from the
            scan with ``estimate_floor_levels`` when omitted.
        cell_size: CA cell edge in metres. 0.5 keeps ~1 m doors open; the engine
            coefficients were tuned for 1 m cells, so treat results as relative.
        cut_height: height above each floor of the wall/contents slice.
        band: half-thickness of each slice in metres.
        min_points: points a cell needs in a slice to count as occupied.
        contents_material: material of tall contents (racks, stacked goods).
        room_material: material of open interior cells.
        stair_weights: ``(up, down)`` chimney weights of detected stairwells.
    """
    pts = np.asarray(points, dtype=np.float64)
    if floor_z is None:
        floor_z = estimate_floor_levels(pts)
    floor_z = sorted(float(z) for z in floor_z)
    origin = pts[:, :2].min(axis=0) - cell_size          # one-cell margin all round
    shape = tuple(int(n) for n in np.ceil((pts[:, :2].max(axis=0) - origin) / cell_size) + 2)
    ij = ((pts[:, :2] - origin) / cell_size).astype(np.int64)
    z = pts[:, 2]
    top_z = float(z.max())

    def occupied(z0: float, z1: float) -> np.ndarray:
        sel = (z >= z0) & (z < z1)
        grid = np.zeros(shape, dtype=np.int64)
        np.add.at(grid, (ij[sel, 0], ij[sel, 1]), 1)
        return grid >= min_points

    building = Building(building_id, name)
    grid = ScanGrid(origin=(float(origin[0]), float(origin[1])), cell_size=cell_size,
                    floor_z=floor_z)
    for i, fz in enumerate(floor_z):
        ceiling = floor_z[i + 1] if i + 1 < len(floor_z) else top_z
        at_cut = occupied(fz + cut_height - band, fz + cut_height + band)
        high = ceiling - 0.6
        at_ceiling = occupied(high - band, high + band) if high > fz + cut_height + band else at_cut
        wall = at_cut & at_ceiling
        contents = at_cut & ~at_ceiling
        outside = _flood_outside(wall)
        room = ~wall & ~outside
        contents = _close(contents) & room

        floor = Floor(f"{i + 1}F", *shape, default_material=room_material)
        floor.wall = wall | outside
        floor.material[wall] = int(Material.CONCRETE)
        floor.material[contents] = int(contents_material)
        building.add_floor(floor)
        grid.rooms.append(room)
        grid.contents.append(contents)

    up, down = stair_weights
    for i in range(len(floor_z) - 1):
        slab = occupied(floor_z[i + 1] - 0.4, floor_z[i + 1] + 0.3)
        for x, y in zip(*np.nonzero(grid.rooms[i] & grid.rooms[i + 1] & ~slab)):
            building.add_connection(ConnectionCell(i, int(x), int(y), i + 1, int(x), int(y), up, down))
    return building, grid
