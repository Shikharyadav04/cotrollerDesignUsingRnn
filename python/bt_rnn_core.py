"""Core algorithms: Balanced Truncation, automatic order selection, classical baselines,
and the PyTorch BT-Constrained Linear Recurrent Readout (BT-RNN).

Architecture aligned with the revised manuscript:
- Fixed BT recurrence (Phi, Gamma, b0) registered as non-trainable buffers in
  `TrainableBTReadout(nn.Module)`; only the r-1 readout coordinates `theta` are trained
  with PyTorch Adam (`ReduceLROnPlateau`, gradient clipping, early stopping).
- Exact DC-gain preservation via fixed b0.
- Automatic order selection: smallest r satisfying 2 * sum_{j=r+1}^n sigma_j <= epsilon,
  reporting both the classical BT H-infinity upper bound and the universal lower bound
  sigma_{r+1}. (The BT bound certifies standard BT only; BT-RNN is validated independently.)
- Classical comparison methods: Balanced Truncation, Gain-corrected BT, Routh
  approximation (Hutton-Friedland gamma-delta), Routh stability method (exact rational
  arithmetic), and Stability equation method. Moment matching is intentionally excluded.

All reduction maths is performed in scaled time t' = W0 * t (W0 = 2*pi*1 kHz) so that
high-order physical plants (e.g. 23rd-order, 10^5 rad/s LCL inverter) stay numerically
well conditioned. Reduced transfer functions are stored as descending polynomials in
s' = s / W0; `tf_freqresp` and `rom_ss_physical` convert back to physical units.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from fractions import Fraction
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import scipy.linalg as la
import scipy.signal as sig
import torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

W0 = 2.0 * np.pi * 1e3


# ---------------------------------------------------------------------------
# Reproducibility & basic utilities
# ---------------------------------------------------------------------------

def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def trapz(y: np.ndarray, t: np.ndarray) -> float:
    fn = getattr(np, "trapezoid", None)
    if fn is None:
        fn = np.trapz
    return float(fn(y, t))


def scale_ss(sys, w0: float = W0):
    A, B, C, D = sys
    return A / w0, B / w0, C, D


def ss_dcgain(sys) -> float:
    A, B, C, D = sys
    return float((D - C @ np.linalg.solve(A, B))[0, 0])


def tf_freqresp(num: np.ndarray, den: np.ndarray, w_phys: np.ndarray) -> np.ndarray:
    s = 1j * np.asarray(w_phys, dtype=float) / W0
    return np.polyval(num, s) / np.polyval(den, s)


def ss_to_tf(sys) -> Tuple[np.ndarray, np.ndarray]:
    A, B, C, D = sys
    den = np.real_if_close(np.poly(np.linalg.eigvals(A)), tol=1000).astype(float)
    num_all, _ = sig.ss2tf(A, B, C, D)
    num = np.real_if_close(num_all[0], tol=1000).astype(float)
    return num / den[0], den / den[0]


def companion_from_den(den_desc: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Controllable companion form for D(s) = s^r + a_{r-1} s^{r-1} + ... + a_0."""
    den_desc = np.asarray(den_desc, dtype=float)
    r = len(den_desc) - 1
    A = np.zeros((r, r), dtype=float)
    if r > 1:
        A[:-1, 1:] = np.eye(r - 1)
    A[-1, :] = -den_desc[:0:-1]
    B = np.zeros((r, 1), dtype=float)
    B[-1, 0] = 1.0
    return A, B


def rom_ss_physical(num: np.ndarray, den: np.ndarray, w0: float = W0):
    """Build physical-unit companion state-space from a strictly proper scaled-time TF."""
    den = np.asarray(den, dtype=float).reshape(-1)
    num = np.asarray(num, dtype=float).reshape(-1)
    r = len(den) - 1
    if len(num) < r:
        num = np.pad(num, (r - len(num), 0))
    elif len(num) > r:
        num = num[-r:]
    Ac, Bc = companion_from_den(den / den[0])
    Cc = (num[::-1] / den[0]).reshape(1, -1)
    Dc = np.zeros((1, 1), dtype=float)
    return Ac * w0, Bc * w0, Cc, Dc


# ---------------------------------------------------------------------------
# Balanced truncation & automatic order selection
# ---------------------------------------------------------------------------

def hankel_and_transforms(sys):
    """Square-root BT: returns HSVs and balanced transformation factors."""
    A, B, C, D = sys
    if np.max(np.real(la.eigvals(A))) >= -1e-10:
        raise ValueError("Full-order plant must be asymptotically stable")
    P = la.solve_continuous_lyapunov(A, -(B @ B.T))
    Q = la.solve_continuous_lyapunov(A.T, -(C.T @ C))
    P = 0.5 * (P + P.T)
    Q = 0.5 * (Q + Q.T)

    def _factor(M):
        w, V = la.eigh(M)
        scale = float(np.max(np.abs(w)))
        if scale <= np.finfo(float).tiny:
            raise RuntimeError("Gramian is numerically zero")
        if np.min(w) < -1e-7 * scale:
            raise RuntimeError("Gramian is not positive semidefinite")
        w = np.maximum(w, 0.0)
        return V * np.sqrt(w)

    Lc, Lo = _factor(P), _factor(Q)
    U, s, Vt = la.svd(Lo.T @ Lc, full_matrices=False)
    return s, (s, Lc, Lo, U, Vt.T)


def balanced_truncation(sys, r: int, cache=None):
    if cache is None:
        _, cache = hankel_and_transforms(sys)
    hsv, Lc, Lo, U, V = cache
    A, B, C, D = sys
    n = A.shape[0]
    if not (1 <= r < n):
        raise ValueError(f"Reduced order r={r} must satisfy 1 <= r < n={n}")
    S = np.diag(hsv[:r] ** -0.5)
    T = Lc @ V[:, :r] @ S
    Ti = S @ U[:, :r].T @ Lo.T
    Ar, Br, Cr, Dr = Ti @ A @ T, Ti @ B, C @ T, D.copy()
    if np.max(np.real(la.eigvals(Ar))) >= -1e-8:
        raise RuntimeError("BT reduced model is not numerically stable")
    return Ar, Br, Cr, Dr


def bt_error_upper_bound(hsv: np.ndarray, r: int) -> float:
    """Classical BT H-infinity upper bound: 2 * sum_{j=r+1}^n sigma_j."""
    return float(2.0 * np.sum(np.asarray(hsv, dtype=float)[r:]))


def order_r_lower_bound(hsv: np.ndarray, r: int) -> float:
    """Universal order-r H-infinity lower bound: sigma_{r+1}."""
    hsv = np.asarray(hsv, dtype=float)
    return float(hsv[r]) if r < len(hsv) else 0.0


def choose_order_from_bt_bound(
    hsv: np.ndarray, epsilon: float, min_order: int = 1
) -> Tuple[int, Dict[str, object]]:
    """Select smallest r satisfying 2 * sum_{j=r+1}^n sigma_j <= epsilon.

    Note: this certificate applies to the standard BT ROM only; the learned-numerator
    BT-RNN model is validated independently.
    """
    hsv = np.asarray(hsv, dtype=float)
    n = len(hsv)
    if not np.isfinite(epsilon) or epsilon <= 0:
        raise ValueError("epsilon must be finite and positive")
    if min_order < 1 or min_order >= n:
        raise ValueError(f"min_order must satisfy 1 <= min_order < {n}")

    for r in range(min_order, n):
        upper = bt_error_upper_bound(hsv, r)
        if upper <= epsilon:
            lower = order_r_lower_bound(hsv, r)
            prev_upper = bt_error_upper_bound(hsv, r - 1) if r > min_order else None
            return r, {
                "epsilon": float(epsilon),
                "selected_order": int(r),
                "bt_hinf_upper_bound": upper,
                "universal_order_r_lower_bound": lower,
                "previous_order_bt_upper_bound": prev_upper,
                "smallest_order_meeting_bt_bound": int(r),
            }

    min_possible = bt_error_upper_bound(hsv, n - 1)
    raise ValueError(
        f"No reduced order r < n={n} satisfies epsilon={epsilon:g} "
        f"(smallest possible BT bound at r={n-1} is {min_possible:.6g})."
    )


# Backwards-compatible aliases
bt_error_bound = bt_error_upper_bound


def choose_order(hsv: np.ndarray, eps: float, min_order: int = 2) -> int:
    r, _ = choose_order_from_bt_bound(hsv, eps, min_order=min_order)
    return r


# ---------------------------------------------------------------------------
# Classical comparison methods (moment matching intentionally excluded)
# ---------------------------------------------------------------------------

def routh_approximation(num: np.ndarray, den: np.ndarray, r: int) -> Tuple[np.ndarray, np.ndarray]:
    """Classical gamma-delta Routh approximation (Hutton-Friedland form).

    Distinct from the Routh stability-array reduction below.
    Returns (num_desc, den_desc) normalized to a monic denominator.
    """
    num = np.asarray(num, dtype=float).reshape(-1)
    den = np.asarray(den, dtype=float).reshape(-1)
    n = len(den) - 1
    if not (1 <= r < n):
        raise ValueError(f"Routh approximation requires 1 <= r < {n}")
    if len(num) > len(den):
        raise ValueError("Routh approximation requires a proper transfer function")
    if abs(den[0]) < 1e-14:
        raise ValueError("Denominator leading coefficient is zero")

    a = den[::-1].copy()
    A = [a[0::2], a[1::2]]
    gamma: List[float] = []

    for i in range(1, n):
        prev, cur = A[i - 1], A[i]
        if len(cur) == 0 or abs(cur[0]) < 1e-13:
            raise ValueError("Routh approximation encountered a zero denominator pivot")
        g = float(prev[0] / cur[0])
        gamma.append(g)
        x, y = prev[1:], cur[1:]
        width = max(len(x), len(y))
        nxt = np.pad(x, (0, width - len(x))) - g * np.pad(y, (0, width - len(y)))
        A.append(nxt)

    if len(A) <= n or abs(A[n][0]) < 1e-13:
        raise ValueError("Routh approximation could not complete denominator table")
    gamma.append(float(A[n - 1][0] / A[n][0]))

    b = num[::-1].copy()
    b = np.pad(b, (0, max(0, n + 1 - len(b))))[: n + 1]
    B = [b[0::2], b[1::2]]
    delta: List[float] = []
    for i in range(1, n + 1):
        if i >= len(A) or len(B) < i or len(B[i - 1]) == 0:
            raise ValueError("Routh approximation numerator table is incomplete")
        pivot = float(A[i][0])
        if abs(pivot) < 1e-13:
            raise ValueError("Routh approximation encountered a zero numerator pivot")
        d = float(B[i - 1][0] / pivot)
        delta.append(d)
        if i < n:
            x, y = B[i - 1][1:], A[i][1:]
            width = max(len(x), len(y))
            nxt = np.pad(x, (0, width - len(x))) - d * np.pad(y, (0, width - len(y)))
            B.append(nxt)

    chain: List[Optional[np.ndarray]] = [None] * (r + 2)
    chain[r + 1] = np.array([1.0])
    chain[r] = np.array([gamma[r - 1]])
    for i in range(r - 1, 1, -1):
        term1 = gamma[i - 1] * chain[i + 1]
        term2 = np.r_[0.0, 0.0, chain[i + 2]]
        width = max(len(term1), len(term2))
        chain[i] = np.pad(term1, (0, width - len(term1))) + np.pad(term2, (0, width - len(term2)))

    if r == 1:
        chain[1] = np.array([gamma[0], 1.0])
    else:
        term1a = gamma[0] * chain[2]
        term1b = np.r_[0.0, chain[2]]
        w1 = max(len(term1a), len(term1b))
        term1 = np.pad(term1a, (0, w1 - len(term1a))) + np.pad(term1b, (0, w1 - len(term1b)))
        term2 = np.r_[0.0, 0.0, chain[3]]
        width = max(len(term1), len(term2))
        chain[1] = np.pad(term1, (0, width - len(term1))) + np.pad(term2, (0, width - len(term2)))

    p_asc = np.zeros(1)
    for i in range(1, r + 1):
        term = np.r_[np.zeros(i - 1), delta[i - 1] * chain[i + 1]]
        width = max(len(p_asc), len(term))
        p_asc = np.pad(p_asc, (0, width - len(p_asc))) + np.pad(term, (0, width - len(term)))

    q_asc = chain[1]
    p_desc = np.trim_zeros(p_asc[::-1], trim="f")
    q_desc = np.trim_zeros(q_asc[::-1], trim="f")
    if len(q_desc) != r + 1 or abs(q_desc[0]) < 1e-13:
        raise ValueError("Routh approximation generated an invalid reduced denominator")
    p_desc = p_desc / q_desc[0]
    q_desc = q_desc / q_desc[0]
    if not (np.all(np.isfinite(p_desc)) and np.all(np.isfinite(q_desc))):
        raise ValueError("Routh approximation generated non-finite coefficients")
    return p_desc, q_desc


def routh_stability_reduction(
    num: np.ndarray, den: np.ndarray, r: int
) -> Tuple[np.ndarray, np.ndarray]:
    """Routh stability-array reduction using exact rational arithmetic."""
    Fr = Fraction
    D = [Fr(str(float(c))) for c in den]
    N = [Fr(str(float(c))) for c in num]
    n = len(D) - 1
    d0 = D[0]
    if d0 == 0:
        raise ValueError("Leading denominator coefficient is zero")
    D = [c / d0 for c in D]
    N = [c / d0 for c in N]

    L = n // 2 + 2
    a = [[Fr(0)] * L for _ in range(n + 3)]
    for t, c in enumerate(D[0::2]):
        a[1][t] = c
    for t, c in enumerate(D[1::2]):
        a[2][t] = c

    alpha = [Fr(0)] * (n + 2)
    for i in range(1, n + 1):
        if a[i + 1][0] == 0:
            raise ValueError("Routh array has a zero in its first column")
        alpha[i] = a[i][0] / a[i + 1][0]
        for t in range(L - 1):
            a[i + 2][t] = a[i][t + 1] - alpha[i] * a[i + 1][t + 1]

    c_last = a[n + 1][0]

    def row_poly(j: int):
        p = [Fr(0)] * (n + 1)
        for t in range(L):
            power = n - j + 1 - 2 * t
            if power >= 0:
                p[power] = a[j][t]
        return p

    residual = [Fr(0)] * (n + 1)
    for power, c in enumerate(N[::-1]):
        residual[power] = c

    beta: Dict[int, Fraction] = {}
    for j in range(2, n + 2):
        pj = row_poly(j)
        degree = n - j + 1
        if j <= n:
            pj[0] = Fr(0)
        if pj[degree] == 0:
            raise ValueError("Routh stability reduction encountered a zero pivot")
        beta[j] = residual[degree] / pj[degree]
        residual = [x - beta[j] * y for x, y in zip(residual, pj)]

    rows = {r + 1: [c_last], r + 2: [Fr(0)]}
    for k in range(r, 0, -1):
        alpha_k = alpha[n - r + k]
        shifted = [Fr(0)] + rows[k + 1]
        following = rows[k + 2]
        width = max(len(shifted), len(following))
        shifted += [Fr(0)] * (width - len(shifted))
        following += [Fr(0)] * (width - len(following))
        rows[k] = [alpha_k * x + y for x, y in zip(shifted, following)]

    reduced_den = [Fr(0)] * (r + 1)
    for k in (1, 2):
        for i, c in enumerate(rows[k]):
            reduced_den[i] += c

    reduced_num = [Fr(0)] * r
    for kp in range(2, r + 2):
        for i, c in enumerate(rows[kp]):
            if i == 0 and kp <= r:
                continue
            if i < r:
                reduced_num[i] += beta[kp + n - r] * c

    q = np.array([float(c) for c in reduced_num[::-1]], dtype=float)
    p = np.array([float(c) for c in reduced_den[::-1]], dtype=float)
    if abs(p[0]) < 1e-14 or not (np.all(np.isfinite(q)) and np.all(np.isfinite(p))):
        raise ValueError("Routh stability reduction produced invalid coefficients")
    return q / p[0], p / p[0]


def _retain_small_magnitude_z_roots(coeff_ascending: np.ndarray, count: int) -> np.ndarray:
    """Retain low-magnitude roots of a real polynomial in z = s^2, preserving conjugacy."""
    coeff = np.trim_zeros(np.asarray(coeff_ascending, dtype=float), trim="b")
    degree = len(coeff) - 1
    if count < 0 or count > degree:
        raise ValueError("Invalid stability-equation factor count")
    if count == 0:
        return np.array([coeff[0]], dtype=float)

    roots = np.roots(coeff[::-1])
    # Group real roots and conjugate pairs cleanly
    used = np.zeros(len(roots), dtype=bool)
    groups: List[Tuple[float, List[complex]]] = []
    for i, rt in enumerate(roots):
        if used[i]:
            continue
        if abs(rt.imag) <= 1e-7 * max(1.0, abs(rt)):
            groups.append((abs(rt), [complex(rt.real, 0.0)]))
            used[i] = True
        else:
            dists = np.abs(roots - np.conj(rt))
            dists[used] = np.inf
            dists[i] = np.inf
            j = int(np.argmin(dists))
            if np.isfinite(dists[j]) and dists[j] <= 1e-4 * max(1.0, abs(rt)):
                groups.append((abs(rt), [rt, roots[j]]))
                used[i] = used[j] = True
            else:
                groups.append((abs(rt), [rt]))
                used[i] = True

    groups.sort(key=lambda g: g[0])
    selected: List[complex] = []
    for _, grp in groups:
        if len(selected) + len(grp) <= count:
            selected.extend(grp)
        elif len(grp) == 2 and len(selected) + 1 == count:
            # Find smallest remaining real root to keep real polynomial exact
            real_fallback = [g for _, g in groups if len(g) == 1 and g[0] not in selected]
            if real_fallback:
                selected.extend(real_fallback[0])
                break
        if len(selected) == count:
            break

    if len(selected) != count:
        raise ValueError("Could not select conjugate-closed stability-equation root subset")

    poly = np.polynomial.polynomial.polyfromroots(np.asarray(selected, dtype=complex))
    if abs(poly[0]) < 1e-14:
        raise ValueError("Selected stability-equation roots give a zero constant term")
    scale = coeff[0] / poly[0]
    poly = np.real_if_close(scale * poly, tol=1000)
    if np.max(np.abs(np.imag(poly))) > 1e-6:
        raise ValueError("Stability-equation truncation did not retain real conjugate factors")
    return np.asarray(np.real(poly), dtype=float)


def _stability_equation_truncate(poly_desc: np.ndarray, target_degree: int) -> np.ndarray:
    poly_asc = np.trim_zeros(np.asarray(poly_desc, dtype=float)[::-1], trim="b")
    degree = len(poly_asc) - 1
    target_degree = min(int(target_degree), degree)
    if target_degree < 0:
        raise ValueError("Invalid target polynomial degree")
    if target_degree == degree:
        return poly_asc[::-1].copy()

    even = poly_asc[0::2]
    odd = poly_asc[1::2]

    if target_degree % 2 == 0:
        even_degree_s = target_degree
        odd_degree_s = max(target_degree - 1, -1)
    else:
        even_degree_s = target_degree - 1
        odd_degree_s = target_degree

    even_count = max(even_degree_s, 0) // 2
    odd_count = max(odd_degree_s - 1, 0) // 2 if odd_degree_s >= 1 else 0

    even_red = _retain_small_magnitude_z_roots(even, even_count)
    odd_red = (
        _retain_small_magnitude_z_roots(odd, odd_count)
        if odd_count
        else np.array([odd[0] if len(odd) else 0.0], dtype=float)
    )

    out = np.zeros(max(2 * (len(even_red) - 1), 2 * (len(odd_red) - 1) + 1) + 1)
    out[0::2][: len(even_red)] = even_red
    if len(odd_red):
        out[1::2][: len(odd_red)] = odd_red
    out = np.trim_zeros(out, trim="b")
    if len(out) - 1 != target_degree:
        raise ValueError(
            f"Stability-equation reduction produced degree {len(out)-1}, expected {target_degree}"
        )
    return out[::-1]


def stability_equation_reduction(
    num: np.ndarray, den: np.ndarray, r: int
) -> Tuple[np.ndarray, np.ndarray]:
    """Classical stability-equation reduction by even/odd factor truncation in s^2."""
    num = np.asarray(num, dtype=float).reshape(-1)
    den = np.asarray(den, dtype=float).reshape(-1)
    n = len(den) - 1
    if not (1 <= r < n):
        raise ValueError(f"Stability-equation reduction requires 1 <= r < {n}")
    if np.max(np.real(np.roots(den))) >= -1e-9:
        raise ValueError("Stability-equation method requires a stable full-order denominator")

    den_r = _stability_equation_truncate(den, r)
    den_scale = float(den_r[0])
    num_trim = np.trim_zeros(num, trim="f")
    if len(num_trim) == 0:
        raise ValueError("Zero numerator")
    num_target = min(len(num_trim) - 1, r - 1)
    num_r = _stability_equation_truncate(num_trim, num_target)
    if len(num_r) > len(den_r) - 1:
        num_r = num_r[-(len(den_r) - 1) :]
    den_r = den_r / den_scale
    num_r = num_r / den_scale
    if np.max(np.real(np.roots(den_r))) >= -1e-8:
        raise ValueError("Stability-equation reduced denominator is not stable")
    return num_r, den_r


# ---------------------------------------------------------------------------
# Discrete-time simulation & excitation signals
# ---------------------------------------------------------------------------

def zoh_states(Phi: np.ndarray, Gamma: np.ndarray, U: np.ndarray) -> np.ndarray:
    """Batch recurrence x[k+1] = Phi x[k] + Gamma u[k]; returns x[k] BEFORE applying u[k]."""
    N, T = U.shape
    r = Phi.shape[0]
    g = np.asarray(Gamma, dtype=float).reshape(-1)
    X = np.zeros((N, T, r), dtype=float)
    x = np.zeros((N, r), dtype=float)
    PhiT = Phi.T
    for k in range(T):
        X[:, k, :] = x
        x = x @ PhiT + U[:, k : k + 1] * g[None, :]
    return X


def full_outputs(sys_scaled, U: np.ndarray, dt_scaled: float) -> np.ndarray:
    A, B, C, _ = sys_scaled
    n = A.shape[0]
    M = np.zeros((n + 1, n + 1), dtype=float)
    M[:n, :n] = A * dt_scaled
    M[:n, n:] = B * dt_scaled
    E = la.expm(M)
    Ad, Bd = E[:n, :n], E[:n, n:]
    X = zoh_states(Ad, Bd[:, 0], U)
    return (X @ C.T).squeeze(-1)


def zoh_step_response(sys_phys, T: float = 0.04, dt: float = 5e-6) -> Tuple[np.ndarray, np.ndarray]:
    """Exact ZOH unit-step response in physical seconds."""
    A, B, C, _ = sys_phys
    n = A.shape[0]
    M = np.zeros((n + 1, n + 1), dtype=float)
    M[:n, :n] = A * dt
    M[:n, n:] = B * dt
    E = la.expm(M)
    Ad, Bd = E[:n, :n], E[:n, n:]
    N = int(round(T / dt)) + 1
    x = np.zeros((n, 1), dtype=float)
    y = np.zeros(N, dtype=float)
    for k in range(N):
        y[k] = float((C @ x)[0, 0])
        x = Ad @ x + Bd
        if not np.all(np.isfinite(x)) or np.max(np.abs(x)) > 1e12:
            y[k + 1 :] = np.nan
            break
    return np.arange(N) * dt, y


def zoh_impulse_response(sys_phys, T: float = 0.04, dt: float = 5e-6) -> Tuple[np.ndarray, np.ndarray]:
    """Exact continuous impulse response sampled on the evaluation grid: h(t_k) = C exp(A t_k) B."""
    A, B, C, _ = sys_phys
    Ad = la.expm(A * dt)
    N = int(round(T / dt)) + 1
    x = B.copy()
    h = np.zeros(N, dtype=float)
    for k in range(N):
        h[k] = float((C @ x)[0, 0])
        x = Ad @ x
    return np.arange(N) * dt, h


def make_excitations(
    n_seq: int,
    n_steps: int,
    dt_phys: float,
    seed: int,
    include_step: bool = True,
    step_repeats: int = 8,
    fmax: float = 3.2e3,
    f_corner: float = 150.0,
    p_kind: Tuple[float, float, float] = (0.25, 0.50, 0.25),
) -> np.ndarray:
    """Independent broadband excitations (unit steps + random hold + tilted multisine + noisy hold).

    Multisine amplitudes are tilted by sqrt(1 + (f/f_corner)^2) so the output of an inductive
    1/(L s)-type plant retains informative energy across the full control and resonance band.
    """
    rng = np.random.default_rng(seed)
    t = np.arange(n_steps, dtype=float) * dt_phys
    out: List[np.ndarray] = []
    if include_step:
        out.extend([np.ones(n_steps, dtype=float) for _ in range(min(step_repeats, n_seq))])

    while len(out) < n_seq:
        kind = int(rng.choice(3, p=p_kind))
        if kind == 0:
            u = np.zeros(n_steps, dtype=float)
            k = 0
            while k < n_steps:
                w = max(1, int(round(rng.uniform(1.5e-4, 2.5e-3) / dt_phys)))
                u[k : k + w] = rng.uniform(-1.0, 1.0)
                k += w
        elif kind == 1:
            freqs = np.exp(rng.uniform(np.log(20.0), np.log(fmax), size=24))
            amps = np.sqrt(1.0 + (freqs / f_corner) ** 2) * rng.uniform(0.5, 1.0, size=freqs.size)
            phases = rng.uniform(0.0, 2.0 * np.pi, size=freqs.size)
            u = np.sum(amps[:, None] * np.sin(2.0 * np.pi * freqs[:, None] * t[None, :] + phases[:, None]), axis=0)
            u = u / max(float(np.max(np.abs(u))), 1e-12)
        else:
            u = np.zeros(n_steps, dtype=float)
            k = 0
            while k < n_steps:
                w = max(1, int(round(rng.uniform(4e-4, 3e-3) / dt_phys)))
                u[k : k + w] = rng.uniform(-1.0, 1.0)
                k += w
            u = np.clip(u + 0.18 * rng.normal(size=n_steps), -1.25, 1.25)
        out.append(u)
    return np.stack(out)


def make_realworld_stress_excitations(
    n_steps: int, dt_phys: float, seed: int = 999
) -> Dict[str, np.ndarray]:
    """Out-of-distribution real-world power-electronics waveforms never seen in training."""
    rng = np.random.default_rng(seed)
    t = np.arange(n_steps, dtype=float) * dt_phys
    T_end = t[-1]

    # 1. Logarithmic swept chirp (20 Hz -> 4 kHz) crossing control band & 1.7 kHz LCL resonance
    chirp = sig.chirp(t, f0=20.0, f1=4000.0, t1=T_end, method="logarithmic")

    # 2. Grid-harmonic distortion (50 Hz fundamental + 5th, 7th, 11th, 13th harmonics)
    harm = (
        0.55 * np.sin(2 * np.pi * 50.0 * t)
        + 0.22 * np.sin(2 * np.pi * 250.0 * t + 0.4)
        + 0.16 * np.sin(2 * np.pi * 350.0 * t - 0.7)
        + 0.10 * np.sin(2 * np.pi * 550.0 * t + 1.1)
        + 0.08 * np.sin(2 * np.pi * 650.0 * t - 0.3)
    )
    harm /= np.max(np.abs(harm))

    # 3. Multi-step power-dispatch profile
    dispatch = np.zeros(n_steps, dtype=float)
    levels = [1.0, 0.3, -0.8, 1.2, -0.4, 0.0]
    seg = max(1, n_steps // len(levels))
    for i, lv in enumerate(levels):
        dispatch[i * seg : (i + 1) * seg] = lv
    dispatch[len(levels) * seg :] = levels[-1]

    # 4. Noisy PRBS switching sequence
    prbs = np.zeros(n_steps, dtype=float)
    bit_w = max(1, int(round(3.5e-4 / dt_phys)))
    for k in range(0, n_steps, bit_w):
        prbs[k : k + bit_w] = rng.choice([-1.0, 1.0])
    prbs_noisy = np.clip(prbs + 0.20 * rng.normal(size=n_steps), -1.35, 1.35)

    return {
        "Swept Chirp (20 Hz - 4 kHz)": chirp,
        "Grid Harmonics (50 Hz + 5/7/11/13th)": harm,
        "Multi-Step Power Dispatch": dispatch,
        "Noisy Switching PRBS": prbs_noisy,
    }


# ---------------------------------------------------------------------------
# PyTorch Trainable Linear Recurrent Readout (fixed BT denominator)
# ---------------------------------------------------------------------------

class TrainableBTReadout(nn.Module):
    """Fixed BT recurrence with a PyTorch Adam-trainable linear output readout.

    Phi, Gamma, b0, and feat_scale are non-trainable buffers derived from the fixed BT
    denominator and DC gain. Only `theta_scaled` (r-1 parameters) is learned.
    """

    def __init__(
        self,
        Phi: np.ndarray,
        Gamma: np.ndarray,
        b0: float,
        feat_scale: Optional[np.ndarray] = None,
        dtype: torch.dtype = torch.float64,
    ):
        super().__init__()
        r = len(Gamma)
        if feat_scale is None:
            feat_scale = np.ones(r - 1, dtype=float)
        self.register_buffer("Phi", torch.tensor(Phi, dtype=dtype))
        self.register_buffer("Gamma", torch.tensor(np.asarray(Gamma, dtype=float).reshape(-1), dtype=dtype))
        self.register_buffer("b0", torch.tensor(float(b0), dtype=dtype))
        self.register_buffer("feat_scale", torch.tensor(np.asarray(feat_scale, dtype=float), dtype=dtype))
        self.theta_scaled = nn.Parameter(torch.zeros(r - 1, dtype=dtype))

    @property
    def theta(self) -> torch.Tensor:
        """Unscaled dimensionless readout coordinates [b_1, ..., b_{r-1}]."""
        return self.theta_scaled / self.feat_scale

    def forward(self, u_seq: torch.Tensor) -> torch.Tensor:
        """Explicit PyTorch recurrence over u_seq [batch, time] -> output [batch, time]."""
        batch_size, n_steps = u_seq.shape
        state_dim = self.Gamma.numel()
        x = torch.zeros(batch_size, state_dim, dtype=u_seq.dtype, device=u_seq.device)
        readout = torch.cat([self.b0.reshape(1), self.theta])
        outputs = []
        PhiT = self.Phi.T
        g_row = self.Gamma.unsqueeze(0)
        r_row = readout.unsqueeze(0)
        for k in range(n_steps):
            yk = torch.sum(x * r_row, dim=1)
            outputs.append(yk)
            x = x @ PhiT + u_seq[:, k : k + 1] * g_row
        return torch.stack(outputs, dim=1)

    def forward_from_states(self, X_seq: torch.Tensor) -> torch.Tensor:
        """Mathematically identical readout evaluation using precomputed fixed recurrence states.

        Because Phi and Gamma are non-trainable buffers, dL/dtheta_scaled is bit-for-bit
        equivalent to backpropagating through `forward(u_seq)` while running ~100x faster
        for long sequences and multi-order/multi-seed sweeps.
        """
        readout = torch.cat([self.b0.reshape(1), self.theta])
        return torch.einsum("btr,r->bt", X_seq, readout)


def least_squares_readout(
    Xtrain: np.ndarray, ytrain_residual: np.ndarray, ridge: float = 1e-10
) -> np.ndarray:
    """Closed-form ridge-stabilized LS oracle for the linear readout (reference only)."""
    X = Xtrain.reshape(-1, Xtrain.shape[-1])
    y = ytrain_residual.reshape(-1)
    scale = np.sqrt(np.mean(X ** 2, axis=0)) + 1e-30
    Xs = X / scale
    gram = Xs.T @ Xs
    reg = ridge * max(float(np.trace(gram)) / max(gram.shape[0], 1), 1.0)
    theta_s = la.solve(gram + reg * np.eye(gram.shape[0]), Xs.T @ y, assume_a="pos")
    return theta_s / scale


def numerator_from_theta(
    theta: np.ndarray, den_nd: np.ndarray, wnd: float, gain: float, r: int
) -> np.ndarray:
    """Dimensionless ascending [b0, theta...] -> scaled-time numerator (descending powers of s')."""
    b_asc = np.concatenate([[den_nd[-1]], np.asarray(theta, dtype=float)])
    return b_asc[::-1] * gain * (wnd ** np.arange(1, r + 1, dtype=float))


def train_bt_rnn(
    full_sys_scaled,
    bt_den: np.ndarray,
    gain: float,
    r: int,
    *,
    T_fit: float = 0.050,
    dt_fit: float = 25e-6,
    n_train: int = 80,
    n_val: int = 24,
    n_test: int = 40,
    step_repeats: int = 10,
    epochs: int = 600,
    lr: float = 0.02,
    batch_size: int = 16,
    seed: int = 2026,
    device: Optional[torch.device] = None,
    use_explicit_recurrence: bool = False,
    verbose: bool = True,
) -> Tuple[np.ndarray, np.ndarray, Dict[str, object]]:
    """Train the PyTorch BT-constrained linear recurrent readout with Adam.

    Creates independent train/validation/held-out-test splits, trains `TrainableBTReadout`
    with Adam + ReduceLROnPlateau + grad clipping + early stopping, verifies exact agreement
    with the explicit PyTorch recurrence, and returns (theta_adam, theta_ls, info).
    """
    set_seed(seed)
    if device is None:
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    # Geometric mean of BT poles keeps the dimensionless companion matrix O(1) well conditioned
    # even for stiff multi-scale real-world plants (e.g. 23rd-order LCL inverter).
    bt_poles = np.roots(bt_den)
    wnd = float(np.exp(np.mean(np.log(np.maximum(np.abs(bt_poles), 1e-12)))))
    den_nd = np.asarray(bt_den, dtype=float) / (wnd ** np.arange(0, r + 1, dtype=float))
    b0 = float(den_nd[-1])

    Ac, Bc = companion_from_den(den_nd)
    n_steps = int(round(T_fit / dt_fit))
    dt_s = dt_fit * W0
    dtau = dt_s * wnd

    M = np.zeros((r + 1, r + 1), dtype=float)
    M[:r, :r] = Ac * dtau
    M[:r, r:] = Bc * dtau
    E = la.expm(M)
    Phi, Gamma = E[:r, :r], E[:r, r]

    # Independent train / val / held-out test excitations (distinct seeds)
    Utr = make_excitations(n_train, n_steps, dt_fit, seed + 101, include_step=True, step_repeats=step_repeats)
    Uva = make_excitations(n_val, n_steps, dt_fit, seed + 202, include_step=True, step_repeats=1)
    Ute = make_excitations(n_test, n_steps, dt_fit, seed + 303, include_step=False)

    ytr = full_outputs(full_sys_scaled, Utr, dt_s) / gain
    yva = full_outputs(full_sys_scaled, Uva, dt_s) / gain
    yte = full_outputs(full_sys_scaled, Ute, dt_s) / gain

    Xtr = zoh_states(Phi, Gamma, Utr)
    Xva = zoh_states(Phi, Gamma, Uva)
    Xte = zoh_states(Phi, Gamma, Ute)

    feat_scale = np.sqrt(np.mean(Xtr[:, :, 1:].reshape(-1, r - 1) ** 2, axis=0)) + 1e-30
    dtype = torch.float64

    model = TrainableBTReadout(Phi, Gamma, b0, feat_scale=feat_scale, dtype=dtype).to(device)

    # Sanity check: verify forward_from_states == explicit PyTorch recurrence
    with torch.no_grad():
        u_chk = torch.tensor(Uva[:2], dtype=dtype, device=device)
        x_chk = torch.tensor(Xva[:2], dtype=dtype, device=device)
        recur_err = float(torch.max(torch.abs(model(u_chk) - model.forward_from_states(x_chk))).item())
        if recur_err > 1e-9:
            raise RuntimeError(f"Recurrence equivalence check failed: max diff={recur_err:.3e}")

    optimizer = torch.optim.Adam(model.parameters(), lr=lr)
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(
        optimizer, mode="min", factor=0.5, patience=25
    )

    if use_explicit_recurrence:
        ds = TensorDataset(torch.tensor(Utr, dtype=dtype), torch.tensor(ytr, dtype=dtype))
        val_in = torch.tensor(Uva, dtype=dtype, device=device)
    else:
        ds = TensorDataset(torch.tensor(Xtr, dtype=dtype), torch.tensor(ytr, dtype=dtype))
        val_in = torch.tensor(Xva, dtype=dtype, device=device)

    val_y = torch.tensor(yva, dtype=dtype, device=device)
    loader = DataLoader(ds, batch_size=batch_size, shuffle=True)

    best_val = float("inf")
    best_state = None
    bad_epochs = 0
    patience = max(80, epochs // 4)
    history: List[Dict[str, float]] = []

    with torch.no_grad():
        val_zero = float(torch.mean((b0 * torch.tensor(Xva[:, :, 0], dtype=dtype, device=device) - val_y) ** 2).item())

    for epoch in range(1, epochs + 1):
        model.train()
        tr_sum = 0.0
        n_batches = 0
        for xb, yb in loader:
            xb = xb.to(device)
            yb = yb.to(device)
            optimizer.zero_grad(set_to_none=True)
            pred = model(xb) if use_explicit_recurrence else model.forward_from_states(xb)
            loss = torch.mean((pred - yb) ** 2)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), max_norm=5.0)
            optimizer.step()
            tr_sum += float(loss.detach().item())
            n_batches += 1

        model.eval()
        with torch.no_grad():
            pred_val = model(val_in) if use_explicit_recurrence else model.forward_from_states(val_in)
            val_loss = float(torch.mean((pred_val - val_y) ** 2).item())

        train_loss = tr_sum / max(n_batches, 1)
        scheduler.step(val_loss)
        history.append({
            "epoch": epoch,
            "train_mse_normalized": train_loss,
            "validation_mse_normalized": val_loss,
            "learning_rate": float(optimizer.param_groups[0]["lr"]),
        })

        if val_loss < best_val - 1e-12:
            best_val = val_loss
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            bad_epochs = 0
        else:
            bad_epochs += 1

        if verbose and (epoch == 1 or epoch % 100 == 0):
            print(
                f"    epoch {epoch:04d}/{epochs}: train MSE={train_loss:.4e}, "
                f"val MSE={val_loss:.4e}, lr={optimizer.param_groups[0]['lr']:.2e}"
            )
        if bad_epochs >= patience:
            if verbose:
                print(f"    early stopping at epoch {epoch}")
            break

    if best_state is not None:
        model.load_state_dict(best_state)

    theta_adam = model.theta.detach().cpu().numpy().astype(float)
    ytr_res = ytr - b0 * Xtr[:, :, 0]
    theta_ls = least_squares_readout(Xtr[:, :, 1:], ytr_res)

    # Validation & held-out test metrics (Adam vs LS oracle)
    yva_adam = b0 * Xva[:, :, 0] + np.einsum("ntr,r->nt", Xva[:, :, 1:], theta_adam)
    yva_ls = b0 * Xva[:, :, 0] + np.einsum("ntr,r->nt", Xva[:, :, 1:], theta_ls)
    yte_adam = b0 * Xte[:, :, 0] + np.einsum("ntr,r->nt", Xte[:, :, 1:], theta_adam)
    yte_ls = b0 * Xte[:, :, 0] + np.einsum("ntr,r->nt", Xte[:, :, 1:], theta_ls)

    adam_te = normalized_response_metrics(yte, yte_adam)
    ls_te = normalized_response_metrics(yte, yte_ls)

    info = {
        "omega_nd": wnd,
        "den_nd": den_nd,
        "b0": b0,
        "Phi": Phi,
        "Gamma": Gamma,
        "feat_scale": feat_scale,
        "dt_fit": dt_fit,
        "T_fit": T_fit,
        "n_steps": n_steps,
        "recurrence_equivalence_err": recur_err,
        "history": history,
        "val_mse_zero": val_zero,
        "val_mse_adam": float(np.mean((yva - yva_adam) ** 2)),
        "val_mse_ls": float(np.mean((yva - yva_ls) ** 2)),
        "test_metrics": {
            "Adam_test_normalized_RMSE": adam_te["normalized_RMSE"],
            "Adam_test_relative_RMSE": adam_te["relative_RMSE"],
            "LS_test_normalized_RMSE": ls_te["normalized_RMSE"],
            "LS_test_relative_RMSE": ls_te["relative_RMSE"],
        },
        "state_dict": {k: v.detach().cpu() for k, v in model.state_dict().items()},
        "model": model,
    }
    return theta_adam, theta_ls, info


# ---------------------------------------------------------------------------
# Quantitative fidelity metrics
# ---------------------------------------------------------------------------

def normalized_response_metrics(y: np.ndarray, yhat: np.ndarray) -> Dict[str, float]:
    if not (np.all(np.isfinite(y)) and np.all(np.isfinite(yhat))):
        return {"normalized_RMSE": float("nan"), "relative_RMSE": float("nan"), "R2": float("nan")}
    diff = y - yhat
    mse = float(np.mean(diff ** 2))
    rmse = math.sqrt(mse)
    denom = max(float(np.sqrt(np.mean(y ** 2))), 1e-12)
    var = max(float(np.var(y)), 1e-12)
    return {
        "normalized_RMSE": rmse,
        "relative_RMSE": rmse / denom,
        "R2": 1.0 - mse / var,
    }


def finite_step_metrics(
    y: np.ndarray, yhat: np.ndarray, h: np.ndarray, t: np.ndarray
) -> Dict[str, float]:
    if not (np.all(np.isfinite(y)) and np.all(np.isfinite(yhat))):
        return {
            "ISE": float("nan"),
            "RISE_step_error_over_impulse_energy": float("nan"),
            "IAE": float("nan"),
            "ITAE": float("nan"),
            "step_RMSE": float("nan"),
        }
    e = y - yhat
    ise = trapz(e * e, t)
    impulse_energy = max(trapz(h * h, t), 1e-15)
    return {
        "ISE": ise,
        "RISE_step_error_over_impulse_energy": ise / impulse_energy,
        "IAE": trapz(np.abs(e), t),
        "ITAE": trapz(t * np.abs(e), t),
        "step_RMSE": float(np.sqrt(np.mean(e * e))),
    }