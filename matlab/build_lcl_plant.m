function [sys, info] = build_lcl_plant(p)
%BUILD_LCL_PLANT  High-order grid-connected inverter plant (d-axis, decoupled dq).
%   sys = build_lcl_plant(p) returns the full-order state-space model
%   v_d (modulation voltage [V]) -> i_gd (measured grid-side current [A]).
%
%   Chain: VSI -> L1 -> Cf(+Rc) -> L2 -> N-section cable ladder -> Lg -> grid
%          + PWM/computation delay (Pade) + 2nd-order Butterworth current sensor.
%   Order = (2N+5) + pade_order + 2   (N=6, pade 4 -> n = 23)
%
%   p fields: L1 R1 Cf Rc L2 R2 Lg Rg N Rk Lk Ck Rck fs delay_Ts pade_order f_sensor
%   Mirrors python/lcl_plant.py one-to-one.

W0 = 2*pi*1e3;                      % scaling used only to realise delay/sensor well conditioned

% ---------------- electrical ladder -------------------------------------
series = [p.L1 p.R1; p.L2 p.R2; repmat([p.Lk p.Rk], p.N, 1); p.Lg p.Rg];
shunts = [p.Cf p.Rc; repmat([p.Ck p.Rck], p.N+1, 1)];
ns = size(series,1);  nsh = size(shunts,1);  n = ns + nsh;
assert(ns == nsh + 1, 'ladder bookkeeping error');
A = zeros(n); B = zeros(n,1); C = zeros(1,n);
ii = @(k) 2*k + 1;                  % k is zero-based branch index -> 1-based state index
vv = @(k) 2*k + 2;
for k = 0:ns-1
    L = series(k+1,1);  R = series(k+1,2);  row = ii(k);
    if k == 0
        B(row) = B(row) + 1/L;
    else
        Rcp = shunts(k,2);
        A(row,vv(k-1)) = A(row,vv(k-1)) + 1/L;
        A(row,ii(k-1)) = A(row,ii(k-1)) + Rcp/L;
        A(row,ii(k))   = A(row,ii(k))   - Rcp/L;
    end
    if k < nsh
        Rcn = shunts(k+1,2);
        A(row,vv(k))   = A(row,vv(k))   - 1/L;
        A(row,ii(k))   = A(row,ii(k))   - Rcn/L;
        A(row,ii(k+1)) = A(row,ii(k+1)) + Rcn/L;
    end
    A(row,ii(k)) = A(row,ii(k)) - R/L;
end
for k = 0:nsh-1
    Cc = shunts(k+1,1);
    A(vv(k),ii(k))   = A(vv(k),ii(k))   + 1/Cc;
    A(vv(k),ii(k+1)) = A(vv(k),ii(k+1)) - 1/Cc;
end
C(ii(ns-1)) = 1;
Gnet = ss(A, B, C, 0);

% ---------------- Pade delay (realised in scaled time) --------------------
nP = p.pade_order;  Td = p.delay_Ts / p.fs * W0;
c = zeros(1, nP+1);
for k = 0:nP
    c(k+1) = factorial(2*nP-k)*factorial(nP)/(factorial(2*nP)*factorial(k)*factorial(nP-k));
end
den = c(end:-1:1) .* Td.^(nP:-1:0);
num = c(end:-1:1) .* (-Td).^(nP:-1:0);
[Ad,Bd,Cd,Dd] = tf2ss(num/den(1), den/den(1));
Gdel = ss(W0*Ad, W0*Bd, Cd, Dd);

% ---------------- current-sensor filter (2nd-order Butterworth) ------------
wc = 2*pi*p.f_sensor / W0;
[As,Bs,Cs,Ds] = tf2ss(wc^2, [1 sqrt(2)*wc wc^2]);
Gsen = ss(W0*As, W0*Bs, Cs, Ds);

sys = Gsen * Gnet * Gdel;           % input -> delay -> network -> sensor
info.order = size(sys.A,1);
info.dcgain = dcgain(sys);
end
