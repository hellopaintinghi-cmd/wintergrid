"""Optional deep-learning comparison: a small GRU over the last 14 days (demand + observed weather)
plus static/forecast-weather context, predicting all three horizons jointly. It needs PyTorch and is
NOT an operational model unless it beats the tree models (see training report)."""
from __future__ import annotations

import time

import numpy as np
import pandas as pd
import torch
from torch import nn

from .dataset import RESOURCES
from .evaluation import metrics
from .features import STATIC_COLS, WVI_COLS

CTX = STATIC_COLS + WVI_COLS + ["fc_temp_min_c", "fc_apparent_temp_mean_c", "fc_wind_speed_max_kmh",
                                "target_day_of_season", "dos_sin", "dos_cos"]
WX = ["temp_min_c", "apparent_temp_mean_c", "wind_speed_max_kmh"]


class GRUForecaster(nn.Module):
    def __init__(self, n_seq: int, n_ctx: int, hidden: int):
        super().__init__()
        self.gru = nn.GRU(n_seq, hidden, batch_first=True)
        self.head = nn.Sequential(nn.Linear(hidden + n_ctx, 64), nn.ReLU(), nn.Linear(64, 3))

    def forward(self, seq, ctx):
        _, h = self.gru(seq)
        return nn.functional.softplus(self.head(torch.cat([h[-1], ctx], 1)))   # non-negative


def _tensors(data: dict, r: str):
    inputs, S = data["inputs"], data["samples"]["simulated_forecast"]
    wide = S.pivot_table(index=["zone_id", "issuance_date"], columns="horizon", values=f"target_{r}")
    wide = wide.dropna()
    ctx_rows = S[S.horizon == 1].set_index(["zone_id", "issuance_date"]).loc[wide.index]
    zpos = {z: i for i, z in enumerate(inputs.zone_ids)}
    w = inputs.weather.set_index("date")[WX].reindex(inputs.dates).to_numpy()
    seqs = []
    for (z, d) in wide.index:
        i = inputs.date_pos[d]
        dem = inputs.panel[r][zpos[z], i - 13:i + 1]
        seqs.append(np.column_stack([np.log1p(dem), w[i - 13:i + 1]]))
    seq = np.nan_to_num(np.stack(seqs).astype(np.float32))
    ctx = ctx_rows[CTX].to_numpy(dtype=np.float32)
    split = ctx_rows["split"].to_numpy()
    return seq, ctx, wide.to_numpy(dtype=np.float32), split


def gru_experiment(data: dict, fcfg: dict) -> dict:
    cfg = fcfg["models"]["deep_learning"]
    torch.manual_seed(fcfg["random_seed"])
    np.random.seed(fcfg["random_seed"])
    device = "cuda" if torch.cuda.is_available() else "cpu"
    out = {"status": "ran", "architecture": "GRU(14-day sequence) + context MLP, joint 3-horizon output",
           "device": device, "resources": {}}
    for r in RESOURCES:
        t0 = time.perf_counter()
        seq, ctx, y, split = _tensors(data, r)
        tr = split == "train"
        mu_s, sd_s = seq[tr].mean((0, 1)), seq[tr].std((0, 1)) + 1e-6   # train-only scaling
        mu_c, sd_c = ctx[tr].mean(0), ctx[tr].std(0) + 1e-6
        seq_n, ctx_n = (seq - mu_s) / sd_s, (ctx - mu_c) / sd_c
        T = lambda a: torch.tensor(a, device=device)  # noqa: E731
        model = GRUForecaster(seq.shape[2], ctx.shape[1], cfg["hidden"]).to(device)
        opt = torch.optim.Adam(model.parameters(), lr=cfg["lr"])
        Xs, Xc, Y = T(seq_n[tr]), T(ctx_n[tr]), T(y[tr])
        best, best_state = np.inf, None
        va = split == "validation"
        for _ in range(cfg["epochs"]):
            model.train()
            perm = torch.randperm(len(Y), device=device)
            for b in range(0, len(Y), cfg["batch_size"]):
                idx = perm[b:b + cfg["batch_size"]]
                opt.zero_grad()
                loss = nn.functional.poisson_nll_loss(model(Xs[idx], Xc[idx]), Y[idx], log_input=False)
                loss.backward()
                opt.step()
            model.eval()
            with torch.no_grad():
                pv = model(T(seq_n[va]), T(ctx_n[va])).cpu().numpy()
            v = np.abs(pv - y[va]).mean()
            if v < best:                      # early stopping on validation
                best, best_state = v, {k: t.clone() for k, t in model.state_dict().items()}
        model.load_state_dict(best_state)
        te = split == "test"
        with torch.no_grad():
            pt = model(T(seq_n[te]), T(ctx_n[te])).cpu().numpy()
        out["resources"][r] = {"val_mae": float(best), "test_mae": metrics(y[te].ravel(), pt.ravel())["mae"],
                               **{f"test_mae_h{h + 1}": metrics(y[te][:, h], pt[:, h])["mae"] for h in range(3)},
                               "train_seconds": round(time.perf_counter() - t0, 1),
                               "n_params": int(sum(p.numel() for p in model.parameters()))}
    return out
