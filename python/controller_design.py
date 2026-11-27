"""Downstream closed-loop controller validation on the full-order physical plant.

Designs a standard industrial PI current controller solely from each reduced model, then
tests it on the true 23rd-order plant across:
1. Reference-step tracking & loop margins (fc, PM, GM, Ms, Mt);
2. Digital-twin prediction fidelity (ROM-predicted closed loop vs actual full plant);
3. Real-world grid-voltage sag disturbance rejection (v_g step entering at Lg);
4. Current-sensor measurement noise amplification (output current & actuator effort RMS).
"""
from __future__ import annotations

from typing import Dict, Optional, Tuple
import numpy as np
import scipy.linalg as la

from bt_rnn_core import rom_ss_physical, tf_freqresp
from lcl_plant import freqresp

# Real-world reference current step for the 50 kVA, 400 V (L-L RMS), 50 Hz LCL inverter
# (I_rated_rms = 72.17 A, I_rated_peak = 102.06 A): 25.0 A is a ~0.25 p.u. (~12.25 kW)
# active-current dispatch step that keeps modulation peaks (~233 V) within the +/-300 V DC-bus limit.
DEFAULT_I_REF: float = 25.0


def design_pi(num: np.ndarray, den: np.ndarray, fc: float, pm_deg: float) -> Tuple[float, float, float]:
    """Compute (Kp, Ki) so C(jw)G_r(jw) has |L|=1 and phase = -180 + PM at w = 2*pi*fc."""
    wc = 2.0 * np.pi * fc
    g = tf_freqresp(num, den, np.array([wc]))[0]
    if not np.isfinite(g) or abs(g) < 1e-14:
        return float("nan"), float("nan"), float("nan")
    phic = np.radians(-180.0 + pm_deg) - np.angle(g)
    phic = (phic + np.pi) % (2.0 * np.pi) - np.pi
    Kp = np.cos(phic) / abs(g)
    Ki = -wc * np.sin(phic) / abs(g)
    return float(Kp), float(Ki), float(np.degrees(phic))


def closed_loop_ss(sys, Kp: float, Ki: float, B_dist: Optional[np.ndarray] = None):
    """Augmented closed-loop state space with integrator state x_i (dx_i/dt = r - y_meas).

    Returns (Acl, B_ref, Ccl, B_cl_dist, B_cl_noise).
    """
    A, B, C, _ = sys
    n = A.shape[0]
    Acl = np.block([[A - Kp * (B @ C), Ki * B], [-C, np.zeros((1, 1))]])
    B_ref = np.vstack([Kp * B, [[1.0]]])
    Ccl = np.hstack([C, np.zeros((1, 1))])
    B_cl_noise = np.vstack([-Kp * B, [[-1.0]]])
    if B_dist is not None:
        B_cl_dist = np.vstack([B_dist, np.zeros((1, 1))])
    else:
        B_cl_dist = np.zeros((n + 1, 1))
    return Acl, B_ref, Ccl, B_cl_dist, B_cl_noise


def _discretize_zoh(A: np.ndarray, B_mat: np.ndarray, dt: float) -> Tuple[np.ndarray, np.ndarray]:
    n = A.shape[0]
    m = B_mat.shape[1]
    M = np.zeros((n + m, n + m), dtype=float)
    M[:n, :n] = A * dt
    M[:n, n:] = B_mat * dt
    E = la.expm(M)
    return E[:n, :n], E[:n, n:]


def simulate_step(
    sys, Kp: float, Ki: float, T: float = 0.04, dt: float = 5e-6, amp: float = DEFAULT_I_REF
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Exact ZOH simulation of closed-loop reference step; returns (t, y, u)."""
    N = int(round(T / dt)) + 1
    t = np.arange(N) * dt
    if not (np.isfinite(Kp) and np.isfinite(Ki)):
        return t, np.full(N, np.nan), np.full(N, np.nan)

    Acl, B_ref, Ccl, _, _ = closed_loop_ss(sys, Kp, Ki)
    Ad, Bd = _discretize_zoh(Acl, B_ref, dt)
    n = Acl.shape[0]
    x = np.zeros((n, 1), dtype=float)
    y = np.zeros(N, dtype=float)
    u = np.zeros(N, dtype=float)
    for k in range(N):
        y[k] = float((Ccl @ x)[0, 0])
        u[k] = Kp * (amp - y[k]) + Ki * float(x[-1, 0])
        x = Ad @ x + Bd * amp
        if not np.all(np.isfinite(x)) or np.max(np.abs(x)) > 1e12:
            y[k + 1 :] = np.nan
            u[k + 1 :] = np.nan
            break
    return t, y, u


def simulate_disturbance(
    sys,
    B_dist: np.ndarray,
    Kp: float,
    Ki: float,
    T: float = 0.04,
    dt: float = 5e-6,
    v_sag: float = -10.0,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, Dict[str, float]]:
    """Simulate a sudden grid-voltage sag step (v_g = v_sag [V]) at zero reference deviation.

    Measures peak grid-current excursion, 2% recovery time, and disturbance IAE.
    """
    N = int(round(T / dt)) + 1
    t = np.arange(N) * dt
    if not (np.isfinite(Kp) and np.isfinite(Ki)):
        nan_m = dict(stable=False, peak_dev_A=np.nan, recovery_ms=np.nan, dist_IAE=np.nan)
        return t, np.full(N, np.nan), np.full(N, np.nan), nan_m

    Acl, _, Ccl, B_cl_dist, _ = closed_loop_ss(sys, Kp, Ki, B_dist=B_dist)
    Ad, Bd = _discretize_zoh(Acl, B_cl_dist, dt)
    n = Acl.shape[0]
    x = np.zeros((n, 1), dtype=float)
    y = np.zeros(N, dtype=float)
    u = np.zeros(N, dtype=float)
    for k in range(N):
        y[k] = float((Ccl @ x)[0, 0])
        u[k] = -Kp * y[k] + Ki * float(x[-1, 0])
        x = Ad @ x + Bd * v_sag
        if not np.all(np.isfinite(x)) or np.max(np.abs(x)) > 1e12:
            y[k + 1 :] = np.nan
            u[k + 1 :] = np.nan
            break

    if not np.all(np.isfinite(y)):
        return t, y, u, dict(stable=False, peak_dev_A=np.nan, recovery_ms=np.nan, dist_IAE=np.nan)

    peak_dev = float(np.max(np.abs(y)))
    thresh = max(0.05 * peak_dev, 1e-3)
    outside = np.where(np.abs(y) > thresh)[0]
    rec_ms = float(t[outside[-1]] * 1e3) if len(outside) else 0.0
    dist_iae = float(np.sum(np.abs(y)) * dt)
    return t, y, u, dict(
        stable=True,
        peak_dev_A=peak_dev,
        recovery_ms=rec_ms,
        dist_IAE=dist_iae,
    )


def simulate_noise_rejection(
    sys,
    Kp: float,
    Ki: float,
    T: float = 0.02,
    dt: float = 10e-6,
    sigma_n: float = 0.02,
    seed: int = 42,
) -> Dict[str, float]:
    """Evaluate output current noise RMS & actuator voltage effort RMS under sensor noise."""
    if not (np.isfinite(Kp) and np.isfinite(Ki)):
        return dict(stable=False, current_noise_rms_A=np.nan, control_effort_rms_V=np.nan, control_peak_V=np.nan)

    Acl, _, Ccl, _, B_cl_noise = closed_loop_ss(sys, Kp, Ki)
    if np.max(np.real(np.linalg.eigvals(Acl))) >= 0.0:
        return dict(stable=False, current_noise_rms_A=np.nan, control_effort_rms_V=np.nan, control_peak_V=np.nan)

    Ad, Bn = _discretize_zoh(Acl, B_cl_noise, dt)
    N = int(round(T / dt)) + 1
    rng = np.random.default_rng(seed)
    noise = rng.normal(0.0, sigma_n, size=N)
    n = Acl.shape[0]
    x = np.zeros((n, 1), dtype=float)
    y = np.zeros(N, dtype=float)
    u = np.zeros(N, dtype=float)
    for k in range(N):
        y[k] = float((Ccl @ x)[0, 0])
        u[k] = -Kp * (y[k] + noise[k]) + Ki * float(x[-1, 0])
        x = Ad @ x + Bn * noise[k]
        if not np.all(np.isfinite(x)) or np.max(np.abs(x)) > 1e12:
            return dict(stable=False, current_noise_rms_A=np.nan, control_effort_rms_V=np.nan, control_peak_V=np.nan)

    # Discard initial 10% transient
    k0 = N // 10
    return dict(
        stable=True,
        current_noise_rms_A=float(np.sqrt(np.mean(y[k0:] ** 2))),
        control_effort_rms_V=float(np.sqrt(np.mean(u[k0:] ** 2))),
        control_peak_V=float(np.max(np.abs(u[k0:]))),
    )


def step_metrics(t: np.ndarray, y: np.ndarray, amp: float = DEFAULT_I_REF) -> Dict[str, float]:
    if not np.all(np.isfinite(y)):
        return dict(stable=False, overshoot=np.nan, settling=np.nan, rise=np.nan, IAE=np.nan, ITAE=np.nan)
    e = amp - y
    dt = t[1] - t[0]
    iae = float(np.sum(np.abs(e)) * dt)
    itae = float(np.sum(t * np.abs(e)) * dt)
    os_ = max(0.0, float((y.max() - amp) / amp * 100.0))
    outside = np.where(np.abs(e) > 0.02 * amp)[0]
    ts = float(t[outside[-1]]) if len(outside) else 0.0
    try:
        idx90 = np.where(y >= 0.9 * amp)[0]
        idx10 = np.where(y >= 0.1 * amp)[0]
        tr = float(t[idx90[0]] - t[idx10[0]]) if (len(idx90) and len(idx10)) else np.nan
    except Exception:
        tr = np.nan
    return dict(stable=True, overshoot=os_, settling=ts, rise=tr, IAE=iae, ITAE=itae)


def closed_loop_prediction_error(y_pred: Optional[np.ndarray], y_actual: np.ndarray) -> float:
    """Digital-twin accuracy: RMSE between ROM-predicted closed-loop step and actual full plant."""
    if y_pred is None or not (np.all(np.isfinite(y_pred)) and np.all(np.isfinite(y_actual))):
        return float("nan")
    return float(np.sqrt(np.mean((y_pred - y_actual) ** 2)))


def loop_analysis(sys, Kp: float, Ki: float, f: Optional[np.ndarray] = None) -> Dict[str, object]:
    """Closed-loop poles + frequency-domain margins (fc, PM, GM_dB, Ms, Mt) of L = C*G."""
    if f is None:
        f = np.logspace(0.5, np.log10(2e4), 6000)
    if not (np.isfinite(Kp) and np.isfinite(Ki)):
        return dict(
            stable=False, pole_max=np.nan, fc=np.nan, pm=np.nan, gm_db=np.nan,
            f_pc=np.nan, Ms=np.nan, Mt=np.nan, f=f, L=np.full_like(f, np.nan), S=np.full_like(f, np.nan),
        )

    Acl, _, _, _, _ = closed_loop_ss(sys, Kp, Ki)
    pole_max = float(np.max(np.linalg.eigvals(Acl).real))
    w = 2.0 * np.pi * f
    G = freqresp(sys, w)
    Cj = Kp + Ki / (1j * w)
    L = Cj * G
    S = 1.0 / (1.0 + L)
    mag = np.abs(L)
    ph = np.unwrap(np.angle(L))

    # Gain crossover (|L| = 1) -> Phase Margin
    idx_gc = np.where((mag[:-1] >= 1.0) & (mag[1:] < 1.0))[0]
    if len(idx_gc):
        i = idx_gc[0]
        fc = float(np.interp(0.0, [np.log(mag[i + 1]), np.log(mag[i])], [f[i + 1], f[i]]))
        pm = float(180.0 + np.degrees(np.interp(fc, f[i : i + 2], ph[i : i + 2])))
    else:
        fc, pm = np.nan, np.nan

    # Phase crossover (phase = -pi) -> Gain Margin
    ph_deg = np.degrees(ph)
    idx_pc = np.where((ph_deg[:-1] >= -180.0) & (ph_deg[1:] < -180.0))[0]
    if len(idx_pc):
        gms = []
        fpcs = []
        for i in idx_pc:
            fpc = float(np.interp(-180.0, [ph_deg[i + 1], ph_deg[i]], [f[i + 1], f[i]]))
            mag_pc = float(np.interp(fpc, f[i : i + 2], mag[i : i + 2]))
            gms.append(-20.0 * np.log10(max(mag_pc, 1e-15)))
            fpcs.append(fpc)
        k_min = int(np.argmin(gms))
        gm_db, f_pc = float(gms[k_min]), float(fpcs[k_min])
    else:
        gm_db, f_pc = float("inf"), np.nan

    return dict(
        stable=pole_max < 0.0,
        pole_max=pole_max,
        fc=fc,
        pm=pm,
        gm_db=gm_db,
        f_pc=f_pc,
        Ms=float(np.max(np.abs(S))),
        Mt=float(np.max(np.abs(L * S))),
        f=f,
        L=L,
        S=S,
    )