"""Load a trained surrogate and use it to score layouts and drive placement search."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import torch

from firewatch.ai.features import CHANNELS, SHAPE, coverage_mask, encode, fit, walking_distance
from firewatch.ai.model import UNet
from firewatch.importers.pointcloud import ScanGrid
from firewatch.optimize.sprinkler import Head, candidate_heads

DEFAULT_MODEL = Path(__file__).with_name("surrogate_factory.pt")
_COV, _HEADS = CHANNELS.index("coverage"), CHANNELS.index("heads")


class Surrogate:
    """A trained U-Net that predicts the CA ensemble's burn-probability map."""

    def __init__(self, path: str | Path = DEFAULT_MODEL) -> None:
        ckpt = torch.load(path, map_location="cpu", weights_only=True)
        self.meta = ckpt["meta"]
        if list(self.meta["channels"]) != list(CHANNELS) or tuple(self.meta["shape"]) != SHAPE:
            raise ValueError("model was trained with different input features")
        self.model = UNet(len(CHANNELS), self.meta["base"])
        self.model.load_state_dict({k: v.float() if v.is_floating_point() else v
                                    for k, v in ckpt["state_dict"].items()})
        self.model.eval()

    @property
    def radius_cells(self) -> float:
        return float(self.meta["radius_cells"])

    @torch.no_grad()
    def predict(self, x: np.ndarray, batch: int = 256) -> np.ndarray:
        """Burn probabilities ``(N, *SHAPE)`` for inputs ``(N, C, *SHAPE)`` (0 off-interior)."""
        out = []
        for i in range(0, len(x), batch):
            xb = torch.from_numpy(np.ascontiguousarray(x[i:i + batch], dtype=np.float32))
            out.append((torch.sigmoid(self.model(xb)) * xb[:, 0]).numpy())
        return np.concatenate(out) if out else np.zeros((0, *SHAPE), np.float32)

    def risk_map(self, building, grid: ScanGrid, heads: list[Head], ignitions: list[Head]) -> np.ndarray:
        """Mean predicted burn probability over ``ignitions`` for one layout, ``(nx, ny)``."""
        x = np.stack([encode(building, grid, heads, ign, self.radius_cells) for ign in ignitions])
        nx, ny = building.floors[0].get_grid_size()
        return self.predict(x).mean(axis=0)[:nx, :ny]

    def expected_burned(self, building, grid: ScanGrid, layouts: list[list[Head]],
                        ignitions: list[Head], chunk: int = 512) -> np.ndarray:
        """Expected burned cells of each layout, averaged over ``ignitions``.

        The layout-independent channels are encoded once per ignition; only
        the coverage and head channels change per layout.
        """
        base = [encode(building, grid, [], ign, self.radius_cells) for ign in ignitions]
        per_layout = [(fit(coverage_mask(building, h, self.radius_cells).astype(np.float32)),
                       _head_channel(building, h)) for h in layouts]
        pairs = [(li, ii) for li in range(len(layouts)) for ii in range(len(ignitions))]
        sums = np.zeros(len(pairs))
        for s in range(0, len(pairs), chunk):
            block = pairs[s:s + chunk]
            x = np.stack([base[ii] for _, ii in block])
            for j, (li, _) in enumerate(block):
                x[j, _COV], x[j, _HEADS] = per_layout[li]
            sums[s:s + len(block)] = self.predict(x).sum(axis=(1, 2))
        return sums.reshape(len(layouts), len(ignitions)).mean(axis=1)


def _head_channel(building, heads) -> np.ndarray:
    m = np.zeros(building.floors[0].get_grid_size(), dtype=np.float32)
    for f, x, y in heads:
        if f == 0:
            m[x, y] = 1.0
    return fit(m)


def optimize_with_surrogate(
    surrogate: Surrogate, building, grid: ScanGrid, budget: int, ignitions: list[Head],
    candidates: list[Head] | None = None, prescreen: int = 60, progress=None,
) -> tuple[list[Head], list[float]]:
    """Greedy placement scored entirely by the surrogate (single-floor buildings).

    Each step ranks candidates by the predicted risk they would newly cover and
    scores the top ``prescreen`` with the network — several times more
    candidates than the simulation-scored search can afford. Validate the
    result with the CA (``optimize.sprinkler.score_layout``) before trusting it.
    """
    if building.num_floors != 1:
        raise ValueError("the surrogate is trained on single-storey buildings")
    say = progress or (lambda _m: None)
    cands = candidates or candidate_heads(building)
    risk = surrogate.risk_map(building, grid, [], ignitions)
    passable = ~building.floors[0].wall
    from firewatch.engine.ca_engine import head_coverage
    cover = {c: head_coverage(passable, c[1], c[2], surrogate.radius_cells) for c in cands}
    covered = np.zeros(risk.shape, dtype=bool)
    chosen: list[Head] = []
    curve: list[float] = []
    for k in range(budget):
        pool = [c for c in cands if c not in chosen]
        gain = np.array([(risk[cover[c]] * ~covered[cover[c]]).sum() for c in pool])
        top = [pool[i] for i in np.argsort(-gain)[:prescreen]]
        scores = surrogate.expected_burned(building, grid, [chosen + [c] for c in top], ignitions)
        best = int(np.argmin(scores))
        chosen.append(top[best])
        covered[cover[top[best]]] = True
        curve.append(float(scores[best]))
        say(f"[AI] head {k + 1}/{budget} at {top[best]} -> predicted burned {scores[best]:.1f} cells")
    return chosen, curve
