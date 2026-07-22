"""
Full thermal cycle simulator.

Simulates the complete furnace process sequence:
  1. Load wafers at T_load with purge gas
  2. Ramp to process temperature (linear ramp at rate ramp_rate_C_per_min)
  3. Hold at process temperature for process_time
  4. Cool-down (controlled or uncontrolled)

For oxidation: integrates Deal-Grove growth over the full T(t) trajectory.
For diffusion: integrates Fick PDE over the full T(t) trajectory.

The ramp contribution is significant — especially for wet oxidation
where a considerable fraction of the final oxide can grow during ramp.

Thermal shock guidance
----------------------
Silicon wafers are at risk of slip dislocations if dT/dt > ~5–10 °C/min
during transitions through the elastic-plastic transition zone (550–750 °C).
Safe practices:
  - Load/unload at ≤ 800 °C (below slip threshold for most processes)
  - Limit ramp rate to 5 °C/min through 550–750 °C range
  - For 50+ wafers or large Si pieces: consider ≤ 3 °C/min below 750 °C

This module optionally auto-segments the ramp into safe-rate zones.
"""
from __future__ import annotations

import numpy as np
from dataclasses import dataclass, field
from typing import Optional
from scipy.integrate import solve_ivp

from src.engines.oxidation.deal_grove import (
    OxidationType, CrystalOrientation, OxidationModel,
    OxidationResult, rate_constants, DealGroveParams,
    MASSOUD_LIBRARY, MassoudParams,
)
from src.engines.diffusion.diffusion_engine import (
    DopantType, DiffusionModel, DiffusionResult,
    intrinsic_diffusivity, fair_diffusivity, tsai_diffusivity,
    solid_solubility, junction_depth_cm, sheet_resistance,
    lateral_diffusion_estimate,
)


# -------------------------------------------------------------------
# Thermal schedule
# -------------------------------------------------------------------

@dataclass
class ThermalSchedule:
    """
    Define the full furnace thermal cycle.

    Attributes
    ----------
    T_load_C          : temperature when wafers are pushed in (°C)
    T_process_C       : target process temperature (°C)
    ramp_rate_C_per_min: ramp rate from T_load to T_process (°C/min)
    hold_time_min     : time at T_process (min)
    cool_rate_C_per_min: controlled cool-down rate (°C/min); 0 = uncontrolled pull
    T_unload_C        : temperature at which wafers are pulled (°C)
    n_time_steps      : integration resolution (total time points)
    """
    T_load_C: float = 800.0
    T_process_C: float = 1000.0
    ramp_rate_C_per_min: float = 5.0
    hold_time_min: float = 60.0
    cool_rate_C_per_min: float = 3.0       # 0 = pull immediately (uncontrolled)
    T_unload_C: float = 800.0
    n_time_steps: int = 600


@dataclass
class CycleProfile:
    """Time-resolved temperature and process result arrays."""
    time_min: np.ndarray
    temperature_C: np.ndarray
    # Oxidation (None if not computed)
    oxide_thickness_A: Optional[np.ndarray] = None
    # Diffusion (None if not computed)
    xj_um: Optional[np.ndarray] = None
    Rsh_ohm_sq: Optional[np.ndarray] = None
    # Summary
    total_time_min: float = 0.0
    ramp_time_min: float = 0.0
    cool_time_min: float = 0.0
    ramp_contribution_pct: float = 0.0


def build_temperature_profile(schedule: ThermalSchedule) -> tuple[np.ndarray, np.ndarray]:
    """
    Build time (min) and temperature (°C) arrays for the full thermal cycle.

    Segments:
      0 → ramp_time       : linear ramp  T_load → T_process
      ramp_time → ramp+hold : constant at T_process
      ramp+hold → total   : linear cool  T_process → T_unload
    """
    dT_ramp = schedule.T_process_C - schedule.T_load_C
    t_ramp = abs(dT_ramp) / max(schedule.ramp_rate_C_per_min, 0.1)

    if schedule.cool_rate_C_per_min > 0:
        dT_cool = abs(schedule.T_process_C - schedule.T_unload_C)
        t_cool = dT_cool / schedule.cool_rate_C_per_min
    else:
        t_cool = 0.0   # immediate unload

    t_total = t_ramp + schedule.hold_time_min + t_cool
    n = schedule.n_time_steps
    t = np.linspace(0.0, t_total, n)

    T = np.zeros(n)
    for i, ti in enumerate(t):
        if ti <= t_ramp:
            T[i] = schedule.T_load_C + schedule.ramp_rate_C_per_min * ti * np.sign(dT_ramp)
        elif ti <= t_ramp + schedule.hold_time_min:
            T[i] = schedule.T_process_C
        else:
            t_into_cool = ti - t_ramp - schedule.hold_time_min
            if schedule.cool_rate_C_per_min > 0:
                sign_cool = -1 if schedule.T_process_C > schedule.T_unload_C else 1
                T[i] = schedule.T_process_C + sign_cool * schedule.cool_rate_C_per_min * t_into_cool
            else:
                T[i] = schedule.T_unload_C

    # Clamp to physical range
    T_min = min(schedule.T_load_C, schedule.T_unload_C)
    T = np.clip(T, T_min, schedule.T_process_C)
    return t, T, t_ramp, t_cool


def thermal_shock_assessment(schedule: ThermalSchedule) -> dict:
    """
    Evaluate slip dislocation risk based on ramp/cool rates.
    SEMI M1 / ASTM guidelines: < 5 °C/min through 550–750 °C for wafers.
    """
    SLIP_ZONE = (550, 750)  # °C — critical range
    passes_through_slip = (
        min(schedule.T_load_C, schedule.T_unload_C) < SLIP_ZONE[1]
        and schedule.T_process_C > SLIP_ZONE[0]
    )
    ramp_risk = schedule.ramp_rate_C_per_min > 5.0 and passes_through_slip
    cool_risk = schedule.cool_rate_C_per_min > 5.0 and passes_through_slip
    uncontrolled_cool = schedule.cool_rate_C_per_min == 0.0

    recommendations = []
    if ramp_risk:
        recommendations.append(
            f"Ramp rate {schedule.ramp_rate_C_per_min:.0f} °C/min exceeds 5 °C/min "
            f"through the slip zone {SLIP_ZONE[0]}–{SLIP_ZONE[1]} °C. "
            "Recommend ≤ 5 °C/min (≤ 3 °C/min for thick wafer stacks)."
        )
    if uncontrolled_cool:
        recommendations.append(
            "Uncontrolled pull (cool_rate = 0) generates large thermal gradients. "
            "For ≤ 10 s pull time through open tube, peak ΔT/dt can exceed 50 °C/min. "
            "Acceptable for T_unload ≤ 800 °C if wafer thermal mass is low (pieces OK). "
            "For 4\" full wafers consider controlled cool to ≤ 600 °C first."
        )
    elif cool_risk:
        recommendations.append(
            f"Cool rate {schedule.cool_rate_C_per_min:.0f} °C/min exceeds 5 °C/min "
            f"through the slip zone. Recommend ≤ 3 °C/min for large wafers."
        )
    if not recommendations:
        recommendations.append("Thermal schedule is within safe ramp/cool guidelines.")

    return {
        "ramp_risk": ramp_risk,
        "cool_risk": cool_risk,
        "uncontrolled_cool": uncontrolled_cool,
        "passes_slip_zone": passes_through_slip,
        "recommendations": recommendations,
    }


# -------------------------------------------------------------------
# Oxidation time-stepper
# -------------------------------------------------------------------

def simulate_oxidation_cycle(
    schedule: ThermalSchedule,
    ox_type: OxidationType,
    orientation: CrystalOrientation = CrystalOrientation.SI_100,
    initial_oxide_A: float = 0.0,
    model: OxidationModel = OxidationModel.DEAL_GROVE,
    params: Optional[DealGroveParams] = None,
    doped_enhancement: float = 1.0,
    steam_fraction: float = 0.0,
) -> CycleProfile:
    """
    Integrate oxide growth over the full thermal cycle.

    Uses RK45 on the Deal-Grove ODE:
        dx/dt = B(T(t)) / (2x + A(T(t)))

    The ramp and cool segments contribute to oxide growth at temperatures
    where the rate is non-negligible (typically > ~700 °C for wet, > ~800 °C dry).

    steam_fraction : 0–1 mole fraction of steam; only used for OxidationType.MIXED.
    """
    t_min, T_C, t_ramp, t_cool = build_temperature_profile(schedule)
    t_sec = t_min * 60.0

    # Massoud correction params: for MIXED interpolate between wet and dry
    if ox_type == OxidationType.MIXED:
        mw = MASSOUD_LIBRARY[OxidationType.WET]
        md = MASSOUD_LIBRARY[OxidationType.DRY]
        x_s = float(np.clip(steam_fraction, 0.0, 1.0))
        from src.engines.oxidation.deal_grove import MassoudParams
        massoud_p = MassoudParams(
            C1=x_s * mw.C1 + (1 - x_s) * md.C1,
            L1=x_s * mw.L1 + (1 - x_s) * md.L1,
            C2=x_s * mw.C2 + (1 - x_s) * md.C2,
            L2=x_s * mw.L2 + (1 - x_s) * md.L2,
        )
    else:
        massoud_p = MASSOUD_LIBRARY.get(ox_type, MASSOUD_LIBRARY[OxidationType.DRY])

    def dxdt(t, x_arr):
        """ODE RHS: dx/dt = B(T)/(2x+A(T)) + Massoud correction if thin."""
        x = max(x_arr[0], 0.0)
        T_now = float(np.interp(t / 60.0, t_min, T_C))
        if T_now < 600.0:
            return [0.0]
        B, BA = rate_constants(T_now, ox_type, orientation, params,
                               doped_enhancement, steam_fraction)
        A = B / BA  # μm
        x_um = x * 1e-4  # Å → μm
        rate_um_hr = B / (2.0 * x_um + A)

        if model == OxidationModel.MASSOUD and x < 2500.0:
            mp = massoud_p
            rate_um_hr += (mp.C1 * np.exp(-x_um / mp.L1) +
                           mp.C2 * np.exp(-x_um / mp.L2))
        rate_A_sec = rate_um_hr * 1e4 / 3600.0  # μm/hr → Å/s
        return [rate_A_sec]

    x_init = [initial_oxide_A]
    sol = solve_ivp(
        dxdt, [t_sec[0], t_sec[-1]], x_init,
        method="RK45", rtol=1e-6, atol=0.1,
        t_eval=t_sec,
    )

    ox_A = np.maximum(sol.y[0], 0.0)
    ramp_oxide = ox_A[int(len(t_sec) * t_ramp / t_min[-1])] - initial_oxide_A
    total_growth = ox_A[-1] - initial_oxide_A
    ramp_pct = 100.0 * ramp_oxide / max(total_growth, 1.0)

    return CycleProfile(
        time_min=t_min,
        temperature_C=T_C,
        oxide_thickness_A=ox_A,
        total_time_min=float(t_min[-1]),
        ramp_time_min=float(t_ramp),
        cool_time_min=float(t_cool),
        ramp_contribution_pct=float(ramp_pct),
    )


# -------------------------------------------------------------------
# Diffusion time-stepper
# -------------------------------------------------------------------

def simulate_diffusion_cycle(
    schedule: ThermalSchedule,
    dopant: DopantType,
    C_surface: float,
    C_background: float,
    model: DiffusionModel = DiffusionModel.FAIR,
    max_depth_um: float = 20.0,
    n_depth: int = 400,
    initial_profile: Optional[np.ndarray] = None,
) -> CycleProfile:
    """
    Integrate diffusion over the full thermal cycle using variable-T.

    Approximation: at each time step, compute D(T(t), C) and advance
    the concentration profile by explicit Euler (small steps).
    Uses operator splitting: PDE solve in space, temperature update in time.
    """
    t_min, T_C, t_ramp, t_cool = build_temperature_profile(schedule)
    n_t = len(t_min)

    depth_cm = np.linspace(0.0, max_depth_um * 1e-4, n_depth)
    dx = depth_cm[1] - depth_cm[0]

    C = initial_profile.copy() if initial_profile is not None else np.full(n_depth, C_background)
    C[0] = C_surface

    xj_list = []
    Rsh_list = []

    # Step through time with variable-T
    for i in range(1, n_t):
        dt_min = t_min[i] - t_min[i - 1]
        dt_s = dt_min * 60.0
        T_now = float(0.5 * (T_C[i - 1] + T_C[i]))

        if T_now < 400.0 or dt_s <= 0:
            xj_list.append(junction_depth_cm(depth_cm, C, C_background, dopant) * 1e4)
            Rsh_list.append(sheet_resistance(depth_cm, C, C_background, dopant))
            continue

        # Compute D_eff at each grid point
        if model in (DiffusionModel.FAIR, DiffusionModel.OED):
            D = fair_diffusivity(T_now, C, dopant, C_background)
        elif model == DiffusionModel.TSAI:
            D = tsai_diffusivity(T_now, C, dopant, C_background)
        else:
            D0 = intrinsic_diffusivity(T_now, dopant)
            D = np.full(n_depth, D0)

        # Explicit Euler — use sub-stepping to satisfy CFL condition
        dt_cfl = 0.4 * dx**2 / max(D.max(), 1e-25)  # CFL factor 0.4
        n_sub = max(int(np.ceil(dt_s / dt_cfl)), 1)
        dt_sub = dt_s / n_sub

        for _ in range(n_sub):
            D_half = 0.5 * (D[:-1] + D[1:])
            flux = D_half * np.diff(C) / dx
            dC = np.zeros(n_depth)
            dC[1:-1] = np.diff(flux) / dx * dt_sub
            C = C + dC
            C[0] = C_surface     # Dirichlet surface BC
            C[-1] = C[-2]        # Zero-flux deep BC
            C = np.maximum(C, 0.0)

        xj_list.append(junction_depth_cm(depth_cm, C, C_background, dopant) * 1e4)
        Rsh_list.append(sheet_resistance(depth_cm, C, C_background, dopant))

    # Final result
    return CycleProfile(
        time_min=t_min[1:],
        temperature_C=T_C[1:],
        xj_um=np.array(xj_list),
        Rsh_ohm_sq=np.array(Rsh_list),
        total_time_min=float(t_min[-1]),
        ramp_time_min=float(t_ramp),
        cool_time_min=float(t_cool),
    )
