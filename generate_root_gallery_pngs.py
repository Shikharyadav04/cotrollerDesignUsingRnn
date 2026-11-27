#!/usr/bin/env python3
"""Generate updated 25 A showcase figures (A, B, C, E) and the new Parameter & TF
Summary figure (F_parameters_and_tf_summary.png) in the project root directory.

Reads live parameters from results/summary.json and results/bt_rnn_lcl_results.mat
without overwriting summary/CSV benchmark artifacts.
"""
from __future__ import annotations

import json
import math
import sys
from dataclasses import replace
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
PY_DIR = str(ROOT / "python")
if PY_DIR not in sys.path:
    sys.path.insert(0, PY_DIR)

from bt_rnn_core import W0, scale_ss, ss_to_tf, tf_freqresp  # noqa: E402
from controller_design import simulate_disturbance, simulate_step  # noqa: E402
from get_transfer_functions import (  # noqa: E402
    exact_full_plant_tf_scaled,
    load_saved_btrnn_tf,
    scaled_tf_to_physical,
    tf_eval,
)
from lcl_plant import LCLParams, build_plant_with_disturbance, freqresp  # noqa: E402

NAVY = "#1f2a44"
RED = "#e4262c"
TEAL = "#0a9396"
AMBER = "#e69f00"
GREY = "#8a8f98"
GREEN = "#059669"

plt.rcParams.update({
    "font.size": 10.2,
    "axes.grid": True,
    "grid.alpha": 0.25,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "savefig.dpi": 180,
    "savefig.bbox": "tight",
    "legend.frameon": False,
    "axes.titleweight": "bold",
    "axes.titlesize": 11.2,
})


def build_all_root_pngs() -> None:
    S = json.loads((RESULTS / "summary.json").read_text(encoding="utf-8"))
    cl_map = {row["method"]: row for row in S["closed_loop_table"]}
    osel = S["order_selection"]
    fid = S["open_loop_fidelity"]
    stress = S["realworld_stress_tests"]
    wg = S["weak_grid_summary"]
    spec = S["closed_loop_spec"]

    i_ref = float(spec["i_ref_A"])
    n_full = int(S["original_order"])
    r = int(S["reduced_order"])
    hsv = np.asarray(osel["hankel_singular_values"], dtype=float)

    P0 = LCLParams()
    sysp, Bd = build_plant_with_disturbance(P0)
    ss_scaled = scale_ss(sysp)
    loaded = load_saved_btrnn_tf(RESULTS)
    if loaded is None:
        raise FileNotFoundError("Could not find saved BT-RNN TF in results/bt_rnn_lcl_results.mat or .pt")
    num_rnn_s, den_rnn_s, _ = loaded

    fom_cl = cl_map["Full-order (oracle)"]
    rnn_cl = cl_map["Proposed BT-RNN"]

    # ------------------------------------------------------------------ A_reduction.png
    fig, ax = plt.subplots(1, 2, figsize=(13.2, 4.6))
    k = np.arange(1, len(hsv) + 1)
    ax[0].bar(k[:r], hsv[:r], color=RED, label=f"kept (r={r})")
    ax[0].bar(k[r:], hsv[r:], color=GREY, label="discarded")
    ax[0].set_yscale("log")
    ax[0].set_ylim(1e-12, 3.0)
    ax[0].set(
        xlabel="state index",
        ylabel="Hankel singular value",
        title=f'The plant is "effectively" {r}th order (23 -> {r})',
    )
    ax[0].annotate(
        f"6x drop\n({hsv[r-1]:.4f} -> {hsv[r]:.4f})",
        xy=(r + 1, hsv[r]),
        xytext=(r + 3.2, 0.08),
        arrowprops=dict(arrowstyle="->", color=NAVY, lw=1.1),
        fontsize=8.8,
        color=NAVY,
        fontweight="bold",
    )
    ax[0].legend(fontsize=9.5)

    ev = np.linalg.eigvals(sysp[0]) / (2.0 * np.pi * 1e3)
    evr = np.roots(den_rnn_s)
    ax[1].scatter(ev.real, ev.imag, s=36, c=GREY, label=f"full order (n={n_full})")
    ax[1].scatter(evr.real, evr.imag, s=135, marker="x", c=RED, lw=2.4, label=f"BT-RNN model (r={r})")
    ax[1].set(
        xlim=(-6.5, 0.3),
        ylim=(-30, 30),
        xlabel="Re(s) [kHz]",
        ylabel="Im(s) [kHz]",
        title="Dominant dynamics kept, fast modes removed",
    )
    ax[1].legend(loc="lower left", fontsize=9.5)
    fig.tight_layout()
    fig.savefig(ROOT / "A_reduction.png")
    plt.close(fig)

    # ------------------------------------------------------------------ B_fidelity.png
    f_grid = np.logspace(1.0, np.log10(5e3), 1200)
    w_grid = 2.0 * np.pi * f_grid
    Gf = freqresp(sysp, w_grid)
    Gr = tf_freqresp(num_rnn_s, den_rnn_s, w_grid)

    fig, ax = plt.subplots(3, 1, figsize=(11.0, 8.6), sharex=True, gridspec_kw={"height_ratios": [2.2, 2.0, 1.3]})
    ax[0].semilogx(f_grid, 20.0 * np.log10(np.abs(Gf)), c=NAVY, lw=2.8, label=f"Full order (n={n_full})")
    ax[0].semilogx(f_grid, 20.0 * np.log10(np.abs(Gr)), c=RED, lw=2.0, ls="--", label=f"BT-RNN model (r={r})")
    ax[0].set(
        ylabel="magnitude [dB]",
        ylim=(-45, 6),
        title=f"Frequency response: {r} states reproduce the {n_full}-state plant (incl. 1715.1 Hz LCL resonance)",
    )
    ax[0].legend(loc="lower left", fontsize=9.5)

    ax[1].semilogx(f_grid, np.degrees(np.unwrap(np.angle(Gf))), c=NAVY, lw=2.8)
    ax[1].semilogx(f_grid, np.degrees(np.unwrap(np.angle(Gr))), c=RED, lw=2.0, ls="--")
    ax[1].set(ylabel="phase [deg]")

    mag_err_db = 20.0 * np.log10(np.abs(Gr) / np.abs(Gf))
    ax[2].semilogx(f_grid, mag_err_db, c=TEAL, lw=1.9)
    ax[2].axhline(0.0, c="k", lw=0.6)
    ax[2].axvspan(50.0, 1000.0, color=TEAL, alpha=0.08)
    cb = fid["Proposed BT-RNN"]
    ax[2].text(
        60.0,
        2.3,
        f"control band 50 Hz-1 kHz\n(mag err {cb['ctrl_band_err_pct']:.2f}%, phase err {cb['ctrl_band_phase_err_deg']:.2f} deg)",
        color=TEAL,
        fontsize=8.6,
        fontweight="bold",
    )
    ax[2].text(2050.0, -2.55, "error grows above 3.5 kHz\n(outside control band)", color="#64748b", fontsize=8.0)
    ax[2].set(xlabel="frequency [Hz]", ylabel="mag. error [dB]", ylim=(-3.2, 4.0))
    fig.tight_layout()
    fig.savefig(ROOT / "B_fidelity.png")
    plt.close(fig)

    # ------------------------------------------------------------------ C_closed_loop.png (25 A)
    t_f, y_f, u_f = simulate_step(sysp, fom_cl["Kp"], fom_cl["Ki"], T=0.02, dt=5e-6, amp=i_ref)
    t_r, y_r, u_r = simulate_step(sysp, rnn_cl["Kp"], rnn_cl["Ki"], T=0.02, dt=5e-6, amp=i_ref)

    fig, ax = plt.subplots(2, 2, figsize=(13.2, 8.2), constrained_layout=True)
    ax[0, 0].plot(t_f * 1e3, y_f, c=NAVY, lw=2.3, label=f"Full-order design (PM={fom_cl['achieved_PM_deg']:.1f} deg, ts={fom_cl['settling_ms']:.2f} ms)")
    ax[0, 0].plot(t_r * 1e3, y_r, c=RED, ls="--", lw=2.2, label=f"BT-RNN design (r={r}, PM={rnn_cl['achieved_PM_deg']:.1f} deg, ts={rnn_cl['settling_ms']:.2f} ms)")
    ax[0, 0].axhline(i_ref, color=GREY, ls=":", lw=0.9)
    ax[0, 0].set(xlim=(0, 12), ylim=(0, i_ref * 1.38), ylabel="grid current [A]", xlabel="time [ms]", title=f"{i_ref:g} A current step on the FULL {n_full}rd-order plant")
    ax[0, 0].legend(loc="lower right", fontsize=8.8)

    ax[0, 1].plot(t_f * 1e3, y_f, c=NAVY, lw=2.3)
    ax[0, 1].plot(t_r * 1e3, y_r, c=RED, ls="--", lw=2.2)
    ax[0, 1].axhline(i_ref, color=GREY, ls=":", lw=0.9)
    ax[0, 1].set(xlim=(0, 4.0), ylim=(0, i_ref * 1.38), ylabel="grid current [A]", xlabel="time [ms]", title=f"zoom: rise ({rnn_cl['rise_ms']:.3f} ms) and overshoot ({rnn_cl['overshoot_pct']:.1f}%)")

    ax[1, 0].plot(t_f * 1e3, u_f, c=NAVY, lw=2.3, label=f"Full-order peak = {np.max(np.abs(u_f)):.1f} V")
    ax[1, 0].plot(t_r * 1e3, u_r, c=RED, ls="--", lw=2.2, label=f"BT-RNN peak = {np.max(np.abs(u_r)):.1f} V (< 300 V rail)")
    ax[1, 0].axhline(300.0, color=AMBER, ls=":", lw=1.3, label="DC-bus limit (+300 V)")
    ax[1, 0].set(xlim=(0, 6.0), ylim=(0, 325), ylabel="controller output voltage [V]", xlabel="time [ms]", title=f"controller output voltage [V] ({i_ref:g} A step)")
    ax[1, 0].legend(loc="upper right", fontsize=8.6)

    ax[1, 1].semilogy(t_f[1:] * 1e3, np.abs(i_ref - y_f[1:]) + 1e-4, c=NAVY, lw=2.0, label=f"Oracle IAE = {fom_cl['IAE_mAs']:.2f} mA*s")
    ax[1, 1].semilogy(t_r[1:] * 1e3, np.abs(i_ref - y_r[1:]) + 1e-4, c=RED, ls="--", lw=1.9, label=f"BT-RNN IAE = {rnn_cl['IAE_mAs']:.2f} mA*s")
    ax[1, 1].set(xlim=(0, 12), ylim=(1e-3, i_ref * 1.5), ylabel=f"|{i_ref:g} - i| [A]", xlabel="time [ms]", title=f"tracking error |{i_ref:g} - i| [A] (log scale)")
    ax[1, 1].legend(loc="upper right", fontsize=8.8)

    fig.savefig(ROOT / "C_closed_loop.png")
    plt.close(fig)

    # ------------------------------------------------------------------ E_weak_grid_steps.png (25 A)
    cases = [
        (0.2e-3, "very strong grid\n0.2 mH (SCR=50.9)"),
        (1.0e-3, "nominal\n1.0 mH (SCR=10.2)"),
        (5.0e-3, "weak grid\n5.0 mH (SCR=2.0)"),
        (10.0e-3, "very weak grid\n10.0 mH (SCR=1.02)"),
    ]
    fig, ax = plt.subplots(1, 4, figsize=(16.5, 4.1), sharey=True)
    for idx, (a_, (lg, label)) in enumerate(zip(ax, cases)):
        sp = build_plant_with_disturbance(replace(P0, Lg=lg))[0]
        tf_, yf_, _ = simulate_step(sp, fom_cl["Kp"], fom_cl["Ki"], T=0.015, dt=5e-6, amp=i_ref)
        tr_, yr_, _ = simulate_step(sp, rnn_cl["Kp"], rnn_cl["Ki"], T=0.015, dt=5e-6, amp=i_ref)
        a_.plot(tf_ * 1e3, yf_, c=NAVY, lw=2.2, label="Full-order design")
        a_.plot(tr_ * 1e3, yr_, c=RED, ls="--", lw=2.1, label=f"BT-RNN design (r={r}, first shot)")
        a_.axhline(i_ref, color=GREY, ls=":", lw=0.9)
        a_.set(title=label, xlim=(0, 12), ylim=(0, i_ref * 1.48), xlabel="time [ms]")
        if idx == 0:
            a_.set_ylabel("grid current [A]")
            a_.legend(loc="lower right", fontsize=8.4)
    fig.suptitle(
        f"Same {i_ref:g} A controllers, changing grid impedance (50x sweep) — no retuning (PM_min = {wg['Proposed BT-RNN']['min_pm_deg']:.1f} deg)",
        fontweight="bold",
        y=1.03,
    )
    fig.tight_layout()
    fig.savefig(ROOT / "E_weak_grid_steps.png")
    plt.close(fig)

    # ------------------------------------------------------------------ F_parameters_and_tf_summary.png (NEW)
    fig, ax = plt.subplots(2, 2, figsize=(14.6, 8.8), constrained_layout=True)

    # Panel A: Frequency-domain robustness margins vs industry bounds
    m_keys = ["Full-order (oracle)", "Proposed BT-RNN", "Balanced Truncation (BT)", "Routh stability method"]
    m_lbls = ["Oracle\n(n=23)", "BT-RNN\n(r=5)", "Standard BT\n(r=5)", "Routh Stab.\n(r=5)"]
    m_cols = [NAVY, RED, AMBER, TEAL]
    x = np.arange(len(m_keys))

    pms = [cl_map[m]["achieved_PM_deg"] for m in m_keys]
    gms = [cl_map[m]["achieved_GM_dB"] for m in m_keys]
    mss = [cl_map[m]["Ms"] for m in m_keys]
    mts = [cl_map[m]["Mt"] for m in m_keys]

    axA2 = ax[0, 0].twinx()
    axA2.spines["top"].set_visible(False)
    w_b = 0.22
    b1 = ax[0, 0].bar(x - 1.5 * w_b, pms, width=w_b, color=NAVY, label="PM [deg] (left, >=45)")
    b2 = ax[0, 0].bar(x - 0.5 * w_b, gms, width=w_b, color=TEAL, label="GM [dB] (left, >=6)")
    b3 = axA2.bar(x + 0.5 * w_b, mss, width=w_b, color=RED, alpha=0.88, label="Ms peak (right, <=2.0)")
    b4 = axA2.bar(x + 1.5 * w_b, mts, width=w_b, color=AMBER, alpha=0.88, label="Mt peak (right, <=1.5)")

    ax[0, 0].axhline(45.0, color=NAVY, ls=":", lw=1.0)
    axA2.axhline(2.0, color=RED, ls="--", lw=1.1)
    ax[0, 0].set_ylim(0, 76)
    axA2.set_ylim(0, 3.0)
    ax[0, 0].set_xticks(x)
    ax[0, 0].set_xticklabels(m_lbls)
    ax[0, 0].set_ylabel("Margin (PM [deg] / GM [dB])")
    axA2.set_ylabel("Sensitivity Peak (Ms, Mt)")
    ax[0, 0].set_title("A. Stability Margins & Sensitivity Peaks vs. Industry Limits")
    for bars in (b1, b2, b3, b4):
        for bar in bars:
            hv = bar.get_height()
            bar_ax = axA2 if bars in (b3, b4) else ax[0, 0]
            bar_ax.text(bar.get_x() + bar.get_width() / 2.0, hv + 0.04 * bar_ax.get_ylim()[1] * 0.4, f"{hv:.1f}", ha="center", va="bottom", fontsize=7.0, fontweight="bold")
    h1, l1 = ax[0, 0].get_legend_handles_labels()
    h2, l2 = axA2.get_legend_handles_labels()
    ax[0, 0].legend(h1 + h2, l1 + l2, loc="upper right", fontsize=7.3, ncol=2)

    # Panel B: 25 A closed-loop time-domain, sag & digital-twin metrics (% of Oracle / raw values)
    metrics_b = [
        ("Settling ts\n[ms]", "settling_ms", 10.0),
        ("Overshoot\n[% / 15]", "overshoot_pct", 15.0),
        ("25 A IAE\n[mA*s]", "IAE_mAs", 25.0),
        ("Sag Peak\n[A on -10V]", "sag_peak_dev_A", 1.2),
        ("Twin RMSE\n[A]", "cl_pred_RMSE", 1.0),
    ]
    xb = np.arange(len(metrics_b))
    wb = 0.27
    show_methods = [("Full-order (oracle)", NAVY, "Oracle"), ("Proposed BT-RNN", RED, "BT-RNN"), ("Balanced Truncation (BT)", AMBER, "BT")]
    for idx_m, (mname, col, slabel) in enumerate(show_methods):
        vals_raw = []
        vals_plot = []
        for _, key, scale in metrics_b:
            val = float(cl_map[mname].get(key, float("nan")))
            if not np.isfinite(val):
                val = 0.0
            vals_raw.append(val)
            vals_plot.append(100.0 * val / scale)
        bars = ax[0, 1].bar(xb + (idx_m - 1) * wb, vals_plot, width=wb, color=col, alpha=0.9, label=slabel)
        for bi, (bar, raw) in enumerate(zip(bars, vals_raw)):
            if mname == "Full-order (oracle)" and bi == 4:
                txt = "ref"
            elif raw >= 10:
                txt = f"{raw:.1f}"
            else:
                txt = f"{raw:.2f}"
            y_bump = 8.5 if (idx_m == 1 and bi in (2, 3)) else 2.2
            ax[0, 1].text(bar.get_x() + bar.get_width() / 2.0, bar.get_height() + y_bump, txt, ha="center", va="bottom", fontsize=6.8, fontweight="bold")
    ax[0, 1].axhline(100.0, color=GREY, ls=":", lw=1.0)
    ax[0, 1].set_xticks(xb)
    ax[0, 1].set_xticklabels([m[0] for m in metrics_b], fontsize=8.3)
    ax[0, 1].set_ylim(0, 195)
    ax[0, 1].set_ylabel("% of Ref / Standard Ceiling")
    ax[0, 1].set_title(f"B. {i_ref:g} A Closed-Loop, Grid-Sag & Digital-Twin Metrics (Routh Twin = 2.99e9 A!)")
    ax[0, 1].legend(loc="upper right", fontsize=8.3)

    # Panel C: All 6 ROMs: Control-Band Phase Error, LCL Peak Error & Mean OOD Stress RMSE
    roms6 = [
        ("Proposed BT-RNN", "BT-RNN"),
        ("Balanced Truncation (BT)", "BT"),
        ("Gain-corrected BT", "Gain-BT"),
        ("Routh approximation", "Routh\nApprox"),
        ("Routh stability method", "Routh\nStab."),
        ("Stability equation method", "Stab.\nEq."),
    ]
    xc = np.arange(len(roms6))
    ph_errs = [fid[m]["ctrl_band_phase_err_deg"] for m, _ in roms6]
    res_dbs = [fid[m]["resonance_mag_err_db"] for m, _ in roms6]
    ood_avgs = [float(np.mean([stress[sc][m]["relative_RMSE"] * 100.0 for sc in stress])) for m, _ in roms6]

    wc = 0.26
    ax[1, 0].bar(xc - wc, ph_errs, width=wc, color=NAVY, label="Ctrl-band phase err [deg]")
    ax[1, 0].bar(xc, ood_avgs, width=wc, color=RED, alpha=0.9, label="Mean OOD stress RMSE [%]")
    ax[1, 0].bar(xc + wc, res_dbs, width=wc, color=TEAL, label="1.7 kHz peak err [dB]")
    ax[1, 0].axhline(10.0, color=NAVY, ls=":", lw=1.0, label="10 deg / 10% guideline")
    ax[1, 0].axhline(5.0, color=RED, ls="--", lw=1.0, label="5% OOD limit")
    for xi, (pe, oo, rd) in enumerate(zip(ph_errs, ood_avgs, res_dbs)):
        ax[1, 0].text(xi - wc, pe + 1.0, f"{pe:.1f}", ha="center", va="bottom", fontsize=7.0, fontweight="bold")
        ax[1, 0].text(xi, oo + 1.0, f"{oo:.1f}", ha="center", va="bottom", fontsize=7.0, fontweight="bold")
        ax[1, 0].text(xi + wc, rd + 1.0, f"{rd:.1f}", ha="center", va="bottom", fontsize=7.0, fontweight="bold")
    ax[1, 0].set_xticks(xc)
    ax[1, 0].set_xticklabels([s for _, s in roms6], fontsize=8.4)
    ax[1, 0].set_ylim(0, 62)
    ax[1, 0].set_ylabel("Error Magnitude (deg / % / dB)")
    ax[1, 0].set_title("C. Why Classical 5-State ROMs Fail vs. BT-RNN Across Bandwidth & OOD")
    ax[1, 0].legend(loc="upper left", fontsize=7.5, ncol=2)

    # Panel D: Why 4 Full-Order Forms Exist — Exact Precision vs Max Polynomial Scale
    num_ss2tf, den_ss2tf = ss_to_tf(ss_scaled)
    num_ex_s, den_ex_s = exact_full_plant_tf_scaled(P0)
    num_ex_p, den_ex_p = scaled_tf_to_physical(num_ex_s, den_ex_s, W0)

    Gf_ref = freqresp(sysp, w_grid)
    G_ss2tf = tf_freqresp(num_ss2tf, den_ss2tf, w_grid)
    G_ex_s = tf_eval(num_ex_s, den_ex_s, 1j * w_grid / W0)
    G_ex_p = tf_eval(num_ex_p, den_ex_p, 1j * w_grid)

    err_ss2tf = float(np.max(np.abs(G_ss2tf - Gf_ref) / np.abs(Gf_ref)))
    err_ex_s = float(np.max(np.abs(G_ex_s - Gf_ref) / np.abs(Gf_ref)))
    err_ex_p = float(np.max(np.abs(G_ex_p - Gf_ref) / np.abs(Gf_ref)))

    forms = [
        "1. State-Space\n(A,B,C,D)\n[Used in Sim]",
        "2. Naive\nss_to_tf()\n[Baselines Only]",
        "3. Exact Scaled\nG_full(s')\n[Table 6 Safe]",
        "4. Exact Phys.\nG_full(s)\n[Textbook tf()]",
        f"5. BT-RNN ROM\nG_r(s') (r={r})\n[18.4x Fewer MACs]",
    ]
    coef_log10 = [
        math.log10(float(np.max(np.abs(sysp[0])))),
        math.log10(float(np.max(np.abs(den_ss2tf)))),
        math.log10(float(np.max(np.abs(den_ex_s)))),
        math.log10(float(np.max(np.abs(den_ex_p)))),
        math.log10(float(np.max(np.abs(den_rnn_s)))),
    ]
    rel_notes = [
        "Exact Ref (0 err)\nNo poly overflow",
        f"Err={err_ss2tf:.1e}\nGhost s^22 coefs",
        f"Err={err_ex_s:.1e}\nTrue deg 12/23",
        f"Err={err_ex_p:.1e}\n10^107 range",
        f"DC=0.0% | Ctrl=2.2%\nMin scale (O(34))",
    ]
    xd = np.arange(len(forms))
    cols_d = [GREEN, GREY, TEAL, AMBER, RED]
    bars_d = ax[1, 1].bar(xd, coef_log10, color=cols_d, alpha=0.88, width=0.56)
    for bar, note in zip(bars_d, rel_notes):
        h_ = bar.get_height()
        ax[1, 1].text(bar.get_x() + bar.get_width() / 2.0, h_ + 2.5, f"10^{h_:.1f}\n{note}", ha="center", va="bottom", fontsize=7.1, fontweight="bold")
    ax[1, 1].set_xticks(xd)
    ax[1, 1].set_xticklabels(forms, fontsize=8.0)
    ax[1, 1].set_ylim(0, 128)
    ax[1, 1].set_ylabel("Max Matrix / Poly Magnitude (log10)")
    ax[1, 1].set_title("D. Why 4 Full-Order Forms Exist: Numerical Scale vs. Exact Usage")

    fig.suptitle(
        f"Complete Parameter Audit & Full-Order TF Comparison Summary (50 kVA / 400 V | I_ref = {i_ref:g} A)",
        fontweight="bold",
        fontsize=12.5,
    )
    fig.savefig(ROOT / "F_parameters_and_tf_summary.png")
    plt.close(fig)
    print("Generated A_reduction.png, B_fidelity.png, C_closed_loop.png, E_weak_grid_steps.png, F_parameters_and_tf_summary.png")


if __name__ == "__main__":
    build_all_root_pngs()

