%% RUN_MATLAB_VALIDATION  Cross-check the Python BT-RNN study and close the loop in Simulink.
%  Prerequisite:  python run_all.py   ->   results/bt_rnn_lcl_results.mat
%  Needs: MATLAB R2024a, Control System Toolbox, Simulink.  (No Simscape needed.)
%  NOTE: written to be run as-is, but it could not be executed in the authoring
%        sandbox (no MATLAB there) - see README "Verification status".
clear; clc; close all;
here = fileparts(mfilename('fullpath'));
S = load(fullfile(here,'..','results','bt_rnn_lcl_results.mat'));
fc_spec = double(S.spec_fc_Hz);  pm_spec = double(S.spec_PM_deg);
if isfield(S, 'spec_I_ref_A')
    I_ref = double(S.spec_I_ref_A);
else
    I_ref = 25.0;
end
if iscell(S.methods) || isstring(S.methods)
    nMethods = numel(S.methods);
else
    nMethods = size(S.methods, 1);
end
names = cell(1, nMethods);
for idx_m = 1:nMethods
    names{idx_m} = strtrim(char(S.(sprintf('m%d_name', idx_m - 1))));
end
cols  = [0 0 0; .89 .15 .17; .00 .45 .70; .90 .62 .00; .00 .62 .45; .48 .24 .72; .40 .40 .40];

%% 1) Rebuild the plant in MATLAB and compare with the Python-exported model
p = default_lcl_params();
[Gm, info] = build_lcl_plant(p);
Gpy = ss(S.A_full, S.B_full, S.C_full, S.D_full);
w = 2*pi*logspace(1, log10(5e3), 400);
d = squeeze(freqresp(Gm,w)) ./ squeeze(freqresp(Gpy,w)) - 1;
fprintf('Plant order (MATLAB) = %d, DC gain = %.4f A/V (Python %.4f)\n', info.order, info.dcgain, S.dc_gain);
fprintf('Max relative |G_matlab/G_python - 1| over 10 Hz..5 kHz = %.2e  (expect ~1e-9 or below)\n', max(abs(d)));

%% 2) Hankel singular values: MATLAB hsvd vs Python
hsv_m = hsvd(Gm);
fprintf('First 6 HSV  MATLAB: %s\n', mat2str(hsv_m(1:6).', 4));
fprintf('First 6 HSV  Python: %s\n', mat2str(S.hsv(1:6), 4));
r = double(S.reduced_order);
Gbal = balred(Gm, r);                       % MATLAB's own BT (reference)
fprintf('Selected order r = %d\n', r);

figure('Name','HSV','Color','w');
semilogy(hsv_m,'o-','LineWidth',1.4); hold on; semilogy(S.hsv,'x--'); grid on;
xline(r+0.5,'g-.'); xlabel('j'); ylabel('\sigma_j'); legend('MATLAB hsvd','Python','cut');
title('Hankel singular values (should overlap)');

%% 3) Closed loops on the FULL plant (MATLAB step) vs Python curves
tt = 0:5e-6:0.04;
figure('Name','Closed loop (MATLAB)','Color','w'); hold on; grid on;
for i = 0:(nMethods-1)
    Kp = double(S.(sprintf('m%d_Kp',i)));  Ki = double(S.(sprintf('m%d_Ki',i)));
    Cpi = tf([Kp Ki],[1 0]);
    T = feedback(Cpi*Gm, 1);
    stable = isstable(T);
    [y,t] = step(T, tt);
    y = I_ref * y;
    yp = interp1(double(S.(sprintf('m%d_py_t',i))).', double(S.(sprintf('m%d_py_y',i))).', t, 'linear','extrap');
    fprintf('%-24s Kp=%8.3f Ki=%9.1f stable=%d  max|y_matlab - y_python| = %.2e A\n', names{i+1}, Kp, Ki, stable, max(abs(y-yp)));
    if stable && max(abs(y)) < 5 * I_ref
        plot(t*1e3, y, 'Color', cols(i+1,:), 'LineWidth', 1.5, 'DisplayName', names{i+1});
    end
end
xlabel('time [ms]'); ylabel('grid current [A]'); xlim([0 8]); legend('Location','southeast');
title(sprintf('PI designed on each reduced model, applied to the FULL plant (I_{ref} = %.0f A)', I_ref));

%% 4) Same closed loops, simulated in Simulink (programmatic model)
mdl = 'bt_rnn_lcl_closed_loop';
if bdIsLoaded(mdl), close_system(mdl,0); end
new_system(mdl); open_system(mdl);
add_block('simulink/Sources/Step',               [mdl '/Ref'],   'Time','0','Before','0','After',num2str(I_ref),'Position',[30 95 60 125]);
add_block('simulink/Math Operations/Sum',        [mdl '/Sum'],   'Inputs','|+-','Position',[100 95 120 115]);
add_block('simulink/Continuous/Transfer Fcn',    [mdl '/PI'],    'Numerator','[Kp Ki]','Denominator','[1 0]','Position',[160 85 240 125]);
add_block('simulink/Continuous/State-Space',     [mdl '/Plant'], 'A','A_p','B','B_p','C','C_p','D','D_p','Position',[290 85 390 125]);
add_block('simulink/Sinks/To Workspace',         [mdl '/Yout'],  'VariableName','y_sim','SaveFormat','Timeseries','Position',[450 95 510 115]);
add_block('simulink/Sinks/Scope',                [mdl '/Scope'], 'Position',[450 145 480 175]);
add_line(mdl,'Ref/1','Sum/1');   add_line(mdl,'Sum/1','PI/1');     add_line(mdl,'PI/1','Plant/1');
add_line(mdl,'Plant/1','Yout/1'); add_line(mdl,'Plant/1','Scope/1'); add_line(mdl,'Plant/1','Sum/2','autorouting','on');
set_param(mdl,'Solver','ode15s','StopTime','0.04','MaxStep','1e-5','RelTol','1e-7','AbsTol','1e-9');

A_p = Gm.A;  B_p = Gm.B;  C_p = Gm.C;  D_p = Gm.D;   %#ok<NASGU>  (used by the State-Space block)
figure('Name','Closed loop (Simulink)','Color','w'); hold on; grid on;
for i = 0:(nMethods-1)
    Kp = double(S.(sprintf('m%d_Kp',i)));  Ki = double(S.(sprintf('m%d_Ki',i)));  %#ok<NASGU>
    assignin('base','Kp',Kp); assignin('base','Ki',Ki);
    assignin('base','A_p',A_p); assignin('base','B_p',B_p); assignin('base','C_p',C_p); assignin('base','D_p',D_p);
    try
        out = sim(mdl);
        y = out.y_sim;
        if max(abs(y.Data)) < 5 * I_ref
            plot(y.Time*1e3, y.Data, 'Color', cols(i+1,:), 'LineWidth', 1.5, 'DisplayName', names{i+1});
        end
    catch ME
        warning('Simulink run failed for %s: %s', names{i+1}, ME.message);
    end
end
xlabel('time [ms]'); ylabel('grid current [A]'); xlim([0 8]); legend('Location','southeast');
title(sprintf('Simulink: PI designed on each reduced model, FULL plant (I_{ref} = %.0f A)', I_ref));
save_system(mdl, fullfile(here, [mdl '.slx']));

%% 5) Using the reduced model *inside* Simulink (what the BT-RNN buys you)
%  Replace the State-Space block parameters by the reduced model of your choice, e.g. BT-RNN:
%      A_p = S.m5_A;  B_p = S.m5_B;  C_p = S.m5_C;  D_p = S.m5_D;
%  A 5th-order plant simulates far faster than the 23rd-order one (and is the model you
%  would embed in an MPC / observer / real-time target).
fprintf('\nDone. Compare the three figures with the Python figures in ../results.\n');
