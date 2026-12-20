"""Model selection, rolling-origin backtests, final test evaluation, ablations and robustness tests.

Protocol
--------
* Candidate models are fit on TRAIN samples only (issuance and target both in the train period).
* Hyper-parameters are chosen on VALIDATION, and model families are compared with a rolling-origin
  backtest inside the training period (train on seasons < S, evaluate on season S).
* The VALIDATION period then calibrates the conformal intervals. TEST is used only for final reporting.
* The operational models use target-day weather from a documented forecast-error simulation
  (``simulated_forecast``). ``oracle`` (true future weather) is reported separately as an upper bound.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.model_selection import GroupKFold

from ml.preprocessing.common import PROJECT_ROOT

from . import baselines as B
from . import uncertainty as U
from .dataset import RESOURCES, ForecastInputs, load_fcfg
from .evaluation import by_horizon, improvement, metrics
from .features import (FC_VARS, OBS_MAP, StaticContext, build_samples, demand_features, feature_groups,
                       forecast_noise, model_features)
from .models import make_model, predict, save_model

log = logging.getLogger("wintergrid.forecasting")


def out_dir(fcfg, key) -> Path:
    p = PROJECT_ROOT / fcfg["paths"][key]
    p.mkdir(parents=True, exist_ok=True)
    return p


# ---------------------------------------------------------------------------- data
def build_all(fcfg: dict) -> dict:
    t0 = time.perf_counter()
    inputs = ForecastInputs.load(fcfg)
    static = StaticContext(inputs)
    noise = forecast_noise(inputs, fcfg["random_seed"])
    i0 = inputs.issuance_positions()
    S = {m: build_samples(inputs, static, i0, fcfg["horizons_days"], m, noise)
         for m in ("simulated_forecast", "persistence", "oracle")}
    log.info("built forecast samples %s in %.1fs", S["simulated_forecast"].shape, time.perf_counter() - t0)
    return {"inputs": inputs, "static": static, "noise": noise, "samples": S}


def _xy(df, r, feats):
    m = df[f"target_{r}"].notna()
    return df.loc[m, feats], df.loc[m, f"target_{r}"].to_numpy(), m


# ---------------------------------------------------------------------------- selection
def tune_and_backtest(S: pd.DataFrame, r: str, fcfg: dict) -> dict:
    seed, feats = fcfg["random_seed"], model_features(r)
    tr, va = S[S.split == "train"], S[S.split == "validation"]
    Xtr, ytr, _ = _xy(tr, r, feats)
    Xva, yva, _ = _xy(va, r, feats)
    res = {}
    for name in fcfg["models"]["candidates"]:
        trials = []
        for params in fcfg["models"]["search"][name]:
            t = time.perf_counter()
            m = make_model(name, params, seed).fit(Xtr, ytr)
            fit_s = time.perf_counter() - t
            t = time.perf_counter()
            p = predict(m, Xva)
            pred_s = time.perf_counter() - t
            trials.append({"params": params, "val_mae": metrics(yva, p)["mae"], "fit_s": fit_s,
                           "pred_ms_per_1k": 1000 * pred_s / len(Xva) * 1000, "model": m, "pred": p})
        best = min(trials, key=lambda d: d["val_mae"])
        # Rolling-origin backtest inside the training period with the selected hyper-parameters.
        folds = {}
        for s in fcfg["models"]["backtest_eval_seasons"]:
            a, b = tr[tr.season < s], tr[tr.season == s]
            Xa, ya, _ = _xy(a, r, feats)
            Xb, yb, _ = _xy(b, r, feats)
            folds[s] = metrics(yb, predict(make_model(name, best["params"], seed).fit(Xa, ya), Xb))["mae"]
        res[name] = {"params": best["params"], "val_mae": best["val_mae"], "backtest_mae": folds,
                     "selection_score": float(np.mean(list(folds.values()) + [best["val_mae"]])),
                     "fit_seconds": round(best["fit_s"], 2), "predict_ms_per_1k_rows": round(best["pred_ms_per_1k"], 3),
                     "trials": [{"params": t["params"], "val_mae": t["val_mae"]} for t in trials],
                     "_model": best["model"], "_val_pred": best["pred"]}
    # Naive baselines on the same folds/validation, for reference.
    for meth in B.NAIVE:
        folds = {s: metrics(tr[(tr.season == s) & tr[f"target_{r}"].notna()][f"target_{r}"],
                            B.naive_predict(tr[(tr.season == s) & tr[f"target_{r}"].notna()], r, meth))["mae"]
                 for s in fcfg["models"]["backtest_eval_seasons"]}
        vm = va[f"target_{r}"].notna()
        v = metrics(va.loc[vm, f"target_{r}"], B.naive_predict(va[vm], r, meth))["mae"]
        res[meth] = {"val_mae": v, "backtest_mae": folds, "selection_score": float(np.mean(list(folds.values()) + [v]))}
    return res


# ---------------------------------------------------------------------------- deep learning (optional)
def deep_learning_experiment(data: dict, fcfg: dict) -> dict:
    try:
        from .deep import gru_experiment
    except ImportError as e:                       # torch not installed
        return {"status": "skipped", "reason": f"PyTorch unavailable ({e}); see docs/part3_report.md for Colab steps"}
    return gru_experiment(data, fcfg)


# ---------------------------------------------------------------------------- recursive vs direct
def recursive_eval(data: dict, model_h1, r: str, feats: list[str], split: str = "test") -> pd.DataFrame:
    """Iterate a horizon-1 model; intermediate observed weather is taken as known (optimistic)."""
    inputs, S = data["inputs"], data["samples"]["simulated_forecast"]
    F1 = S[(S.horizon == 1) & (S.split == split)].copy()
    by_iss = {d: g for d, g in F1.groupby("issuance_date")}
    rows = []
    for d0, g0 in by_iss.items():
        d1, d2 = d0 + pd.Timedelta(days=1), d0 + pd.Timedelta(days=2)
        if d1 not in by_iss or d2 not in by_iss:
            continue
        panel = {k: v.copy() for k, v in inputs.panel.items()}
        p1 = predict(model_h1, g0[feats])
        i0 = inputs.date_pos[d0]
        preds = [p1]
        for step, dn in ((1, d1), (2, d2)):
            panel[r][:, i0 + step] = preds[-1]                     # inject the previous prediction
            g = by_iss[dn].copy()
            for name, arr in demand_features(inputs, panel, np.array([i0 + step]), 1, data["static"].adjacency).items():
                if name.startswith(r + "__"):
                    g[name] = arr[:, 0]
            preds.append(predict(model_h1, g[feats]))
        for h, p in enumerate(preds, start=1):
            tgt_d = d0 + pd.Timedelta(days=h)
            y = inputs.panel[r][:, inputs.date_pos[tgt_d]]
            rows.append(pd.DataFrame({"zone_id": g0.zone_id.values, "issuance_date": d0, "horizon": h,
                                      "y": y, "pred": p}))
    return pd.concat(rows, ignore_index=True)


# ---------------------------------------------------------------------------- main
def run_training(fcfg: dict | None = None) -> dict:
    fcfg = fcfg or load_fcfg()
    t_all = time.perf_counter()
    data = build_all(fcfg)
    S = data["samples"]
    sim = S["simulated_forecast"]
    seed, Q = fcfg["random_seed"], fcfg["uncertainty"]["quantiles"]
    adir = out_dir(fcfg, "artifacts")
    report: dict = {"dataset": {
        "n_samples": int(len(sim)),
        "by_split": sim.split.value_counts().to_dict(),
        "issuance_range": {s: [str(g.issuance_date.min().date()), str(g.issuance_date.max().date())]
                           for s, g in sim.groupby("split")},
        "n_issuance_dates": int(sim.issuance_date.nunique()),
        "horizons_days": fcfg["horizons_days"],
        "min_history_days": fcfg["min_history_days"]}}
    selection, models, calib, test_preds = {}, {}, {}, []
    baseline_rows, ablation_rows = [], []
    for r in RESOURCES:
        log.info("== %s", r)
        feats = model_features(r)
        sel = tune_and_backtest(sim, r, fcfg)
        learned = [k for k in fcfg["models"]["candidates"]]
        best = min(learned, key=lambda k: sel[k]["selection_score"])
        selection[r] = {"selected": best, "reason": "lowest mean MAE over rolling-origin folds + validation",
                        "candidates": {k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")} for k, v in sel.items()}}
        model = sel[best]["_model"]
        models[r] = (best, model, sel[best]["params"])
        # Best naive baseline per horizon, chosen on validation.
        va = sim[(sim.split == "validation") & sim[f"target_{r}"].notna()]
        naive_choice = {}
        for h, g in va.groupby("horizon"):
            naive_choice[int(h)] = min(B.NAIVE, key=lambda m: metrics(g[f"target_{r}"], B.naive_predict(g, r, m))["mae"])
        # Conformal calibration on validation, per weather mode.
        calib[r] = {}
        for mode in ("simulated_forecast", "persistence"):
            v = S[mode][(S[mode].split == "validation") & S[mode][f"target_{r}"].notna()].copy()
            v["pred"] = predict(model, v[feats])
            sel_p = U.select_power(v, f"target_{r}", "pred", Q)
            calib[r][mode] = U.calibrate(v, f"target_{r}", "pred", Q, sel_p["selected_power"])
            report.setdefault("interval_scale_selection", {}).setdefault(r, {})[mode] = sel_p
        # ---- final TEST evaluation (touched once, after selection) ----
        te = sim[(sim.split == "test") & sim[f"target_{r}"].notna()].copy()
        te["pred"] = predict(model, te[feats])
        iv = U.intervals(te.pred, te.horizon, calib[r]["simulated_forecast"], Q)
        te["lower"], te["median"], te["upper"] = iv["lower"], iv["median"], iv["upper"]
        te["resource"] = r
        te["y"] = te[f"target_{r}"]
        te["naive_pred"] = [0.0] * len(te)
        for h in naive_choice:
            mh = te.horizon == h
            te.loc[mh, "naive_pred"] = B.naive_predict(te[mh], r, naive_choice[h])
        test_preds.append(te)
        for name, preds in ([(k, predict(sel[k]["_model"], te[feats])) for k in learned] +
                            [(k, B.naive_predict(te, r, k)) for k in B.NAIVE]):
            for h in ["all", 1, 2, 3]:
                g = te if h == "all" else te[te.horizon == h]
                pp = preds if h == "all" else preds[(te.horizon == h).to_numpy()]
                mt = metrics(g.y, pp)
                cm = by_horizon(g.assign(_p=pp), "y", "_p")["city_all"]
                baseline_rows.append({"resource": r, "model": name, "horizon": h, **mt,
                                      "city_mae": cm["mae"], "city_wape": cm["wape"],
                                      "selected": name == best, "is_naive": name in B.NAIVE})
        # ---- ablation (selected params of the XGBoost family, nested feature groups) ----
        xgb_params = sel["xgboost"]["params"]
        groups = fcfg["feature_groups"]
        tr = sim[(sim.split == "train") & sim[f"target_{r}"].notna()]
        for k in range(1, len(groups) + 1):
            fs = model_features(r, groups[:k])
            m = make_model("xgboost", xgb_params, seed).fit(tr[fs], tr[f"target_{r}"])
            ablation_rows.append({"resource": r, "feature_set": " + ".join(groups[:k]), "n_features": len(fs),
                                  "val_mae": metrics(va[f"target_{r}"], predict(m, va[fs]))["mae"],
                                  "test_mae": metrics(te.y, predict(m, te[fs]))["mae"],
                                  "test_wape": metrics(te.y, predict(m, te[fs]))["wape"]})
    # Improvement over the selected naive baseline.
    bdf = pd.DataFrame(baseline_rows)
    tp = pd.concat(test_preds, ignore_index=True)
    report["selection"] = selection
    report["test"] = {}
    for r in RESOURCES:
        g = tp[tp.resource == r]
        res = by_horizon(g, "y", "pred")
        nv = by_horizon(g, "y", "naive_pred")
        for k in res:
            res[k]["improvement_vs_naive_pct"] = improvement(res[k]["mae"], nv[k]["mae"])
            res[k]["naive_mae"] = nv[k]["mae"]
        res["coverage"] = {"all": U.coverage(g.y, g.lower, g.upper),
                           **{f"h{h}": U.coverage(x.y, x.lower, x.upper) for h, x in g.groupby("horizon")},
                           "high_demand_top10pct": U.coverage(*(lambda x: (x.y, x.lower, x.upper))(g[g.y >= g.y.quantile(.9)]))}
        report["test"][r] = res
    report["ablation"] = ablation_rows

    # ---- oracle & persistence-weather comparisons (same fitted models) ----
    report["weather_modes"] = {}
    for mode in ("oracle", "persistence"):
        report["weather_modes"][mode] = {}
        for r in RESOURCES:
            fam, model, _ = models[r]
            x = S[mode][(S[mode].split == "test") & S[mode][f"target_{r}"].notna()]
            p = predict(model, x[model_features(r)])
            cov = U.intervals(p, x.horizon, calib[r][mode if mode == "persistence" else "simulated_forecast"], Q)
            report["weather_modes"][mode][r] = {"mae": metrics(x[f"target_{r}"], p)["mae"],
                                                "coverage": U.coverage(x[f"target_{r}"], cov["lower"], cov["upper"])["coverage"]}
    report["weather_modes"]["note"] = ("oracle = true future weather (NOT available operationally); persistence = "
                                       "last observed day carried forward (offline fallback, own calibration).")
    # ---- recursive vs direct (XGBoost horizon-1 model) ----
    rec = {}
    for r in RESOURCES:
        feats = model_features(r)
        tr = sim[(sim.split == "train") & (sim.horizon == 1) & sim[f"target_{r}"].notna()]
        m1 = make_model("xgboost", selection[r]["candidates"]["xgboost"]["params"], seed).fit(tr[feats], tr[f"target_{r}"])
        rd = recursive_eval(data, m1, r, feats).dropna(subset=["y"])
        direct = tp[tp.resource == r]
        rec[r] = {f"h{h}": {"recursive_mae": metrics(g.y, g.pred)["mae"],
                            "direct_selected_mae": metrics(direct[direct.horizon == h].y, direct[direct.horizon == h].pred)["mae"]}
                  for h, g in rd.groupby("horizon")}
    report["recursive_vs_direct"] = rec
    report["recursive_note"] = "Recursive uses observed intermediate-day weather (optimistic for recursion)."

    # ---- no-history fallback models ----
    fallback = {}
    for r in RESOURCES:
        fs = [c for c in model_features(r) if not c.startswith(r + "__") or "__nb_" in c]
        fs = [c for c in fs if "__nb_" not in c]
        tr = sim[(sim.split == "train") & sim[f"target_{r}"].notna()]
        te = sim[(sim.split == "test") & sim[f"target_{r}"].notna()]
        va = sim[(sim.split == "validation") & sim[f"target_{r}"].notna()].copy()
        m = make_model("xgboost", selection[r]["candidates"]["xgboost"]["params"], seed).fit(tr[fs], tr[f"target_{r}"])
        va["pred"] = predict(m, va[fs])
        cal = U.calibrate(va, f"target_{r}", "pred", Q, U.select_power(va, f"target_{r}", "pred", Q)["selected_power"])
        p = predict(m, te[fs])
        iv = U.intervals(p, te.horizon, cal, Q)
        fallback[r] = {"features": fs, "model": m, "calibration": cal,
                       "test": {"mae": metrics(te[f"target_{r}"], p)["mae"],
                                "coverage": U.coverage(te[f"target_{r}"], iv["lower"], iv["upper"])["coverage"]}}
    report["fallback_no_history"] = {r: v["test"] for r, v in fallback.items()}

    # ---- deep learning (optional) ----
    report["deep_learning"] = deep_learning_experiment(data, fcfg)

    # ---- OOD ranges (training) ----
    trs = sim[sim.split == "train"]
    ood = {c: [float(trs[c].quantile(fcfg["ood"]["lower_pct"] / 100)), float(trs[c].quantile(fcfg["ood"]["upper_pct"] / 100))]
           for c in fcfg["ood"]["watch_features"]}
    medians = {c: float(trs[c].median()) for c in sorted(set(sum((model_features(r) for r in RESOURCES), [])))
               if trs[c].notna().any()}

    # ---- save artifacts (remove model files from earlier runs first, so no stale artifact survives) ----
    for old in list(adir.glob("model_*")) + list(adir.glob("fallback_*")):
        old.unlink()
    files = {}
    for r in RESOURCES:
        fam, model, params = models[r]
        files[r] = {"family": fam, "file": save_model(model, fam, adir / f"model_{r}"), "params": params,
                    "features": model_features(r)}
        files[f"fallback_{r}"] = {"family": "xgboost", "file": save_model(fallback[r]["model"], "xgboost", adir / f"fallback_{r}"),
                                  "features": fallback[r]["features"]}
    (adir / "calibration.json").write_text(json.dumps(
        {"method": fcfg["uncertainty"]["method"], "quantiles": Q, "calibration_period": "validation",
         "models": calib, "fallback": {r: fallback[r]["calibration"] for r in RESOURCES}}, indent=2))
    schema = {"resources": fcfg["resources"], "feature_groups": {r: feature_groups(r) for r in RESOURCES},
              "observed_weather_map": OBS_MAP, "forecast_weather_vars": FC_VARS, "ood_ranges": ood,
              "training_medians": medians}
    (adir / "feature_schema.json").write_text(json.dumps(schema, indent=2))
    cfg_hash = hashlib.sha256(json.dumps({k: v for k, v in fcfg.items() if not k.startswith("_")},
                                         sort_keys=True, default=str).encode()).hexdigest()[:10]
    meta = {"version": f"{fcfg['version']}+{cfg_hash}", "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "models": files, "train_period": report["dataset"]["issuance_range"].get("train"),
            "calibration_period": report["dataset"]["issuance_range"].get("validation"),
            "test_period": report["dataset"]["issuance_range"].get("test"),
            "operational_weather_mode": fcfg["operational_weather_mode"],
            "data_status": "simulation_based", "seed": seed}
    (adir / "metadata.json").write_text(json.dumps(meta, indent=2, default=str))
    (adir / "forecasting_config.json").write_text(json.dumps({k: v for k, v in fcfg.items() if not k.startswith("_")},
                                                             indent=2, default=str))
    report["artifacts"] = {p.name: p.stat().st_size for p in sorted(adir.iterdir())}
    report["training_seconds"] = round(time.perf_counter() - t_all, 1)
    report["version"] = meta["version"]
    log.info("training finished in %.1fs", report["training_seconds"])
    return {"data": data, "report": report, "models": models, "calibration": calib, "test_preds": tp,
            "baseline_table": bdf, "fallback": fallback}


# ---------------------------------------------------------------------------- robustness
def robustness(T: dict, fcfg: dict) -> dict:
    data, models, calib = T["data"], T["models"], T["calibration"]
    sim = data["samples"]["simulated_forecast"]
    oracle = data["samples"]["oracle"]
    seed, Q = fcfg["random_seed"], fcfg["uncertainty"]["quantiles"]
    out: dict = {}
    te = sim[sim.split == "test"].copy()
    te_or = oracle[oracle.split == "test"]
    for r in RESOURCES:
        fam, model, params = models[r]
        feats = model_features(r)
        m = te[f"target_{r}"].notna()
        x, y = te[m], te.loc[m, f"target_{r}"].to_numpy()
        base = predict(model, x[feats])
        pers = B.naive_predict(x, r, "persistence")
        res = {"baseline_mae": metrics(y, base)["mae"]}
        # 1 missing recent demand history: model with NaN history vs dedicated fallback
        xm = x[feats].copy()
        xm[[c for c in feats if c.startswith(r + "__")]] = np.nan
        fb = T["fallback"][r]
        res["missing_history"] = {"selected_model_with_nan_history_mae": metrics(y, predict(model, xm))["mae"],
                                  "fallback_model_mae": metrics(y, predict(fb["model"], x[fb["features"]]))["mae"]}
        # 2 missing weather
        xw = x[feats].copy()
        wcols = [c for c in feats if c.startswith(("obs_", "fc_"))]
        xw[wcols] = np.nan
        res["missing_weather"] = {"nan_weather_mae": metrics(y, predict(model, xw))["mae"]}
        # 3 sudden temperature drop (true target-day Tmin >= 3 °C below issuance day)
        drop = te_or.loc[x.index, "fc_tmin_change_c"].to_numpy() <= -3
        if drop.any():
            res["sudden_cold"] = {"n": int(drop.sum()), "model_mae": metrics(y[drop], base[drop])["mae"],
                                  "persistence_mae": metrics(y[drop], pers[drop])["mae"],
                                  "model_bias": metrics(y[drop], base[drop])["bias"]}
        # 4 severe cold (true target-day Tmin < 7 °C)
        sev = te_or.loc[x.index, "fc_temp_min_c"].to_numpy() < 7
        if sev.any():
            iv = U.intervals(base[sev], x.horizon.to_numpy()[sev], calib[r]["simulated_forecast"], Q)
            res["severe_cold"] = {"n": int(sev.sum()), "model_mae": metrics(y[sev], base[sev])["mae"],
                                  "persistence_mae": metrics(y[sev], pers[sev])["mae"],
                                  "model_bias": metrics(y[sev], base[sev])["bias"],
                                  "interval_coverage": U.coverage(y[sev], iv["lower"], iv["upper"])["coverage"]}
        # 5 sudden demand increase (target >= 1.5 × last observed, last observed >= 5)
        surge = (y >= 1.5 * x[f"{r}__lag1"].to_numpy()) & (x[f"{r}__lag1"].to_numpy() >= 5)
        if surge.any():
            iv = U.intervals(base[surge], x.horizon.to_numpy()[surge], calib[r]["simulated_forecast"], Q)
            res["demand_surge"] = {"n": int(surge.sum()), "model_mae": metrics(y[surge], base[surge])["mae"],
                                   "persistence_mae": metrics(y[surge], pers[surge])["mae"],
                                   "model_bias": metrics(y[surge], base[surge])["bias"],
                                   "interval_coverage": U.coverage(y[surge], iv["lower"], iv["upper"])["coverage"]}
        # 6 demographic assumption variation (±20% on all static population-derived features)
        xd = x[feats].copy()
        for c in ["population", "priority_population", "population_density_per_km2"]:
            xd[c] = xd[c] * 1.2
        res["demographics_plus20pct_mean_pred_change_pct"] = float(100 * (predict(model, xd).mean() / base.mean() - 1))
        # 7 extreme cold beyond training range (all temperatures −8 °C)
        xe = x[feats].copy()
        tcols = [c for c in feats if ("temp" in c and c.startswith(("obs_", "fc_")) and "anomaly" not in c
                                     and "change" not in c)]
        xe[tcols] = xe[tcols] - 8
        pe = predict(model, xe)
        res["extreme_minus8C"] = {"mean_pred_change_pct": float(100 * (pe.mean() / base.mean() - 1)),
                                  "all_finite_nonneg": bool(np.isfinite(pe).all() and (pe >= 0).all()),
                                  "share_rows_flagged_ood": float((xe["fc_temp_min_c"] < np.percentile(
                                      sim[sim.split == "train"].fc_temp_min_c, fcfg["ood"]["lower_pct"])).mean())}
        out[r] = res
    # 8 unseen zones: GroupKFold over zones; train on train-period samples of other zones, score validation.
    tr, va = sim[sim.split == "train"], sim[sim.split == "validation"]
    zones = np.array(sorted(sim.zone_id.unique()))
    unseen = {}
    for r in RESOURCES:
        fam, _, params = models[r]
        feats = model_features(r)
        y_all, p_all, ps_all = [], [], []
        for a, b in GroupKFold(n_splits=5).split(zones, groups=zones):
            ztr, zte = set(zones[a]), set(zones[b])
            A = tr[tr.zone_id.isin(ztr) & tr[f"target_{r}"].notna()]
            Bv = va[va.zone_id.isin(zte) & va[f"target_{r}"].notna()]
            mdl = make_model(fam, params, seed).fit(A[feats], A[f"target_{r}"])
            y_all.append(Bv[f"target_{r}"].to_numpy()); p_all.append(predict(mdl, Bv[feats]))
            ps_all.append(B.naive_predict(Bv, r, "persistence"))
        y, p, ps = map(np.concatenate, (y_all, p_all, ps_all))
        seen = va[va[f"target_{r}"].notna()]
        unseen[r] = {"unseen_zone_mae": metrics(y, p)["mae"], "persistence_mae": metrics(y, ps)["mae"],
                     "seen_zone_validation_mae": metrics(seen[f"target_{r}"], predict(models[r][1], seen[feats]))["mae"]}
    out["unseen_zones"] = unseen
    # 9 per-season test performance
    out["by_season"] = {}
    tp = T["test_preds"]
    for (r, s), g in tp.groupby(["resource", "season"]):
        out["by_season"].setdefault(r, {})[s] = {"mae": metrics(g.y, g.pred)["mae"], "wape": metrics(g.y, g.pred)["wape"],
                                                 "n": int(len(g))}
    return out
