"""
Wafer and boat uniformity calculator.

Combines furnace temperature profile, oxidant flow profile, and
oxidation/diffusion models to predict:
  - Oxide thickness variation across the boat (wafer-to-wafer)
  - Oxide thickness variation across a single wafer (center-to-edge)
  - Doping uniformity across boat and wafer

Also includes the calibration data overlay helper.
"""
from __future__ import annotations

import numpy as np
from dataclasses import dataclass
from typing import Optional

from src.engines.furnace.temperature_profile import (
    FurnaceGeometry, FurnaceSetpoint, temperature_profile_boat
)
from src.engines.furnace.flow_model import FlowConfig, oxidant_profile
from src.engines.oxidation.deal_grove import (
    OxidationType, CrystalOrientation, OxidationModel,
    oxide_thickness, DealGroveParams
)
from src.engines.diffusion.diffusion_engine import (
    DopantType, DiffusionModel, diffuse, DiffusionResult
)
from src.engines.diffusion.source_model import (
    SourceType, BoatGeometry, surface_concentration, flux_uniformity_profile
)


@dataclass
class UniformityResult:
    """Boat-level and wafer-level uniformity data."""
    # Boat scan
    wafer_positions_mm: np.ndarray
    wafer_temps_C: np.ndarray
    boat_oxide_A: Optional[np.ndarray] = None    # Oxide thickness at each slot
    boat_Rsh: Optional[np.ndarray] = None        # Sheet resistance at each slot
    boat_xj_um: Optional[np.ndarray] = None      # Junction depth at each slot

    # Radial scan (single representative wafer)
    radial_r_mm: Optional[np.ndarray] = None
    radial_oxide_A: Optional[np.ndarray] = None
    radial_Rsh: Optional[np.ndarray] = None

    # Statistics
    oxide_mean_A: float = 0.0
    oxide_std_A: float = 0.0
    oxide_ptv_A: float = 0.0
    oxide_nu_pct: float = 0.0       # Non-uniformity = std / mean * 100

    Rsh_mean: float = 0.0
    Rsh_std: float = 0.0
    Rsh_nu_pct: float = 0.0

    # Calibration residuals
    measured_oxide_A: Optional[np.ndarray] = None
    residuals_A: Optional[np.ndarray] = None


def oxidation_uniformity(
    geometry: FurnaceGeometry,
    setpoint: FurnaceSetpoint,
    t_hours: float,
    ox_type: OxidationType,
    flow_config: FlowConfig,
    orientation: CrystalOrientation = CrystalOrientation.SI_100,
    initial_oxide_A: float = 0.0,
    model: OxidationModel = OxidationModel.DEAL_GROVE,
    params: Optional[DealGroveParams] = None,
    n_slots: Optional[int] = None,
    measured_oxide_A: Optional[np.ndarray] = None,
) -> UniformityResult:
    """
    Predict oxide thickness at every wafer slot in the boat.

    Accounts for:
    - Temperature gradient across the boat
    - Oxidant concentration gradient (consumption along tube)
    """
    positions_mm, temps_C = temperature_profile_boat(geometry, setpoint, n_slots)
    n = len(positions_mm)

    # Oxidant profile at wafer positions
    flow_result = oxidant_profile(flow_config, z_wafer_mm=positions_mm)

    oxide_A = np.zeros(n)
    for i in range(n):
        T = temps_C[i]
        # Scale time-effective oxidant by local partial pressure ratio
        P_ox_local = flow_result.C_oxidant[i]
        P_ox_nominal = flow_result.C_oxidant[0] if flow_result.C_oxidant[0] > 0 else 1.0
        # For deal-grove: B is proportional to oxidant partial pressure
        local_params = params
        if local_params is None and P_ox_local < P_ox_nominal * 0.95:
            # Adjust parabolic rate by oxidant fraction
            from src.engines.oxidation.deal_grove import DEAL_GROVE_LIBRARY
            base = DEAL_GROVE_LIBRARY[(ox_type, orientation)]
            from src.engines.oxidation.deal_grove import DealGroveParams
            frac = P_ox_local / P_ox_nominal
            local_params = DealGroveParams(
                B_pre=base.B_pre * frac, B_Ea=base.B_Ea,
                BA_pre=base.BA_pre * frac, BA_Ea=base.BA_Ea,
            )
        r = oxide_thickness(T, t_hours, ox_type, orientation,
                            initial_oxide_A, model, local_params)
        oxide_A[i] = r.thickness_A

    mean_A = float(np.mean(oxide_A))
    std_A = float(np.std(oxide_A))
    nu = 100.0 * std_A / mean_A if mean_A > 0 else 0.0

    residuals = None
    if measured_oxide_A is not None and len(measured_oxide_A) == n:
        residuals = oxide_A - np.asarray(measured_oxide_A, dtype=float)

    return UniformityResult(
        wafer_positions_mm=positions_mm,
        wafer_temps_C=temps_C,
        boat_oxide_A=oxide_A,
        oxide_mean_A=mean_A,
        oxide_std_A=std_A,
        oxide_ptv_A=float(oxide_A.max() - oxide_A.min()),
        oxide_nu_pct=nu,
        measured_oxide_A=np.asarray(measured_oxide_A) if measured_oxide_A is not None else None,
        residuals_A=residuals,
    )


def diffusion_uniformity(
    geometry: FurnaceGeometry,
    setpoint: FurnaceSetpoint,
    t_seconds: float,
    dopant: DopantType,
    source_type: SourceType,
    boat_geo: BoatGeometry,
    model: DiffusionModel = DiffusionModel.FAIR,
    C_background: float = 1e14,
    n_slots: Optional[int] = None,
    user_activity: float = 1.0,
) -> UniformityResult:
    """
    Predict sheet resistance and junction depth at every wafer slot.
    """
    positions_mm, temps_C = temperature_profile_boat(geometry, setpoint, n_slots)
    n = len(positions_mm)

    Rsh_arr = np.zeros(n)
    xj_arr = np.zeros(n)

    for i in range(n):
        T = temps_C[i]
        C_s = surface_concentration(T, T, source_type, boat_geo, user_activity)
        result = diffuse(
            T, t_seconds, dopant, C_s, C_background,
            model=model, max_depth_um=15.0, n_points=300,
        )
        Rsh_arr[i] = result.sheet_resistance_ohm_sq
        xj_arr[i] = result.junction_depth_um

    mean_Rsh = float(np.mean(Rsh_arr[np.isfinite(Rsh_arr)]))
    std_Rsh = float(np.std(Rsh_arr[np.isfinite(Rsh_arr)]))
    nu_Rsh = 100.0 * std_Rsh / mean_Rsh if mean_Rsh > 0 else 0.0

    return UniformityResult(
        wafer_positions_mm=positions_mm,
        wafer_temps_C=temps_C,
        boat_Rsh=Rsh_arr,
        boat_xj_um=xj_arr,
        Rsh_mean=mean_Rsh,
        Rsh_std=std_Rsh,
        Rsh_nu_pct=nu_Rsh,
    )


def radial_oxide_uniformity(
    geometry: FurnaceGeometry,
    setpoint: FurnaceSetpoint,
    t_hours: float,
    ox_type: OxidationType,
    wafer_position_mm: float,
    wafer_diameter_mm: float = 100.0,
    n_radial: int = 50,
    orientation: CrystalOrientation = CrystalOrientation.SI_100,
    initial_oxide_A: float = 0.0,
    model: OxidationModel = OxidationModel.DEAL_GROVE,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Estimate radial thickness variation across a single wafer.

    Assumes the main source of radial non-uniformity is the radial temperature
    gradient (edge cooler than center due to thermal radiation losses).
    Empirical edge-cool correction: ΔT_edge ≈ 5–15 °C for a 4" wafer in a
    1200 °C furnace. Model parameterizes this as a parabolic T drop.

    Returns (r_mm, thickness_A).
    """
    T_center = temperature_at_position_func(wafer_position_mm, geometry, setpoint)
    # Radial temperature drop: empirical ΔT ≈ 8 °C at wafer edge (4")
    dT_edge = 8.0  # °C; user can adjust in UI
    r = np.linspace(0, wafer_diameter_mm / 2.0, n_radial)
    # Parabolic: T(r) = T_center - dT_edge * (2r/D)^2
    T_r = T_center - dT_edge * (2.0 * r / wafer_diameter_mm)**2

    thick_A = np.array([
        oxide_thickness(T, t_hours, ox_type, orientation, initial_oxide_A, model).thickness_A
        for T in T_r
    ])
    return r, thick_A


def temperature_at_position_func(z_mm, geometry, setpoint):
    """Thin wrapper to avoid circular import — calls module function."""
    from src.engines.furnace.temperature_profile import temperature_at_position
    return temperature_at_position(z_mm, geometry, setpoint)


def fit_model_to_measurements(
    measured_positions_mm: np.ndarray,
    measured_oxide_A: np.ndarray,
    geometry: FurnaceGeometry,
    setpoint: FurnaceSetpoint,
    t_hours: float,
    ox_type: OxidationType,
    orientation: CrystalOrientation = CrystalOrientation.SI_100,
) -> dict:
    """
    Fit Deal-Grove rate constants to measured thickness vs. position data.

    Adjusts B and B/A (at process temperature) to minimize RMS error
    between model prediction and measured data.
    Returns fitted parameters and goodness of fit.
    """
    from scipy.optimize import minimize
    from src.engines.oxidation.deal_grove import (
        rate_constants, DEAL_GROVE_LIBRARY, DealGroveParams,
        classic_deal_grove, OxidationModel
    )

    positions_mm, temps_C = temperature_profile_boat(geometry, setpoint)
    base = DEAL_GROVE_LIBRARY[(ox_type, orientation)]

    # Scale factors for B_pre and BA_pre (fit at reference temperature)
    def residual(log_scales):
        s_B, s_BA = np.exp(log_scales)
        errs = []
        for pos, meas in zip(measured_positions_mm, measured_oxide_A):
            T = float(np.interp(pos, positions_mm, temps_C))
            adjusted = DealGroveParams(
                B_pre=base.B_pre * s_B, B_Ea=base.B_Ea,
                BA_pre=base.BA_pre * s_BA, BA_Ea=base.BA_Ea,
            )
            pred = classic_deal_grove(T, t_hours, ox_type, orientation, 0.0, adjusted)
            errs.append((pred.thickness_A - meas)**2)
        return float(np.mean(errs))

    result = minimize(residual, [0.0, 0.0], method="Nelder-Mead",
                      options={"xatol": 1e-4, "fatol": 1.0, "maxiter": 2000})
    s_B, s_BA = np.exp(result.x)

    fitted_params = DealGroveParams(
        B_pre=base.B_pre * s_B, B_Ea=base.B_Ea,
        BA_pre=base.BA_pre * s_BA, BA_Ea=base.BA_Ea,
        name="Fitted parameters", reference="Fit to measurement data",
    )

    # Compute predictions with fitted params
    preds = []
    for pos in measured_positions_mm:
        T = float(np.interp(pos, positions_mm, temps_C))
        r = classic_deal_grove(T, t_hours, ox_type, orientation, 0.0, fitted_params)
        preds.append(r.thickness_A)
    preds = np.array(preds)
    residuals = preds - np.asarray(measured_oxide_A)
    rms_A = float(np.sqrt(np.mean(residuals**2)))

    return {
        "fitted_params": fitted_params,
        "B_scale": s_B,
        "BA_scale": s_BA,
        "rms_error_A": rms_A,
        "predictions_A": preds,
        "residuals_A": residuals,
        "success": result.success,
        "message": result.message,
    }
