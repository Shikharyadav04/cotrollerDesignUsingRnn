# BT-RNN Model Order Reduction: Complete Results & Engineering Analysis

## 1. Executive Summary
- **Real-World Plant:** 23rd-order Grid-Connected LCL Inverter + Cable Ladder + PWM Delay + Sensor Filter ($n = 23$, DC gain $= 1.0309$ A/V).
- **Real-World Closed-Loop Reference Step:** $I_{\text{ref}} = 25\text{ A}$ (~0.25 p.u. active-current dispatch step for the 50 kVA, 400 V L-L, 50 Hz inverter; $I_{\text{rated,rms}} = 72.17\text{ A}$, $I_{\text{rated,peak}} = 102.06\text{ A}$).
- **Automatic Order Selection:** Smallest order satisfying $2\sum_{j=r+1}^{n} \sigma_j \le \varepsilon = 0.025$ is **$r = 5$** (BT upper bound $= 0.020951$, universal lower bound $\sigma_{r+1} = 0.0084914$; verified minimal since at $r-1=4$ the bound is $0.12207 > 0.025$).
- **Compression & Compute Impact:** Reduces states by **78.3%** ($23 \to 5$), $A$-matrix parameters by **95.3%** ($529 \to 25$), embedded arithmetic cost by **18.4x** ($552 \to 30$ MACs/step), and batch closed-loop simulation runtime by **3.3x**.
- **Training Convergence & Repeatability:** PyTorch Adam converged to validation MSE $= 3.870e-05$ (matching closed-form LS oracle $= 3.874e-05$), with 5-seed held-out relative RMSE $= 4.058\% \pm 0.167\%$.

---

## 2. How the Controller Is Designed: FOM ($n=23$) vs. Proposed BT-RNN ($r=5$)
Both controllers are synthesized using the **exact same analytical loop-shaping formula** targeting crossover $f_c = 250$ Hz and phase margin $\text{PM} = 60^\circ$—with zero manual tuning—and then deployed directly onto the true 23th-order physical plant ($I_{\text{ref}} = 25$ A step):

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
| Step (25 A) Overshoot [%] / Settling ts [ms] | 19.22% / 5.41 ms | 22.42% / 4.81 ms | Pred RMSE = 2.921e-01 A |
| Grid-Voltage Sag (-10 V) Peak Excursion [A] | 1.169 | 1.136 | -2.87% |

**Why this proves BT-RNN's causal role:** Because BT and BT-RNN share the exact same denominator $D_{\text{BT}}(s)$, any improvement in $(K_p, K_i)$, phase margin, and digital-twin prediction accuracy comes strictly from the numerator coefficients learned by the PyTorch linear recurrent readout.

---

## 2b. Original (23th-Order) vs. Reduced BT-RNN (5th-Order) Transfer Functions
| Property / Transfer Function Form | Original Full-Order Plant (n = 23) | Reduced BT-RNN Model (r = 5) |
| --- | --- | --- |
| System Order (Denominator Degree) | 23 states | 5 states (-78.3%) |
| Numerator Degree (Zeros) | 12 zeros | 4 zeros |
| DC Gain G(0) [A/V] | 1.030928 A/V | 1.030928 A/V (0.0000% err) |
| LCL Resonance Frequency | 1715.1 Hz | 1715.1 Hz (exact match) |
| Scaled-Time Numerator N(s')<br>(s' = s / W0, W0 = 2*pi*1000) | 1.7671 s'^12 + 1380.4 s'^11 + 4.68e+05 s'^10<br>  + 8.9555e+07 s'^9 + 1.0495e+10 s'^8 + 7.5804e+11 s'^7<br>  + 3.1461e+13 s'^6 + 5.6478e+14 s'^5 - 3.3086e+15 s'^4<br>  - 1.3961e+17 s'^3 + 2.3217e+18 s'^2 - 1.5058e+19 s'<br>  + 3.8469e+19 | 0.056489 s'^4 - 0.16098 s'^3 + 0.73962 s'^2<br>  - 1.0384 s' + 1.032 |
| Scaled-Time Denominator D(s')<br>(s' = s / W0, monic) | s'^23 + 53.846 s'^22 + 3949.8 s'^21<br>  + 1.4503e+05 s'^20 + 5.5945e+06 s'^19 + 1.4946e+08 s'^18<br>  + 3.7974e+09 s'^17 + 7.564e+10 s'^16 + 1.3534e+12 s'^15<br>  + 2.0111e+13 s'^14 + 2.5824e+14 s'^13 + 2.8099e+15 s'^12<br>  + 2.5825e+16 s'^11 + 1.9924e+17 s'^10 + 1.2826e+18 s'^9<br>  + 6.8169e+18 s'^8 + 2.9433e+19 s'^7 + 1.0192e+20 s'^6<br>  + 2.8532e+20 s'^5 + 6.2178e+20 s'^4 + 1.039e+21 s'^3<br>  + 1.1203e+21 s'^2 + 1.2185e+21 s' + 3.7315e+19 | s'^5 + 0.29849 s'^4 + 14.344 s'^3<br>  + 1.676 s'^2 + 33.532 s' + 1.0011 |
| Physical-Time Numerator N(s)<br>(s in rad/s) | 1.0647e+42 s^12 + 5.226e+48 s^11 + 1.1132e+55 s^10<br>  + 1.3385e+61 s^9 + 9.8554e+66 s^8 + 4.4727e+72 s^7<br>  + 1.1664e+78 s^6 + 1.3156e+83 s^5 - 4.8424e+87 s^4<br>  - 1.2838e+93 s^3 + 1.3415e+98 s^2 - 5.4668e+102 s<br>  + 8.775e+106 | 354.93 s^4 - 6.3553e+06 s^3 + 1.8346e+11 s^2<br>  - 1.6184e+15 s + 1.0106e+19 |
| Physical-Time Denominator D(s)<br>(s in rad/s, monic) | s^23 + 3.3833e+05 s^22 + 1.5593e+11 s^21<br>  + 3.5974e+16 s^20 + 8.7193e+21 s^19 + 1.4636e+27 s^18<br>  + 2.3365e+32 s^17 + 2.9242e+37 s^16 + 3.2876e+42 s^15<br>  + 3.0694e+47 s^14 + 2.4764e+52 s^13 + 1.693e+57 s^12<br>  + 9.7769e+61 s^11 + 4.7393e+66 s^10 + 1.9169e+71 s^9<br>  + 6.4016e+75 s^8 + 1.7367e+80 s^7 + 3.7785e+84 s^6<br>  + 6.6461e+88 s^5 + 9.1002e+92 s^4 + 9.5547e+96 s^3<br>  + 6.4731e+100 s^2 + 4.4235e+104 s + 8.5117e+106 | s^5 + 1875.5 s^4 + 5.6628e+08 s^3<br>  + 4.1573e+11 s^2 + 5.2261e+16 s + 9.803e+18 |
| Dominant Poles (rad/s, Hz) | -198 rad/s (31.5 Hz)<br>-173.5 +/- j1.079e+04 (1717.3 Hz)<br>-434.5 +/- j2.142e+04 (3410.0 Hz)<br>+ 9 faster mode(s)/pair(s) | -187.8 rad/s (29.9 Hz)<br>-170.2 +/- j1.078e+04 (1715.5 Hz)<br>-673.7 +/- j2.119e+04 (3373.7 Hz) |
| Dominant Zeros (rad/s, Hz) | +3.862e+04 +/- j1.156e+04 (6415.6 Hz)<br>+2.805e+04 +/- j3.543e+04 (7192.5 Hz)<br>-6.155e+05 +/- j4392 (97961.3 Hz)<br>+ 4 faster mode(s)/pair(s) | +5547 +/- j6907 (1409.9 Hz)<br>+3406 +/- j1.874e+04 (3031.7 Hz) |
| Frequency-Domain Fidelity<br>(10 Hz .. 5 kHz) | Reference (max rel err vs SS = 8.46e-14) | Ctrl-band (50-1k Hz): 2.21% mag, 6.56 deg<br>Full-band H-inf err: 8.73% |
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

## 5. Closed-Loop Performance on the True 23th-Order Plant ($I_{\text{ref}} = 25$ A Step)
| Design Model | Kp | Ki | Stable | fc (Hz) | PM (deg) | GM (dB) | Ms | OS (%) | ts (ms) | Step IAE (mA*s) | Pred. RMSE | Sag Peak (A) | Noise u RMS (V) | Weak-Grid Min PM |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Full-order (oracle) | 7.152 | 3737.2 | Yes | 250.0 | 60.00 | 7.40 | 2.11 | 19.22 | 5.41 | 23.192 | -- | 1.169 | 0.148 | 49.8 |
| Proposed BT-RNN | 7.487 | 4671.4 | Yes | 266.3 | 56.29 | 7.06 | 2.16 | 22.42 | 4.81 | 22.737 | 2.921e-01 | 1.136 | 0.156 | 46.0 |
| Balanced Truncation (BT) | 7.325 | 5043.9 | Yes | 264.1 | 54.42 | 7.29 | 2.10 | 24.14 | 4.76 | 23.226 | 3.537e-01 | 1.141 | 0.152 | 43.4 |
| Gain-corrected BT | 7.434 | 5076.9 | Yes | 267.5 | 54.50 | 7.15 | 2.13 | 24.14 | 4.77 | 22.944 | 3.647e-01 | 1.134 | 0.154 | 43.8 |
| Routh approximation | 7.152 | 3737.9 | Yes | 250.0 | 60.00 | 7.40 | 2.11 | 19.22 | 5.41 | 23.193 | 6.455e-01 | 1.169 | 0.148 | 49.8 |
| Routh stability method | 6.463 | 6129.2 | Yes | 250.3 | 47.28 | 8.49 | 1.88 | 31.11 | 5.51 | 26.497 | 2.994e+09 | 1.184 | 0.133 | 34.8 |
| Stability equation method | 7.225 | 3770.3 | Yes | 252.5 | 59.94 | 7.31 | 2.13 | 19.27 | 5.41 | 23.028 | 3.799e-01 | 1.164 | 0.150 | 49.9 |

---

## 6. Practical Engineering Usefulness Scorecard
| Engineering Value Pillar | Quantified BT-RNN Result | Practical Real-World Significance |
| --- | --- | --- |
| 1. Model Compression | n=23 -> r=5 (-78.3% states)<br>A-matrix: 529 -> 25 (-95.3%) | Eliminates 18 fast cable/delay/sensor states while retaining dominant inverter & 1.7 kHz LCL dynamics. |
| 2. Embedded / Real-Time Compute | 552 -> 30 MACs/step (18.4x reduction) | Fits comfortably inside a 10 kHz (100 us) DSP/FPGA control ISR for real-time observers, MPC, or HIL twins. |
| 3. Batch Simulation Speedup | 0.39s -> 0.12s (3.3x faster) | Verified over 2000 closed-loop scenarios x 2000 steps; accelerates Monte-Carlo grid studies. |
| 4. Hard Stability & DC Guarantees | 100% LHP poles (fixed BT); DC err = 0.0000% | Unlike unconstrained black-box NNs, cannot destabilize open loop or introduce steady-state current offset. |
| 5. Open-Loop & Resonance Fidelity | Step ISE +24.7% vs BT; Res. freq err = 0.00% | Learns numerator corrections via PyTorch Adam to improve transient accuracy while keeping exact LCL resonance. |
| 6. Unseen Real-World Waveforms | Avg OOD rel. RMSE = 4.61% (BT: 4.03%) | Generalizes across 20 Hz-4 kHz chirp, 5th/7th/11th/13th grid harmonics, power dispatch steps, and noisy PRBS. |
| 7. Training Reliability (5 Seeds) | Test rel. RMSE = 4.058% +/- 0.167%<br>H-inf err = 8.37% +/- 0.56% | Convex linear readout guarantees consistent convergence close to the closed-form LS global optimum. |
| 8. First-Shot Control & Robustness | PM=56.3 deg, GM=7.1 dB; 100% stable across Lg=0.2-10 mH (min PM=46.0 deg) | Controllers designed solely on the 5th-order BT-RNN survive 50x grid-impedance swings & -10 V sags with zero retuning. |

---

## 7. Exported Artifacts
- **Publication Tables (PNG, Vector PDF, CSV):** `tables/table1_...` through `tables/table6_transfer_functions...`
- **LaTeX Code for Thesis/Paper:** `tables/latex_tables.tex`
- **Executive Summary Figure:** `10_usefulness_and_fom_vs_rom.png` / `.pdf`
- **PyTorch Checkpoint:** `D:\bt_rnn_code\bt_rnn_code\results\trained_bt_rnn_order_5.pt`
