#!/usr/bin/env python3
"""End-to-end real-world validation suite for the PyTorch BT-RNN MOR method.

Primary focus: validating the BT-constrained linear recurrent readout (BT-RNN) on a
23rd-order grid-connected LCL inverter + cable ladder + PWM delay + sensor filter plant
across open-loop fidelity, out-of-distribution real-world excitations, multi-seed
reproducibility, order convergence, and downstream closed-loop controller deployment
(tracking, disturbance rejection, sensor noise, weak-grid robustness, and HIL speed),
followed by full publication-ready tables and written analysis via `analysis_report.py`.

Run:
    python run_all.py
    python run_all.py --skip-sweeps     # faster run (~40 s) without sweeps
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import time
import warnings
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import scipy.io as sio
import scipy.linalg as la
import scipy.signal as sig
import torch

from analysis_report import generate_all_reports
from bt_rnn_core import (
    W0,
    balanced_truncation,
    bt_error_upper_bound,
    choose_order_from_bt_bound,
    finite_step_metrics,
    full_outputs,
    hankel_and_transforms,
    make_realworld_stress_excitations,
    normalized_response_metrics,
    numerator_from_theta,
    order_r_lower_bound,
    rom_ss_physical,
    routh_approximation,
    routh_stability_reduction,
    scale_ss,
    set_seed,
    ss_dcgain,
    ss_to_tf,
    stability_equation_reduction,
    tf_freqresp,
    train_bt_rnn,
    zoh_impulse_response,
    zoh_step_response,
)
from controller_design import (
    DEFAULT_I_REF,
    closed_loop_prediction_error,
    closed_loop_ss,
    design_pi,
    loop_analysis,
    simulate_disturbance,
    simulate_noise_rejection,
    simulate_step,
    step_metrics,
)
from get_transfer_functions import build_report, exact_full_plant_tf_scaled
from lcl_plant import LCLParams, build_plant, build_plant_with_disturbance, freqresp

warnings.filterwarnings("ignore")

DEFAULT_OUT = Path(__file__).resolve().parent.parent / "results"

ROM_ORDER = [
    "Proposed BT-RNN",
    "Balanced Truncation (BT)",
    "Gain-corrected BT",
    "Routh approximation",
    "Routh stability method",
    "Stability equation method",
]

COL = {
    "Full-order (oracle)": "#111111",
    "Proposed BT-RNN": "#e4262c",
    "Balanced Truncation (BT)": "#0072B2",
    "Gain-corrected BT": "#E69F00",
    "Routh approximation": "#009E73",
    "Routh stability method": "#7A3DB8",
    "Stability equation method": "#666666",
}

LS = {
    "Full-order (oracle)": "-",
    "Proposed BT-RNN": "-",
    "Balanced Truncation (BT)": "--",
    "Gain-corrected BT": "-.",
    "Routh approximation": ":",
    "Routh stability method": (0, (4, 1, 1, 1)),
    "Stability equation method": (0, (2, 1)),
}

SHORT = {
    "Full-order (oracle)": "Oracle",
    "Proposed BT-RNN": "BT-RNN",
    "Balanced Truncation (BT)": "BT",
    "Gain-corrected BT": "Gain-BT",
    "Routh approximation": "Routh\napprox",
    "Routh stability method": "Routh\nstab.",
    "Stability equation method": "Stab.\neqn.",
}

plt.rcParams.update({
    "font.size": 10,
    "axes.grid": True,
    "grid.alpha": 0.28,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "figure.dpi": 120,
    "savefig.dpi": 180,
    "savefig.bbox": "tight",
    "legend.frameon": False,
})


def bt_rom(ss, cache, r: int) -> Tuple[np.ndarray, np.ndarray]:
    Ar, Br, Cr, Dr = balanced_truncation(ss, r, cache)
    den = np.real_if_close(np.poly(np.linalg.eigvals(Ar)), tol=1000).astype(float)
    num_all, _ = sig.ss2tf(Ar, Br, Cr, Dr)
    num = np.real_if_close(num_all[0], tol=1000).astype(float)[-r:]
    return num / den[0], den / den[0]


def build_all_roms(
    ss,
    cache,
    numF: np.ndarray,
    denF: np.ndarray,
    gain: float,
    r: int,
    *,
    train_kw: Optional[Dict] = None,
    verbose: bool = False,
) -> Tuple[Dict[str, Tuple[np.ndarray, np.ndarray]], Dict[str, object], Dict[str, str]]:
    """Construct all 6 reduced models at order r (moment matching excluded)."""
    num_bt, den_bt = bt_rom(ss, cache, r)
    num_gain = num_bt.copy()
    num_gain[-1] = gain * den_bt[-1]

    th, th_ls, info = train_bt_rnn(ss, den_bt, gain, r, verbose=verbose, **(train_kw or {}))
    num_rnn = numerator_from_theta(th, info["den_nd"], info["omega_nd"], gain, r)
    num_ls = numerator_from_theta(th_ls, info["den_nd"], info["omega_nd"], gain, r)
    info["theta_adam"] = th
    info["theta_ls"] = th_ls
    info["num_ls"] = num_ls

    mods: Dict[str, Tuple[np.ndarray, np.ndarray]] = {
        "Proposed BT-RNN": (num_rnn, den_bt),
        "Balanced Truncation (BT)": (num_bt, den_bt),
        "Gain-corrected BT": (num_gain, den_bt),
    }
    method_errors: Dict[str, str] = {}

    def _add_classical(label: str, builder):
        try:
            q, p = builder()
            q = np.asarray(q, dtype=float).reshape(-1)
            p = np.asarray(p, dtype=float).reshape(-1)
            if len(p) != r + 1:
                raise ValueError(f"returned order {len(p)-1}, expected {r}")
            if not (np.all(np.isfinite(q)) and np.all(np.isfinite(p))):
                raise ValueError("non-finite coefficients")
            if np.max(np.abs(q)) > 1e14 or np.max(np.abs(p)) > 1e14:
                raise ValueError("severely ill-conditioned coefficients (>1e14)")
            mods[label] = (q, p)
        except Exception as exc:
            method_errors[label] = str(exc)
            if verbose:
                print(f"    WARNING: {label} skipped/failed at r={r}: {exc}")

    _add_classical("Routh approximation", lambda: routh_approximation(numF, denF, r))
    _add_classical("Routh stability method", lambda: routh_stability_reduction(numF, denF, r))
    _add_classical("Stability equation method", lambda: stability_equation_reduction(numF, denF, r))
    return mods, info, method_errors


def save_paper_response_figures(
    t: np.ndarray,
    y_full: np.ndarray,
    step_outputs: Dict[str, np.ndarray],
    output_dir: Path,
) -> None:
    """Publication-ready vector PDF + 600 DPI PNG open-loop step and error figures."""
    output_dir.mkdir(parents=True, exist_ok=True)
    valid_outputs = {
        k: v for k, v in step_outputs.items()
        if np.all(np.isfinite(v)) and np.max(np.abs(v)) < 10.0 * max(1.0, np.max(np.abs(y_full)))
    }
    errors = {k: y_full - v for k, v in valid_outputs.items()}

    rc = {
        "font.family": "serif",
        "font.serif": ["DejaVu Serif"],
        "font.size": 8,
        "axes.labelsize": 8,
        "xtick.labelsize": 7,
        "ytick.labelsize": 7,
        "legend.fontsize": 6.5,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "axes.linewidth": 0.7,
    }

    with plt.rc_context(rc):
        fig, axs = plt.subplots(2, 1, figsize=(7.0, 5.0), sharex=True)
        axs[0].plot(t * 1e3, y_full, color="black", lw=1.6, label="Full-order (n=23)", zorder=8)
        for name, y in valid_outputs.items():
            axs[0].plot(
                t * 1e3, y, color=COL.get(name, "#555"),
                linestyle=LS.get(name, "-"),
                lw=1.3 if "Proposed" in name else 0.95,
                label=name,
            )
            axs[1].plot(
                t * 1e3, errors[name] * 1e3, color=COL.get(name, "#555"),
                linestyle=LS.get(name, "-"),
                lw=1.3 if "Proposed" in name else 0.95,
                label=name,
            )
        axs[0].set(ylabel="Open-loop current (A/V)", xlim=(t[0] * 1e3, t[-1] * 1e3))
        axs[0].grid(alpha=0.25, linestyle=":")
        axs[1].axhline(0.0, color="black", lw=0.5)
        axs[1].set(xlabel="Time (ms)", ylabel="Error FOM - ROM (mA)", xlim=(t[0] * 1e3, t[-1] * 1e3))
        axs[1].grid(alpha=0.25, linestyle=":")
        handles, labels = axs[0].get_legend_handles_labels()
        fig.legend(handles, labels, loc="lower center", ncol=3, bbox_to_anchor=(0.5, 0.005), frameon=False)
        fig.subplots_adjust(left=0.11, right=0.985, top=0.98, bottom=0.17, hspace=0.22)
        fig.savefig(output_dir / "step_and_error_paper.pdf", bbox_inches="tight")
        fig.savefig(output_dir / "step_and_error_paper.png", dpi=600, bbox_inches="tight")
        plt.close(fig)

    with (output_dir / "step_and_error_data.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        names = list(valid_outputs.keys())
        w.writerow(["time_s", "full_order"] + [f"resp_{n}" for n in names] + [f"err_{n}" for n in names])
        for k in range(len(t)):
            w.writerow([t[k], y_full[k]] + [valid_outputs[n][k] for n in names] + [errors[n][k] for n in names])


def _method_slug(name: str) -> str:
    return "_".join("".join(ch.lower() if ch.isalnum() else " " for ch in name).split())


def _plot_digital_twin_panel(
    ax,
    m: str,
    rec: Dict[str, Any],
    oracle_rec: Dict[str, Any],
    i_ref: float,
    *,
    legend_fs: float = 7.0,
    show_ylabel: bool = False,
) -> None:
    if rec["pred_t"] is not None and np.all(np.isfinite(rec["pred_y"])):
        ax.plot(rec["pred_t"] * 1e3, rec["pred_y"], "--", color=COL.get(m, "#555"), label="Predicted (ROM)")
    if np.all(np.isfinite(rec["y"])) and np.max(np.abs(rec["y"])) < 20.0 * i_ref:
        ax.plot(rec["t"] * 1e3, rec["y"], color=COL.get(m, "#555"), lw=2.0, label="Actual (Full Plant)")
    ax.plot(oracle_rec["t"] * 1e3, oracle_rec["y"], "k:", label="Oracle")
    kw: Dict[str, Any] = dict(xlim=(0, 8), ylim=(0, 1.6 * i_ref), xlabel="Time [ms]", title=f"{m}\n(RMSE={rec['pred_rmse']:.3g} A)")
    if show_ylabel:
        kw["ylabel"] = "Grid current [A]"
    ax.set(**kw)
    ax.legend(fontsize=legend_fs)


def save_digital_twin_figure(
    cl_res: Dict[str, Dict[str, Any]],
    active_rom_names: List[str],
    i_ref: float,
    out_dir: Path,
) -> List[Path]:
    """Save 06b_predicted_vs_actual.{png,pdf} and one vector PDF per finite ROM method."""
    out_dir = Path(out_dir)
    dt_rom_names = [m for m in active_rom_names if m != "Routh stability method"]
    n_rom_plots = len(dt_rom_names)
    oracle_rec = cl_res["Full-order (oracle)"]

    with plt.rc_context({"pdf.fonttype": 42, "ps.fonttype": 42}):
        fig, ax = plt.subplots(1, n_rom_plots, figsize=(4.2 * n_rom_plots, 4.0), sharey=True)
        if n_rom_plots == 1:
            ax = [ax]
        for a_, m in zip(ax, dt_rom_names):
            _plot_digital_twin_panel(a_, m, cl_res[m], oracle_rec, i_ref, legend_fs=7.0, show_ylabel=False)
        fig.savefig(out_dir / "06b_predicted_vs_actual.png")
        fig.savefig(out_dir / "06b_predicted_vs_actual.pdf")
        plt.close(fig)

        panel_dir = out_dir / "digital_twin_panels"
        panel_dir.mkdir(parents=True, exist_ok=True)
        exported: List[Path] = [out_dir / "06b_predicted_vs_actual.png", out_dir / "06b_predicted_vs_actual.pdf"]
        for m in dt_rom_names:
            fig_i, ax_i = plt.subplots(figsize=(4.6, 3.6))
            _plot_digital_twin_panel(ax_i, m, cl_res[m], oracle_rec, i_ref, legend_fs=8.0, show_ylabel=True)
            pdf_path = panel_dir / f"06b_digital_twin_{_method_slug(m)}.pdf"
            fig_i.savefig(pdf_path)
            plt.close(fig_i)
            exported.append(pdf_path)
    return exported


def _batch_hil_speedup(
    sys_full, sys_rom, Kp_f, Ki_f, Kp_r, Ki_r, i_ref: float = DEFAULT_I_REF, B=2000, T=2000, dt=5e-6, reps=3
):
    def _bench(sys, Kp, Ki):
        Acl, B_ref, _, _, _ = closed_loop_ss(sys, Kp, Ki)
        n = Acl.shape[0]
        M = np.zeros((n + 1, n + 1))
        M[:n, :n] = Acl * dt
        M[:n, n:] = B_ref * dt
        E = la.expm(M)
        Ad = np.ascontiguousarray(E[:n, :n].T)
        Bd = E[:n, n:].T
        best = 1e9
        rng = np.random.default_rng(0)
        rr = rng.random((B, 1)) * i_ref
        for _ in range(reps):
            x = np.zeros((B, n))
            t0 = time.perf_counter()
            for _k in range(T):
                x = x @ Ad + rr * Bd
            best = min(best, time.perf_counter() - t0)
        return best

    t_full = _bench(sys_full, Kp_f, Ki_f)
    t_rom = _bench(sys_rom, Kp_r, Ki_r)
    return dict(t_full_s=t_full, t_rom_s=t_rom, speedup=t_full / max(t_rom, 1e-12), scenarios=B, steps=T)


def run_pipeline(
    *,
    out_dir: Path = DEFAULT_OUT,
    eps: float = 0.025,
    min_order: int = 2,
    i_ref: float = DEFAULT_I_REF,
    fc_spec: float = 250.0,
    pm_spec: float = 60.0,
    epochs: int = 600,
    lr: float = 0.02,
    seed: int = 2026,
    cpu: bool = False,
    skip_sweeps: bool = False,
) -> Dict[str, object]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    log = lambda *a: print(f"[{time.time()-t0:6.1f}s]", *a, flush=True)

    set_seed(seed)
    device = torch.device("cpu" if cpu or not torch.cuda.is_available() else "cuda")
    log(f"Device: {device} | Model: PyTorch TrainableBTReadout (fixed BT recurrence)")

    # ------------------------------------------------------------------ 1. Plant & Automatic Order Selection
    P0 = LCLParams()
    sysp, Bd_phys = build_plant_with_disturbance(P0)
    ss = scale_ss(sysp)
    gain = ss_dcgain(ss)
    n_full = sysp[0].shape[0]
    hsv, cache = hankel_and_transforms(ss)
    r, order_report = choose_order_from_bt_bound(hsv, eps, min_order=min_order)
    numF, denF = ss_to_tf(ss)

    log(
        f"Real-world LCL plant: n={n_full}, DC gain={gain:.4f} A/V -> auto order r={r} "
        f"(BT upper bound={order_report['bt_hinf_upper_bound']:.5g} <= eps={eps:g}; "
        f"universal lower bound sigma_(r+1)={order_report['universal_order_r_lower_bound']:.5g})"
    )
    if order_report["previous_order_bt_upper_bound"] is not None:
        log(f"  Minimality check: at r-1={r-1}, BT upper bound={order_report['previous_order_bt_upper_bound']:.5g} > {eps:g}")

    order_rows = [
        {
            "candidate_order_r": cr,
            "discarded_hsv_sum": float(np.sum(hsv[cr:])),
            "bt_hinf_upper_bound": bt_error_upper_bound(hsv, cr),
            "universal_hinf_lower_bound_sigma_r_plus_1": order_r_lower_bound(hsv, cr),
            "selected": cr == r,
        }
        for cr in range(1, len(hsv))
    ]
    with (out_dir / "order_selection.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(order_rows[0].keys()))
        w.writeheader()
        w.writerows(order_rows)

    f_grid = np.logspace(1.0, np.log10(5e3), 1000)
    w_grid = 2.0 * np.pi * f_grid
    Gf = freqresp(sysp, w_grid)
    Gmax = float(np.max(np.abs(Gf)))
    res_band = (f_grid >= 800.0) & (f_grid <= 3000.0)
    f_res_full = float(f_grid[res_band][np.argmax(np.abs(Gf[res_band]))])
    mag_res_full = float(np.max(np.abs(Gf[res_band])))

    # ------------------------------------------------------------------ 2. Train BT-RNN & Build All 6 ROMs
    log("Building all 6 ROMs and training PyTorch BT-RNN readout ...")
    mods, info, method_errors = build_all_roms(
        ss, cache, numF, denF, gain, r,
        train_kw=dict(epochs=epochs, lr=lr, seed=seed, device=device),
        verbose=True,
    )
    log(
        f"  PyTorch Adam val MSE={info['val_mse_adam']:.3e} vs LS oracle={info['val_mse_ls']:.3e} "
        f"| held-out test rel RMSE: Adam={info['test_metrics']['Adam_test_relative_RMSE']:.4e}, "
        f"LS={info['test_metrics']['LS_test_relative_RMSE']:.4e}"
    )

    ckpt_path = out_dir / f"trained_bt_rnn_order_{r}.pt"
    torch.save({
        "theta_dimensionless_ascending": info["theta_adam"],
        "state_dict": info["state_dict"],
        "Phi": info["Phi"],
        "Gamma": info["Gamma"],
        "b0_dimensionless": info["b0"],
        "feat_scale": info["feat_scale"],
        "BT_denominator_scaled_descending": mods["Proposed BT-RNN"][1],
        "RNN_numerator_scaled_descending": mods["Proposed BT-RNN"][0],
        "W0": W0,
        "omega_nd": info["omega_nd"],
        "DC_gain": gain,
        "reduced_order": r,
        "seed": seed,
        "description": "Fixed BT recurrence with PyTorch Adam-trained linear readout; not a nonlinear GRU/LSTM.",
    }, ckpt_path)

    with (out_dir / "training_history.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(info["history"][0].keys()))
        w.writeheader()
        w.writerows(info["history"])

    active_rom_names = [m for m in ROM_ORDER if m in mods]
    methods_all = ["Full-order (oracle)"] + active_rom_names

    roms: Dict[str, Dict[str, object]] = {}
    for m in active_rom_names:
        nu, de = mods[m]
        roms[m] = dict(
            num=nu,
            den=de,
            ss=rom_ss_physical(nu, de),
            stable=bool(np.all(np.roots(de).real < -1e-9)),
        )
    roms["Full-order (oracle)"] = dict(num=numF, den=denF, ss=sysp, stable=True)

    def Gof(m: str, w: np.ndarray) -> np.ndarray:
        return freqresp(sysp, w) if m == "Full-order (oracle)" else tf_freqresp(roms[m]["num"], roms[m]["den"], w)

    # ------------------------------------------------------------------ 3. Open-Loop Fidelity
    log("Evaluating open-loop fidelity (ISE, RISE, IAE, ITAE, H-inf, resonance peak) ...")
    t_ol, y_full_ol = zoh_step_response(sysp, T=0.04, dt=5e-6)
    _, h_full_ol = zoh_impulse_response(sysp, T=0.04, dt=5e-6)

    fid: Dict[str, Dict[str, object]] = {}
    step_outputs: Dict[str, np.ndarray] = {}
    ctrl_band = (f_grid >= 50.0) & (f_grid <= 1000.0)

    for m in active_rom_names:
        Gr = Gof(m, w_grid)
        err_f = np.abs(Gr - Gf)
        ph_err_deg = np.abs(np.degrees(np.angle(Gr / Gf)))
        f_res_r = float(f_grid[res_band][np.argmax(np.abs(Gr[res_band]))])
        mag_res_r = float(np.max(np.abs(Gr[res_band])))

        y_rom = zoh_step_response(roms[m]["ss"], T=0.04, dt=5e-6)[1] if roms[m]["stable"] else np.full_like(y_full_ol, np.nan)
        step_outputs[m] = y_rom
        sm = finite_step_metrics(y_full_ol, y_rom, h_full_ol, t_ol)
        dc_r = float(roms[m]["num"][-1] / roms[m]["den"][-1])

        fid[m] = {
            "method": m,
            "stable": roms[m]["stable"],
            **sm,
            "hinf_err": float(err_f.max()),
            "hinf_err_pct": float(100.0 * err_f.max() / Gmax),
            "ctrl_band_err": float(err_f[ctrl_band].max()),
            "ctrl_band_err_pct": float(100.0 * err_f[ctrl_band].max() / Gmax),
            "ctrl_band_phase_err_deg": float(np.max(ph_err_deg[ctrl_band])),
            "resonance_freq_err_pct": float(100.0 * abs(f_res_r - f_res_full) / f_res_full),
            "resonance_mag_err_db": float(abs(20.0 * np.log10(max(mag_res_r, 1e-12) / mag_res_full))),
            "dc_gain": dc_r,
            "dc_err_pct": float(100.0 * abs(dc_r - gain) / abs(gain)),
        }

    fid_rows = [fid[m] for m in active_rom_names]
    with (out_dir / "open_loop_fidelity.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(fid_rows[0].keys()))
        w.writeheader()
        w.writerows(fid_rows)
    save_paper_response_figures(t_ol, y_full_ol, step_outputs, out_dir / "paper_figures")

    # ------------------------------------------------------------------ 4. OOD Real-World Excitation Stress Tests
    log("Running out-of-distribution real-world excitation stress tests ...")
    dt_stress = 20e-6
    n_stress = 2000
    stress_inputs = make_realworld_stress_excitations(n_stress, dt_stress, seed=seed + 777)
    stress_results: Dict[str, Dict[str, Dict[str, float]]] = {}
    stress_waveforms: Dict[str, Dict[str, np.ndarray]] = {}

    for sname, u_sig in stress_inputs.items():
        U_batch = u_sig[None, :]
        y_ref = full_outputs(ss, U_batch, dt_stress * W0)[0]
        stress_results[sname] = {}
        stress_waveforms[sname] = {"Full-order (oracle)": y_ref, "_t": np.arange(n_stress) * dt_stress}
        for m in active_rom_names:
            if roms[m]["stable"]:
                y_m = full_outputs(scale_ss(roms[m]["ss"]), U_batch, dt_stress * W0)[0]
            else:
                y_m = np.full_like(y_ref, np.nan)
            stress_waveforms[sname][m] = y_m
            stress_results[sname][m] = normalized_response_metrics(y_ref, y_m)

    stress_rows = [
        {"scenario": sname, "method": m, **met}
        for sname, mdict in stress_results.items()
        for m, met in mdict.items()
    ]
    with (out_dir / "realworld_stress_tests.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(stress_rows[0].keys()))
        w.writeheader()
        w.writerows(stress_rows)

    # ------------------------------------------------------------------ 5. Multi-Seed Reproducibility (5 Seeds)
    log("Running multi-seed reproducibility test (5 seeds) ...")
    repro_seeds = [seed + k * 100 for k in range(5)]
    _, den_bt_main = bt_rom(ss, cache, r)
    repro_rows = []
    for sd in repro_seeds:
        th_s, _, inf_s = train_bt_rnn(
            ss, den_bt_main, gain, r,
            epochs=min(epochs, 450), lr=lr, seed=sd, device=device, verbose=False,
        )
        num_s = numerator_from_theta(th_s, inf_s["den_nd"], inf_s["omega_nd"], gain, r)
        Gr_s = tf_freqresp(num_s, den_bt_main, w_grid)
        _, y_s = zoh_step_response(rom_ss_physical(num_s, den_bt_main), T=0.04, dt=5e-6)
        sm_s = finite_step_metrics(y_full_ol, y_s, h_full_ol, t_ol)
        repro_rows.append({
            "seed": sd,
            "val_mse": inf_s["val_mse_adam"],
            "test_rel_RMSE": inf_s["test_metrics"]["Adam_test_relative_RMSE"],
            "step_ISE": sm_s["ISE"],
            "hinf_err_pct": float(100.0 * np.max(np.abs(Gr_s - Gf)) / Gmax),
            "ctrl_band_err_pct": float(100.0 * np.max(np.abs(Gr_s[ctrl_band] - Gf[ctrl_band])) / Gmax),
        })
    with (out_dir / "reproducibility.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(repro_rows[0].keys()))
        w.writeheader()
        w.writerows(repro_rows)

    # ------------------------------------------------------------------ 6. Closed-Loop Validation on Full Plant
    log(f"Running closed-loop validation (I_ref={i_ref:g} A step, PI tracking, digital-twin, grid sag, noise) ...")
    cl_res: Dict[str, Dict[str, Any]] = {}
    for m in methods_all:
        Kp, Ki, phic = design_pi(roms[m]["num"], roms[m]["den"], fc_spec, pm_spec)
        rec: Dict[str, Any] = dict(Kp=Kp, Ki=Ki, phic=phic)

        if m != "Full-order (oracle)" and roms[m]["stable"]:
            tp, yp, _ = simulate_step(roms[m]["ss"], Kp, Ki, amp=i_ref)
            rec["pred_t"], rec["pred_y"] = tp, yp
            rec["pred_metrics"] = step_metrics(tp, yp, amp=i_ref)
        else:
            rec["pred_t"], rec["pred_y"] = None, None

        tf, yf, uf = simulate_step(sysp, Kp, Ki, amp=i_ref)
        td, yd, ud, dm = simulate_disturbance(sysp, Bd_phys, Kp, Ki, v_sag=-10.0)
        nm = simulate_noise_rejection(sysp, Kp, Ki, sigma_n=0.02, seed=42)
        la_res = loop_analysis(sysp, Kp, Ki)

        rec.update(
            t=tf, y=yf, u=uf,
            metrics=step_metrics(tf, yf, amp=i_ref),
            loop=la_res,
            pred_rmse=closed_loop_prediction_error(rec["pred_y"], yf),
            dist_t=td, dist_y=yd, dist_u=ud, dist_metrics=dm,
            noise_metrics=nm,
        )
        cl_res[m] = rec
        log(
            f"  {m:26s} | stable={str(la_res['stable']):5s} fc={la_res['fc']:5.0f}Hz "
            f"PM={la_res['pm']:5.1f}deg GM={la_res['gm_db']:5.1f}dB Ms={la_res['Ms']:4.2f} "
            f"| sag_peak={dm['peak_dev_A']:.2f}A noise_u={nm['control_effort_rms_V']:.2f}V"
        )

    # Record exact FOM vs. BT-RNN controller design walkthrough numbers at wc = 2*pi*fc
    wc_spec = 2.0 * np.pi * fc_spec
    g_fom_fc = freqresp(sysp, np.array([wc_spec]))[0]
    g_rnn_fc = tf_freqresp(roms["Proposed BT-RNN"]["num"], roms["Proposed BT-RNN"]["den"], np.array([wc_spec]))[0]
    fom_vs_rom_design = {
        "fc_Hz": fc_spec,
        "PM_deg": pm_spec,
        "fom": {
            "mag_at_fc": float(abs(g_fom_fc)),
            "phase_at_fc_deg": float(np.degrees(np.angle(g_fom_fc))),
            "phic_deg": float(cl_res["Full-order (oracle)"]["phic"]),
            "Kp": float(cl_res["Full-order (oracle)"]["Kp"]),
            "Ki": float(cl_res["Full-order (oracle)"]["Ki"]),
        },
        "bt_rnn": {
            "mag_at_fc": float(abs(g_rnn_fc)),
            "phase_at_fc_deg": float(np.degrees(np.angle(g_rnn_fc))),
            "phic_deg": float(cl_res["Proposed BT-RNN"]["phic"]),
            "Kp": float(cl_res["Proposed BT-RNN"]["Kp"]),
            "Ki": float(cl_res["Proposed BT-RNN"]["Ki"]),
        },
    }

    valid_cl = {
        m: bool(
            cl_res[m]["loop"]["stable"]
            and np.isfinite(cl_res[m]["loop"]["pm"])
            and abs(cl_res[m]["loop"]["pm"] - pm_spec) < 60.0
        )
        for m in methods_all
    }

    # Weak-grid robustness sweep (Lg = 0.2 mH -> 10 mH, no retuning)
    log("Running weak-grid robustness sweep (Lg = 0.2 mH -> 10 mH) ...")
    Lg_list = np.linspace(0.2e-3, 10.0e-3, 17)
    rob = {m: dict(pole=[], pm=[], gm=[], Ms=[]) for m in methods_all}
    f_rob = np.logspace(0.5, np.log10(2e4), 2000)
    for Lg in Lg_list:
        sp = build_plant(replace(P0, Lg=float(Lg)))
        for m in methods_all:
            la_ = loop_analysis(sp, cl_res[m]["Kp"], cl_res[m]["Ki"], f=f_rob)
            rob[m]["pole"].append(la_["pole_max"])
            rob[m]["pm"].append(la_["pm"])
            rob[m]["gm"].append(la_["gm_db"])
            rob[m]["Ms"].append(la_["Ms"])

    weak_grid_summary = {
        m: {
            "all_stable": bool(all(p < 0.0 for p in rob[m]["pole"] if np.isfinite(p)) and len(rob[m]["pole"]) > 0),
            "min_pm_deg": float(np.nanmin(rob[m]["pm"])) if any(np.isfinite(rob[m]["pm"])) else float("nan"),
            "max_Ms": float(np.nanmax(rob[m]["Ms"])) if any(np.isfinite(rob[m]["Ms"])) else float("nan"),
            "min_gm_dB": float(np.nanmin(rob[m]["gm"])) if any(np.isfinite(rob[m]["gm"])) else float("nan"),
        }
        for m in methods_all
    }

    # ------------------------------------------------------------------ 7. Order Sweep & Design-Space Map
    sweep_r = list(range(3, 10))
    sweep = {m: [] for m in active_rom_names}
    sweep_ctrl = {m: [] for m in active_rom_names}
    sweep_dc = {m: [] for m in active_rom_names}
    FC_LIST = [100, 150, 200, 250, 300, 400]
    R_LIST = [3, 4, 5, 6, 7, 8]
    DM = {
        m: dict(pm=np.full((len(R_LIST), len(FC_LIST)), np.nan), ok=np.zeros((len(R_LIST), len(FC_LIST)), bool))
        for m in active_rom_names
    }

    if not skip_sweeps:
        log("Running order-sweep convergence (r=3..9) ...")
        for rr in sweep_r:
            mm, _, _ = build_all_roms(
                ss, cache, numF, denF, gain, rr,
                train_kw=dict(epochs=min(epochs, 350), lr=lr, n_train=48, n_val=16, n_test=20, seed=seed, device=device),
                verbose=False,
            )
            for m in active_rom_names:
                if m in mm:
                    Gr_ = tf_freqresp(mm[m][0], mm[m][1], w_grid)
                    e_ = np.abs(Gr_ - Gf)
                    sweep[m].append(float(e_.max()))
                    sweep_ctrl[m].append(float(e_[ctrl_band].max()))
                    sweep_dc[m].append(float(100.0 * abs(mm[m][0][-1] / mm[m][1][-1] - gain) / abs(gain)))
                else:
                    sweep[m].append(np.nan)
                    sweep_ctrl[m].append(np.nan)
                    sweep_dc[m].append(np.nan)

        log("Running closed-loop design-space map (order x bandwidth, 3 training seeds for BT-RNN) ...")
        dm_seeds = [seed + 11, seed + 12, seed + 13]
        for i, rr in enumerate(R_LIST):
            _, den_bt_ = bt_rom(ss, cache, rr)
            base, _, _ = build_all_roms(
                ss, cache, numF, denF, gain, rr,
                train_kw=dict(epochs=min(epochs, 300), lr=lr, n_train=48, n_val=16, n_test=16, seed=seed, device=device),
                verbose=False,
            )
            cand = {m: [base[m]] for m in base if m != "Proposed BT-RNN"}
            cand["Proposed BT-RNN"] = []
            for sd in dm_seeds:
                th_, _, inf_ = train_bt_rnn(
                    ss, den_bt_, gain, rr,
                    epochs=min(epochs, 300), lr=lr, n_train=48, n_val=16, n_test=16,
                    seed=sd, device=device, verbose=False,
                )
                cand["Proposed BT-RNN"].append(
                    (numerator_from_theta(th_, inf_["den_nd"], inf_["omega_nd"], gain, rr), den_bt_)
                )
            for m, lst in cand.items():
                if m not in DM:
                    continue
                for j, fcx in enumerate(FC_LIST):
                    pms, oks = [], []
                    for nu_, de_ in lst:
                        Kp_, Ki_, _ = design_pi(nu_, de_, fcx, pm_spec)
                        La = loop_analysis(sysp, Kp_, Ki_, f=f_rob)
                        pms.append(La["pm"])
                        oks.append(bool(La["stable"] and np.isfinite(La["pm"])))
                    DM[m]["ok"][i, j] = all(oks)
                    DM[m]["pm"][i, j] = float(np.nanmax(np.abs(np.array(pms) - pm_spec))) if all(np.isfinite(pms)) else np.nan

    # ------------------------------------------------------------------ 8. HIL Speed Benchmark
    log("Benchmarking batch closed-loop simulation speed (23 states -> r states) ...")
    speed_info = _batch_hil_speedup(
        sysp, roms["Proposed BT-RNN"]["ss"],
        cl_res["Full-order (oracle)"]["Kp"], cl_res["Full-order (oracle)"]["Ki"],
        cl_res["Proposed BT-RNN"]["Kp"], cl_res["Proposed BT-RNN"]["Ki"],
        i_ref=i_ref,
    )
    log(
        f"  Speedup: full={speed_info['t_full_s']:.2f}s, BT-RNN(r={r})={speed_info['t_rom_s']:.2f}s "
        f"-> {speed_info['speedup']:.1f}x faster"
    )

    # ------------------------------------------------------------------ 9. Export Consolidated Tables & JSON
    cl_table = []
    for m in methods_all:
        L = cl_res[m]["loop"]
        M_ = cl_res[m]["metrics"]
        D_ = cl_res[m]["dist_metrics"]
        N_ = cl_res[m]["noise_metrics"]
        row = dict(
            method=m,
            Kp=cl_res[m]["Kp"],
            Ki=cl_res[m]["Ki"],
            closed_loop_stable=bool(L["stable"]),
            achieved_fc_Hz=L["fc"],
            achieved_PM_deg=L["pm"],
            achieved_GM_dB=L["gm_db"],
            Ms=L["Ms"],
            Mt=L["Mt"],
            overshoot_pct=M_["overshoot"],
            settling_ms=M_["settling"] * 1e3,
            rise_ms=M_["rise"] * 1e3,
            IAE_mAs=M_["IAE"] * 1e3,
            ITAE=M_["ITAE"],
            cl_pred_RMSE=cl_res[m]["pred_rmse"],
            sag_peak_dev_A=D_["peak_dev_A"],
            sag_recovery_ms=D_["recovery_ms"],
            sag_dist_IAE_mAs=D_["dist_IAE"] * 1e3 if np.isfinite(D_["dist_IAE"]) else np.nan,
            noise_i_rms_A=N_["current_noise_rms_A"],
            noise_u_rms_V=N_["control_effort_rms_V"],
        )
        if m in fid:
            row.update({k: v for k, v in fid[m].items() if k != "method"})
        cl_table.append(row)

    keys = list(dict.fromkeys(k for rw in cl_table for k in rw))
    with (out_dir / "summary_table.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(cl_table)

    numF_exact_s, denF_exact_s = exact_full_plant_tf_scaled(P0)
    _, tf_payload = build_report(
        P0,
        numF_exact_s,
        denF_exact_s,
        roms["Proposed BT-RNN"]["num"],
        roms["Proposed BT-RNN"]["den"],
        "Proposed BT-RNN (in-pipeline)",
        sysp=sysp,
    )

    summary = {
        "plant": "23rd-order Grid-Connected LCL Inverter + Cable Ladder + PWM Delay + Sensor Filter",
        "original_order": n_full,
        "reduced_order": int(r),
        "dc_gain": gain,
        "order_selection": {
            **order_report,
            "hankel_singular_values": hsv.tolist(),
            "bound_certifies": "standard Balanced Truncation ROM only; BT-RNN validated independently",
        },
        "transfer_functions": tf_payload,
        "comparison_method_errors": method_errors,
        "bt_rnn_training": {
            "val_mse_zero": info["val_mse_zero"],
            "val_mse_adam": info["val_mse_adam"],
            "val_mse_ls": info["val_mse_ls"],
            "test_input_metrics": info["test_metrics"],
            "recurrence_equivalence_err": info["recurrence_equivalence_err"],
            "checkpoint": str(ckpt_path),
        },
        "open_loop_fidelity": fid,
        "realworld_stress_tests": stress_results,
        "reproducibility_5_seeds": repro_rows,
        "closed_loop_spec": {
            "i_ref_A": float(i_ref),
            "fc_Hz": fc_spec,
            "PM_deg": pm_spec,
            "grid_sag_V": -10.0,
            "sensor_noise_sigma_A": 0.02,
        },
        "fom_vs_rom_design": fom_vs_rom_design,
        "weak_grid_summary": weak_grid_summary,
        "closed_loop_table": cl_table,
        "hil_speedup": speed_info,
        "runtime_seconds": time.time() - t0,
    }
    with (out_dir / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, default=float)

    # ------------------------------------------------------------------ 10. Figures
    log("Generating diagnostic figures & full publication analysis report ...")
    mcol = lambda m: dict(color=COL.get(m, "#555"), ls=LS.get(m, "-"), lw=2.1 if "Proposed" in m else 1.25)

    # 01: Poles, HSV, Automatic Order Selection
    fig, ax = plt.subplots(1, 3, figsize=(16, 4.3))
    ev = np.linalg.eigvals(sysp[0]) / (2.0 * np.pi * 1e3)
    evr = np.roots(roms["Proposed BT-RNN"]["den"])
    ax[0].scatter(ev.real, ev.imag, s=28, c="k", label=f"Full order (n={n_full})")
    ax[0].scatter(evr.real, evr.imag, s=110, marker="x", c=COL["Proposed BT-RNN"], lw=2.2, label=f"BT / BT-RNN poles (r={r})")
    ax[0].set_xlim(-6.5, 0.3); ax[0].set_ylim(-30, 30)
    ax[0].set(xlabel="Re(s) [kHz]", ylabel="Im(s) [kHz]", title="Dominant poles preserved by BT")
    ax[0].legend(loc="lower left", fontsize=8)

    k_idx = np.arange(1, len(hsv) + 1)
    ax[1].semilogy(k_idx, hsv, "o-", color="#0072B2")
    ax[1].axvline(r + 0.5, color="tab:green", ls="-.", label=f"cutoff r={r}")
    ax[1].set(xlabel="index j", ylabel=r"Hankel singular value $\sigma_j$", title="HSV spectrum", ylim=(1e-12, 3))
    ax[1].legend(fontsize=8)

    rs = np.arange(1, min(14, len(hsv)))
    ax[2].semilogy(rs, [bt_error_upper_bound(hsv, int(i)) for i in rs], "s-", color="#E69F00", label=r"BT upper: $2\sum_{j>r}\sigma_j$")
    ax[2].semilogy(rs, [order_r_lower_bound(hsv, int(i)) for i in rs], "o--", color="#0072B2", label=r"Lower: $\sigma_{r+1}$")
    ax[2].axhline(eps, color="k", ls=":", label=rf"$\varepsilon={eps:g}$ A/V")
    ax[2].axvline(r, color="tab:green", ls="-.")
    ax[2].set(xlabel="reduced order r", ylabel=r"$\mathcal{H}_\infty$ bound [A/V]", title=f"Automatic order selection -> r={r}", ylim=(1e-8, 5))
    ax[2].legend(fontsize=8)
    fig.suptitle(f"23rd-Order LCL Inverter Plant -> Automatic BT Order Selection (r={r})", fontweight="bold", y=1.03)
    fig.savefig(out_dir / "01_plant_poles_hsv.png")
    plt.close(fig)

    # 02: Bode & Frequency Error
    fig, ax = plt.subplots(3, 1, figsize=(10.5, 9.8), sharex=True)
    ax[0].semilogx(f_grid, 20 * np.log10(np.abs(Gf)), "k", lw=2.4, label=f"Full order (n={n_full})")
    ax[1].semilogx(f_grid, np.degrees(np.unwrap(np.angle(Gf))), "k", lw=2.4)
    for m in active_rom_names:
        Gr = Gof(m, w_grid)
        ax[0].semilogx(f_grid, 20 * np.log10(np.abs(Gr) + 1e-30), label=m, **mcol(m))
        ax[1].semilogx(f_grid, np.degrees(np.unwrap(np.angle(Gr))), **mcol(m))
        ax[2].loglog(f_grid, np.abs(Gr - Gf) / Gmax * 100.0, label=m, **mcol(m))
    ax[0].set(ylim=(-70, 10), ylabel="|G(jw)| [dB A/V]", title=f"Frequency-Domain Fidelity Across All Methods (r={r})")
    ax[0].legend(ncol=2, fontsize=8)
    ax[1].set(ylabel="Phase [deg]")
    ax[2].set(ylabel="|G - Gr| / max|G| [%]", xlabel="Frequency [Hz]", ylim=(1e-3, 1e4))
    ax[2].axvspan(50, 1000, color="tab:green", alpha=0.08)
    ax[2].axvline(f_res_full, color="tab:red", ls=":", alpha=0.5)
    ax[2].text(60, 2e3, "Control band (50 Hz - 1 kHz)", color="tab:green", fontsize=8)
    ax[2].text(f_res_full * 1.05, 5e2, f"LCL resonance ({f_res_full/1e3:.2f} kHz)", color="tab:red", fontsize=8)
    fig.savefig(out_dir / "02_bode_comparison.png")
    plt.close(fig)

    # 03: Order Sweep Convergence
    if not skip_sweeps:
        fig, ax = plt.subplots(1, 3, figsize=(16, 4.3))
        for m in active_rom_names:
            kw = {k_: v for k_, v in mcol(m).items() if k_ != "ls"}
            ax[0].semilogy(sweep_r, np.array(sweep[m]) / Gmax * 100.0, "o-", label=m, **kw)
            ax[1].semilogy(sweep_r, np.array(sweep_ctrl[m]) / Gmax * 100.0, "o-", label=m, **kw)
            ax[2].semilogy(sweep_r, np.maximum(sweep_dc[m], 1e-8), "o-", label=m, **kw)
        titles = ["Full-band max error [% of max|G|]", "Control-band (50-1000 Hz) max error [%]", "DC-gain error [%] (floor 1e-8)"]
        for a_, t_ in zip(ax, titles):
            a_.axvline(r, color="tab:green", ls="-.", alpha=0.6)
            a_.set(xlabel="Reduced order r", title=t_)
        ax[0].set_ylim(1e-3, 1e4); ax[1].set_ylim(1e-3, 1e4); ax[0].legend(fontsize=8)
        fig.suptitle("BT-RNN vs Classical Baselines: Model Error Across Reduced Orders", fontweight="bold", y=1.03)
        fig.savefig(out_dir / "03_error_vs_order.png")
        plt.close(fig)

    # 04: Open-Loop Step Response & Error
    fig, ax = plt.subplots(1, 2, figsize=(14, 4.5))
    ax[0].plot(t_ol * 1e3, y_full_ol, "k", lw=2.3, label="Full order (n=23)")
    for m in active_rom_names:
        y_ = step_outputs[m]
        if np.all(np.isfinite(y_)) and np.max(np.abs(y_)) < 10.0:
            ax[0].plot(t_ol * 1e3, y_, label=m, **mcol(m))
            ax[1].plot(t_ol * 1e3, (y_full_ol - y_) * 1e3, label=m, **mcol(m))
    ax[0].set(xlabel="Time [ms]", ylabel="Current [A/V]", title="Open-Loop Unit-Step Response")
    ax[0].legend(fontsize=8)
    ax[1].axhline(0.0, color="k", lw=0.6)
    ax[1].set(xlabel="Time [ms]", ylabel="Error FOM - ROM [mA]", title="Open-Loop Step Error")
    fig.savefig(out_dir / "04_open_loop_step.png")
    plt.close(fig)

    # 04b: OOD Real-World Excitation Stress Tests
    fig, ax = plt.subplots(2, 2, figsize=(14, 7.5))
    for a_, (sname, wf) in zip(ax.flat, stress_waveforms.items()):
        t_s = wf["_t"] * 1e3
        y_ref = wf["Full-order (oracle)"]
        a_.plot(t_s, y_ref, "k", lw=2.0, label="Full order")
        for m in active_rom_names:
            ym = wf[m]
            if np.all(np.isfinite(ym)) and np.max(np.abs(ym)) < 10.0 * max(1.0, np.max(np.abs(y_ref))):
                rel_pct = stress_results[sname][m]["relative_RMSE"] * 100.0
                a_.plot(t_s, ym, label=f"{SHORT.get(m, m).replace(chr(10), ' ')} ({rel_pct:.2f}%)", **mcol(m))
        a_.set(title=sname, xlabel="Time [ms]", ylabel="Grid current [A]")
        a_.legend(fontsize=7, loc="upper right")
    fig.suptitle("Out-of-Distribution Real-World Excitation Stress Tests (Unseen Waveforms)", fontweight="bold", y=1.02)
    fig.tight_layout()
    fig.savefig(out_dir / "04b_realworld_excitations.png")
    plt.close(fig)

    # 05: PyTorch Training, Held-Out Test & Multi-Seed Reproducibility
    H = info["history"]
    fig, ax = plt.subplots(1, 3, figsize=(16, 4.3))
    ep_arr = [h["epoch"] for h in H]
    ax[0].semilogy(ep_arr, [h["train_mse_normalized"] for h in H], label="Train MSE")
    ax[0].semilogy(ep_arr, [h["validation_mse_normalized"] for h in H], label="Validation MSE")
    ax[0].axhline(info["val_mse_ls"], color="k", ls=":", label="LS oracle")
    ax[0].set(xlabel="Epoch", ylabel="Normalized MSE", title="PyTorch Adam Training (Fixed BT Recurrence)")
    ax[0].legend(fontsize=8)

    tm = info["test_metrics"]
    ax[1].bar(
        ["Zero init\n(val)", "BT-RNN\n(val)", "LS oracle\n(val)", "BT-RNN\n(test)", "LS oracle\n(test)"],
        [
            math.sqrt(info["val_mse_zero"]),
            math.sqrt(info["val_mse_adam"]),
            math.sqrt(info["val_mse_ls"]),
            tm["Adam_test_normalized_RMSE"],
            tm["LS_test_normalized_RMSE"],
        ],
        color=["#bbb", COL["Proposed BT-RNN"], "#333", "#e85d61", "#666"],
    )
    ax[1].set_yscale("log")
    ax[1].set(ylabel="Normalized RMSE", title="Validation & Held-Out Test Generalization")

    seeds_lbl = [str(row["seed"]) for row in repro_rows]
    ax[2].bar(seeds_lbl, [row["test_rel_RMSE"] * 100.0 for row in repro_rows], color=COL["Proposed BT-RNN"])
    ax[2].set(xlabel="Random seed", ylabel="Held-out relative RMSE [%]", title="Multi-Seed Reproducibility (5 Seeds)")
    fig.savefig(out_dir / "05_training_and_reproducibility.png")
    plt.close(fig)

    # 06: Closed-Loop Step & Grid-Voltage Sag Disturbance Rejection
    fig, ax = plt.subplots(1, 3, figsize=(17, 4.6))
    for m in methods_all:
        if valid_cl[m]:
            ax[0].plot(cl_res[m]["t"] * 1e3, cl_res[m]["y"], label=m, **mcol(m))
            ax[1].plot(cl_res[m]["dist_t"] * 1e3, cl_res[m]["dist_y"], **mcol(m))
            ax[2].plot(cl_res[m]["t"] * 1e3, cl_res[m]["u"], **mcol(m))
        else:
            ax[0].plot([], [], label=f"{m} (UNSTABLE)", **mcol(m))
    ax[0].axhline(i_ref, color="gray", lw=0.6)
    ax[0].set(
        xlim=(0, 10), ylim=(0, 1.55 * i_ref),
        xlabel="Time [ms]", ylabel="Grid current [A]",
        title=f"Closed-Loop {i_ref:g} A Reference Step (Full Plant)",
    )
    ax[0].legend(fontsize=7)
    ax[1].axhline(0.0, color="gray", lw=0.6)
    ax[1].set(xlim=(0, 12), xlabel="Time [ms]", ylabel="Current deviation [A]", title="Grid-Voltage Sag Rejection (-10 V Step)")
    ax[2].set(xlim=(0, 8), xlabel="Time [ms]", ylabel="Inverter voltage [V]", title=f"Controller Effort ({i_ref:g} A Step)")
    fig.savefig(out_dir / "06_closed_loop_and_disturbance.png")
    plt.close(fig)

    # 06b: Digital-Twin Fidelity (Predicted vs Actual Closed Loop)
    save_digital_twin_figure(cl_res, active_rom_names, i_ref, out_dir)

    # 07: Loop Margins & Sensitivity
    fig, ax = plt.subplots(1, 3, figsize=(17, 4.6))
    for m in methods_all:
        if not valid_cl[m]:
            continue
        Lr = cl_res[m]["loop"]
        ax[0].semilogx(Lr["f"], 20 * np.log10(np.abs(Lr["L"])), label=m, **mcol(m))
        ax[1].semilogx(Lr["f"], np.degrees(np.unwrap(np.angle(Lr["L"]))), **mcol(m))
        ax[2].semilogx(Lr["f"], 20 * np.log10(np.abs(Lr["S"])), **mcol(m))
    ax[0].axhline(0, color="gray", lw=0.7); ax[0].set(xlim=(10, 1e4), ylim=(-60, 40), xlabel="Frequency [Hz]", title="Open-Loop Gain |L| [dB]")
    ax[0].legend(fontsize=7)
    ax[1].axhline(-180, color="r", lw=0.7); ax[1].set(xlim=(10, 1e4), xlabel="Frequency [Hz]", title="Open-Loop Phase [deg]")
    ax[2].axhline(6, color="r", ls=":", lw=0.8, label="Ms = 2 (6 dB)"); ax[2].set(xlim=(10, 1e4), xlabel="Frequency [Hz]", title="Sensitivity |S| [dB]")
    ax[2].legend(fontsize=8)
    fig.savefig(out_dir / "07_loop_margins.png")
    plt.close(fig)

    # 08: Weak-Grid Robustness Sweep
    fig, ax = plt.subplots(1, 3, figsize=(17, 4.4))
    for m in methods_all:
        lab = m if valid_cl[m] else f"{m} (unstable)"
        ax[0].plot(Lg_list * 1e3, rob[m]["pole"], **mcol(m), label=lab)
        if valid_cl[m]:
            ax[1].plot(Lg_list * 1e3, rob[m]["pm"], **mcol(m))
            ax[2].plot(Lg_list * 1e3, np.minimum(rob[m]["Ms"], 20.0), **mcol(m))
    ax[0].axhline(0, color="r", lw=1.0); ax[0].set_yscale("symlog", linthresh=50)
    ax[0].set(title="Max Closed-Loop Pole Real Part [1/s]", xlabel="Grid inductance Lg [mH]")
    ax[0].legend(fontsize=7)
    ax[1].set(title="Phase Margin vs Grid Impedance [deg]", xlabel="Grid inductance Lg [mH]")
    ax[2].set(title="Peak Sensitivity Ms (clipped at 20)", xlabel="Grid inductance Lg [mH]")
    for a_ in ax:
        a_.axvline(1.0, color="gray", ls=":")
    fig.suptitle("Weak-Grid Robustness Without Retuning (Nominal Lg = 1.0 mH)", fontweight="bold", y=1.03)
    fig.savefig(out_dir / "08_weak_grid_robustness.png")
    plt.close(fig)

    # 09: Design-Space Map
    if not skip_sweeps:
        fig, ax = plt.subplots(1, n_rom_plots, figsize=(4.3 * n_rom_plots, 4.5), sharey=True)
        if n_rom_plots == 1:
            ax = [ax]
        for a_, m in zip(ax, active_rom_names):
            pmE, ok = DM[m]["pm"], DM[m]["ok"]
            show = np.where(ok, np.clip(pmE, 0, 40), np.nan)
            a_.imshow(show, cmap="RdYlGn_r", vmin=0, vmax=40, aspect="auto", origin="lower")
            for i in range(len(R_LIST)):
                for j in range(len(FC_LIST)):
                    if ok[i, j]:
                        a_.text(j, i, f"{pmE[i, j]:.0f}", ha="center", va="center", fontsize=8)
                    else:
                        a_.add_patch(plt.Rectangle((j - 0.5, i - 0.5), 1, 1, color="#555", alpha=0.85))
                        a_.text(j, i, "x", ha="center", va="center", color="w", fontsize=11, fontweight="bold")
            a_.set_xticks(range(len(FC_LIST))); a_.set_xticklabels(FC_LIST)
            a_.set_yticks(range(len(R_LIST))); a_.set_yticklabels(R_LIST)
            a_.set(xlabel="Target crossover [Hz]", title=m)
            a_.grid(False)
        ax[0].set_ylabel("Reduced order r")
        fig.suptitle(f"Design-Space Map: |Achieved - Target PM| [deg] (Target {pm_spec:.0f} deg; x = Unstable)", fontweight="bold", y=1.04)
        fig.savefig(out_dir / "09_design_space_map.png")
        plt.close(fig)

    # Generate all 5 publication tables, LaTeX tables, Figure 10, and ANALYSIS_REPORT.md
    generate_all_reports(summary, out_dir)

    # 11: MATLAB / Simulink export
    mat = dict(
        A_full=sysp[0], B_full=sysp[1], B_dist_full=Bd_phys, C_full=sysp[2], D_full=sysp[3],
        W0=W0, reduced_order=r, dc_gain=gain, hsv=hsv,
        spec_I_ref_A=float(i_ref), spec_fc_Hz=fc_spec, spec_PM_deg=pm_spec,
        methods=np.array(methods_all, dtype=object),
    )
    for i, m in enumerate(methods_all):
        key = f"m{i}"
        mat[f"{key}_name"] = m
        mat[f"{key}_Kp"] = cl_res[m]["Kp"]
        mat[f"{key}_Ki"] = cl_res[m]["Ki"]
        mat[f"{key}_py_t"] = cl_res[m]["t"][::10]
        mat[f"{key}_py_y"] = cl_res[m]["y"][::10]
        mat[f"{key}_dist_y"] = cl_res[m]["dist_y"][::10]
        if m != "Full-order (oracle)":
            mat[f"{key}_num_scaled"] = roms[m]["num"]
            mat[f"{key}_den_scaled"] = roms[m]["den"]
            A_, B_, C_, D_ = roms[m]["ss"]
            mat[f"{key}_A"], mat[f"{key}_B"], mat[f"{key}_C"], mat[f"{key}_D"] = A_, B_, C_, D_
    sio.savemat(out_dir / "bt_rnn_lcl_results.mat", mat)

    log(f"Completed in {time.time() - t0:.1f}s. All artifacts saved to: {out_dir.resolve()}")
    return dict(
        out_dir=out_dir, P0=P0, sysp=sysp, Bd_phys=Bd_phys, ss=ss, gain=gain,
        n_full=n_full, hsv=hsv, r=r, i_ref=i_ref, order_report=order_report,
        f_grid=f_grid, w_grid=w_grid, Gf=Gf, Gmax=Gmax, f_res_full=f_res_full,
        roms=roms, active_rom_names=active_rom_names, methods_all=methods_all,
        fid=fid, step_outputs=step_outputs, t_ol=t_ol, y_full_ol=y_full_ol,
        stress_results=stress_results, stress_waveforms=stress_waveforms,
        repro_rows=repro_rows, cl_res=cl_res, valid_cl=valid_cl,
        Lg_list=Lg_list, rob=rob, weak_grid_summary=weak_grid_summary,
        fom_vs_rom_design=fom_vs_rom_design, DM=DM, R_LIST=R_LIST, FC_LIST=FC_LIST,
        speed_info=speed_info, info=info, summary=summary,
    )


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Real-world BT-RNN MOR + closed-loop validation suite")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    p.add_argument("--eps", type=float, default=0.025, help="BT H-infinity upper-bound tolerance [A/V]")
    p.add_argument("--min-order", type=int, default=2)
    p.add_argument("--i-ref", type=float, default=DEFAULT_I_REF, help="Closed-loop reference current step [A] (default 25.0 A)")
    p.add_argument("--fc", type=float, default=250.0, help="Closed-loop target crossover [Hz]")
    p.add_argument("--pm", type=float, default=60.0, help="Closed-loop target phase margin [deg]")
    p.add_argument("--epochs", type=int, default=600)
    p.add_argument("--lr", type=float, default=0.02)
    p.add_argument("--seed", type=int, default=2026)
    p.add_argument("--cpu", action="store_true", help="Force CPU execution")
    p.add_argument("--skip-sweeps", action="store_true", help="Skip order sweep & design-space map for faster runs")
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    run_pipeline(
        out_dir=args.out,
        eps=args.eps,
        min_order=args.min_order,
        i_ref=args.i_ref,
        fc_spec=args.fc,
        pm_spec=args.pm,
        epochs=args.epochs,
        lr=args.lr,
        seed=args.seed,
        cpu=args.cpu,
        skip_sweeps=args.skip_sweeps,
    )