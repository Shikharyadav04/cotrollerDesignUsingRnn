%% verify_in_matlab.m
% Independent cross-verification of Python BT-RNN results using MATLAB Control System Toolbox.
%
% Verifies:
%   1. Hankel singular values (hsvd) & official MATLAB Balanced Truncation vs Python
%   2. Continuous H-infinity error norm ||G_full - G_rom||_inf & control-band error
%   3. Closed-loop stability, crossover fc, PM, GM, Ms via MATLAB allmargin() & norm(S, inf)
%   4. Embedded MAC complexity (n^2 + n and n^2 + 2n) & Python-vs-MATLAB step agreement
%   5. Exports matlab_verification_table.csv and publication-ready verification plots

clear; clc; close all;

% Locate results/bt_rnn_lcl_results.mat regardless of working directory
scriptDir = fileparts(mfilename('fullpath'));
candidates = {
    fullfile('..', 'results', 'bt_rnn_lcl_results.mat')
    fullfile('results', 'bt_rnn_lcl_results.mat')
    fullfile(scriptDir, '..', 'results', 'bt_rnn_lcl_results.mat')
    fullfile(scriptDir, 'results', 'bt_rnn_lcl_results.mat')
};
matPath = '';
for k = 1:numel(candidates)
    if isfile(candidates{k})
        matPath = candidates{k};
        break;
    end
end
assert(~isempty(matPath), 'bt_rnn_lcl_results.mat not found. Run python run_all.py first.');

S = load(matPath);
outDir = fileparts(matPath);
fprintf('Loaded MAT file: %s\n\n', matPath);

% Determine number of exported methods robustly
if iscell(S.methods)
    nMethods = numel(S.methods);
elseif isstring(S.methods)
    nMethods = numel(S.methods);
else
    nMethods = size(S.methods, 1);
end

% Build exact 23rd-order physical plant in MATLAB
G_full = ss(double(S.A_full), double(S.B_full), double(S.C_full), double(S.D_full));
n_full = size(S.A_full, 1);
r      = double(S.reduced_order);
fc_sp  = double(S.spec_fc_Hz);
pm_sp  = double(S.spec_PM_deg);
if isfield(S, 'spec_I_ref_A')
    I_ref = double(S.spec_I_ref_A);
else
    I_ref = 25.0;
end

%% 1. Independent HSV & MATLAB Balanced Truncation Verification
hsv_mat = hsvd(G_full);
hsv_py  = double(S.hsv(:));
hsv_rel_diff = norm(hsv_mat - hsv_py) / norm(hsv_mat);

if exist('reducespec', 'file') == 2
    R_bt = reducespec(G_full, 'balanced');
    G_bt_mat = getrom(R_bt, 'Order', r);
else
    opts = balredOptions('StateElimMethod', 'Truncate');
    G_bt_mat = balred(G_full, r, opts);
end

hinf_bt_mat = norm(G_full - G_bt_mat, inf);
bt_bound    = 2 * sum(hsv_mat(r+1:end));

fprintf('=== 1. Independent MATLAB Control System Toolbox Verification ===\n');
fprintf('Full order n = %d -> Auto-selected reduced order r = %d\n', n_full, r);
fprintf('HSV agreement (MATLAB hsvd vs Python): rel diff = %.3e\n', hsv_rel_diff);
fprintf('MATLAB official BT H-inf error: %.5f A/V  (Upper bound 2*sum = %.5f A/V)\n', ...
    hinf_bt_mat, bt_bound);

% Real-time embedded MAC complexity counts
mac_state_full = n_full * (n_full + 1);
mac_state_rom  = r * (r + 1);
mac_full_step  = n_full * (n_full + 2);
mac_rom_step   = r * (r + 2);
fprintf('Embedded MACs/step (state update n^2+n):   %d -> %d (%.1fx reduction)\n', ...
    mac_state_full, mac_state_rom, mac_state_full / mac_state_rom);
fprintf('Embedded MACs/step (state+output n^2+2n):  %d -> %d (%.1fx reduction)\n\n', ...
    mac_full_step, mac_rom_step, mac_full_step / mac_rom_step);

%% 2. Evaluate Every Exported Method on the True 23rd-Order Plant
f_hz     = logspace(1, log10(5e3), 1200);
w_rad    = 2 * pi * f_hz;
G_full_f = squeeze(freqresp(G_full, w_rad));
G_max    = max(abs(G_full_f));
ctrl_m   = (f_hz >= 50) & (f_hz <= 1000);
dc_full  = dcgain(G_full);

G_roms = cell(nMethods, 1);
CL_sys = cell(nMethods, 1);
names  = cell(nMethods, 1);
rows   = {};

fprintf('=== 2. Open-Loop & Closed-Loop Comparison (Evaluated on True 23rd-Order Plant) ===\n');
fprintf('%-26s | %8s | %8s | %7s | %6s | %7s | %7s | %6s | %5s | %6s\n', ...
    'Method', 'HinfErr%', 'CtrlErr%', 'DCErr%', 'Stable', 'fc(Hz)', 'PM(deg)', 'GM(dB)', 'Ms', 'OS(%)');
fprintf('%s\n', repmat('-', 1, 108));

t_step = linspace(0, 0.04, 4001);
idx_btrnn = -1;

for i = 1:nMethods
    key = sprintf('m%d', i - 1);
    mname = strtrim(char(S.([key '_name'])));
    names{i} = mname;
    if contains(mname, 'BT-RNN')
        idx_btrnn = i;
    end

    Kp = double(S.([key '_Kp']));
    Ki = double(S.([key '_Ki']));

    if isfield(S, [key '_A'])
        Gr = ss(double(S.([key '_A'])), double(S.([key '_B'])), ...
                double(S.([key '_C'])), double(S.([key '_D'])));
        G_roms{i} = Gr;
        if all(real(eig(Gr)) < 0)
            hinf_pct = 100 * norm(G_full - Gr, inf) / G_max;
            Gr_f     = squeeze(freqresp(Gr, w_rad));
            ctrl_pct = 100 * max(abs(Gr_f(ctrl_m) - G_full_f(ctrl_m))) / G_max;
            dc_pct   = 100 * abs(dcgain(Gr) - dc_full) / abs(dc_full);
        else
            hinf_pct = NaN; ctrl_pct = NaN; dc_pct = NaN;
        end
    else
        G_roms{i} = G_full;
        hinf_pct = 0.0; ctrl_pct = 0.0; dc_pct = 0.0;
    end

    % Closed-loop deployment on TRUE 23rd-order plant
    if isfinite(Kp) && isfinite(Ki)
        C_pi = tf([Kp, Ki], [1, 0]);
        L    = C_pi * G_full;
        T_cl = feedback(L, 1);
        S_cl = feedback(1, L);
        CL_sys{i} = T_cl;

        cl_ok = all(real(pole(T_cl)) < 0);
        if cl_ok
            am = allmargin(L);
            if ~isempty(am.PMFrequency)
                [pm_deg, ip] = min(am.PhaseMargin);
                fc_hz = am.PMFrequency(ip) / (2 * pi);
            else
                pm_deg = NaN; fc_hz = NaN;
            end
            if ~isempty(am.GainMargin)
                gm_db = 20 * log10(min(am.GainMargin));
            else
                gm_db = Inf;
            end
            Ms = norm(S_cl, inf);
            y_cl = I_ref * step(T_cl, t_step);
            info_s = stepinfo(y_cl, t_step, I_ref);
            os_pct = info_s.Overshoot;
            ts_ms  = info_s.SettlingTime * 1e3;
        else
            fc_hz = NaN; pm_deg = NaN; gm_db = NaN; Ms = NaN; os_pct = NaN; ts_ms = NaN;
        end
    else
        cl_ok = false;
        fc_hz = NaN; pm_deg = NaN; gm_db = NaN; Ms = NaN; os_pct = NaN; ts_ms = NaN;
    end

    st_str = 'No';
    if cl_ok, st_str = 'Yes'; end
    fprintf('%-26s | %7.2f%% | %7.2f%% | %6.3f%% | %6s | %7.1f | %7.2f | %6.2f | %5.2f | %6.2f\n', ...
        mname, hinf_pct, ctrl_pct, dc_pct, st_str, fc_hz, pm_deg, gm_db, Ms, os_pct);

    rows(end+1, :) = {mname, hinf_pct, ctrl_pct, dc_pct, Kp, Ki, cl_ok, fc_hz, pm_deg, gm_db, Ms, os_pct, ts_ms}; %#ok<SAGROW>
end

T_out = cell2table(rows, 'VariableNames', ...
    {'Method','Hinf_Err_Pct','CtrlBand_Err_Pct','DC_Err_Pct','Kp','Ki','CL_Stable', ...
     'fc_Hz','PM_deg','GM_dB','Ms','Overshoot_Pct','Settling_ms'});
csvOut = fullfile(outDir, 'matlab_verification_table.csv');
writetable(T_out, csvOut);
fprintf('\nSaved MATLAB verification CSV: %s\n', csvOut);

%% 3. Cross-check Python vs MATLAB Closed-Loop Trajectory Agreement
if idx_btrnn > 0
    key_r = sprintf('m%d', idx_btrnn - 1);
    if isfield(S, [key_r '_py_t']) && isfield(S, [key_r '_py_y']) && ~isempty(CL_sys{idx_btrnn})
        t_py = double(S.([key_r '_py_t'])(:));
        y_py = double(S.([key_r '_py_y'])(:));
        y_mt = I_ref * step(CL_sys{idx_btrnn}, t_py);
        py_mat_rmse = sqrt(mean((y_py - y_mt).^2));
        fprintf('Python vs MATLAB closed-loop step agreement (BT-RNN, %.0f A): RMSE = %.3e A\n', I_ref, py_mat_rmse);
    end
end

%% 4. Publication-Grade MATLAB Verification Figure
fig = figure('Name', 'MATLAB Verification: Open-Loop Bode & Closed-Loop Step', 'Position', [80 80 1300 520]);

subplot(1, 2, 1);
semilogx(f_hz, 20*log10(abs(G_full_f)), 'k-', 'LineWidth', 2.4, 'DisplayName', 'Full Order (n=23)'); hold on;
grid on;
for i = 2:nMethods
    if ~isempty(G_roms{i}) && all(real(eig(G_roms{i})) < 0)
        Gr_f = squeeze(freqresp(G_roms{i}, w_rad));
        is_rnn = contains(names{i}, 'BT-RNN');
        lw = 1.2 + 1.1 * is_rnn;
        ls = '--';
        if is_rnn, ls = '-'; end
        semilogx(f_hz, 20*log10(abs(Gr_f)), 'LineStyle', ls, 'LineWidth', lw, 'DisplayName', names{i});
    end
end
xlabel('Frequency [Hz]'); ylabel('|G(j\omega)| [dB A/V]');
title(sprintf('MATLAB Verification: Open-Loop Bode Magnitude (r = %d)', r));
ylim([-65, 10]); legend('Location', 'southwest');

subplot(1, 2, 2);
t_plot = linspace(0, 0.012, 2400);
for i = 1:nMethods
    if ~isempty(CL_sys{i}) && all(real(pole(CL_sys{i})) < 0)
        y = I_ref * step(CL_sys{i}, t_plot);
        is_main = (i == 1) || contains(names{i}, 'BT-RNN');
        lw = 1.15 + 1.15 * is_main;
        ls = '-';
        if contains(names{i}, 'BT-RNN'), ls = '--'; end
        plot(t_plot * 1e3, y, 'LineStyle', ls, 'LineWidth', lw, 'DisplayName', names{i}); hold on;
    end
end
yline(I_ref, ':k', 'HandleVisibility', 'off');
grid on; xlabel('Time [ms]'); ylabel('Grid Current i_g [A]');
title(sprintf('Closed-Loop %.0f A Step on True 23rd-Order Plant (Spec: %.0f Hz, %.0f deg)', I_ref, fc_sp, pm_sp));
ylim([0, 1.5 * I_ref]); legend('Location', 'southeast');

saveas(fig, fullfile(outDir, 'matlab_verification_plot.png'));
try
    exportgraphics(fig, fullfile(outDir, 'matlab_verification_plot.pdf'), 'ContentType', 'vector');
catch
    saveas(fig, fullfile(outDir, 'matlab_verification_plot.pdf'));
end
fprintf('Saved MATLAB verification plots (PNG & PDF) in: %s\n', outDir);
