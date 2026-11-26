%% build_digital_twin_observer_simulink.m
% Programmatically builds `bt_rnn_digital_twin_hil.slx`:
% Runs the 23rd-order Full Physical LCL Plant and the 5th-order Proposed BT-RNN ROM
% in parallel under identical composite real-world excitation (Step + 250 Hz 5th Grid
% Harmonic + 50-2500 Hz Chirp crossing the 1.7 kHz LCL resonance), logging and plotting
% the live digital-twin tracking residual e(t) = i_full(t) - i_BT-RNN(t).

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

% Locate Proposed BT-RNN matrices in MAT export
key_rnn = '';
for i = 1:nMethods
    k = sprintf('m%d', i - 1);
    if contains(strtrim(char(S.([k '_name']))), 'BT-RNN')
        key_rnn = k;
        break;
    end
end
assert(~isempty(key_rnn), 'Proposed BT-RNN not found in MAT file.');

assignin('base', 'A_full', double(S.A_full));
assignin('base', 'B_full', double(S.B_full));
assignin('base', 'C_full', double(S.C_full));
assignin('base', 'D_full', double(S.D_full));

assignin('base', 'A_rnn',  double(S.([key_rnn '_A'])));
assignin('base', 'B_rnn',  double(S.([key_rnn '_B'])));
assignin('base', 'C_rnn',  double(S.([key_rnn '_C'])));
assignin('base', 'D_rnn',  double(S.([key_rnn '_D'])));

T_stop = 0.040; % 40 ms

mdl = 'bt_rnn_digital_twin_hil';
if bdIsLoaded(mdl), close_system(mdl, 0); end
slxPath = fullfile(outDir, [mdl '.slx']);
if isfile(slxPath), delete(slxPath); end

new_system(mdl);
set_param(mdl, ...
    'Solver', 'ode23tb', ...
    'StopTime', num2str(T_stop), ...
    'MaxStep', '1e-5', ...
    'RelTol', '1e-6', ...
    'ReturnWorkspaceOutputs', 'on');

% Composite real-world excitation: Step + 5th harmonic (250 Hz) + 50-2500 Hz Chirp
add_block('simulink/Sources/Step', [mdl '/Step_Input'], ...
    'Time', '0.002', 'Before', '0', 'After', '10.0', ...
    'Position', [45, 70, 80, 100]);

add_block('simulink/Sources/Sine Wave', [mdl '/Harmonic_5th_250Hz'], ...
    'Amplitude', '0.35', 'Frequency', num2str(2*pi*250), ...
    'Position', [45, 140, 80, 170]);

add_block('simulink/Sources/Chirp Signal', [mdl '/Chirp_50Hz_to_2500Hz'], ...
    'f1', '50', 'T', num2str(T_stop), 'f2', '2500', ...
    'Position', [45, 210, 80, 240]);

add_block('simulink/Math Operations/Gain', [mdl '/Chirp_Gain'], ...
    'Gain', '0.4', 'Position', [120, 210, 155, 240]);

add_block('simulink/Math Operations/Sum', [mdl '/Input_Sum'], ...
    'Inputs', '+++', 'Position', [200, 135, 225, 175]);

% Parallel models: 23rd-order Physical Plant vs 5th-order BT-RNN Digital Twin
add_block('simulink/Continuous/State-Space', [mdl '/Full_23rd_Order_Plant'], ...
    'A', 'A_full', 'B', 'B_full', 'C', 'C_full', 'D', 'D_full', ...
    'Position', [300, 85, 425, 135]);

add_block('simulink/Continuous/State-Space', [mdl '/BT_RNN_5th_Order_Twin'], ...
    'A', 'A_rnn', 'B', 'B_rnn', 'C', 'C_rnn', 'D', 'D_rnn', ...
    'Position', [300, 185, 425, 235]);

% Live residual e(t) = i_full - i_btrnn
add_block('simulink/Math Operations/Sum', [mdl '/Residual_Err'], ...
    'Inputs', '+-', 'Position', [500, 220, 520, 245]);

add_block('simulink/Signal Routing/Mux', [mdl '/Compare_Mux'], ...
    'Inputs', '2', 'Position', [505, 115, 510, 165]);

add_block('simulink/Sinks/Scope', [mdl '/Twin_Compare_Scope'], ...
    'Position', [575, 125, 610, 155]);

add_block('simulink/Sinks/Scope', [mdl '/Residual_Error_Scope'], ...
    'Position', [575, 218, 610, 248]);

add_block('simulink/Sinks/To Workspace', [mdl '/Log_Full'], ...
    'VariableName', 'y_full_dt', 'SaveFormat', 'StructureWithTime', ...
    'Position', [575, 60, 650, 90]);

add_block('simulink/Sinks/To Workspace', [mdl '/Log_BTRNN'], ...
    'VariableName', 'y_rnn_dt', 'SaveFormat', 'StructureWithTime', ...
    'Position', [575, 280, 650, 310]);

add_line(mdl, 'Step_Input/1',            'Input_Sum/1', 'autorouting', 'on');
add_line(mdl, 'Harmonic_5th_250Hz/1',    'Input_Sum/2', 'autorouting', 'on');
add_line(mdl, 'Chirp_50Hz_to_2500Hz/1',  'Chirp_Gain/1', 'autorouting', 'on');
add_line(mdl, 'Chirp_Gain/1',            'Input_Sum/3', 'autorouting', 'on');
add_line(mdl, 'Input_Sum/1',             'Full_23rd_Order_Plant/1', 'autorouting', 'on');
add_line(mdl, 'Input_Sum/1',             'BT_RNN_5th_Order_Twin/1', 'autorouting', 'on');
add_line(mdl, 'Full_23rd_Order_Plant/1', 'Compare_Mux/1', 'autorouting', 'on');
add_line(mdl, 'BT_RNN_5th_Order_Twin/1', 'Compare_Mux/2', 'autorouting', 'on');
add_line(mdl, 'Full_23rd_Order_Plant/1', 'Residual_Err/1', 'autorouting', 'on');
add_line(mdl, 'BT_RNN_5th_Order_Twin/1', 'Residual_Err/2', 'autorouting', 'on');
add_line(mdl, 'Compare_Mux/1',           'Twin_Compare_Scope/1', 'autorouting', 'on');
add_line(mdl, 'Residual_Err/1',          'Residual_Error_Scope/1', 'autorouting', 'on');
add_line(mdl, 'Full_23rd_Order_Plant/1', 'Log_Full/1', 'autorouting', 'on');
add_line(mdl, 'BT_RNN_5th_Order_Twin/1', 'Log_BTRNN/1', 'autorouting', 'on');

save_system(mdl, slxPath);

% Simulate and compute quantitative digital-twin accuracy (unique timestamps for ode23tb)
simOut = sim(mdl);
sf = simOut.get('y_full_dt');
sr = simOut.get('y_rnn_dt');
[t, idxF]  = unique(sf.time, 'stable');
yf         = sf.signals.values(idxF);
[tR, idxR] = unique(sr.time, 'stable');
yr         = interp1(tR, sr.signals.values(idxR), t, 'linear', 'extrap');

err = yf - yr;
rel_rmse_pct = 100 * sqrt(mean(err.^2)) / sqrt(mean(yf.^2));
r2_score = 1 - var(err) / var(yf);

fprintf('Simulink Parallel Digital-Twin Test (Step + 250 Hz Harmonic + 50-2500 Hz Chirp):\n');
fprintf('  Relative RMSE = %.3f%%   |   R^2 = %.5f\n', rel_rmse_pct, r2_score);

fig = figure('Name', 'Simulink Digital-Twin Verification (23rd-Order vs 5th-Order BT-RNN)', 'Position', [90 90 1150 560]);
subplot(2, 1, 1);
plot(t*1e3, yf, 'k-', 'LineWidth', 2.0, 'DisplayName', 'Full 23rd-Order Plant'); hold on;
plot(t*1e3, yr, 'r--', 'LineWidth', 1.6, 'DisplayName', sprintf('Proposed BT-RNN Digital Twin (r=%d)', double(S.reduced_order)));
grid on; ylabel('Grid Current [A]');
title(sprintf('Simulink Real-Time Digital Twin: Rel. RMSE = %.2f%%, R^2 = %.5f', rel_rmse_pct, r2_score));
legend('Location', 'best');

subplot(2, 1, 2);
plot(t*1e3, err*1e3, 'b-', 'LineWidth', 1.2);
yline(0, ':k'); grid on;
xlabel('Time [ms]'); ylabel('Residual Error [mA]');
title('Live Residual Error: i_{full}(t) - i_{BT-RNN}(t)');

saveas(fig, fullfile(outDir, 'simulink_digital_twin_results.png'));
try
    exportgraphics(fig, fullfile(outDir, 'simulink_digital_twin_results.pdf'), 'ContentType', 'vector');
catch
    saveas(fig, fullfile(outDir, 'simulink_digital_twin_results.pdf'));
end

open_system(mdl);
fprintf('Opened %s.slx for live demonstration.\n', mdl);
