"""High-order grid-connected inverter plant (d-axis, decoupled dq frame).

Control channel:     inverter modulation voltage v_d  ->  measured grid-side current i_gd.
Disturbance channel: grid voltage perturbation v_g    ->  measured grid-side current i_gd.

Model chain (physical units, SI):
    VSI -> [PWM/comp delay (Pade, order 4)] -> L1 -> Cf (shunt) -> L2
    -> cable ladder (N pi-sections) -> grid (+Lg, v_g)
    -> current-sensor filter (2nd-order Butterworth)
Order = (2N+5) + 4 + 2  (N=6 -> n=23).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from math import factorial
import numpy as np
import scipy.linalg as la
import scipy.signal as sig


@dataclass(frozen=True)
class LCLParams:
    L1: float = 2.0e-3      # inverter-side inductor [H]
    R1: float = 0.10        # its ESR [ohm]
    Cf: float = 5.0e-6      # filter capacitor [F]
    Rc: float = 0.30        # capacitor ESR (passive damping) [ohm]
    L2: float = 1.0e-3      # grid-side inductor [H]
    R2: float = 0.05        # ESR [ohm]
    Lg: float = 1.0e-3      # grid (feeder) inductance [H]  <- varied for weak-grid test
    Rg: float = 0.10        # grid resistance [ohm]
    N: int = 6              # cable pi-sections
    Rk: float = 0.12        # cable series R per section [ohm]
    Lk: float = 0.15e-3     # cable series L per section [H]
    Ck: float = 0.8e-6      # cable shunt C per section [F]
    Rck: float = 2.0        # series damping of each shunt C [ohm]
    fs: float = 10e3        # switching/sampling frequency [Hz]
    delay_Ts: float = 1.5   # total delay in sampling periods
    pade_order: int = 4
    f_sensor: float = 4e3   # sensor (anti-alias) filter corner [Hz]


def _series(sys1, sys2):
    """Series connection sys1 -> sys2 of (A,B,C,D) tuples (SISO)."""
    A1, B1, C1, D1 = sys1
    A2, B2, C2, D2 = sys2
    n1, n2 = A1.shape[0], A2.shape[0]
    A = np.block([[A1, np.zeros((n1, n2))], [B2 @ C1, A2]])
    B = np.vstack([B1, B2 @ D1])
    C = np.hstack([D2 @ C1, C2])
    D = D2 @ D1
    return A, B, C, D


def electrical_network(p: LCLParams, return_disturbance: bool = False):
    """State-space of [v_inv, v_grid] -> i_grid for the LCL + cable ladder.

    Built as a ladder (series branches = current states, shunt branches = voltage states):
    x = [i_L1, v_C, i_L2, (v_Ck, i_Lk)*N, i_Lg].
    Shunt capacitor branches carry a series damping resistor Rc.
    Output: current of the last series branch (grid-side current).
    """
    series = [(p.L1, p.R1), (p.L2, p.R2)] + [(p.Lk, p.Rk)] * p.N + [(p.Lg, p.Rg)]
    shunts = [(p.Cf, p.Rc)] + [(p.Ck, p.Rck)] * (p.N + 1)
    ns, nsh = len(series), len(shunts)
    assert ns == nsh + 1
    n = ns + nsh

    A = np.zeros((n, n))
    B = np.zeros((n, 1))
    B_dist = np.zeros((n, 1))
    C = np.zeros((1, n))

    ii = lambda k: 2 * k
    vv = lambda k: 2 * k + 1

    for k, (L, R) in enumerate(series):
        # L di_k/dt = e_{k-1} - e_k - R i_k   (e_{-1}=v_inv, e_last=v_grid)
        row = ii(k)
        if k == 0:
            B[row, 0] += 1.0 / L
        else:
            _, Rcp = shunts[k - 1]
            A[row, vv(k - 1)] += 1.0 / L
            A[row, ii(k - 1)] += Rcp / L
            A[row, ii(k)] -= Rcp / L

        if k < nsh:
            _, Rcn = shunts[k]
            A[row, vv(k)] -= 1.0 / L
            A[row, ii(k)] -= Rcn / L
            A[row, ii(k + 1)] += Rcn / L
        else:
            # Grid voltage disturbance v_g opposes grid-side current: L_g di_g/dt = ... - v_g
            B_dist[row, 0] -= 1.0 / L

        A[row, ii(k)] -= R / L

    for k, (Cc, _) in enumerate(shunts):
        # C dv_k/dt = i_k - i_{k+1}
        A[vv(k), ii(k)] += 1.0 / Cc
        A[vv(k), ii(k + 1)] -= 1.0 / Cc

    C[0, ii(ns - 1)] = 1.0
    D = np.zeros((1, 1))
    if return_disturbance:
        return (A, B, C, D), B_dist
    return A, B, C, D


_W0 = 2.0 * np.pi * 1e3  # scaling frequency used only for realisation conditioning


def _scaled_back(num, den):
    """Realise tf in scaled time s'=s/_W0 (well-conditioned companion form), return physical ss."""
    A, B, C, D = sig.tf2ss(num, den)
    return A * _W0, B * _W0, C, D


def _pade(Td: float, n: int):
    c = [
        factorial(2 * n - k) * factorial(n)
        / (factorial(2 * n) * factorial(k) * factorial(n - k))
        for k in range(n + 1)
    ]
    den = np.array([c[k] * Td ** k for k in range(n, -1, -1)], dtype=float)
    num = np.array([c[k] * (-Td) ** k for k in range(n, -1, -1)], dtype=float)
    return num / den[0], den / den[0]


def pade_delay(Td: float, order: int):
    num, den = _pade(Td * _W0, order)
    return _scaled_back(num, den)


def sensor_filter(fc: float):
    b, a = sig.butter(2, 2.0 * np.pi * fc / _W0, analog=True)
    return _scaled_back(b, a)


def build_plant_with_disturbance(
    p: LCLParams = LCLParams(),
    with_delay: bool = True,
    with_sensor: bool = True,
):
    """Build full-order physical state-space + grid-voltage disturbance input matrix B_dist.

    Returns:
        sys: (A, B, C, D) for control channel v_inv [V] -> measured i_grid [A]
        B_dist: (n, 1) input matrix for grid-voltage disturbance v_grid [V] -> measured i_grid [A]
    """
    (Ae, Be, Ce, De), Bde = electrical_network(p, return_disturbance=True)
    A, B, C, D = Ae, Be, Ce, De
    Bd = Bde

    if with_delay:
        # Delay acts on inverter voltage command only (not on physical grid voltage v_g).
        Ad, Bd_in, Cd, Dd = pade_delay(p.delay_Ts / p.fs, p.pade_order)
        n1, n2 = Ad.shape[0], A.shape[0]
        A = np.block([[Ad, np.zeros((n1, n2))], [B @ Cd, A]])
        B = np.vstack([Bd_in, B @ Dd])
        Bd = np.vstack([np.zeros((n1, 1)), Bd])
        C = np.hstack([D @ Cd, C])
        D = D @ Dd

    if with_sensor:
        # Sensor filter acts on measured grid current (both control & disturbance responses).
        As, Bs, Cs, Ds = sensor_filter(p.f_sensor)
        n1, n2 = A.shape[0], As.shape[0]
        A = np.block([[A, np.zeros((n1, n2))], [Bs @ C, As]])
        B = np.vstack([B, Bs @ D])
        Bd = np.vstack([Bd, np.zeros((n2, 1))])
        C = np.hstack([Ds @ C, Cs])
        D = Ds @ D

    A, B, C, D, Bd = [np.asarray(x, dtype=float) for x in (A, B, C, D, Bd)]
    # Diagonal similarity balancing (mixed A / V states) -> well-conditioned Gramians
    Ab, T = la.matrix_balance(A, permute=False, separate=False)
    Ti = np.linalg.inv(T)
    return (Ab, Ti @ B, C @ T, D), Ti @ Bd


def build_plant(p: LCLParams = LCLParams(), with_delay: bool = True, with_sensor: bool = True):
    """Full-order plant: ss tuple (A,B,C,D), physical units. Input = voltage [V], output = current [A]."""
    sys, _ = build_plant_with_disturbance(p, with_delay=with_delay, with_sensor=with_sensor)
    return sys


def freqresp(sys, w):
    A, B, C, D = sys
    n = A.shape[0]
    I = np.eye(n)
    return np.array([(C @ np.linalg.solve(1j * wi * I - A, B) + D)[0, 0] for wi in w])


if __name__ == "__main__":
    (A, B, C, D), Bd = build_plant_with_disturbance()
    ev = np.linalg.eigvals(A)
    k_ctrl = float(-(C @ np.linalg.solve(A, B))[0, 0])
    k_dist = float(-(C @ np.linalg.solve(A, Bd))[0, 0])
    print("order:", A.shape[0], "max Re(pole):", ev.real.max())
    print(f"DC gain control (v_inv->i_g): {k_ctrl:.6f} A/V")
    print(f"DC gain disturb (v_g  ->i_g): {k_dist:.6f} A/V  (check sum={k_ctrl + k_dist:.2e})")