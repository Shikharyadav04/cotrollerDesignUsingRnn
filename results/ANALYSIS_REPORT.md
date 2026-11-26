# BT-RNN Model Order Reduction: Complete Results & Engineering Analysis

## 1. Executive Summary
- **Real-World Plant:** 23rd-order Grid-Connected LCL Inverter + Cable Ladder + PWM Delay + Sensor Filter ($n = 23$, DC gain $= 1.0309$ A/V).
- **Automatic Order Selection:** Smallest order satisfying $2\sum_{j=r+1}^{n} \sigma_j \le \varepsilon = 0.025$ is **$r = 5$** (BT upper bound $= 0.020951$, universal lower bound $\sigma_{r+1} = 0.0084914$; verified minimal since at $r-1=4$ the bound is $0.12207 > 0.025$).
- **Compression & Compute Impact:** Reduces states by **78.3%** ($23 \to 5$), $A$-matrix parameters by **95.3%** ($529 \to 25$), embedded arithmetic cost by **18.4x** ($552 \to 30$ MACs/step), and batch closed-loop simulation runtime by **4.1x**.
- **Training Convergence & Repeatability:** PyTorch Adam converged to validation MSE $= 3.870e-05$ (matching closed-form LS oracle $= 3.874e-05$), with 5-seed held-out relative RMSE $= 4.058\% \pm 0.167\%$.

---

## 2. How the Controller Is Designed: FOM ($n=23$) vs. Proposed BT-RNN ($r=5$)
Both controllers are synthesized using the **exact same analytical loop-shaping formula** targeting crossover $f_c = 250$ Hz and phase margin $\text{PM} = 60^\circ$—with zero manual tuning—and then deployed directly onto the true 23th-order physical plant:

| Design Stage / Metric | Full-Order Model (FOM, n = 23) | Proposed BT-RNN ROM (r = 5) | Difference / Compression |
| --- | --- | --- | --- |
| Plant State Dimension (n -> r) | 23 states | 5 states | -78.3% states |
| State Matrix Entries (A: n^2 -> r^2) | 529 entries | 25 entries | -95.3% parameters |
| Discrete Update Cost (MACs / step) | 552 MACs | 30 MACs | 18.4x fewer ops |
| Plant DC Gain G(0) [A/V] | 1.03093 | 1.03093 | 0.0000% (exact b0) |
| Plant Magnitude |G(j*2pi*250Hz)| [A/V] | 0.13267 | 0.12413 | -6.44% |
| Plant Phase angle(G(j*2pi*250Hz)) [deg] | -101.60 | -98.34 | +3.26 deg |
| Required PI Phase phi_c [deg] | -18.40 | -21.66 | -3.26 deg |
| Synthesized Proportional Gain Kp [V/A] | 7.1519 | 7.4871 | +4.69% |
| Synthesized Integral Gain Ki [V/(A*s)] | 3737.24 | 4671.40 | +25.00% |
| Closed-Loop State Order (Plant + Integrator) | 24 poles | 6 poles (design) / 24 (real) | 100% stable on real plant |
| Achieved Crossover fc on Full Plant [Hz] | 250.00 | 266.32 | +6.53% |
| Achieved Phase Margin PM on Full Plant [deg] | 60.00 | 56.29 | -3.71 deg |
| Achieved Gain Margin GM on Full Plant [dB] | 7.40 | 7.06 | -0.34 dB |
| Peak Sensitivity Ms (Robustness) | 2.113 | 2.158 | +2.11% |
| Step Overshoot [%] / Settling ts [ms] | 19.22% / 5.41 ms | 22.42% / 4.81 ms | Pred RMSE = 1.168e-02 A |
| Grid-Voltage Sag (-10 V) Peak Excursion [A] | 1.169 | 1.136 | -2.87% |

**Why this proves BT-RNN's causal role:** Because BT and BT-RNN share the exact same denominator $D_{\text{BT}}(s)$, any improvement in $(K_p, K_i)$, phase margin, and digital-twin prediction accuracy comes strictly from the numerator coefficients learned by the PyTorch linear recurrent readout.

---

## 3. Open-Loop Model Reduction Performance (All 6 Methods)
| Method | Stable | Step ISE | RISE | Step IAE | Step ITAE | DC Err (%) | H-inf Err (%) | Ctrl Band Err (%) | Ctrl Phase Err (deg) | Res. Freq Err (%) | Res. Peak Err (dB) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Proposed BT-RNN | Yes | 2.890e-06 | 1.237e-08 | 2.470e-04 | 2.711e-06 | 0.000 | 8.73 | 2.21 | 6.56 | 0.00 | 0.22 |
| Balanced Truncation (BT) | Yes | 3.836e-06 | 1.642e-08 | 3.501e-04 | 8.740e-06 | 1.365 | 1.69 | 1.46 | 11.19 | 0.00 | 0.06 |
| Gain-corrected BT | Yes | 2.536e-06 | 1.085e-08 | 2.334e-04 | 2.601e-06 | 0.000 | 2.56 | 2.17 | 10.60 | 0.00 | 0.12 |
| Routh approximation | Yes | 1.299e-06 | 5.559e-09 | 1.065e-04 | 5.957e-07 | 0.000 | 86.57 | 0.33 | 1.90 | 47.98 | 17.13 |
| Routh stability method | Yes | 4.070e-06 | 1.742e-08 | 1.621e-04 | 8.963e-07 | 0.000 | 115.92 | 4.84 | 51.24 | 0.00 | 0.20 |
| Stability equation method | Yes | 2.528e-07 | 1.082e-09 | 4.205e-05 | 1.958e-07 | 0.000 | 35.07 | 1.07 | 1.85 | 0.00 | 4.52 |

---

## 4. Out-of-Distribution Real-World Excitation Stress Tests
Waveforms never seen during training (swept 20 Hz–4 kHz chirp crossing the 1.7 kHz LCL resonance, 50 Hz + 5th/7th/11th/13th grid harmonics, multi-step dispatch profile, and noisy switching PRBS):

| Method | Swept Chirp (20 Hz - 4 kHz) | Grid Harmonics (50 Hz + 5/7/11/13th) | Multi-Step Power Dispatch | Noisy Switching PRBS | Average Rel. RMSE (%) |
| --- | --- | --- | --- | --- | --- |
| Proposed BT-RNN | 4.86% | 3.73% | 3.42% | 6.41% | 4.61% |
| Balanced Truncation (BT) | 4.25% | 2.59% | 2.57% | 6.71% | 4.03% |
| Gain-corrected BT | 4.92% | 3.71% | 3.44% | 6.99% | 4.76% |
| Routh approximation | 27.19% | 0.30% | 4.91% | 66.90% | 24.83% |
| Routh stability method | 33.31% | 4.78% | 7.61% | 92.27% | 34.49% |
| Stability equation method | 11.72% | 0.25% | 2.12% | 31.33% | 11.36% |

---

## 5. Closed-Loop Performance on the True 23th-Order Plant
| Design Model | Kp | Ki | Stable | fc (Hz) | PM (deg) | GM (dB) | Ms | OS (%) | ts (ms) | Step IAE (mA*s) | Pred. RMSE | Sag Peak (A) | Noise u RMS (V) | Weak-Grid Min PM |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Full-order (oracle) | 7.152 | 3737.2 | Yes | 250.0 | 60.00 | 7.40 | 2.11 | 19.22 | 5.41 | 0.928 | -- | 1.169 | 0.148 | 49.8 |
| Proposed BT-RNN | 7.487 | 4671.4 | Yes | 266.3 | 56.29 | 7.06 | 2.16 | 22.42 | 4.81 | 0.909 | 1.168e-02 | 1.136 | 0.156 | 46.0 |
| Balanced Truncation (BT) | 7.325 | 5043.9 | Yes | 264.1 | 54.42 | 7.29 | 2.10 | 24.14 | 4.76 | 0.929 | 1.415e-02 | 1.141 | 0.152 | 43.4 |
| Gain-corrected BT | 7.434 | 5076.9 | Yes | 267.5 | 54.50 | 7.15 | 2.13 | 24.14 | 4.77 | 0.918 | 1.459e-02 | 1.134 | 0.154 | 43.8 |
| Routh approximation | 7.152 | 3737.9 | Yes | 250.0 | 60.00 | 7.40 | 2.11 | 19.22 | 5.41 | 0.928 | 2.582e-02 | 1.169 | 0.148 | 49.8 |
| Routh stability method | 6.463 | 6129.2 | Yes | 250.3 | 47.28 | 8.49 | 1.88 | 31.11 | 5.51 | 1.060 | 1.198e+08 | 1.184 | 0.133 | 34.8 |
| Stability equation method | 7.225 | 3770.3 | Yes | 252.5 | 59.94 | 7.31 | 2.13 | 19.27 | 5.41 | 0.921 | 1.520e-02 | 1.164 | 0.150 | 49.9 |

---

## 6. Practical Engineering Usefulness Scorecard
| Engineering Value Pillar | Quantified BT-RNN Result | Practical Real-World Significance |
| --- | --- | --- |
| 1. Model Compression | n=23 -> r=5 (-78.3% states); A-matrix: 529 -> 25 (-95.3%) | Eliminates 18 fast cable/delay/sensor states while retaining dominant inverter & 1.7 kHz LCL dynamics. |
| 2. Embedded / Real-Time Compute | 552 -> 30 MACs/step (18.4x reduction) | Fits comfortably inside a 10 kHz (100 us) DSP/FPGA control ISR for real-time observers, MPC, or HIL twins. |
| 3. Batch Simulation Speedup | 1.01s -> 0.25s (4.1x faster) | Verified over 2000 closed-loop scenarios x 2000 steps; accelerates Monte-Carlo grid studies. |
| 4. Hard Stability & DC Guarantees | 100% LHP poles (fixed BT); DC err = 0.0000% | Unlike unconstrained black-box NNs, cannot destabilize open loop or introduce steady-state current offset. |
| 5. Open-Loop & Resonance Fidelity | Step ISE +24.7% vs BT; Res. freq err = 0.00% | Learns numerator corrections via PyTorch Adam to improve transient accuracy while keeping exact LCL resonance. |
| 6. Unseen Real-World Waveforms | Avg OOD rel. RMSE = 4.61% (BT: 4.03%) | Generalizes across 20 Hz-4 kHz chirp, 5th/7th/11th/13th grid harmonics, power dispatch steps, and noisy PRBS. |
| 7. Training Reliability (5 Seeds) | Test rel. RMSE = 4.058% +/- 0.167%; H-inf err = 8.37% +/- 0.56% | Convex linear readout guarantees consistent convergence close to the closed-form LS global optimum. |
| 8. First-Shot Control & Robustness | PM=56.3 deg, GM=7.1 dB; 100% stable across Lg=0.2-10 mH (min PM=46.0 deg) | Controllers designed solely on the 5th-order BT-RNN survive 50x grid-impedance swings & -10 V sags with zero retuning. |

---

## 7. Exported Artifacts
- **Publication Tables (PNG, Vector PDF, CSV):** `tables/table1_...` through `tables/table5_...`
- **LaTeX Code for Thesis/Paper:** `tables/latex_tables.tex`
- **Executive Summary Figure:** `10_usefulness_and_fom_vs_rom.png` / `.pdf`
- **PyTorch Checkpoint:** `C:\Users\shikh\OneDrive\Desktop\bt_rnn_code\bt_rnn_code\results\trained_bt_rnn_order_5.pt`
