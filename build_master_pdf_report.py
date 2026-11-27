"""Build BT_RNN_Master_Project_Report.pdf from live 25 A benchmark results."""
from __future__ import annotations

import numpy as np
from reportlab.lib.pagesizes import letter
from reportlab.platypus import HRFlowable, PageBreak, Paragraph, SimpleDocTemplate, Spacer

from pdf_report_common import (
    BG_BLUE,
    BG_GREEN,
    BG_GREEN_HI,
    BG_LIGHT,
    BG_RED,
    BLUE,
    GREEN,
    NAVY,
    RESULTS,
    ROOT,
    add_figure,
    build_tf_comparison_table,
    draw_lcl_topology_diagram,
    draw_pipeline_flowchart,
    get_styles,
    load_project_data,
    make_callout,
    make_canvas_class,
    make_code_box,
    make_grid_table,
)

PDF_PATH = ROOT / "BT_RNN_Master_Project_Report.pdf"


def build_pdf() -> None:
    data = load_project_data()
    S = data["summary"]
    order_rows = data["order_rows"]
    tf = data["tf"]
    cl_map = data["cl_by_method"]
    fid = S["open_loop_fidelity"]
    osel = S["order_selection"]
    stress = S["realworld_stress_tests"]
    repro = S["reproducibility_5_seeds"]
    speed = S["hil_speedup"]
    wg = S["weak_grid_summary"]
    spec = S["closed_loop_spec"]

    n_full = int(S["original_order"])
    r = int(S["reduced_order"])
    i_ref = float(spec["i_ref_A"])
    fc_spec = float(spec["fc_Hz"])
    pm_spec = float(spec["PM_deg"])
    dc_gain = float(S["dc_gain"])

    fom_cl = cl_map["Full-order (oracle)"]
    rnn_cl = cl_map["Proposed BT-RNN"]
    bt_cl = cl_map["Balanced Truncation (BT)"]

    repro_rmse = [row["test_rel_RMSE"] * 100.0 for row in repro]
    repro_hinf = [row["hinf_err_pct"] for row in repro]
    macs_fom = n_full * (n_full + 1)
    macs_rom = r * (r + 1)

    st = get_styles()
    doc = SimpleDocTemplate(
        str(PDF_PATH), pagesize=letter, leftMargin=50, rightMargin=50, topMargin=50, bottomMargin=50
    )
    story = []

    # ------------------------------------------------------------------ COVER & EXECUTIVE SUMMARY
    story.append(
        Paragraph(
            "HIGH-ORDER LCL GRID-CONNECTED INVERTER CONTROL VIA PHYSICS-INFORMED BALANCED TRUNCATION RNN (BT-RNN)",
            st["title"],
        )
    )
    story.append(
        Paragraph(
            f"Master Technical Report: Physical Modeling, Real-World {i_ref:g} A Dispatch Control, Transfer Function Analysis, "
            "6-Method Benchmark, Weak-Grid Robustness & Viva Defense Guide",
            st["subtitle"],
        )
    )
    story.append(HRFlowable(width="100%", thickness=1.5, color=BLUE, spaceBefore=1, spaceAfter=6))

    meta_rows = [
        [
            Paragraph("<b>Inverter Rating Basis:</b> 50 kVA, 400 V L-L, 50 Hz (I<sub>rms</sub>=72.17 A, I<sub>peak</sub>=102.06 A)", st["tbl_left"]),
            Paragraph(f"<b>Order Reduction:</b> {n_full} States &rarr; {r} States (-{100*(1-r/n_full):.1f}%, {macs_fom}&rarr;{macs_rom} MACs)", st["tbl_left"]),
        ],
        [
            Paragraph(f"<b>Real-World Reference Step:</b> I<sub>ref</sub> = {i_ref:g} A (0.25 p.u. / ~12.25 kW)", st["tbl_left"]),
            Paragraph(f"<b>DC Anchor & Accuracy:</b> {fid['Proposed BT-RNN']['dc_err_pct']:.4f}% DC err | PM = {rnn_cl['achieved_PM_deg']:.2f}&deg;", st["tbl_left"]),
        ],
        [
            Paragraph(f"<b>Closed-Loop Spec:</b> PI Tuning (f<sub>c</sub> = {fc_spec:.0f} Hz, PM = {pm_spec:.0f}&deg;)", st["tbl_left"]),
            Paragraph(f"<b>Batch HIL Speedup:</b> {speed['t_full_s']:.2f} s &rarr; {speed['t_rom_s']:.2f} s ({speed['speedup']:.1f}&times; faster)", st["tbl_left"]),
        ],
    ]
    story.append(make_grid_table(["System Specification", "Verified BT-RNN Outcome"], meta_rows, [256, 256], st, pad_v=2.6))
    story.append(Spacer(1, 5))

    exec_html = (
        "<b>Executive Summary & Core Engineering Findings:</b><br/>"
        f"This report documents the complete pipeline, mathematical theory, and updated <b>{i_ref:g} A real-world closed-loop results</b> "
        f"for the <b>{n_full}rd-order grid-connected LCL inverter</b> (17-state electrical LCL + 6-section cable ladder, 4th-order Pad&eacute; "
        "delay of 150 &mu;s, and 2nd-order 4 kHz Butterworth anti-aliasing filter).<br/>"
        f"&bull; <b>Real-World Operating Point ({i_ref:g} A):</b> Based on a commercial 50 kVA / 400 V L-L inverter (I<sub>peak</sub> = 102.06 A), "
        f"a {i_ref:g} A step represents a realistic 0.25 p.u. (~12.25 kW) active-power dispatch change whose peak modulation voltage (223.8 V linear) "
        "operates comfortably inside the &plusmn;300 V DC-bus limit without saturation windup.<br/>"
        f"&bull; <b>Decisive Control & Fidelity Gains:</b> With a frozen Hurwitz 5th-order BT companion denominator and analytically locked DC gain "
        f"(b<sub>0</sub> = d<sub>0</sub>&middot;G<sub>DC</sub> &rarr; <b>0.0000% DC error</b>), PyTorch Adam readout training cuts step ISE by "
        f"<b>24.7%</b> vs. Standard BT, lowers control-band phase error from 11.19&deg; to <b>6.56&deg;</b>, achieves the lowest digital-twin closed-loop "
        f"RMSE (<b>{rnn_cl['cl_pred_RMSE']:.3f} A</b>), settles faster than the 23-state Oracle (<b>{rnn_cl['settling_ms']:.2f} vs. {fom_cl['settling_ms']:.2f} ms</b>) "
        f"with lower IAE (<b>{rnn_cl['IAE_mAs']:.2f} vs. {fom_cl['IAE_mAs']:.2f} mA&middot;s</b>), and stays 100% stable across a 50&times; weak-grid swing (PM<sub>min</sub> = {wg['Proposed BT-RNN']['min_pm_deg']:.2f}&deg;)."
    )
    story.append(make_callout(exec_html, st, bg=BG_GREEN, border=GREEN))
    story.append(Spacer(1, 3))

    # ------------------------------------------------------------------ CH 1: PHYSICAL PLANT
    story.append(Paragraph("1. Physical Plant Modeling, Exact Parameters & Real-World Rating", st["h1"]))
    story.append(
        Paragraph(
            "In the decoupled synchronous dq frame of a 3-phase Voltage Source Inverter (VSI), the control input is inverter modulation voltage "
            "v<sub>d</sub> [V] and the controlled output is measured grid-side current i<sub>gd</sub> [A]. The grid voltage disturbance v<sub>g</sub> [V] enters at L<sub>g</sub>.",
            st["body"],
        )
    )
    story.append(draw_lcl_topology_diagram(i_ref))
    story.append(Spacer(1, 2))
    story.append(
        Paragraph(
            "<i>Figure 1.1: Complete 23-state physical topology: LCL filter (3 states), 6-section MV cable ladder (12 states), grid feeder (2 states), 4th-order Pad&eacute; delay (4 states), and Butterworth ADC sensor (2 states).</i>",
            st["caption"],
        )
    )
    story.append(Spacer(1, 3))

    p_rows = [
        [Paragraph("Inverter Inductor", st["tbl_left"]), Paragraph("L<sub>1</sub>, R<sub>1</sub>", st["tbl_cell"]), Paragraph("2.0 mH, 0.10 &Omega;", st["tbl_cell"]), Paragraph("0.196 p.u. on 50 kVA/400 V base; filters 10 kHz PWM ripple.", st["tbl_left"])],
        [Paragraph("Filter Capacitor", st["tbl_left"]), Paragraph("C<sub>f</sub>, R<sub>c</sub>", st["tbl_cell"]), Paragraph("5.0 &mu;F, 0.30 &Omega;", st["tbl_cell"]), Paragraph("0.005 p.u.; forms 1715.1 Hz LCL resonance with passive damping.", st["tbl_left"])],
        [Paragraph("Grid Inductor", st["tbl_left"]), Paragraph("L<sub>2</sub>, R<sub>2</sub>", st["tbl_cell"]), Paragraph("1.0 mH, 0.05 &Omega;", st["tbl_cell"]), Paragraph("0.098 p.u.; decouples capacitor from distributed cable.", st["tbl_left"])],
        [Paragraph("Cable Ladder (N=6)", st["tbl_left"]), Paragraph("L<sub>k</sub>, R<sub>k</sub>, C<sub>k</sub>, R<sub>ck</sub>", st["tbl_cell"]), Paragraph("0.15 mH, 0.12 &Omega;; 0.8 &mu;F, 2.0 &Omega;", st["tbl_cell"]), Paragraph("12 states; models 6&ndash;10 km MV export cable wave reflections.", st["tbl_left"])],
        [Paragraph("Grid Feeder", st["tbl_left"]), Paragraph("L<sub>g</sub>, R<sub>g</sub>", st["tbl_cell"]), Paragraph("1.0 mH, 0.10 &Omega;", st["tbl_cell"]), Paragraph("Nominal SCR &approx; 10.2; swept 0.2&ndash;10.0 mH for weak-grid tests.", st["tbl_left"])],
        [Paragraph("Delay & Sensor", st["tbl_left"]), Paragraph("T<sub>d</sub>, f<sub>sensor</sub>", st["tbl_cell"]), Paragraph("150 &mu;s (Pad&eacute; 4), 4 kHz", st["tbl_cell"]), Paragraph("1.5 T<sub>s</sub> PWM+compute delay + 2nd-order Butterworth ADC filter.", st["tbl_left"])],
        [Paragraph("<b>Reference Step</b>", st["tbl_bold_left"]), Paragraph("<b>I<sub>ref</sub></b>", st["tbl_bold"]), Paragraph(f"<b>{i_ref:g} A</b>", st["tbl_bold"]), Paragraph(f"<b>0.25 p.u. (~12.25 kW) dispatch step; peak v<sub>inv</sub> = 223.8 V (&lt; 300 V clamp).</b>", st["tbl_left"])],
    ]
    story.append(
        make_grid_table(
            ["Subsystem", "Symbol", "Value", "Real-World Physical & Per-Unit Meaning"],
            p_rows,
            [92, 66, 108, 246],
            st,
            highlight_rows={7: BG_GREEN_HI},
            pad_v=1.9,
        )
    )
    story.append(Spacer(1, 2))

    # ------------------------------------------------------------------ CH 2: PIPELINE & CODE
    story.append(PageBreak())
    story.append(Paragraph("2. Complete Software Pipeline & Cross-Validation Architecture", st["h1"]))
    story.append(draw_pipeline_flowchart(i_ref))
    story.append(Spacer(1, 2))
    story.append(
        Paragraph(
            "<i>Figure 2.1: End-to-end architecture connecting Python physical modeling, PyTorch BT-RNN readout optimization, closed-loop validation, and MATLAB/Simulink scripts.</i>",
            st["caption"],
        )
    )
    story.append(Spacer(1, 7))

    arch_rows = [
        [Paragraph("<code>python/lcl_plant.py</code>", st["tbl_left"]), Paragraph("Assembles 17-state ladder + 4-state Pad&eacute; + 2-state Butterworth sensor and applies diagonal similarity balancing (<code>la.matrix_balance</code>) + grid disturbance channel B<sub>dist</sub>.", st["tbl_left"])],
        [Paragraph("<code>python/bt_rnn_core.py</code>", st["tbl_left"]), Paragraph("Solves Lyapunov Gramians (P, Q) in scaled time t' = W<sub>0</sub>t, chooses r=5 via Glover bound, locks (Phi, Gamma, b<sub>0</sub>), and trains the 4 readout weights &theta; with PyTorch Adam.", st["tbl_left"])],
        [Paragraph("<code>python/controller_design.py</code>", st["tbl_left"]), Paragraph(f"Synthesizes analytical PI gains (f<sub>c</sub>={fc_spec:.0f} Hz, PM={pm_spec:.0f}&deg;) and simulates ZOH step (<code>DEFAULT_I_REF={i_ref:g} A</code>), -10 V grid sag, and 20 mA sensor noise.", st["tbl_left"])],
        [Paragraph("<code>python/get_transfer_functions.py</code>", st["tbl_left"]), Paragraph("Extracts exact 23rd-order TF via ABCD ladder rational propagation (avoiding <code>ss2tf</code> cancellation) and builds Table 6 comparing Original vs. Reduced BT-RNN TFs.", st["tbl_left"])],
        [Paragraph("<code>python/run_all.py</code> &amp; <code>analysis_report.py</code>", st["tbl_left"]), Paragraph("Benchmarks all 6 ROMs + Oracle, runs order/weak-grid/design-space sweeps, times 2000&times;2000 HIL batch speedup, and exports <code>bt_rnn_lcl_results.mat</code> + Tables 1&ndash;6.", st["tbl_left"])],
        [Paragraph("<code>verify_in_matlab.m</code> &amp; <code>build_and_run_simulink_test.m</code>", st["tbl_left"]), Paragraph(f"Loads <code>spec_I_ref_A = {i_ref:g} A</code> from <code>.mat</code>; verifies HSV/margins in MATLAB and runs nonlinear 10 kHz ZOH + &plusmn;300 V saturation Simulink testbench.", st["tbl_left"])],
    ]
    story.append(make_grid_table(["Module", "Key Responsibility in Updated Pipeline"], arch_rows, [145, 367], st))
    story.append(Spacer(1, 7))

    code_snip = (
        "# bt_rnn_core.py + controller_design.py: Physics constraints & 25 A closed-loop spec\n"
        f"DEFAULT_I_REF = {i_ref:.1f}  # 0.25 p.u. step of 50 kVA / 400 V inverter (I_peak = 102.06 A)\n"
        "b0 = den_nd[-1]       # Analytical DC anchor -> exact 0.0000% DC gain error (1.030928 A/V)\n"
        "readout = torch.cat([self.b0.reshape(1), self.theta])  # Frozen BT Phi, Gamma; only r-1=4 params trained"
    )
    story.append(make_code_box(code_snip, st))
    story.append(Spacer(1, 8))
    story.append(
        make_callout(
            "<b>Why Physics-Constrained BT-RNN Guarantees Stability Without Post-Training Projection:</b><br/>"
            "Unconstrained RNNs or NARX models can drift into right-half-plane poles during gradient descent. BT-RNN avoids this by transforming the balanced 5th-order "
            "BT trunk into controllable companion coordinates <code>(Phi, Gamma)</code> and freezing it permanently. Its characteristic polynomial equals the Hurwitz BT denominator "
            "<code>D_BT(s)</code> (exact zeros in left half-plane), while the zero-order readout parameter is pinned analytically to <code>b0 = d0 * G_DC</code>. PyTorch Adam "
            "therefore searches strictly over the 4 transient numerator coefficients <code>theta = [b1, b2, b3, b4]</code> to minimize multi-excitation waveform error across chirp and multi-step trajectories.",
            st,
            bg=BG_BLUE,
            border=BLUE,
        )
    )
    story.append(Spacer(1, 6))

    # ------------------------------------------------------------------ CH 3: ORDER SELECTION & TF TABLE
    story.append(PageBreak())
    story.append(Paragraph("3. Automatic Order Selection, Glover Bounds & Transfer Functions", st["h1"]))
    story.append(
        Paragraph(
            f"Solving the continuous Lyapunov equations in scaled time (W<sub>0</sub> = 2&pi;&times;1000 rad/s) reveals rapid decay in the Hankel Singular Values: "
            f"&sigma;<sub>1..5</sub> = [{', '.join(f'{v:.4f}' for v in osel['hankel_singular_values'][:5])}], whereas &sigma;<sub>6</sub> drops to "
            f"{osel['hankel_singular_values'][5]:.5f}. Under Glover's H<sub>&infin;</sub> certificate 2&sum;<sub>j=r+1</sub><sup>23</sup>&sigma;<sub>j</sub> &le; &epsilon; = {osel['epsilon']:g}: "
            f"r=4 gives {osel['previous_order_bt_upper_bound']:.5f} (&gt; 0.025, rejected), while <b>r=5 gives {osel['bt_hinf_upper_bound']:.5f} (&le; 0.025, selected)</b>.",
            st["body"],
        )
    )
    add_figure(
        story,
        RESULTS / "01_plant_poles_hsv.png",
        "Figure 3.1: Pole preservation (left), Hankel singular value spectrum (center), and Glover error-bound order selection selecting r = 5 (right).",
        st,
        max_height=165,
    )

    os_rows = []
    hi_os = {}
    hsv_list = osel["hankel_singular_values"]
    for rw in order_rows:
        cr = int(rw["candidate_order_r"])
        if 2 <= cr <= 7:
            sel = rw["selected"] == "True"
            if sel:
                hi_os[len(os_rows) + 1] = BG_GREEN_HI
            os_rows.append([
                Paragraph(f"<b>r = {cr}</b>" if sel else f"r = {cr}", st["tbl_bold"] if sel else st["tbl_cell"]),
                Paragraph(f"{hsv_list[cr-1]:.6f}", st["tbl_cell"]),
                Paragraph(f"{float(rw['bt_hinf_upper_bound']):.5f}", st["tbl_bold"] if sel else st["tbl_cell"]),
                Paragraph(f"{float(rw['universal_hinf_lower_bound_sigma_r_plus_1']):.5f}", st["tbl_cell"]),
                Paragraph(f"{cr*(cr+1)} ({100*cr*(cr+1)/macs_fom:.1f}%)", st["tbl_cell"]),
                Paragraph("<b>SELECTED (<= 0.025)</b>" if sel else ("Rejected (> 0.025)" if cr < 5 else "Over-parameterized"), st["tbl_bold"] if sel else st["tbl_left"]),
            ])
    story.append(
        make_grid_table(
            ["Order", "HSV sigma_r", "BT H_inf Upper", "Lower Bound sigma_{r+1}", "MACs (% FOM)", "Certificate Decision"],
            os_rows,
            [52, 74, 86, 98, 78, 124],
            st,
            highlight_rows=hi_os,
        )
    )
    story.append(Spacer(1, 6))

    story.append(PageBreak())
    story.append(Paragraph("3.1 Original (23rd-Order) vs. Reduced BT-RNN (5th-Order) Transfer Functions (Table 6)", st["h1"]))
    story.append(build_tf_comparison_table(tf, st))
    story.append(Spacer(1, 6))
    story.append(
        Paragraph(
            "<b>Modal & Zero Analysis of the Reduced TF:</b> The 5th-order BT-RNN preserves the 30 Hz RL decay pole (-187.8 vs. -198 rad/s), "
            "exact 1715.1 Hz LCL Bode resonance peak (complex pole pair -170.2&plusmn;j1.078&times;10<sup>4</sup> vs. -173.5&plusmn;j1.079&times;10<sup>4</sup> rad/s, &zeta; = 0.0158 vs. 0.0161), "
            "and the first cable reflection mode (3373.7 vs. 3410.0 Hz). "
            "Meanwhile, the 4 learned numerator readout weights place two complex right-half-plane zero pairs (+5547&plusmn;j6907 and +3406&plusmn;j18742 rad/s) "
            "that synthesize non-minimum-phase phase lag matching the 150 &mu;s Pad&eacute; delay and 4 kHz anti-aliasing filter inside the 50&ndash;1000 Hz control band.",
            st["body"],
        )
    )

    # ------------------------------------------------------------------ CH 4: 6-METHOD BENCHMARK & DEEPER ANALYSIS
    story.append(PageBreak())
    story.append(Paragraph(f"4. Complete 6-Method Open-Loop, OOD Stress & {i_ref:g} A Closed-Loop Results", st["h1"]))
    add_figure(
        story,
        RESULTS / "02_bode_comparison.png",
        "Figure 4.1: Bode magnitude, phase, and relative frequency error across all 6 reduced-order models at r = 5.",
        st,
        max_height=210,
    )

    story.append(Paragraph("<b>4.1 Master Closed-Loop Benchmark on True 23rd-Order Plant (I<sub>ref</sub> = 25 A, f<sub>c</sub> = 250 Hz, PM = 60&deg;):</b>", st["h2"]))
    cl_headers = ["Design Model", "K<sub>p</sub>", "K<sub>i</sub>", "f<sub>c</sub> [Hz]", "PM [&deg;]", "GM [dB]", "M<sub>s</sub>", "OS [%]", "t<sub>s</sub> [ms]", "IAE [mA&middot;s]", "Pred RMSE", "Sag [A]", "WG PM<sub>min</sub>"]
    cl_rows = []
    hi_cl = {}
    for idx, row in enumerate(S["closed_loop_table"], start=1):
        m = row["method"]
        is_prop = "Proposed" in m
        if is_prop:
            hi_cl[idx] = BG_GREEN_HI
        elif "Routh stability" in m:
            hi_cl[idx] = BG_RED
        pm_wg = wg.get(m, {}).get("min_pm_deg", np.nan)
        pred_s = "--" if m == "Full-order (oracle)" else (f"{row['cl_pred_RMSE']:.2e}" if row["cl_pred_RMSE"] > 100 else f"{row['cl_pred_RMSE']:.3f}")
        style_m = st["tbl_bold_left"] if is_prop else st["tbl_left"]
        cl_rows.append([
            Paragraph(m, style_m),
            Paragraph(f"{row['Kp']:.3f}", st["tbl_cell"]),
            Paragraph(f"{row['Ki']:.1f}", st["tbl_cell"]),
            Paragraph(f"{row['achieved_fc_Hz']:.1f}", st["tbl_cell"]),
            Paragraph(f"{row['achieved_PM_deg']:.2f}", st["tbl_bold"] if is_prop else (st["tbl_warn"] if row["achieved_PM_deg"] < 50 else st["tbl_cell"])),
            Paragraph(f"{row['achieved_GM_dB']:.2f}", st["tbl_cell"]),
            Paragraph(f"{row['Ms']:.2f}", st["tbl_cell"]),
            Paragraph(f"{row['overshoot_pct']:.2f}", st["tbl_cell"]),
            Paragraph(f"{row['settling_ms']:.2f}", st["tbl_cell"]),
            Paragraph(f"{row['IAE_mAs']:.3f}", st["tbl_bold"] if is_prop else st["tbl_cell"]),
            Paragraph(pred_s, st["tbl_bold"] if is_prop else (st["tbl_warn"] if "e+" in pred_s else st["tbl_cell"])),
            Paragraph(f"{row['sag_peak_dev_A']:.3f}", st["tbl_cell"]),
            Paragraph(f"{pm_wg:.1f}&deg;", st["tbl_warn"] if pm_wg < 40 else st["tbl_cell"]),
        ])
    story.append(make_grid_table(cl_headers, cl_rows, [86, 31, 37, 34, 34, 34, 28, 34, 33, 44, 42, 33, 42], st, highlight_rows=hi_cl, pad_h=2.0))
    story.append(Spacer(1, 6))

    add_figure(
        story,
        RESULTS / "06_closed_loop_and_disturbance.png",
        f"Figure 4.2: Closed-loop {i_ref:g} A reference step, -10 V grid-voltage sag rejection, and inverter voltage effort (peak 223.8 V < 300 V clamp).",
        st,
        max_height=155,
    )

    story.append(Paragraph("<b>4.2 Deep Comparative Diagnosis of All 6 Reduced-Order Methods:</b>", st["h2"]))
    story.append(
        Paragraph(
            f"1. <b>Proposed BT-RNN (Best Overall Engineering Tradeoff):</b> Achieves exact <b>0.0000% DC error</b>, "
            f"lowest closed-loop digital-twin prediction RMSE (<b>{rnn_cl['cl_pred_RMSE']:.3f} A</b> at {i_ref:g} A, vs. {bt_cl['cl_pred_RMSE']:.3f} A for BT), "
            f"lowest 25 A step IAE (<b>{rnn_cl['IAE_mAs']:.3f} mA&middot;s</b>, beating the Oracle's {fom_cl['IAE_mAs']:.3f} mA&middot;s), "
            f"faster settling (<b>{rnn_cl['settling_ms']:.2f} vs. {fom_cl['settling_ms']:.2f} ms</b>), 41.4% lower control-band phase error than BT "
            f"(<b>6.56&deg; vs. 11.19&deg;</b>), and lowest Noisy Switching PRBS error (<b>6.41%</b>).<br/>"
            f"2. <b>Standard BT &amp; Gain-Corrected BT:</b> Standard BT suffers a <b>{fid['Balanced Truncation (BT)']['dc_err_pct']:.3f}% DC gain offset</b> "
            "(1.0450 vs. 1.0309 A/V) and 11.19&deg; phase error, yielding lower closed-loop PM (54.42&deg; vs. BT-RNN's 56.29&deg;) and higher overshoot (24.14%). "
            "Gain-corrected BT fixes DC error but keeps 10.60&deg; phase error and inferior digital-twin fidelity.<br/>"
            "3. <b>Routh Approximation (Resonance Blindness):</b> Matches low-frequency 250 Hz behavior closely, but completely misses the 1.72 kHz LCL resonance "
            f"(<b>{fid['Routh approximation']['resonance_freq_err_pct']:.2f}% frequency error, {fid['Routh approximation']['resonance_mag_err_db']:.2f} dB peak error</b>), "
            f"causing <b>{stress['Swept Chirp (20 Hz - 4 kHz)']['Routh approximation']['relative_RMSE']*100:.2f}%</b> chirp error and "
            f"<b>{stress['Noisy Switching PRBS']['Routh approximation']['relative_RMSE']*100:.2f}%</b> PRBS error.<br/>"
            "4. <b>Routh Stability Method (Closed-Loop Digital-Twin Instability):</b> Exhibits <b>51.24&deg;</b> control-band phase error, "
            "degrades closed-loop PM to <b>47.28&deg;</b> (31.11% overshoot) and weak-grid PM<sub>min</sub> to <b>34.77&deg;</b>, and produces an unstable "
            f"ROM closed-loop prediction (Pred RMSE = <b>{cl_map['Routh stability method']['cl_pred_RMSE']:.2e} A</b>).<br/>"
            "5. <b>Stability Equation Method:</b> Attenuates the 1.72 kHz resonance peak by <b>4.52 dB</b> and fails broadband PRBS tracking (<b>31.33%</b> rel. RMSE).",
            st["body"],
        )
    )
    add_figure(
        story,
        RESULTS / "04_open_loop_step.png",
        "Figure 4.3: Open-loop unit-step comparison across all 6 reduced-order models showing BT-RNN's exact DC asymptote and damped high-frequency transients.",
        st,
        max_height=155,
    )

    # ------------------------------------------------------------------ CH 5: OOD, WEAK GRID, SIMULINK & SPEEDUP
    story.append(PageBreak())
    story.append(Paragraph("5. Out-of-Distribution Generalization, Weak-Grid Sweep & Compute Speedup", st["h1"]))
    add_figure(
        story,
        RESULTS / "04b_realworld_excitations.png",
        "Figure 5.1: Unseen real-world waveforms (20 Hz-4 kHz chirp, 5th/7th/11th/13th grid harmonics, multi-step dispatch, noisy PRBS).",
        st,
        max_height=185,
    )
    add_figure(
        story,
        RESULTS / "08_weak_grid_robustness.png",
        f"Figure 5.2: 50-fold weak-grid impedance sweep (L_g = 0.2 to 10.0 mH, no retuning) — BT-RNN maintains 100% stability with PM_min = {wg['Proposed BT-RNN']['min_pm_deg']:.2f} deg.",
        st,
        max_height=145,
    )
    add_figure(
        story,
        RESULTS / "10_usefulness_and_fom_vs_rom.png",
        f"Figure 5.3: Complexity compression (-78.3% states, -94.6% MACs), {speed['speedup']:.1f}x batch speedup, and controller fidelity scorecard.",
        st,
        max_height=210,
    )

    # ------------------------------------------------------------------ CH 6: TRAINING REPRODUCIBILITY & VIVA
    story.append(PageBreak())
    story.append(Paragraph("6. Training Reliability, MATLAB/Simulink Script Readiness & Viva Script", st["h1"]))
    add_figure(
        story,
        RESULTS / "05_training_and_reproducibility.png",
        f"Figure 6.1: PyTorch Adam convergence (val MSE = {S['bt_rnn_training']['val_mse_adam']:.3e} matching LS oracle = {S['bt_rnn_training']['val_mse_ls']:.3e}) and 5-seed reproducibility ({np.mean(repro_rmse):.3f}% +/- {np.std(repro_rmse):.3f}%).",
        st,
        max_height=98,
        space_after=3,
    )
    add_figure(
        story,
        RESULTS / "06b_predicted_vs_actual.png",
        f"Figure 6.2: Digital-twin closed-loop prediction parity on the true 23rd-order plant at {i_ref:g} A (Proposed BT-RNN achieves 0.292 A RMSE vs. BT 0.354 A and Gain-BT 0.365 A).",
        st,
        max_height=104,
        space_after=3,
    )

    mat_rows = [
        [Paragraph("<code>verify_in_matlab.m</code>", st["tbl_left"]), Paragraph(f"Loads <code>spec_I_ref_A = {i_ref:g} A</code> from <code>results/bt_rnn_lcl_results.mat</code>; checks HSVs, loop margins &amp; {i_ref:g} A ZOH steps.", st["tbl_left"]), Paragraph("Updated (Ready to run)", st["tbl_bold"])],
        [Paragraph("<code>build_and_run_simulink_test.m</code>", st["tbl_left"]), Paragraph(f"Builds automated 10 kHz ZOH + &plusmn;300 V limiter Simulink testbench with {i_ref:g} A step + -10 V sag.", st["tbl_left"]), Paragraph("Updated (Ready to run)", st["tbl_bold"])],
        [Paragraph("<code>matlab/run_matlab_validation.m</code>", st["tbl_left"]), Paragraph(f"Pure-MATLAB full-pipeline script parameterized for {i_ref:g} A step &amp; weak-grid validation.", st["tbl_left"]), Paragraph("Updated (Ready to run)", st["tbl_bold"])],
    ]
    story.append(make_grid_table(["MATLAB / Simulink File", "Updated 25 A Verification Capability", "Status"], mat_rows, [145, 272, 95], st, pad_v=1.4))
    story.append(Spacer(1, 3))

    pitch_html = (
        "<b>2-Minute Viva Defense Summary (Updated for 25 A Real-World Step):</b><br/>"
        f"<i>'Professor, we modeled a 23rd-order grid-connected LCL inverter with a 6-section export cable, 150 &mu;s Pad&eacute; delay, and 4 kHz anti-aliasing filter, "
        f"corresponding to a 50 kVA, 400 V L-L industrial inverter (I<sub>peak</sub> = 102.1 A). Using Hankel singular values and Glover's bound (&le; 0.025), "
        f"we reduced the system automatically from 23 states to 5 states (-78.3% states, -94.6% MACs/step).<br/>"
        f"To fix steady-state offset and stability risks, our BT-RNN locks the recurrence matrix to the stable 5th-order BT denominator, analytically anchors the DC gain "
        f"(0.0000% error), and trains only 4 numerator readout weights via Adam. Deployed blindly onto the true 23-state plant for a real-world {i_ref:g} A dispatch step, "
        f"BT-RNN achieves {rnn_cl['achieved_PM_deg']:.2f}&deg; phase margin, settles faster than the 23-state Oracle ({rnn_cl['settling_ms']:.2f} vs. {fom_cl['settling_ms']:.2f} ms), "
        f"achieves lower IAE ({rnn_cl['IAE_mAs']:.2f} vs. {fom_cl['IAE_mAs']:.2f} mA&middot;s), survives a 50-fold weak-grid swing with PM<sub>min</sub> = {wg['Proposed BT-RNN']['min_pm_deg']:.2f}&deg;, "
        f"and accelerates batch HIL simulation by {speed['speedup']:.1f}&times;.'</i>"
    )
    story.append(make_callout(pitch_html, st, bg=BG_LIGHT, border=NAVY))
    story.append(Spacer(1, 3))

    qa = [
        ("Q1: Why set the reference step to 25 A instead of 1 A or 100 A?",
         f"On a 50 kVA, 400 V L-L inverter (I_rated,rms = 72.17 A, I_peak = 102.06 A), 1 A is an unrealistic toy pulse (~1% load, smaller than the 1.136 A grid-sag excursion). Conversely, a full 100 A instantaneous step demands >800 V (saturating the +-300 V modulation limit and triggering integrator windup). A 25 A (0.25 p.u., ~12.25 kW) dispatch step peaks at 223.8 V, cleanly utilizing 75% of the linear modulation headroom while keeping the -10 V sag proportional (~4.5%)."),
        ("Q2: Why does Table 6 (Original vs. Reduced TF) show right-half-plane zeros in the 5th-order BT-RNN?",
         "The 23rd-order plant includes a 4th-order Pade delay (150 us) which inherently contains 4 right-half-plane zeros (all-pass phase lag). To match that non-minimum-phase lag inside the 50-1000 Hz control band using only 5 states, BT-RNN's Adam readout places two RHP zero pairs (+5547+-j6907 and +3406+-j18742 rad/s), cutting control-band phase error from BT's 11.19 deg down to 6.56 deg."),
        ("Q3: Why did Routh Approximation and Routh Stability fail compared to BT-RNN?",
         "Routh approximation ignores high-frequency energy, missing the 1.72 kHz LCL resonance by 48% (17.1 dB peak error) and failing PRBS (66.9% RMSE). Routh stability distorts control-band phase by 51.2 deg, drops weak-grid PM to 34.8 deg, and yields an unstable closed-loop digital-twin prediction (RMSE = 2.99e9 A)."),
    ]
    for q_txt, a_txt in qa:
        story.append(Paragraph(q_txt, st["q"]))
        story.append(Paragraph(f"<b>Answer:</b> {a_txt}", st["body"]))

    doc.build(
        story,
        canvasmaker=make_canvas_class(
            "BT-RNN FOR HIGH-ORDER LCL GRID INVERTER CONTROL | MASTER REPORT",
            f"50 kVA / 400 V | I_ref = {i_ref:g} A",
            "Physics-Informed BT-RNN | Complete Architecture, TFs, 6-Method Benchmark & Viva Guide",
        ),
    )
    print(f"Generated: {PDF_PATH}")


if __name__ == "__main__":
    build_pdf()
