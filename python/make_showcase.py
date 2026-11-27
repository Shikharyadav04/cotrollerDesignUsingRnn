#!/usr/bin/env python3
"""Method-first showcase figures for the real-world BT-RNN LCL inverter study.

Generates a presentation/paper-ready gallery highlighting:
  A. Automatic order reduction (23 -> r) & pole preservation
  B. Frequency-domain & 1.7 kHz LCL resonance fidelity (BT-RNN vs BT & full order)
  C. Out-of-distribution real-world excitation stress tests (chirp, harmonics, dispatch, PRBS)
  D. Open-loop step accuracy & 5-seed reproducibility
  E. Downstream closed-loop validation on the 23rd-order plant (step + grid-voltage sag)
  F. Weak-grid robustness sweep (0.2 mH -> 10 mH, no retuning)
  G. HIL batch simulation speedup & design-accuracy vs order
"""
from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from bt_rnn_core import tf_freqresp
from controller_design import DEFAULT_I_REF, loop_analysis, simulate_step
from lcl_plant import build_plant
from run_all import DEFAULT_OUT, run_pipeline

NAVY, RED, TEAL, AMBER, GREY = "#1f2a44", "#e4262c", "#0a9396", "#e69f00", "#8a8f98"

plt.rcParams.update({
    "font.size": 10.5,
    "axes.grid": True,
    "grid.alpha": 0.25,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "savefig.dpi": 180,
    "savefig.bbox": "tight",
    "legend.frameon": False,
    "axes.titleweight": "bold",
    "axes.titlesize": 11.5,
})


def build_showcase(res_bundle: dict) -> None:
    out = Path(res_bundle["out_dir"]) / "showcase"
    out.mkdir(parents=True, exist_ok=True)

    m = "Proposed BT-RNN"
    sysp = res_bundle["sysp"]
    roms = res_bundle["roms"]
    cl_res = res_bundle["cl_res"]
    r = res_bundle["r"]
    n_full = res_bundle["n_full"]
    hsv = res_bundle["hsv"]
    num, den = roms[m]["num"], roms[m]["den"]
    num_bt, den_bt = roms["Balanced Truncation (BT)"]["num"], roms["Balanced Truncation (BT)"]["den"]

    # ---- A: Automatic order reduction & pole preservation
    fig, ax = plt.subplots(1, 2, figsize=(13, 4.4))
    k = np.arange(1, len(hsv) + 1)
    ax[0].bar(k[:r], hsv[:r], color=RED, label=f"Kept states (r={r})")
    ax[0].bar(k[r:], hsv[r:], color=GREY, label="Discarded states")
    ax[0].set_yscale("log"); ax[0].set_ylim(1e-12, 3)
    ax[0].set(xlabel="State index", ylabel="Hankel singular value", title=f"Automatic BT Order Selection: n={n_full} -> r={r}")
    ax[0].legend()

    ev = np.linalg.eigvals(sysp[0]) / (2.0 * np.pi * 1e3)
    evr = np.roots(den)  # scaled by W0 = 2*pi*1e3 -> kHz
    ax[1].scatter(ev.real, ev.imag, s=34, c=GREY, label=f"Full order (n={n_full})")
    ax[1].scatter(evr.real, evr.imag, s=130, marker="x", c=RED, lw=2.4, label=f"Fixed BT-RNN poles (r={r})")
    ax[1].set(xlim=(-6.5, 0.3), ylim=(-30, 30), xlabel="Re(s) [kHz]", ylabel="Im(s) [kHz]", title="Exact Stability & Dominant-Pole Preservation")
    ax[1].legend(loc="lower left")
    fig.savefig(out / "A_reduction_and_poles.png")
    plt.close(fig)

    # ---- B: Frequency & LCL Resonance Fidelity (BT-RNN vs Standard BT vs Full Order)
    Gf, w, fH = res_bundle["Gf"], res_bundle["w_grid"], res_bundle["f_grid"]
    Gr = tf_freqresp(num, den, w)
    Gbt = tf_freqresp(num_bt, den_bt, w)

    fig, ax = plt.subplots(3, 1, figsize=(10.5, 8.6), sharex=True, gridspec_kw=dict(height_ratios=[2.2, 2.0, 1.3]))
    ax[0].semilogx(fH, 20 * np.log10(np.abs(Gf)), c=NAVY, lw=3.0, label=f"Full order (n={n_full})")
    ax[0].semilogx(fH, 20 * np.log10(np.abs(Gbt)), c=AMBER, lw=1.6, ls=":", label=f"Standard BT (r={r})")
    ax[0].semilogx(fH, 20 * np.log10(np.abs(Gr)), c=RED, lw=1.9, ls="--", label=f"Proposed BT-RNN (r={r})")
    ax[0].set(ylabel="Magnitude [dB]", ylim=(-45, 6), title=f"Frequency Fidelity: {r} States Capture the {n_full}-State LCL Plant & 1.7 kHz Resonance")
    ax[0].legend(loc="lower left")

    ax[1].semilogx(fH, np.degrees(np.unwrap(np.angle(Gf))), c=NAVY, lw=3.0)
    ax[1].semilogx(fH, np.degrees(np.unwrap(np.angle(Gbt))), c=AMBER, lw=1.6, ls=":")
    ax[1].semilogx(fH, np.degrees(np.unwrap(np.angle(Gr))), c=RED, lw=1.9, ls="--")
    ax[1].set(ylabel="Phase [deg]")

    ax[2].semilogx(fH, 20 * np.log10(np.abs(Gbt) / np.abs(Gf)), c=AMBER, ls=":", lw=1.5, label="BT mag error")
    ax[2].semilogx(fH, 20 * np.log10(np.abs(Gr) / np.abs(Gf)), c=TEAL, lw=1.8, label="BT-RNN mag error")
    ax[2].axhline(0, c="k", lw=0.6)
    ax[2].axvspan(50, 1000, color=TEAL, alpha=0.08)
    ax[2].set(ylabel="Mag error [dB]", xlabel="Frequency [Hz]", ylim=(-3.5, 3.5))
    ax[2].legend(loc="upper left", fontsize=8.5)
    fig.savefig(out / "B_fidelity_and_resonance.png")
    plt.close(fig)

    # ---- C: Out-of-Distribution Real-World Excitation Stress Tests
    stress_wf = res_bundle["stress_waveforms"]
    stress_res = res_bundle["stress_results"]
    fig, ax = plt.subplots(2, 2, figsize=(13.5, 7.2))
    for a_, (sname, wf) in zip(ax.flat, stress_wf.items()):
        t_ms = wf["_t"] * 1e3
        a_.plot(t_ms, wf["Full-order (oracle)"], c=NAVY, lw=2.2, label="Full order")
        a_.plot(t_ms, wf["Balanced Truncation (BT)"], c=AMBER, ls=":", lw=1.4,
                label=f"BT ({stress_res[sname]['Balanced Truncation (BT)']['relative_RMSE']*100:.2f}%)")
        a_.plot(t_ms, wf[m], c=RED, ls="--", lw=1.7,
                label=f"BT-RNN ({stress_res[sname][m]['relative_RMSE']*100:.2f}%)")
        a_.set(title=sname, xlabel="Time [ms]", ylabel="Current [A]")
        a_.legend(fontsize=8)
    fig.suptitle("Method Generalization: Unseen Real-World Inverter & Grid Waveforms", fontweight="bold", y=1.02)
    fig.tight_layout()
    fig.savefig(out / "C_realworld_excitations.png")
    plt.close(fig)

    # ---- D: Open-Loop Accuracy & Multi-Seed Stability
    repro = res_bundle["repro_rows"]
    fid = res_bundle["fid"]
    fig, ax = plt.subplots(1, 2, figsize=(13, 4.4))
    t_ol = res_bundle["t_ol"] * 1e3
    y_full = res_bundle["y_full_ol"]
    ax[0].plot(t_ol, (y_full - res_bundle["step_outputs"]["Balanced Truncation (BT)"]) * 1e3, c=AMBER, ls=":", lw=1.8, label="Standard BT")
    ax[0].plot(t_ol, (y_full - res_bundle["step_outputs"]["Gain-corrected BT"]) * 1e3, c=TEAL, ls="-.", lw=1.6, label="Gain-corrected BT")
    ax[0].plot(t_ol, (y_full - res_bundle["step_outputs"][m]) * 1e3, c=RED, lw=2.0, label="Proposed BT-RNN")
    ax[0].axhline(0, c="k", lw=0.6)
    ax[0].set(xlabel="Time [ms]", ylabel="Step error FOM - ROM [mA]", title="Open-Loop Step Error Reduction")
    ax[0].legend()

    vals = [row["test_rel_RMSE"] * 100.0 for row in repro]
    ax[1].bar([str(row["seed"]) for row in repro], vals, color=RED, alpha=0.85)
    ax[1].axhline(float(np.mean(vals)), color=NAVY, ls="--", lw=1.5, label=f"Mean = {np.mean(vals):.3f}% +/- {np.std(vals):.3f}%")
    ax[1].set(xlabel="PyTorch random seed", ylabel="Held-out test relative RMSE [%]", title="Multi-Seed Training Consistency")
    ax[1].legend()
    fig.savefig(out / "D_open_loop_and_reproducibility.png")
    plt.close(fig)

    # ---- E: Downstream Closed-Loop Validation (Step + Grid-Voltage Sag)
    i_ref = float(res_bundle.get("i_ref", DEFAULT_I_REF))
    ctrl = {
        "Oracle (Full-order design)": (cl_res["Full-order (oracle)"], NAVY, "-"),
        f"BT-RNN design (r={r}, first shot)": (cl_res[m], RED, "--"),
    }
    fig, ax = plt.subplots(2, 2, figsize=(13, 8.2), constrained_layout=True)
    for label, (rec, c, ls) in ctrl.items():
        ax[0, 0].plot(rec["t"] * 1e3, rec["y"], c=c, ls=ls, lw=2.2, label=label)
        ax[0, 1].plot(rec["dist_t"] * 1e3, rec["dist_y"], c=c, ls=ls, lw=2.2, label=label)
        ax[1, 0].plot(rec["t"] * 1e3, rec["u"], c=c, ls=ls, lw=2.2)
        ax[1, 1].semilogy(rec["t"][1:] * 1e3, np.abs(i_ref - rec["y"][1:]) + 1e-6 * i_ref, c=c, ls=ls, lw=2.0)
    ax[0, 0].set(xlim=(0, 10), ylabel="Grid current [A]", title=f"{i_ref:g} A Reference Step on Full 23rd-Order Plant")
    ax[0, 0].legend(loc="lower right", fontsize=9)
    ax[0, 1].set(xlim=(0, 12), ylabel="Current deviation [A]", title="Grid-Voltage Sag Disturbance (-10 V Step)")
    ax[1, 0].set(xlim=(0, 6), ylabel="Inverter voltage [V]", title=f"Controller Effort ({i_ref:g} A Step)")
    ax[1, 1].set(xlim=(0, 12), ylim=(1e-4 * i_ref, 2 * i_ref), ylabel=f"|{i_ref:g} - i| [A]", title="Tracking Error (Log Scale)")
    for a in ax.flat:
        a.set_xlabel("Time [ms]")
    fig.savefig(out / "E_closed_loop_and_disturbance.png")
    plt.close(fig)

    # ---- F: Weak-Grid Robustness Sweep
    Lgs = [0.2e-3, 1.0e-3, 5.0e-3, 10.0e-3]
    names = ["Strong grid\n0.2 mH", "Nominal\n1.0 mH", "Weak grid\n5.0 mH", "Very weak grid\n10.0 mH"]
    fig, ax = plt.subplots(1, 4, figsize=(17, 3.8), sharey=True)
    for a, Lg, nm in zip(ax, Lgs, names):
        sp = build_plant(replace(res_bundle["P0"], Lg=Lg))
        for label, (rec, c, ls) in ctrl.items():
            t_, y_, _ = simulate_step(sp, rec["Kp"], rec["Ki"], T=0.03, amp=i_ref)
            a.plot(t_ * 1e3, y_, c=c, ls=ls, lw=2.1, label=label)
        a.set(title=nm, xlim=(0, 12), ylim=(0, 1.5 * i_ref), xlabel="Time [ms]")
    ax[0].set_ylabel("Grid current [A]")
    ax[0].legend(fontsize=8, loc="lower right")
    fig.suptitle("Weak-Grid Robustness Without Retuning", fontweight="bold", y=1.04)
    fig.savefig(out / "F_weak_grid_robustness.png")
    plt.close(fig)

    # ---- G: Speedup & Open-Loop Summary Numbers
    sp = res_bundle["speed_info"]
    fig, ax = plt.subplots(1, 2, figsize=(10.5, 3.9))
    ax[0].bar(["Full order", "BT-RNN"], [n_full, r], color=[NAVY, RED])
    ax[0].set_title("State-Space Dimension")
    for i, v in enumerate([n_full, r]):
        ax[0].text(i, v, str(v), ha="center", va="bottom", fontweight="bold")
    ax[1].bar(["Full order", "BT-RNN"], [sp["t_full_s"], sp["t_rom_s"]], color=[NAVY, RED])
    ax[1].set_title(f"{sp['scenarios']} Closed-Loop Scenarios ({sp['speedup']:.1f}x Faster)")
    for i, v in enumerate([sp["t_full_s"], sp["t_rom_s"]]):
        ax[1].text(i, v, f"{v:.2f} s", ha="center", va="bottom", fontweight="bold")
    fig.savefig(out / "G_speedup.png")
    plt.close(fig)

    # Compact JSON summary for slides / manuscript
    showcase_nums = {
        "n_full": n_full,
        "r": r,
        "i_ref_A": i_ref,
        "dc_gain": res_bundle["gain"],
        "bt_rnn_open_loop": fid[m],
        "bt_open_loop": fid["Balanced Truncation (BT)"],
        "repro_test_rel_rmse_mean_pct": float(np.mean(vals)),
        "repro_test_rel_rmse_std_pct": float(np.std(vals)),
        "stress_test_rel_rmse_pct": {
            sname: {
                "BT-RNN": float(stress_res[sname][m]["relative_RMSE"] * 100.0),
                "BT": float(stress_res[sname]["Balanced Truncation (BT)"]["relative_RMSE"] * 100.0),
            }
            for sname in stress_res
        },
        "closed_loop": {
            label: {
                "Kp": rec["Kp"], "Ki": rec["Ki"],
                "fc_Hz": rec["loop"]["fc"], "PM_deg": rec["loop"]["pm"],
                "GM_dB": rec["loop"]["gm_db"], "Ms": rec["loop"]["Ms"],
                "overshoot_pct": rec["metrics"]["overshoot"],
                "settling_ms": rec["metrics"]["settling"] * 1e3,
                "sag_peak_A": rec["dist_metrics"]["peak_dev_A"],
                "noise_u_rms_V": rec["noise_metrics"]["control_effort_rms_V"],
            }
            for label, (rec, _, _) in ctrl.items()
        },
        "speedup": sp,
    }
    with (out / "showcase_numbers.json").open("w", encoding="utf-8") as f:
        json.dump(showcase_nums, f, indent=2, default=float)
    print(f"Saved showcase gallery and metrics to: {out.resolve()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build method-first BT-RNN showcase gallery")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--i-ref", type=float, default=DEFAULT_I_REF)
    parser.add_argument("--skip-sweeps", action="store_true")
    parser.add_argument("--cpu", action="store_true")
    args = parser.parse_args()
    bundle = run_pipeline(out_dir=args.out, i_ref=args.i_ref, skip_sweeps=args.skip_sweeps, cpu=args.cpu)
    build_showcase(bundle)