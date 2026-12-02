"""Train the U-Net surrogate on datasets from ``firewatch.ai.dataset``.

    python -m firewatch.ai.train --train data/train.npz --test data/test.npz \\
        --out firewatch/ai/surrogate_factory.pt
"""
from __future__ import annotations

import argparse
import time

import numpy as np
import torch
import torch.nn.functional as F

from firewatch.ai import dataset
from firewatch.ai.features import CHANNELS, SHAPE
from firewatch.ai.model import UNet


def _load(path):
    d = np.load(path)
    return torch.from_numpy(d["x"].astype(np.float32)), torch.from_numpy(d["y"].astype(np.float32))


def masked_loss(logits, y, mask, area_weight=0.2):
    """BCE on interior cells + penalty on the error of the total burned area."""
    bce = F.binary_cross_entropy_with_logits(logits, y, reduction="none")
    n = mask.sum(dim=(1, 2)).clamp(min=1.0)
    loss = ((bce * mask).sum(dim=(1, 2)) / n).mean()
    p = torch.sigmoid(logits) * mask
    area_err = ((p.sum(dim=(1, 2)) - (y * mask).sum(dim=(1, 2))).abs() / n).mean()
    return loss + area_weight * area_err


@torch.no_grad()
def evaluate(model, x, y, batch=128):
    """Per-cell MAE, relative error of expected burned area, and area correlation."""
    model.eval()
    preds = []
    for i in range(0, len(x), batch):
        preds.append(torch.sigmoid(model(x[i:i + batch])))
    p = torch.cat(preds) * x[:, 0]
    t = y * x[:, 0]
    n = x[:, 0].sum(dim=(1, 2))
    mae = ((p - t).abs().sum(dim=(1, 2)) / n).mean().item()
    pa, ta = p.sum(dim=(1, 2)), t.sum(dim=(1, 2))
    area_rel = ((pa - ta).abs() / n).mean().item()
    corr = float(np.corrcoef(pa.numpy(), ta.numpy())[0, 1])
    return {"cell_mae": mae, "area_err_frac": area_rel, "area_corr": corr}


def _augment(x, y):
    """Random mirror flips — the CA rules are symmetric under reflection."""
    if torch.rand(()) < 0.5:
        x, y = x.flip(2), y.flip(1)
    if torch.rand(()) < 0.5:
        x, y = x.flip(3), y.flip(2)
    return x, y


def train(train_path, test_path, out, epochs=30, batch=32, lr=2e-3, base=24, seed=0, log=print):
    torch.manual_seed(seed)
    x, y = _load(train_path)
    xt, yt = _load(test_path)
    perm = torch.randperm(len(x))
    n_val = max(1, len(x) // 10)
    xv, yv = x[perm[:n_val]], y[perm[:n_val]]
    x, y = x[perm[n_val:]], y[perm[n_val:]]
    model = UNet(len(CHANNELS), base)
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    steps = epochs * ((len(x) + batch - 1) // batch)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=lr, total_steps=steps)
    log(f"train {len(x)}  val {len(xv)}  test {len(xt)}  params "
        f"{sum(p.numel() for p in model.parameters()) / 1e6:.2f}M")
    t0 = time.perf_counter()
    for ep in range(epochs):
        model.train()
        order = torch.randperm(len(x))
        total = 0.0
        for i in range(0, len(x), batch):
            idx = order[i:i + batch]
            xb, yb = _augment(x[idx], y[idx])
            loss = masked_loss(model(xb), yb, xb[:, 0])
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
            total += loss.item() * len(idx)
        if ep % 5 == 4 or ep == epochs - 1:
            m = evaluate(model, xv, yv)
            log(f"epoch {ep + 1:3d}  loss {total / len(x):.4f}  val cell MAE {m['cell_mae']:.3f}  "
                f"area err {m['area_err_frac']:.3f}  ({time.perf_counter() - t0:.0f}s)")
    test = evaluate(model, xt, yt)
    meta = dict(channels=list(CHANNELS), shape=list(SHAPE), base=base, cell=dataset.CELL,
                radius_cells=dataset.RADIUS_CELLS, ticks=dataset.TICKS, n_runs=dataset.N_RUNS,
                train_samples=len(x), test_metrics=test)
    torch.save({"state_dict": {k: v.half() if v.is_floating_point() else v
                               for k, v in model.state_dict().items()}, "meta": meta}, out)
    log(f"test (unseen buildings): {test}")
    log(f"saved {out}")
    return model, test


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m firewatch.ai.train")
    p.add_argument("--train", required=True)
    p.add_argument("--test", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--epochs", type=int, default=30)
    p.add_argument("--batch", type=int, default=32)
    p.add_argument("--base", type=int, default=24)
    a = p.parse_args(argv)
    train(a.train, a.test, a.out, epochs=a.epochs, batch=a.batch, base=a.base)


if __name__ == "__main__":
    main()
