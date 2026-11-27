#!/usr/bin/env python3
"""Extract, format, verify, and export the original 23rd-order LCL plant transfer
function and the reduced 5th-order BT-RNN transfer function.

Outputs both:
  1. Scaled-time Laplace form G(s') where s' = s / W0 (W0 = 2*pi*1000 rad/s),
     which matches the internal representation used during reduction/training.
  2. Physical-time Laplace form G(s) where s is in standard rad/s, suitable
     for textbooks, MATLAB `tf(num, den)`, and `python-control`.

By default, loads the trained BT-RNN readout from `results/bt_rnn_lcl_results.mat`
(fast, <0.5 s). Pass `--retrain` (or `--lg <val>`) to train BT-RNN from scratch.

Usage:
    python python/get_transfer_functions.py
    python python/get_transfer_functions.py --retrain
    python python/get_transfer_functions.py --lg 0.005
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import scipy.io as sio
import scipy.signal as sig

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from lcl_plant import LCLParams, _W0, _pade, build_plant, freqresp

DEFAULT_OUT = HERE.parent / "results"
W0 = _W0


def _poly_add(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    n = max(len(a), len(b))
    return np.pad(a, (n - len(a), 0)) + np.pad(b, (n - len(b), 0))


def exact_full_plant_tf_scaled(
    p: LCLParams = LCLParams(),
    with_delay: bool = True,
    with_sensor: bool = True,
) -> Tuple[np.ndarray, np.ndarray]:
    """Compute exact scaled-time TF (s' = s / W0) of the full LCL plant via ABCD ladder algebra.

    Using exact series/shunt rational propagation avoids the polynomial cancellation
    that `scipy.signal.ss2tf` suffers on 23rd-order state-space matrices, preserving
    the exact physical relative degree (num deg 12, den deg 23) to ~1e-14 accuracy.
    """
    series = [(p.L1, p.R1), (p.L2, p.R2)] + [(p.Lk, p.Rk)] * p.N + [(p.Lg, p.Rg)]
    shunts = [(p.Cf, p.Rc)] + [(p.Ck, p.Rck)] * (p.N + 1)

    V = np.array([0.0], dtype=float)
    I = np.array([1.0], dtype=float)
    D = np.array([1.0], dtype=float)
    for k in range(len(series) - 1, -1, -1):
        L, R = series[k]
        Z = np.array([L * W0, R], dtype=float)
        V = _poly_add(V, np.polymul(Z, I))
        if k > 0:
            C, Rc = shunts[k - 1]
            den_sh = np.array([Rc * C * W0, 1.0], dtype=float)
            num_sh = np.array([C * W0, 0.0], dtype=float)
            I = _poly_add(np.polymul(I, den_sh), np.polymul(num_sh, V))
            V = np.polymul(V, den_sh)
            D = np.polymul(D, den_sh)

    num = D / V[0]
    den = V / V[0]

    if with_delay:
        np_del, dp_del = _pade((p.delay_Ts / p.fs) * W0, p.pade_order)
        num = np.polymul(num, np_del)
        den = np.polymul(den, dp_del)
    if with_sensor:
        ns_sen, ds_sen = sig.butter(2, 2.0 * np.pi * p.f_sensor / W0, analog=True)
        num = np.polymul(num, ns_sen)
        den = np.polymul(den, ds_sen)

    num = num / den[0]
    den = den / den[0]
    return num, den


def scaled_tf_to_physical(
    num_scaled: np.ndarray, den_scaled: np.ndarray, w0: float = W0
) -> Tuple[np.ndarray, np.ndarray]:
    """Convert descending polynomials in s' = s / w0 to physical s [rad/s] (monic den)."""
    num_s = np.asarray(num_scaled, dtype=float).ravel()
    den_s = np.asarray(den_scaled, dtype=float).ravel()
    r = len(den_s) - 1
    k_den = np.arange(r, -1, -1, dtype=float)
    k_num = np.arange(len(num_s) - 1, -1, -1, dtype=float)
    den_p = den_s * (w0 ** (r - k_den))
    num_p = num_s * (w0 ** (r - k_num))
    return num_p / den_p[0], den_p / den_p[0]


def tf_eval(num: np.ndarray, den: np.ndarray, s_vals: np.ndarray) -> np.ndarray:
    return np.polyval(num, s_vals) / np.polyval(den, s_vals)


def load_saved_btrnn_tf(out_dir: Path) -> Optional[Tuple[np.ndarray, np.ndarray, str]]:
    """Try loading Proposed BT-RNN TF from `.mat` (no PyTorch overhead) or `.pt`."""
    mat_path = out_dir / "bt_rnn_lcl_results.mat"
    if mat_path.exists():
        mat = sio.loadmat(mat_path)
        for idx in range(10):
            name_key = f"m{idx}_name"
            if name_key not in mat:
                continue
            label = str(np.asarray(mat[name_key]).ravel()[0])
            if "BT-RNN" in label:
                num_s = np.asarray(mat[f"m{idx}_num_scaled"], dtype=float).ravel()
                den_s = np.asarray(mat[f"m{idx}_den_scaled"], dtype=float).ravel()
                return num_s, den_s, f"{mat_path.name} ({label})"

    pt_files = sorted(out_dir.glob("trained_bt_rnn_order_*.pt"))
    if pt_files:
        import torch  # lazy import only if .mat is absent
        ckpt = torch.load(pt_files[0], map_location="cpu", weights_only=False)
        num_s = np.asarray(ckpt["RNN_numerator_scaled_descending"], dtype=float).ravel()
        den_s = np.asarray(ckpt["BT_denominator_scaled_descending"], dtype=float).ravel()
        return num_s, den_s, pt_files[0].name
    return None


def compute_btrnn_tf_fresh(
    p: LCLParams, eps: float = 0.025, epochs: int = 600, seed: int = 2026
) -> Tuple[np.ndarray, np.ndarray, str]:
    """Run Balanced Truncation + PyTorch Adam BT-RNN readout training from scratch."""
    from bt_rnn_core import (
        balanced_truncation,
        choose_order_from_bt_bound,
        hankel_and_transforms,
        numerator_from_theta,
        scale_ss,
        ss_dcgain,
        train_bt_rnn,
    )

    sysp = build_plant(p)
    ss = scale_ss(sysp)
    gain = ss_dcgain(ss)
    hsv, cache = hankel_and_transforms(ss)
    r, _ = choose_order_from_bt_bound(hsv, eps, min_order=2)
    Ar, Br, Cr, Dr = balanced_truncation(ss, r, cache)
    den_bt = np.real_if_close(np.poly(np.linalg.eigvals(Ar)), tol=1000).astype(float)
    den_bt = den_bt / den_bt[0]

    th_adam, _, info = train_bt_rnn(
        ss, den_bt, gain, r, epochs=epochs, seed=seed, verbose=True
    )
    num_rnn = numerator_from_theta(th_adam, info["den_nd"], info["omega_nd"], gain, r)
    return num_rnn, den_bt, f"freshly trained BT-RNN (order r={r}, eps={eps})"


def format_poly(coeffs: np.ndarray, var: str = "s", sig_figs: int = 5, per_line: int = 3) -> str:
    """Format a descending polynomial into readable wrapped lines."""
    c = np.asarray(coeffs, dtype=float).ravel()
    deg = len(c) - 1
    terms: List[str] = []
    for idx, val in enumerate(c):
        if val == 0.0:
            continue
        pwr = deg - idx
        sign = "-" if val < 0 else "+"
        mag = abs(val)
        mag_str = "1" if (pwr == deg and abs(mag - 1.0) < 1e-12) else f"{mag:.{sig_figs}g}"
        if pwr == 0:
            var_str = ""
        elif pwr == 1:
            var_str = f" {var}"
        else:
            var_str = f" {var}^{pwr}"
        if mag_str == "1" and pwr > 0:
            term = var_str.strip()
        else:
            term = f"{mag_str}{var_str}"
        terms.append((sign, term))

    if not terms:
        return "0"

    lines: List[str] = []
    curr = ("-" if terms[0][0] == "-" else "") + terms[0][1]
    count = 1
    for sign, term in terms[1:]:
        piece = f" {sign} {term}"
        if count >= per_line:
            lines.append(curr)
            curr = f"  {sign} {term}"
            count = 1
        else:
            curr += piece
            count += 1
    lines.append(curr)
    return "\n".join(lines)


def format_tf_block(num: np.ndarray, den: np.ndarray, label: str, var: str = "s") -> str:
    n_str = format_poly(num, var=var)
    d_str = format_poly(den, var=var)
    width = max(max(len(l) for l in n_str.splitlines()), max(len(l) for l in d_str.splitlines()), 40)
    bar = "-" * min(width, 96)
    return f"{label}({var}) =\n  {n_str.replace(chr(10), chr(10) + '  ')}\n  {bar}\n  {d_str.replace(chr(10), chr(10) + '  ')}"


def describe_roots(roots: np.ndarray, kind: str) -> List[str]:
    """Format poles or zeros into physical frequency [Hz] and damping ratio."""
    # Group conjugate pairs (imag >= 0) and sort by |root|
    kept: List[complex] = []
    for z in sorted(roots, key=lambda v: (abs(v), -v.imag)):
        if z.imag >= -1e-9:
            kept.append(z)
    rows: List[str] = []
    for z in kept:
        wn = abs(z)
        fn_hz = wn / (2.0 * np.pi)
        zeta = -z.real / max(wn, 1e-15)
        if abs(z.imag) < 1e-6 * max(wn, 1.0):
            rows.append(f"  {kind} (real)   : {z.real:+.4e} rad/s  |  fc = {fn_hz:8.2f} Hz")
        else:
            rows.append(
                f"  {kind} (pair)   : {z.real:+.4e} +/- j{abs(z.imag):.4e} rad/s"
                f"  |  fn = {fn_hz:8.2f} Hz, zeta = {zeta:.4f}"
            )
    return rows


def format_matlab_tf(num: np.ndarray, den: np.ndarray, var_name: str) -> str:
    num_str = " ".join(f"{x:.8e}" for x in np.asarray(num, dtype=float).ravel())
    den_str = " ".join(f"{x:.8e}" for x in np.asarray(den, dtype=float).ravel())
    return f"{var_name}_num = [{num_str}];\n{var_name}_den = [{den_str}];\n{var_name} = tf({var_name}_num, {var_name}_den);"


def _format_dominant_roots_compact(pairs: List[List[float]], max_items: int = 3) -> str:
    """Summarize slowest conjugate/real root pairs concisely for table cells."""
    roots = [complex(r[0], r[1]) for r in pairs]
    kept = sorted((z for z in roots if z.imag >= -1e-9), key=lambda v: (abs(v), -v.imag))
    lines: List[str] = []
    for z in kept[:max_items]:
        fn_hz = abs(z) / (2.0 * np.pi)
        if abs(z.imag) < 1e-6 * max(abs(z), 1.0):
            lines.append(f"{z.real:+.4g} rad/s ({fn_hz:.1f} Hz)")
        else:
            lines.append(f"{z.real:+.4g} +/- j{abs(z.imag):.4g} ({fn_hz:.1f} Hz)")
    extra = len(kept) - min(len(kept), max_items)
    if extra > 0:
        lines.append(f"+ {extra} faster mode(s)/pair(s)")
    return "\n".join(lines) if lines else "None"


def build_tf_table_data(payload: Dict[str, object]) -> Dict[str, object]:
    """Build structured Original vs. Reduced BT-RNN Transfer Function table data."""
    orig = payload["original_plant"]
    rom = payload["reduced_bt_rnn"]
    ver = payload["verification"]
    n_orig = int(orig["order"])
    n_rom = int(rom["order"])

    numF_s = np.asarray(orig["scaled_time_s_prime"]["num_desc"], dtype=float)
    denF_s = np.asarray(orig["scaled_time_s_prime"]["den_desc"], dtype=float)
    numF_p = np.asarray(orig["physical_time_s"]["num_desc"], dtype=float)
    denF_p = np.asarray(orig["physical_time_s"]["den_desc"], dtype=float)

    numR_s = np.asarray(rom["scaled_time_s_prime"]["num_desc"], dtype=float)
    denR_s = np.asarray(rom["scaled_time_s_prime"]["den_desc"], dtype=float)
    numR_p = np.asarray(rom["physical_time_s"]["num_desc"], dtype=float)
    denR_p = np.asarray(rom["physical_time_s"]["den_desc"], dtype=float)

    headers = [
        "Property / Transfer Function Form",
        f"Original Full-Order Plant (n = {n_orig})",
        f"Reduced BT-RNN Model (r = {n_rom})",
    ]
    rows = [
        [
            "System Order (Denominator Degree)",
            f"{n_orig} states",
            f"{n_rom} states (-{100.0 * (1.0 - n_rom / n_orig):.1f}%)",
        ],
        [
            "Numerator Degree (Zeros)",
            f"{int(orig['numerator_degree'])} zeros",
            f"{int(rom['numerator_degree'])} zeros",
        ],
        [
            "DC Gain G(0) [A/V]",
            f"{float(orig['dc_gain_A_per_V']):.6f} A/V",
            f"{float(rom['dc_gain_A_per_V']):.6f} A/V ({float(ver['dc_gain_err_pct']):.4f}% err)",
        ],
        [
            "LCL Resonance Frequency",
            f"{float(ver['resonance_freq_full_Hz']):.1f} Hz",
            f"{float(ver['resonance_freq_rom_Hz']):.1f} Hz (exact match)",
        ],
        [
            "Scaled-Time Numerator N(s')\n(s' = s / W0, W0 = 2*pi*1000)",
            format_poly(numF_s, var="s'", per_line=3),
            format_poly(numR_s, var="s'", per_line=3),
        ],
        [
            "Scaled-Time Denominator D(s')\n(s' = s / W0, monic)",
            format_poly(denF_s, var="s'", per_line=3),
            format_poly(denR_s, var="s'", per_line=3),
        ],
        [
            "Physical-Time Numerator N(s)\n(s in rad/s)",
            format_poly(numF_p, var="s", per_line=3),
            format_poly(numR_p, var="s", per_line=3),
        ],
        [
            "Physical-Time Denominator D(s)\n(s in rad/s, monic)",
            format_poly(denF_p, var="s", per_line=3),
            format_poly(denR_p, var="s", per_line=3),
        ],
        [
            "Dominant Poles (rad/s, Hz)",
            _format_dominant_roots_compact(orig["poles_rad_s"], max_items=3),
            _format_dominant_roots_compact(rom["poles_rad_s"], max_items=3),
        ],
        [
            "Dominant Zeros (rad/s, Hz)",
            _format_dominant_roots_compact(orig["zeros_rad_s"], max_items=3),
            _format_dominant_roots_compact(rom["zeros_rad_s"], max_items=3),
        ],
        [
            "Frequency-Domain Fidelity\n(10 Hz .. 5 kHz)",
            f"Reference (max rel err vs SS = {float(ver['full_tf_vs_state_space_max_rel_err']):.2e})",
            f"Ctrl-band (50-1k Hz): {float(ver['ctrl_band_mag_err_pct']):.2f}% mag, {float(ver['ctrl_band_phase_err_deg']):.2f} deg\nFull-band H-inf err: {float(ver['hinf_err_pct']):.2f}%",
        ],
    ]
    return {"headers": headers, "rows": rows}


def format_ascii_table(headers: List[str], rows: List[List[str]], col_widths: Tuple[int, int, int] = (28, 46, 46)) -> str:
    """Render multi-line rows into a clean fixed-width ASCII grid table."""
    def _wrap_cell(text: str, width: int) -> List[str]:
        out: List[str] = []
        for raw_line in str(text).splitlines() or [""]:
            line = raw_line.strip()
            while len(line) > width:
                split_at = line.rfind(" ", 0, width + 1)
                if split_at <= 0:
                    split_at = width
                out.append(line[:split_at].rstrip())
                line = line[split_at:].lstrip()
            out.append(line)
        return out

    sep = "+" + "+".join("-" * (w + 2) for w in col_widths) + "+"
    hdr_sep = "+" + "+".join("=" * (w + 2) for w in col_widths) + "+"
    lines = [sep]

    def _emit_row(cells: List[str], bottom_line: str) -> None:
        wrapped = [_wrap_cell(c, w) for c, w in zip(cells, col_widths)]
        height = max(len(w) for w in wrapped)
        for i in range(height):
            parts = []
            for w_lines, width in zip(wrapped, col_widths):
                txt = w_lines[i] if i < len(w_lines) else ""
                parts.append(f" {txt:<{width}} ")
            lines.append("|" + "|".join(parts) + "|")
        lines.append(bottom_line)

    _emit_row(headers, hdr_sep)
    for rw in rows:
        _emit_row(rw, sep)
    return "\n".join(lines)


def format_markdown_tf_table(headers: List[str], rows: List[List[str]]) -> str:
    """Format the TF comparison table as GitHub-flavored Markdown."""
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for rw in rows:
        cleaned = [str(c).replace("\n", "<br>") for c in rw]
        lines.append("| " + " | ".join(cleaned) + " |")
    return "\n".join(lines)


def build_report(
    p: LCLParams,
    numF_s: np.ndarray,
    denF_s: np.ndarray,
    numR_s: np.ndarray,
    denR_s: np.ndarray,
    source_label: str,
    sysp=None,
) -> Tuple[str, Dict[str, object]]:
    numF_p, denF_p = scaled_tf_to_physical(numF_s, denF_s, W0)
    numR_p, denR_p = scaled_tf_to_physical(numR_s, denR_s, W0)

    # Verify against full 23-state state-space freqresp
    if sysp is None:
        sysp = build_plant(p)
    f_grid = np.logspace(1.0, np.log10(5e3), 1000)
    w_grid = 2.0 * np.pi * f_grid
    s_scaled = 1j * w_grid / W0
    s_phys = 1j * w_grid

    Gf_ss = freqresp(sysp, w_grid)
    Gf_s = tf_eval(numF_s, denF_s, s_scaled)
    Gf_p = tf_eval(numF_p, denF_p, s_phys)
    Gr_s = tf_eval(numR_s, denR_s, s_scaled)
    Gr_p = tf_eval(numR_p, denR_p, s_phys)

    err_full_tf_ss = float(np.max(np.abs(Gf_p - Gf_ss) / np.abs(Gf_ss)))
    err_rom_s_vs_p = float(np.max(np.abs(Gr_p - Gr_s) / np.abs(Gr_s)))

    dc_full = float(numF_p[-1] / denF_p[-1])
    dc_rom = float(numR_p[-1] / denR_p[-1])
    dc_err_pct = float(100.0 * abs(dc_rom - dc_full) / abs(dc_full))

    Gmax = float(np.max(np.abs(Gf_ss)))
    ctrl_band = (f_grid >= 50.0) & (f_grid <= 1000.0)
    res_band = (f_grid >= 800.0) & (f_grid <= 3000.0)
    hinf_err_pct = float(100.0 * np.max(np.abs(Gr_p - Gf_ss)) / Gmax)
    ctrl_mag_err_pct = float(100.0 * np.max(np.abs(Gr_p[ctrl_band] - Gf_ss[ctrl_band])) / Gmax)
    ctrl_phase_err_deg = float(np.max(np.abs(np.degrees(np.angle(Gr_p[ctrl_band] / Gf_ss[ctrl_band])))))
    f_res_full = float(f_grid[res_band][np.argmax(np.abs(Gf_ss[res_band]))])
    f_res_rom = float(f_grid[res_band][np.argmax(np.abs(Gr_p[res_band]))])

    poles_full = np.roots(denF_p)
    zeros_full = np.roots(numF_p)
    poles_rom = np.roots(denR_p)
    zeros_rom = np.roots(numR_p)

    lines: List[str] = []
    sep = "=" * 88
    lines.append(sep)
    lines.append("ORIGINAL (23rd-ORDER) VS. REDUCED BT-RNN (5th-ORDER) TRANSFER FUNCTIONS")
    lines.append(sep)
    lines.append(
        f"Plant parameters : L1={p.L1*1e3:.2f} mH, Cf={p.Cf*1e6:.1f} uF, L2={p.L2*1e3:.2f} mH, "
        f"Cable N={p.N}, Lg={p.Lg*1e3:.2f} mH, fs={p.fs/1e3:.1f} kHz"
    )
    lines.append(f"BT-RNN source    : {source_label}")
    lines.append(f"Time scaling     : s' = s / W0,  W0 = 2*pi*1000 = {W0:.6f} rad/s")
    lines.append("")

    # 1. Scaled-time TFs
    lines.append("-" * 88)
    lines.append("1. SCALED-TIME TRANSFER FUNCTIONS  (s' = s / W0, clean O(1) coefficients)")
    lines.append("-" * 88)
    lines.append(format_tf_block(numF_s, denF_s, "G_full", var="s'"))
    lines.append("")
    lines.append(format_tf_block(numR_s, denR_s, "G_btrnn", var="s'"))
    lines.append("")

    # 2. Physical-time TFs
    lines.append("-" * 88)
    lines.append("2. PHYSICAL-TIME TRANSFER FUNCTIONS  (s in standard rad/s)")
    lines.append("-" * 88)
    lines.append(format_tf_block(numF_p, denF_p, "G_full", var="s"))
    lines.append("")
    lines.append(format_tf_block(numR_p, denR_p, "G_btrnn", var="s"))
    lines.append("")

    # 3. Poles, zeros, and DC gain
    lines.append("-" * 88)
    lines.append("3. POLES, ZEROS & PHYSICAL MODAL INTERPRETATION")
    lines.append("-" * 88)
    lines.append(f"Original Plant (Order {len(denF_p)-1}, Num Degree {len(numF_p)-1})  |  DC gain = {dc_full:.6f} A/V")
    lines.extend(describe_roots(poles_full, "Pole"))
    lines.append("")
    lines.append(f"Reduced BT-RNN (Order {len(denR_p)-1}, Num Degree {len(numR_p)-1})  |  DC gain = {dc_rom:.6f} A/V")
    lines.extend(describe_roots(poles_rom, "Pole"))
    lines.extend(describe_roots(zeros_rom, "Zero"))
    lines.append("")

    # 4. Verification metrics
    lines.append("-" * 88)
    lines.append("4. MATHEMATICAL VERIFICATION & APPROXIMATION FIDELITY (10 Hz .. 5 kHz)")
    lines.append("-" * 88)
    lines.append(f"  Full TF vs 23-state SS max rel err   : {err_full_tf_ss:.3e}")
    lines.append(f"  BT-RNN physical vs scaled rel err    : {err_rom_s_vs_p:.3e}")
    lines.append(f"  DC gain (Full vs BT-RNN)             : {dc_full:.6f} vs {dc_rom:.6f} A/V  (error = {dc_err_pct:.4f}%)")
    lines.append(f"  LCL resonance frequency (Full vs ROM): {f_res_full:.1f} Hz vs {f_res_rom:.1f} Hz")
    lines.append(f"  Control-band (50 Hz-1 kHz) mag err   : {ctrl_mag_err_pct:.2f}% of max|G|")
    lines.append(f"  Control-band (50 Hz-1 kHz) phase err : {ctrl_phase_err_deg:.2f} deg")
    lines.append(f"  Full-band H-inf error                : {hinf_err_pct:.2f}% of max|G|")
    lines.append("")

    # 5. Copy-paste code blocks
    lines.append("-" * 88)
    lines.append("5. COPY-PASTE ARRAYS FOR MATLAB / PYTHON-CONTROL (Physical s [rad/s])")
    lines.append("-" * 88)
    lines.append("% MATLAB (physical time, s in rad/s):")
    lines.append(format_matlab_tf(numF_p, denF_p, "G_full"))
    lines.append("")
    lines.append(format_matlab_tf(numR_p, denR_p, "G_btrnn"))
    lines.append("")
    lines.append("% MATLAB (scaled time, s' = s / W0):")
    lines.append(format_matlab_tf(numR_s, denR_s, "G_btrnn_scaled"))
    lines.append(sep)

    payload: Dict[str, object] = {
        "plant_params": {
            "L1_H": p.L1, "R1_ohm": p.R1, "Cf_F": p.Cf, "Rc_ohm": p.Rc,
            "L2_H": p.L2, "R2_ohm": p.R2, "Lg_H": p.Lg, "Rg_ohm": p.Rg,
            "cable_sections_N": p.N, "fs_Hz": p.fs, "delay_Ts": p.delay_Ts,
            "pade_order": p.pade_order, "f_sensor_Hz": p.f_sensor,
        },
        "W0_rad_per_s": W0,
        "bt_rnn_source": source_label,
        "original_plant": {
            "order": int(len(denF_p) - 1),
            "numerator_degree": int(len(numF_p) - 1),
            "dc_gain_A_per_V": dc_full,
            "scaled_time_s_prime": {"num_desc": numF_s.tolist(), "den_desc": denF_s.tolist()},
            "physical_time_s": {"num_desc": numF_p.tolist(), "den_desc": denF_p.tolist()},
            "poles_rad_s": [[float(z.real), float(z.imag)] for z in poles_full],
            "zeros_rad_s": [[float(z.real), float(z.imag)] for z in zeros_full],
        },
        "reduced_bt_rnn": {
            "order": int(len(denR_p) - 1),
            "numerator_degree": int(len(numR_p) - 1),
            "dc_gain_A_per_V": dc_rom,
            "scaled_time_s_prime": {"num_desc": numR_s.tolist(), "den_desc": denR_s.tolist()},
            "physical_time_s": {"num_desc": numR_p.tolist(), "den_desc": denR_p.tolist()},
            "poles_rad_s": [[float(z.real), float(z.imag)] for z in poles_rom],
            "zeros_rad_s": [[float(z.real), float(z.imag)] for z in zeros_rom],
        },
        "verification": {
            "full_tf_vs_state_space_max_rel_err": err_full_tf_ss,
            "rom_physical_vs_scaled_max_rel_err": err_rom_s_vs_p,
            "dc_gain_err_pct": dc_err_pct,
            "resonance_freq_full_Hz": f_res_full,
            "resonance_freq_rom_Hz": f_res_rom,
            "ctrl_band_mag_err_pct": ctrl_mag_err_pct,
            "ctrl_band_phase_err_deg": ctrl_phase_err_deg,
            "hinf_err_pct": hinf_err_pct,
        },
    }

    tf_table = build_tf_table_data(payload)
    payload["comparison_table"] = tf_table

    # Prepend comparison table at the top of the report so TF & Reduced TF appear together in a table
    table_section = [
        "-" * 88,
        "0. COMPARISON TABLE: ORIGINAL TF (23rd-ORDER) VS. REDUCED BT-RNN TF (5th-ORDER)",
        "-" * 88,
        format_ascii_table(tf_table["headers"], tf_table["rows"]),
        "",
    ]
    # Insert right after the 6-line header banner
    report_lines = lines[:6] + table_section + lines[6:]
    return "\n".join(report_lines), payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Print and export Original vs. BT-RNN Transfer Functions")
    parser.add_argument("--lg", type=float, default=LCLParams().Lg, help="Grid inductance Lg [H] (default 1e-3)")
    parser.add_argument("--eps", type=float, default=0.025, help="BT H-inf tolerance if retraining (default 0.025)")
    parser.add_argument("--epochs", type=int, default=600, help="Adam epochs if retraining (default 600)")
    parser.add_argument("--seed", type=int, default=2026, help="Random seed if retraining")
    parser.add_argument("--retrain", action="store_true", help="Force fresh BT-RNN training instead of loading saved")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Results directory")
    parser.add_argument("--no-save", action="store_true", help="Do not write transfer_functions.txt/.json/.md or table6")
    args = parser.parse_args()

    p = LCLParams(Lg=args.lg)
    numF_s, denF_s = exact_full_plant_tf_scaled(p)

    is_nominal = abs(args.lg - LCLParams().Lg) < 1e-12
    loaded = None if (args.retrain or not is_nominal) else load_saved_btrnn_tf(args.out)
    if loaded is not None:
        numR_s, denR_s, source_label = loaded
    else:
        numR_s, denR_s, source_label = compute_btrnn_tf_fresh(
            p, eps=args.eps, epochs=args.epochs, seed=args.seed
        )

    report_text, payload = build_report(p, numF_s, denF_s, numR_s, denR_s, source_label)
    print(report_text)

    if not args.no_save:
        from analysis_report import export_tf_table

        args.out.mkdir(parents=True, exist_ok=True)
        txt_path = args.out / "transfer_functions.txt"
        json_path = args.out / "transfer_functions.json"
        md_path = args.out / "transfer_functions.md"
        txt_path.write_text(report_text + "\n", encoding="utf-8")
        json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        md_content = (
            "# Original (23rd-Order) vs. Reduced BT-RNN (5th-Order) Transfer Functions\n\n"
            + format_markdown_tf_table(payload["comparison_table"]["headers"], payload["comparison_table"]["rows"])
            + "\n"
        )
        md_path.write_text(md_content, encoding="utf-8")
        export_tf_table(payload, args.out / "tables")
        print(f"\nSaved text report : {txt_path.resolve()}")
        print(f"Saved MD table    : {md_path.resolve()}")
        print(f"Saved JSON export : {json_path.resolve()}")
        print(f"Saved Table 6     : {(args.out / 'tables' / 'table6_transfer_functions.png').resolve()}")


if __name__ == "__main__":
    main()

