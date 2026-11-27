%% build_and_run_simulink_test.m
% Programmatically builds, saves, and runs `bt_rnn_lcl_closedloop.slx`:
% A realistic nonlinear Simulink closed-loop testbench on the 23rd-order LCL inverter plant.
%
% Real-world hardware effects included:
%   - 10 kHz discrete digital controller sampling (Zero-Order Hold)
%   - Inverter DC-bus modulation clamp (+/- 300 V)
%   - Real-world 25 A reference current step at t = 1 ms (0.25 p.u. on 50 kVA / 400 V inverter)
%   - -10 V sudden grid-voltage sag disturbance at t = 15 ms
%   - Band-limited current-sensor ADC measurement noise
%
% Exports:
%   - results/bt_rnn_lcl_closedloop.slx  (opens live at the end for viva demo)
%   - results/simulink_verification_table.csv
%   - results/simulink_closedloop_results.{png,pdf}

clear; clc; close all;

scriptDir = fileparts(mfilename('fullpath'));
candidates = {
    fullfile('..', 'results', 'bt_rnn_lcl_results.mat')
    fullfile('results', 'bt_rnn_lcl_results.mat')
    fullfile(scriptDir, '..', 'results', 'bt_rnn_lcl_results.mat')
    fullfile(scriptDir, 'results', 'bt_rnn_lcl_results.mat')
};
matPath = '';
for k = 1:numel(candidates)
    if isfile(candidates{k}), matPath = candidates{k}; break; end
end
assert(~isempty(matPath), 'bt_rnn_lcl_results.mat not found. Run python run_all.py first.');

S = load(matPath);
outDir = fileparts(matPath);

if iscell(S.methods) || isstring(S.methods)
    nMethods = numel(S.methods);
else
    nMethods = size(S.methods, 1);
end

A_full = double(S.A_full);
B_ctrl = double(S.B_full);
if isfield(S, 'B_dist_full')
    B_dist = double(S.B_dist_full);
else
    B_dist = -B_ctrl;
end
B_2in  = [B_ctrl, B_dist];
C_full = double(S.C_full);
D_2in  = zeros(size(C_full, 1), 2);

% Hardware & testbench parameters
Ts         = 1 / 10e3;   % 10 kHz digital sampling [s]
V_dc_lim   = 300.0;      % Inverter DC-bus modulation clamp [V]
if isfield(S, 'spec_I_ref_A')
    I_ref = double(S.spec_I_ref_A);
else
    I_ref = 25.0;        % Real-world active-current step [A] (0.25 p.u. of 50 kVA / 400 V)
end
t_step_ref = 0.001;      % Current reference step at 1 ms
t_sag      = 0.015;      % -10 V grid-voltage sag at 15 ms
v_sag_amp  = -10.0;      % Grid voltage sag amplitude [V]
noise_cov  = 1e-9;       % Sensor ADC noise power
T_stop     = 0.030;      % 30 ms simulation duration

assignin('base', 'A_full',   A_full);
assignin('base', 'B_2in',    B_2in);
assignin('base', 'C_full',   C_full);
assignin('base', 'D_2in',    D_2in);
assignin('base', 'Ts',       Ts);
assignin('base', 'V_dc_lim', V_dc_lim);
assignin('base', 'Kp_sim',   1.0);
assignin('base', 'Ki_sim',   100.0);

%% 1. Programmatically Create & Wire the Simulink Model
mdl = 'bt_rnn_lcl_closedloop';
if bdIsLoaded(mdl), close_system(mdl, 0); end
slxPath = fullfile(outDir, [mdl '.slx']);
if isfile(slxPath), delete(slxPath); end

new_system(mdl);
set_param(mdl, ...
    'Solver', 'ode23tb', ...
    'StopTime', num2str(T_stop), ...
    'MaxStep', '5e-6', ...
    'RelTol', '1e-6', ...
    'ReturnWorkspaceOutputs', 'on');

add_block('simulink/Sources/Step', [mdl '/Ref_Step'], ...
    'Time', num2str(t_step_ref), 'Before', '0', 'After', num2str(I_ref), ...
    'Position', [40, 120, 75, 150]);

add_block('simulink/Math Operations/Sum', [mdl '/Err_Sum'], ...
    'Inputs', '|+-', 'Position', [135, 125, 155, 145]);

add_block('simulink/Discrete/Zero-Order Hold', [mdl '/Digital_ZOH_10kHz'], ...
    'SampleTime', 'Ts', 'Position', [190, 120, 225, 150]);

add_block('simulink/Math Operations/Gain', [mdl '/Kp'], ...
    'Gain', 'Kp_sim', 'Position', [285, 85, 335, 115]);

add_block('simulink/Continuous/Integrator', [mdl '/Int'], ...
    'Position', [270, 155, 300, 185]);

add_block('simulink/Math Operations/Gain', [mdl '/Ki'], ...
    'Gain', 'Ki_sim', 'Position', [330, 155, 380, 185]);

add_block('simulink/Math Operations/Sum', [mdl '/PI_Sum'], ...
    'Inputs', '++', 'Position', [420, 120, 440, 140]);

add_block('simulink/Discontinuities/Saturation', [mdl '/Inverter_Sat'], ...
    'UpperLimit', 'V_dc_lim', 'LowerLimit', '-V_dc_lim', ...
    'Position', [480, 115, 515, 145]);

add_block('simulink/Sources/Step', [mdl '/Grid_Sag_Step'], ...
    'Time', num2str(t_sag), 'Before', '0', 'After', num2str(v_sag_amp), ...
    'Position', [480, 200, 515, 230]);

add_block('simulink/Signal Routing/Mux', [mdl '/Plant_Mux'], ...
    'Inputs', '2', 'Position', [565, 130, 570, 195]);

add_block('simulink/Continuous/State-Space', [mdl '/Full_23rd_Order_LCL_Plant'], ...
    'A', 'A_full', 'B', 'B_2in', 'C', 'C_full', 'D', 'D_2in', ...
    'Position', [615, 138, 735, 188]);

add_block('simulink/Sources/Band-Limited White Noise', [mdl '/Sensor_Noise'], ...
    'Cov', num2str(noise_cov), 'Ts', 'Ts', 'seed', '2026', ...
    'Position', [675, 255, 710, 285]);

add_block('simulink/Math Operations/Sum', [mdl '/Meas_Sum'], ...
    'Inputs', '++', 'Position', [785, 155, 805, 175]);

add_block('simulink/Sinks/To Workspace', [mdl '/Log_i_grid'], ...
    'VariableName', 'i_grid_log', 'SaveFormat', 'StructureWithTime', ...
    'Position', [855, 110, 930, 140]);

add_block('simulink/Sinks/To Workspace', [mdl '/Log_v_inv'], ...
    'VariableName', 'v_inv_log', 'SaveFormat', 'StructureWithTime', ...
    'Position', [555, 50, 630, 80]);

add_block('simulink/Sinks/Scope', [mdl '/Live_Scope'], ...
    'Position', [865, 165, 900, 195]);

add_line(mdl, 'Ref_Step/1',                  'Err_Sum/1', 'autorouting', 'on');
add_line(mdl, 'Err_Sum/1',                   'Digital_ZOH_10kHz/1', 'autorouting', 'on');
add_line(mdl, 'Digital_ZOH_10kHz/1',         'Kp/1', 'autorouting', 'on');
add_line(mdl, 'Digital_ZOH_10kHz/1',         'Int/1', 'autorouting', 'on');
add_line(mdl, 'Int/1',                       'Ki/1', 'autorouting', 'on');
add_line(mdl, 'Kp/1',                        'PI_Sum/1', 'autorouting', 'on');
add_line(mdl, 'Ki/1',                        'PI_Sum/2', 'autorouting', 'on');
add_line(mdl, 'PI_Sum/1',                    'Inverter_Sat/1', 'autorouting', 'on');
add_line(mdl, 'Inverter_Sat/1',              'Plant_Mux/1', 'autorouting', 'on');
add_line(mdl, 'Inverter_Sat/1',              'Log_v_inv/1', 'autorouting', 'on');
add_line(mdl, 'Grid_Sag_Step/1',             'Plant_Mux/2', 'autorouting', 'on');
add_line(mdl, 'Plant_Mux/1',                 'Full_23rd_Order_LCL_Plant/1', 'autorouting', 'on');
add_line(mdl, 'Full_23rd_Order_LCL_Plant/1', 'Meas_Sum/1', 'autorouting', 'on');
add_line(mdl, 'Full_23rd_Order_LCL_Plant/1', 'Log_i_grid/1', 'autorouting', 'on');
add_line(mdl, 'Full_23rd_Order_LCL_Plant/1', 'Live_Scope/1', 'autorouting', 'on');
add_line(mdl, 'Sensor_Noise/1',              'Meas_Sum/2', 'autorouting', 'on');
add_line(mdl, 'Meas_Sum/1',                  'Err_Sum/2', 'autorouting', 'on');

save_system(mdl, slxPath);
fprintf('Built and saved Simulink testbench: %s\n\n', slxPath);

%% 2. Simulate Every Method's Blind PI Controller Through the Exact Same Nonlinear Testbench
sim_rows = {};

fprintf('Simulink Nonlinear Test (I_ref=%.1f A, 10 kHz ZOH + +/-%.0fV Sat + -10V Grid Sag + Noise):\n', I_ref, V_dc_lim);
fprintf('%-26s | %8s | %8s | %9s | %10s | %10s\n', ...
    'Method', 'Stable?', 'OS (%)', 'ts (ms)', 'SagPeak(A)', 'CtrlRMS(V)');
fprintf('%s\n', repmat('-', 1, 88));

fig = figure('Name', 'Simulink Real-World Closed-Loop Testbench', 'Position', [70 70 1320 530]);
btrnn_kp = NaN; btrnn_ki = NaN;

for i = 1:nMethods
    key = sprintf('m%d', i - 1);
    mname = strtrim(char(S.([key '_name'])));
    Kp = double(S.([key '_Kp']));
    Ki = double(S.([key '_Ki']));
    if contains(mname, 'BT-RNN')
        btrnn_kp = Kp;
        btrnn_ki = Ki;
    end

    if ~(isfinite(Kp) && isfinite(Ki))
        fprintf('%-26s | %8s | %8s | %9s | %10s | %10s\n', mname, 'INVALID', '-', '-', '-', '-');
        sim_rows(end+1, :) = {mname, false, NaN, NaN, NaN, NaN}; %#ok<SAGROW>
        continue;
    end

    assignin('base', 'Kp_sim', Kp);
    assignin('base', 'Ki_sim', Ki);

    try
        simOut = sim(mdl);
        ig = simOut.get('i_grid_log');
        vi = simOut.get('v_inv_log');
        t  = ig.time;
        y  = ig.signals.values;
        u  = vi.signals.values;

        is_ok = all(isfinite(y)) && max(abs(y)) < 20 * I_ref;
        if is_ok
            step_w   = (t >= t_step_ref) & (t < t_sag);
            sag_w    = (t >= t_sag);
            os_pct   = max(0, (max(y(step_w)) - I_ref) / I_ref * 100);
            out_idx  = find(step_w & abs(y - I_ref) > 0.02 * I_ref, 1, 'last');
            if isempty(out_idx)
                ts_ms = 0;
            else
                ts_ms = (t(out_idx) - t_step_ref) * 1e3;
            end
            sag_peak = max(abs(y(sag_w) - I_ref));
            u_rms    = sqrt(mean(u.^2));

            fprintf('%-26s | %8s | %7.2f%% | %8.2f | %9.3fA | %9.2fV\n', ...
                mname, 'YES', os_pct, ts_ms, sag_peak, u_rms);
            sim_rows(end+1, :) = {mname, true, os_pct, ts_ms, sag_peak, u_rms}; %#ok<SAGROW>

            is_main = (i == 1) || contains(mname, 'BT-RNN');
            lw = 1.15 + 1.15 * is_main;
            ls = '-';
            if contains(mname, 'BT-RNN'), ls = '--'; end

            subplot(1, 2, 1); hold on;
            plot(t * 1e3, y, 'LineStyle', ls, 'LineWidth', lw, 'DisplayName', mname);

            subplot(1, 2, 2); hold on;
            plot(t * 1e3, u, 'LineStyle', ls, 'LineWidth', lw, 'DisplayName', mname);
        else
            fprintf('%-26s | %8s | %8s | %9s | %10s | %10s\n', mname, 'UNSTABLE', '-', '-', '-', '-');
            sim_rows(end+1, :) = {mname, false, NaN, NaN, NaN, NaN}; %#ok<SAGROW>
        end
    catch ME
        fprintf('%-26s | DIVERGED (%s)\n', mname, ME.message);
        sim_rows(end+1, :) = {mname, false, NaN, NaN, NaN, NaN}; %#ok<SAGROW>
    end
end

subplot(1, 2, 1);
xline(t_step_ref * 1e3, ':k', sprintf('%.0fA Step', I_ref), 'HandleVisibility', 'off');
xline(t_sag * 1e3, ':r', '-10V Grid Sag', 'HandleVisibility', 'off');
grid on; xlabel('Time [ms]'); ylabel('Grid Current i_g [A]');
title(sprintf('Simulink Real-World Test (%.0f A Step, 10 kHz Digital + Saturation + Noise)', I_ref));
ylim([-0.2 * I_ref, 1.55 * I_ref]); legend('Location', 'best');

subplot(1, 2, 2);
xline(t_sag * 1e3, ':r', '-10V Grid Sag', 'HandleVisibility', 'off');
grid on; xlabel('Time [ms]'); ylabel('Inverter Voltage v_{inv} [V]');
title('Inverter Modulation Voltage Effort');
legend('Location', 'best');

T_sim = cell2table(sim_rows, 'VariableNames', ...
    {'Method','Simulink_Stable','Overshoot_Pct','Settling_ms','Sag_Peak_A','Ctrl_Effort_RMS_V'});
writetable(T_sim, fullfile(outDir, 'simulink_verification_table.csv'));
saveas(fig, fullfile(outDir, 'simulink_closedloop_results.png'));
try
    exportgraphics(fig, fullfile(outDir, 'simulink_closedloop_results.pdf'), 'ContentType', 'vector');
catch
    saveas(fig, fullfile(outDir, 'simulink_closedloop_results.pdf'));
end

% Reload BT-RNN gains into workspace and open .slx live for presentation
if isfinite(btrnn_kp)
    assignin('base', 'Kp_sim', btrnn_kp);
    assignin('base', 'Ki_sim', btrnn_ki);
end
open_system(mdl);
fprintf('\nSaved Simulink table & plots, and opened %s.slx for live demo.\n', mdl);
