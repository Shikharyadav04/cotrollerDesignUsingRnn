function p = default_lcl_params()
%DEFAULT_LCL_PARAMS  Nominal parameters (identical to python/lcl_plant.py LCLParams()).
p.L1 = 2.0e-3;   p.R1 = 0.10;   p.Cf = 5.0e-6;  p.Rc = 0.30;
p.L2 = 1.0e-3;   p.R2 = 0.05;   p.Lg = 1.0e-3;  p.Rg = 0.10;
p.N  = 6;        p.Rk = 0.12;   p.Lk = 0.15e-3; p.Ck = 0.8e-6; p.Rck = 2.0;
p.fs = 10e3;     p.delay_Ts = 1.5; p.pade_order = 4; p.f_sensor = 4e3;
end
