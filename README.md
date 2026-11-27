# Physics-Informed BT-RNN for High-Order Grid-Connected LCL Inverter Control

This repository implements, benchmarks, and cross-validates a **Balanced Truncation Recurrent Neural Network (BT-RNN)** for order reduction and closed-loop current control of a **23rd-order grid-connected LCL inverter plant** (including a 6-section distributed cable ladder, $150\,\mu\text{s}$ Padé delay, and $4\text{ kHz}$ anti-aliasing sensor filter).

---

## Core Architecture

1. **Physical Plant ($n = 23$ states):** Decoupled $dq$-frame voltage-to-current channel ($v_d \to i_{gd}$) plus grid-voltage disturbance channel ($v_g \to i_{gd}$) with $L_1=2.0\text{ mH}$, $C_f=5.0\,\mu\text{F}$, $L_2=1.0\text{ mH}$, $N=6$ cable $\pi$-sections, nominal $L_g=1.0\text{ mH}$, $1.5\,T_s$ delay ($f_s=10\text{ kHz}$, 4th-order Padé), and 2nd-order Butterworth sensor filter.
2. **Automatic Order Selection ($r = 5$ states):** Solves continuous Lyapunov Gramians and applies Glover's $H_\infty$ bound ($2\sum_{j=r+1}^{n}\sigma_j \le 0.025$) to reduce the plant from **23 states to 5 states** ($-78.3\%$ states, $552 \to 30\text{ MACs/step}$).
3. **Physics-Informed BT-RNN (`TrainableBTReadout`):**
   - **Frozen Hurwitz Recurrence:** State transition matrices $(\Phi, \Gamma)$ are locked to the stable 5th-order Balanced Truncation denominator companion form.
   - **Hard Analytical DC Anchor:** Constant readout term $b_0$ is analytically fixed so DC gain matches the true plant ($1.03093\text{ A/V}$, **$0.0000\%$ error**).
   - **PyTorch Adam Readout:** Only the $r-1 = 4$ remaining numerator readout weights $\theta$ are trained on broadband tilted multisine + step excitations.
4. **Closed-Loop & MATLAB/Simulink Verification:** Synthesizes PI current controllers ($f_c = 250\text{ Hz}, \text{PM} = 60^\circ$) from each reduced model and validates them directly on the **true 23rd-order plant** using a real-world **$I_{\text{ref}} = 25\text{ A}$ step** ($0.25\text{ p.u.}$ active-current dispatch on a $50\text{ kVA} / 400\text{ V}$ inverter, $I_{\text{rated,rms}}=72.17\text{ A}$) in Python and MATLAB/Simulink.

---

## Key Verified Results

| Metric | Full-Order Oracle ($n=23$) | Proposed BT-RNN ($r=5$) | Balanced Truncation ($r=5$) |
| :--- | :---: | :---: | :---: |
| **State Dimension / MACs per step** | $23$ / $552$ | **$5$ / $30$ ($18.4\times$ fewer)** | $5$ / $30$ |
| **DC Gain Error** | $0.00\%$ | **$0.0000\%$** | $1.365\%$ |
| **Achieved Crossover $f_c$ / Phase Margin** | $250.0\text{ Hz}$ / $60.00^\circ$ | $266.3\text{ Hz}$ / **$56.29^\circ$** | $264.1\text{ Hz}$ / $54.42^\circ$ |
| **Gain Margin / Peak Sensitivity $M_s$** | $7.40\text{ dB}$ / $2.11$ | **$7.06\text{ dB}$ / $2.16$** | $7.29\text{ dB}$ / $2.10$ |
| **Step Settling Time / $25\text{ A}$ Step IAE** | $5.41\text{ ms}$ / $23.19\text{ mA}\cdot\text{s}$ | **$4.81\text{ ms}$ / $22.74\text{ mA}\cdot\text{s}$** | $4.76\text{ ms}$ / $23.23\text{ mA}\cdot\text{s}$ |
| **$-10\text{ V}$ Grid-Sag Peak Excursion** | $1.169\text{ A}$ | **$1.136\text{ A}$** | $1.141\text{ A}$ |
| **Weak-Grid Sweep ($L_g = 0.2\text{--}10\text{ mH}$)** | $100\%$ stable ($\text{PM}_{\min}=49.8^\circ$) | **$100\%$ stable ($\text{PM}_{\min}=46.0^\circ$)** | $100\%$ stable ($\text{PM}_{\min}=43.4^\circ$) |
| **Batch HIL Simulation ($2000 \times 2000$ steps)** | $0.88\text{ s}$ | **$0.24\text{ s}$ ($3.7\times$ faster)** | — |

---

## Repository Structure

```text
├── python/
│   ├── lcl_plant.py                             # 23rd-order LCL + cable + delay + sensor model
│   ├── bt_rnn_core.py                           # Lyapunov BT, order selection, baselines, PyTorch BT-RNN
│   ├── controller_design.py                     # Analytical PI synthesis & closed-loop tests
│   ├── run_all.py                               # Master benchmark, sweeps, figures, .mat & .pt exports
│   ├── make_showcase.py                         # Publication showcase gallery
│   ├── analysis_report.py                       # Publication tables, LaTeX, and ANALYSIS_REPORT.md
│   ├── get_transfer_functions.py                # Exact 23rd-order & 5th-order TF extractor (scaled & physical s)
│   ├── verify_in_matlab.m                       # Independent MATLAB Control System Toolbox verification
│   ├── build_and_run_simulink_test.m            # Nonlinear closed-loop Simulink testbench (.slx)
│   └── build_digital_twin_observer_simulink.m   # Simulink HIL digital-twin comparison (.slx)
├── matlab/
│   ├── default_lcl_params.m                     # Nominal LCL parameters in MATLAB
│   ├── build_lcl_plant.m                        # MATLAB 23rd-order state-space builder
│   └── run_matlab_validation.m                  # Cross-check & Simulink validation script
├── results/                                     # Generated figures, CSV/JSON tables, .mat, .pt, .slx
├── requirements.txt                             # Base Python dependencies
└── *.pdf / *.py                                 # Technical reports & PDF generation scripts
```

---

## How to Run

### 1. Install Python Dependencies
```bash
pip install -r requirements.txt torch reportlab
```

### 2. Run the Full Benchmark Pipeline
```bash
cd python
python run_all.py
```
Outputs are written to `results/` (figures `01`–`10`, `summary.json`, `summary_table.csv`, `ANALYSIS_REPORT.md`, `trained_bt_rnn_order_5.pt`, and `bt_rnn_lcl_results.mat`).

### 3. Generate Showcase Gallery & Extract Transfer Functions
```bash
python python/make_showcase.py
python python/get_transfer_functions.py
```

### 4. MATLAB & Simulink Verification (Optional)
Open MATLAB, navigate to `python/`, and run:
```matlab
verify_in_matlab
build_and_run_simulink_test
build_digital_twin_observer_simulink
```

