"""
Gas flow models for horizontal tube furnaces.

Models
------
1. Plug Flow (PF) — uniform velocity, no axial dispersion.
   Good for Pe >> 1 (typical furnace conditions, Pe ~ 50-200).
2. Axial Dispersion (AD) — 1-D convection-diffusion.
   More accurate near tube ends and at low flow rates.

Outputs
-------
- Oxidant concentration profile C(z) along the tube
- Consumption-corrected local oxidant partial pressure at each wafer
- Péclet number (indicates which model is more appropriate)

Reference
---------
Cussler, "Diffusion: Mass Transfer in Fluid Systems", 3rd ed.
Jensen & Kern, J. Electrochem. Soc. 132, 1266 (1985).
"""
from __future__ import annotations

import numpy as np
from dataclasses import dataclass
from scipy.integrate import solve_bvp
from typing import Optional


@dataclass
class FlowConfig:
    """Gas flow configuration for the oxidation furnace."""
    o2_flow_slm: float = 2.0          # O2 flow rate (standard L/min)
    n2_flow_slm: float = 5.0          # N2 purge flow rate (slm)
    steam_partial_pressure: float = 0.0  # Steam partial pressure at inlet (atm); >0 → wet
    tube_id_mm: float = 100.0          # Inner diameter of tube (mm)
    tube_length_mm: float = 1200.0     # Tube length (mm)
    process_temp_C: float = 1000.0     # Process temperature (°C)
    tube_pressure_atm: float = 1.0     # Operating pressure
    model: str = "plug_flow"           # "plug_flow" or "axial_dispersion"


@dataclass
class FlowResult:
    """Output from flow model calculation."""
    z_mm: np.ndarray                   # Axial positions (mm)
    C_oxidant: np.ndarray              # Oxidant concentration (atm partial pressure)
    peclet_number: float               # Pe = v*L/D_ax
    velocity_cms: float                # Mean gas velocity (cm/s)
    D_axial_cm2s: float               # Axial diffusivity (cm²/s)
    total_flow_slm: float              # Total flow (slm)
    model_used: str = "plug_flow"


def gas_velocity_cms(config: FlowConfig, T_celsius: Optional[float] = None) -> float:
    """
    Mean gas velocity in tube at process temperature (cm/s).
    Corrects flow from standard conditions (25 °C, 1 atm) to process conditions.
    """
    T_proc = T_celsius or config.process_temp_C
    T_std_K = 298.15
    T_proc_K = T_proc + 273.15
    P_std = 1.0  # atm

    total_slm = config.o2_flow_slm + config.n2_flow_slm
    # Correct to process T,P
    total_lpm_proc = total_slm * (T_proc_K / T_std_K) * (P_std / config.tube_pressure_atm)
    total_cms3 = total_lpm_proc * 1000.0 / 60.0  # cm³/s

    r_cm = (config.tube_id_mm / 2.0) * 0.1  # mm → cm
    area_cm2 = np.pi * r_cm**2
    return total_cms3 / area_cm2


def axial_diffusivity_cm2s(config: FlowConfig) -> float:
    """
    Axial diffusivity D_ax (cm²/s) — molecular diffusion in the gas phase.
    Uses Chapman-Enskog approximation for O2-N2 binary mixture at furnace temp.

    D_O2_N2 ~ 0.22 cm²/s at 25 °C, 1 atm → scales as T^1.75 / P
    """
    T_K = config.process_temp_C + 273.15
    D_ref = 0.22   # cm²/s at 298 K, 1 atm
    D = D_ref * (T_K / 298.15)**1.75 / config.tube_pressure_atm
    # Turbulent dispersion adds to molecular diffusion, but laminar flow dominates
    # in furnaces (Re << 2300). Effective axial diffusivity ~ molecular D.
    return D


def peclet_number(config: FlowConfig) -> float:
    """Pe = v * L / D_ax. Pe >> 1 → plug flow is valid."""
    v = gas_velocity_cms(config)  # cm/s
    L = config.tube_length_mm * 0.1  # mm → cm
    D = axial_diffusivity_cm2s(config)
    return v * L / D


def _oxidant_partial_pressure_inlet(config: FlowConfig) -> float:
    """Oxidant partial pressure at tube inlet (atm)."""
    total = config.o2_flow_slm + config.n2_flow_slm
    if config.steam_partial_pressure > 0:
        # Wet oxidation: steam is the primary oxidant
        return config.steam_partial_pressure
    if total <= 0:
        return 0.0
    return (config.o2_flow_slm / total) * config.tube_pressure_atm


def plug_flow_profile(
    config: FlowConfig,
    wafer_consumption_rate: float = 0.0,
    n_wafers: int = 25,
    z_wafer_mm: Optional[np.ndarray] = None,
) -> FlowResult:
    """
    Plug flow model: C(z) = C_0 * exp(-k_eff * z / v)

    wafer_consumption_rate : oxidant consumed per wafer per unit time (atm/wafer)
                             default 0 → no depletion (abundant supply regime)
    """
    v = gas_velocity_cms(config)
    D_ax = axial_diffusivity_cm2s(config)
    Pe = peclet_number(config)
    C0 = _oxidant_partial_pressure_inlet(config)
    total = config.o2_flow_slm + config.n2_flow_slm

    if z_wafer_mm is None:
        z_wafer_mm = np.linspace(0, config.tube_length_mm, n_wafers)

    # Exponential depletion profile (consumption-corrected plug flow)
    L_cm = config.tube_length_mm * 0.1
    if wafer_consumption_rate > 0 and v > 0:
        k_eff = wafer_consumption_rate * n_wafers / (C0 * L_cm / v) if C0 > 0 else 0.0
        C = C0 * np.exp(-k_eff * z_wafer_mm * 0.1 / L_cm)
    else:
        C = np.full_like(z_wafer_mm, C0, dtype=float)

    return FlowResult(
        z_mm=z_wafer_mm,
        C_oxidant=C,
        peclet_number=Pe,
        velocity_cms=v,
        D_axial_cm2s=D_ax,
        total_flow_slm=total,
        model_used="plug_flow",
    )


def axial_dispersion_profile(
    config: FlowConfig,
    consumption_coeff: float = 0.0,
    n_points: int = 300,
) -> FlowResult:
    """
    1-D axial dispersion model (steady-state):
      D_ax * d²C/dz² - v * dC/dz - k * C = 0

    Boundary conditions:
      z=0: C = C_0  (Danckwerts inlet BC: v*C_0 = v*C - D_ax*dC/dz at z=0)
      z=L: dC/dz = 0 (open/outflow boundary)
    """
    v = gas_velocity_cms(config)
    D_ax = axial_diffusivity_cm2s(config)
    Pe = peclet_number(config)
    C0 = _oxidant_partial_pressure_inlet(config)
    total = config.o2_flow_slm + config.n2_flow_slm
    L_cm = config.tube_length_mm * 0.1

    z_cm = np.linspace(0, L_cm, n_points)
    k = consumption_coeff  # s⁻¹, first-order consumption

    if Pe > 100.0 or k == 0.0:
        # High Pe → plug flow is indistinguishable from dispersion model
        C = np.full(n_points, C0) * np.exp(-k * z_cm / v if v > 0 else 0.0)
    else:
        # Solve BVP: D*y'' - v*y' - k*y = 0
        def ode(z, y):
            # y = [C, dC/dz]
            return np.array([
                y[1],
                (v * y[1] + k * y[0]) / D_ax
            ])

        def bc(ya, yb):
            # Danckwerts: v*(C0-ya[0]) + D_ax*ya[1] = 0 ; dC/dz|z=L = 0
            return np.array([
                v * (C0 - ya[0]) + D_ax * ya[1],
                yb[1]
            ])

        y_init = np.zeros((2, n_points))
        y_init[0] = C0 * np.exp(-k * z_cm / max(v, 1e-6))
        sol = solve_bvp(ode, bc, z_cm, y_init, tol=1e-6)
        C = sol.sol(z_cm)[0]

    return FlowResult(
        z_mm=z_cm * 10.0,  # back to mm
        C_oxidant=np.clip(C, 0, None),
        peclet_number=Pe,
        velocity_cms=v,
        D_axial_cm2s=D_ax,
        total_flow_slm=total,
        model_used="axial_dispersion",
    )


def oxidant_profile(config: FlowConfig, **kwargs) -> FlowResult:
    """Dispatcher: choose model based on config.model."""
    if config.model == "axial_dispersion":
        return axial_dispersion_profile(config, **kwargs)
    return plug_flow_profile(config, **kwargs)


def model_recommendation(Pe: float) -> str:
    """Return a suggestion on which flow model to use."""
    if Pe > 50:
        return f"Plug flow (Pe={Pe:.0f} >> 1 — dispersion negligible)"
    elif Pe > 10:
        return f"Either model (Pe={Pe:.1f} — moderate dispersion)"
    else:
        return f"Axial dispersion recommended (Pe={Pe:.1f} — diffusion significant)"
