"""
Deal-Grove oxidation model and variants.

Implements:
  - Classic Deal-Grove (1965) analytical linear-parabolic model
  - Massoud et al. (1985) thin-oxide correction (<25 nm)
  - Han-Helms poly-Si grain-boundary enhancement
  - Stress-modified model (Kao et al. 1986)
  - Crystal orientation corrections (<100>, <111>, <110>)
  - Doped-silicon corrections (n+/p+ substrate rate enhancement)
  - Mixed atmosphere: linear superposition of steam and dry-O2 rate constants

All thicknesses in Angstroms (Å) for return values unless stated otherwise.
Internal calculations in μm / hr for rate constants matching the literature.

References
----------
[1] Deal & Grove, J. Appl. Phys. 36, 3770 (1965)
[2] Massoud et al., J. Electrochem. Soc. 132, 2685 (1985)
[3] Han & Helms, J. Electrochem. Soc. 135, 1824 (1988)
[4] Kao et al., Appl. Phys. Lett. 48, 786 (1986)  [stress]
[5] Plummer, Deal & Griffin, Silicon VLSI Technology, Table 3-1
[6] Irene & Ghez, J. Electrochem. Soc. 124, 1757 (1977)
"""
from __future__ import annotations

import numpy as np
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Tuple
from scipy.integrate import solve_ivp

# -------------------------------------------------------------------
# Physical constants
# -------------------------------------------------------------------
K_B_EV = 8.617333e-5        # Boltzmann constant (eV/K)
UM_TO_ANGSTROM = 1.0e4       # 1 μm = 10,000 Å
ANGSTROM_TO_UM = 1.0e-4      # 1 Å = 1e-4 μm


# -------------------------------------------------------------------
# Enumerations
# -------------------------------------------------------------------
class OxidationType(Enum):
    DRY   = "Dry O₂"
    WET   = "Wet (Steam)"
    MIXED = "Mixed (Steam + O₂)"


class CrystalOrientation(Enum):
    SI_100 = "<100>"
    SI_111 = "<111>"
    SI_110 = "<110>"


class OxidationModel(Enum):
    DEAL_GROVE  = "Classic Deal-Grove [1]"
    MASSOUD     = "Massoud Thin-Oxide Corrected [2]"
    POLY_SI     = "Han-Helms Poly-Si [3]"
    HATTANGADY  = "Hattangady Stress-Modified [4]"
    DOPED_SI    = "Deal-Grove Doped-Si Enhanced"


# -------------------------------------------------------------------
# Rate-constant data classes
# -------------------------------------------------------------------
@dataclass
class DealGroveParams:
    """
    Arrhenius parameters for Deal-Grove rate constants.

    B       (parabolic, μm²/hr) = B_pre * exp(-B_Ea / kT)
    B/A     (linear,    μm/hr)  = BA_pre * exp(-BA_Ea / kT)
    """
    B_pre: float        # Pre-exponential for parabolic rate (μm²/hr)
    B_Ea: float         # Activation energy for B (eV)
    BA_pre: float       # Pre-exponential for linear rate (μm/hr)
    BA_Ea: float        # Activation energy for B/A (eV)
    name: str = ""
    reference: str = ""


@dataclass
class MassoudParams:
    """Extra terms for Massoud thin-oxide correction: C_i * exp(-x / L_i) in μm/hr."""
    C1: float
    L1: float   # μm
    C2: float
    L2: float   # μm


@dataclass
class OxidationResult:
    """Container for a single oxidation calculation result."""
    thickness_A: float              # Final oxide thickness (Å)
    thickness_nm: float             # Final oxide thickness (nm)
    B: float                        # Parabolic rate constant (μm²/hr)
    BA: float                       # Linear rate constant (μm/hr)
    A: float                        # A = B/(B/A) (μm)
    tau: float                      # Time offset for initial oxide (hr)
    model: OxidationModel = OxidationModel.DEAL_GROVE
    time_points_hr: Optional[np.ndarray] = field(default=None, repr=False)
    thickness_profile_A: Optional[np.ndarray] = field(default=None, repr=False)


# -------------------------------------------------------------------
# Built-in rate-constant library
# -------------------------------------------------------------------
# Orientation enhancement factors on the linear rate constant B/A.
# Only B/A depends on orientation (surface reaction limited); B does not.
ORIENTATION_FACTOR = {
    CrystalOrientation.SI_100: 1.00,
    CrystalOrientation.SI_111: 1.68,   # Grove (1967) [Ref 2]
    CrystalOrientation.SI_110: 1.45,   # Deal (1978) [Ref 3]
}

# Base parameters for <100> Si from Plummer et al. [5] Table 3-1
_BASE_PARAMS: dict[tuple, DealGroveParams] = {
    (OxidationType.DRY, CrystalOrientation.SI_100): DealGroveParams(
        B_pre=7.72e2,   B_Ea=1.23,
        BA_pre=6.23e6,  BA_Ea=2.00,
        name="Dry O₂ / <100> Si",
        reference="Plummer et al. SVLSI Table 3-1"
    ),
    (OxidationType.WET, CrystalOrientation.SI_100): DealGroveParams(
        B_pre=3.86e2,   B_Ea=0.78,
        BA_pre=1.63e8,  BA_Ea=2.05,
        name="Wet (steam) / <100> Si",
        reference="Plummer et al. SVLSI Table 3-1"
    ),
}

# Auto-generate <111> and <110> entries by scaling BA_pre
def _build_param_library() -> dict:
    lib: dict[tuple, DealGroveParams] = {}
    for (ox, _), p in _BASE_PARAMS.items():
        for ori in CrystalOrientation:
            f = ORIENTATION_FACTOR[ori]
            lib[(ox, ori)] = DealGroveParams(
                B_pre=p.B_pre, B_Ea=p.B_Ea,
                BA_pre=p.BA_pre * f, BA_Ea=p.BA_Ea,
                name=f"{p.name.split('/')[0]}/ {ori.value} Si",
                reference=p.reference
            )
    return lib


DEAL_GROVE_LIBRARY: dict[tuple, DealGroveParams] = _build_param_library()

# Massoud correction parameters from [2]
MASSOUD_LIBRARY: dict[OxidationType, MassoudParams] = {
    OxidationType.DRY: MassoudParams(
        C1=0.268,   L1=7.0e-3,    # μm/hr, μm
        C2=0.030,   L2=35.0e-3,
    ),
    OxidationType.WET: MassoudParams(
        C1=0.720,   L1=10.0e-3,
        C2=0.090,   L2=50.0e-3,
    ),
}

# Doped-Si enhancement factors for B/A (linear rate) at heavy doping
# Source: Irene & Ghez [6]; active for substrate doping > ~1e18 cm⁻³
DOPED_SI_ENHANCEMENT = {
    "n+": 1.35,   # n+ substrate (phosphorus/arsenic)
    "p+": 1.15,   # p+ substrate (boron)
}


# -------------------------------------------------------------------
# Core calculation functions
# -------------------------------------------------------------------

def rate_constants(
    T_celsius: float,
    ox_type: OxidationType,
    orientation: CrystalOrientation,
    params: Optional[DealGroveParams] = None,
    doped_enhancement: float = 1.0,
    steam_fraction: float = 0.0,
) -> Tuple[float, float]:
    """
    Return (B [μm²/hr], B/A [μm/hr]) at temperature T_celsius.

    For OxidationType.MIXED, B and B/A are the mole-fraction-weighted
    linear superposition of wet and dry values [Deal & Grove 1965, §IIA]:
        B_eff   = x_s * B_wet   + (1-x_s) * B_dry
        BA_eff  = x_s * BA_wet  + (1-x_s) * BA_dry
    where x_s = steam_fraction (0 = pure O₂, 1 = pure steam).

    Parameters
    ----------
    steam_fraction : mole fraction of steam in the oxidant mixture (0–1).
                     Only used when ox_type == MIXED.
    doped_enhancement : factor applied to B/A for heavily doped substrates
    """
    T_K = T_celsius + 273.15

    if ox_type == OxidationType.MIXED:
        if params is not None:
            # Calibration override: synthetic params encode the already-scaled values
            # with B_Ea=0 (flat Arrhenius), so the pre-exponential IS the rate constant.
            B  = params.B_pre  * np.exp(-params.B_Ea  / (K_B_EV * T_K))
            BA = params.BA_pre * np.exp(-params.BA_Ea / (K_B_EV * T_K)) * doped_enhancement
            return B, BA
        p_wet = DEAL_GROVE_LIBRARY[(OxidationType.WET, orientation)]
        p_dry = DEAL_GROVE_LIBRARY[(OxidationType.DRY, orientation)]
        B_wet  = p_wet.B_pre  * np.exp(-p_wet.B_Ea  / (K_B_EV * T_K))
        B_dry  = p_dry.B_pre  * np.exp(-p_dry.B_Ea  / (K_B_EV * T_K))
        BA_wet = p_wet.BA_pre * np.exp(-p_wet.BA_Ea / (K_B_EV * T_K))
        BA_dry = p_dry.BA_pre * np.exp(-p_dry.BA_Ea / (K_B_EV * T_K))
        x_s = float(np.clip(steam_fraction, 0.0, 1.0))
        B  = x_s * B_wet  + (1.0 - x_s) * B_dry
        BA = (x_s * BA_wet + (1.0 - x_s) * BA_dry) * doped_enhancement
        return B, BA

    if params is None:
        params = DEAL_GROVE_LIBRARY[(ox_type, orientation)]
    B  = params.B_pre  * np.exp(-params.B_Ea  / (K_B_EV * T_K))
    BA = params.BA_pre * np.exp(-params.BA_Ea / (K_B_EV * T_K)) * doped_enhancement
    return B, BA


def _classic_dg_scalar(
    T_celsius: float,
    t_hours: float,
    ox_type: OxidationType,
    orientation: CrystalOrientation,
    initial_oxide_A: float,
    params: Optional[DealGroveParams],
    doped_enhancement: float,
    steam_fraction: float = 0.0,
) -> Tuple[float, float, float, float, float]:
    """
    Analytical Deal-Grove solution for a single (T, t) point.

    Returns (thickness_A, B, BA, A, tau).
    """
    B, BA = rate_constants(T_celsius, ox_type, orientation, params,
                           doped_enhancement, steam_fraction)
    A = B / BA                              # μm
    x_i = initial_oxide_A * ANGSTROM_TO_UM # μm

    tau = (x_i**2 + A * x_i) / B          # hr

    discriminant = (A / 2.0)**2 + B * (max(t_hours, 0.0) + tau)
    x_um = max(-A / 2.0 + np.sqrt(max(discriminant, 0.0)), 0.0)
    return x_um * UM_TO_ANGSTROM, B, BA, A, tau


def classic_deal_grove(
    T_celsius: float,
    t_hours: float,
    ox_type: OxidationType,
    orientation: CrystalOrientation = CrystalOrientation.SI_100,
    initial_oxide_A: float = 0.0,
    params: Optional[DealGroveParams] = None,
    doped_enhancement: float = 1.0,
    time_profile: bool = False,
    n_time_points: int = 200,
    steam_fraction: float = 0.0,
) -> OxidationResult:
    """Classic Deal-Grove analytical model."""
    thick_A, B, BA, A, tau = _classic_dg_scalar(
        T_celsius, t_hours, ox_type, orientation,
        initial_oxide_A, params, doped_enhancement, steam_fraction
    )
    t_arr = thick_arr = None
    if time_profile and t_hours > 0:
        t_arr = np.linspace(0, t_hours, n_time_points)
        thick_arr = np.array([
            _classic_dg_scalar(T_celsius, t, ox_type, orientation,
                               initial_oxide_A, params, doped_enhancement,
                               steam_fraction)[0]
            for t in t_arr
        ])

    return OxidationResult(
        thickness_A=thick_A,
        thickness_nm=thick_A / 10.0,
        B=B, BA=BA, A=A, tau=tau,
        model=OxidationModel.DEAL_GROVE,
        time_points_hr=t_arr,
        thickness_profile_A=thick_arr,
    )


def massoud_deal_grove(
    T_celsius: float,
    t_hours: float,
    ox_type: OxidationType,
    orientation: CrystalOrientation = CrystalOrientation.SI_100,
    initial_oxide_A: float = 0.0,
    params: Optional[DealGroveParams] = None,
    massoud_params: Optional[MassoudParams] = None,
    doped_enhancement: float = 1.0,
    time_profile: bool = False,
    n_time_points: int = 200,
    steam_fraction: float = 0.0,
) -> OxidationResult:
    """
    Massoud modified Deal-Grove for thin oxides (< ~25 nm).

    dx/dt = B/(2x + A) + C1*exp(-x/L1) + C2*exp(-x/L2)

    For MIXED atmosphere, Massoud correction terms are also interpolated.
    """
    B, BA = rate_constants(T_celsius, ox_type, orientation, params,
                           doped_enhancement, steam_fraction)
    A = B / BA

    # Massoud correction params — interpolate for MIXED
    if massoud_params is not None:
        mp = massoud_params
    elif ox_type == OxidationType.MIXED:
        mw = MASSOUD_LIBRARY[OxidationType.WET]
        md = MASSOUD_LIBRARY[OxidationType.DRY]
        x_s = float(np.clip(steam_fraction, 0.0, 1.0))
        mp = MassoudParams(
            C1=x_s * mw.C1 + (1 - x_s) * md.C1,
            L1=x_s * mw.L1 + (1 - x_s) * md.L1,
            C2=x_s * mw.C2 + (1 - x_s) * md.C2,
            L2=x_s * mw.L2 + (1 - x_s) * md.L2,
        )
    else:
        mp = MASSOUD_LIBRARY.get(ox_type, MASSOUD_LIBRARY[OxidationType.DRY])

    x_i_um = initial_oxide_A * ANGSTROM_TO_UM

    def _dxdt(_t: float, x: list) -> list:
        xv = max(x[0], 0.0)
        dg = B / (2.0 * xv + A)
        correction = (mp.C1 * np.exp(-xv / mp.L1) +
                      mp.C2 * np.exp(-xv / mp.L2))
        return [dg + correction]

    if t_hours <= 0.0:
        _, _B, _BA, _A, _tau = _classic_dg_scalar(
            T_celsius, 0, ox_type, orientation, initial_oxide_A,
            params, doped_enhancement, steam_fraction)
        return OxidationResult(
            thickness_A=initial_oxide_A, thickness_nm=initial_oxide_A / 10.0,
            B=_B, BA=_BA, A=_A, tau=_tau, model=OxidationModel.MASSOUD,
        )

    t_eval = np.linspace(0, t_hours, n_time_points) if time_profile else None
    sol = solve_ivp(
        _dxdt, [0.0, t_hours], [x_i_um],
        method="RK45", rtol=1e-7, atol=1e-10, t_eval=t_eval,
    )
    x_final_um = max(sol.y[0, -1], 0.0)

    _, _, _, A_eff, tau_eff = _classic_dg_scalar(
        T_celsius, t_hours, ox_type, orientation, initial_oxide_A,
        params, doped_enhancement, steam_fraction)

    t_arr = thick_arr = None
    if time_profile:
        t_arr = sol.t
        thick_arr = sol.y[0] * UM_TO_ANGSTROM

    return OxidationResult(
        thickness_A=x_final_um * UM_TO_ANGSTROM,
        thickness_nm=x_final_um * 1e3,
        B=B, BA=BA, A=A_eff, tau=tau_eff,
        model=OxidationModel.MASSOUD,
        time_points_hr=t_arr,
        thickness_profile_A=thick_arr,
    )


def poly_si_oxidation(
    T_celsius: float,
    t_hours: float,
    ox_type: OxidationType,
    grain_size_nm: float = 50.0,
    initial_oxide_A: float = 0.0,
    params: Optional[DealGroveParams] = None,
    doped_enhancement: float = 1.0,
    time_profile: bool = False,
    steam_fraction: float = 0.0,
) -> OxidationResult:
    """Han-Helms model for poly-Si oxidation."""
    k_gb_nm = 7.0
    d_gb_nm = 0.5
    enhancement = 1.0 + k_gb_nm / max(grain_size_nm, 1.0)
    f_gb = min(d_gb_nm / max(grain_size_nm, 1.0), 0.5)
    effective_enhancement = doped_enhancement * (f_gb * enhancement + (1.0 - f_gb))

    result = classic_deal_grove(
        T_celsius, t_hours, ox_type,
        CrystalOrientation.SI_100,
        initial_oxide_A, params, effective_enhancement, time_profile,
        steam_fraction=steam_fraction,
    )
    result.model = OxidationModel.POLY_SI
    return result


def hattangady_oxidation(
    T_celsius: float,
    t_hours: float,
    ox_type: OxidationType,
    orientation: CrystalOrientation = CrystalOrientation.SI_100,
    initial_oxide_A: float = 0.0,
    params: Optional[DealGroveParams] = None,
    doped_enhancement: float = 1.0,
    time_profile: bool = False,
    steam_fraction: float = 0.0,
) -> OxidationResult:
    """Stress-modified Deal-Grove (Kao et al. / Hattangady)."""
    result = classic_deal_grove(
        T_celsius, t_hours, ox_type, orientation,
        initial_oxide_A, params, doped_enhancement, time_profile,
        steam_fraction=steam_fraction,
    )

    E_ox_GPa = 66.0
    sigma_MPa = 300.0
    L_c_nm = 10.0
    x_nm = result.thickness_A / 10.0
    stress_factor = 1.0 / (1.0 + (sigma_MPa / (E_ox_GPa * 1e3)) * (x_nm / L_c_nm))
    corrected_A = result.thickness_A * stress_factor

    result.thickness_A = max(corrected_A, initial_oxide_A)
    result.thickness_nm = result.thickness_A / 10.0
    result.model = OxidationModel.HATTANGADY
    if result.thickness_profile_A is not None:
        result.thickness_profile_A *= stress_factor
    return result


# -------------------------------------------------------------------
# Master dispatcher
# -------------------------------------------------------------------

def oxide_thickness(
    T_celsius: float,
    t_hours: float,
    ox_type: OxidationType,
    orientation: CrystalOrientation = CrystalOrientation.SI_100,
    initial_oxide_A: float = 0.0,
    model: OxidationModel = OxidationModel.DEAL_GROVE,
    params: Optional[DealGroveParams] = None,
    doped_enhancement: float = 1.0,
    poly_grain_size_nm: float = 50.0,
    time_profile: bool = False,
    n_time_points: int = 200,
    steam_fraction: float = 0.0,
) -> OxidationResult:
    """
    Master function: compute oxide thickness for the selected model.

    Parameters
    ----------
    steam_fraction : for OxidationType.MIXED — mole fraction of steam (0–1).
                     0 = pure O₂ (dry), 1 = pure steam (wet).
                     B and B/A are linearly interpolated between wet and dry values.
    """
    kw = dict(steam_fraction=steam_fraction)

    if model in (OxidationModel.DEAL_GROVE, OxidationModel.DOPED_SI):
        return classic_deal_grove(
            T_celsius, t_hours, ox_type, orientation,
            initial_oxide_A, params, doped_enhancement, time_profile, n_time_points,
            **kw,
        )
    elif model == OxidationModel.MASSOUD:
        return massoud_deal_grove(
            T_celsius, t_hours, ox_type, orientation,
            initial_oxide_A, params, None, doped_enhancement, time_profile, n_time_points,
            **kw,
        )
    elif model == OxidationModel.POLY_SI:
        return poly_si_oxidation(
            T_celsius, t_hours, ox_type, poly_grain_size_nm,
            initial_oxide_A, params, doped_enhancement, time_profile,
            **kw,
        )
    elif model == OxidationModel.HATTANGADY:
        return hattangady_oxidation(
            T_celsius, t_hours, ox_type, orientation,
            initial_oxide_A, params, doped_enhancement, time_profile,
            **kw,
        )
    else:
        raise ValueError(f"Unknown oxidation model: {model}")


def oxide_boat_profile(
    T_profile_celsius: np.ndarray,
    t_hours: float,
    ox_type: OxidationType,
    orientation: CrystalOrientation = CrystalOrientation.SI_100,
    initial_oxide_A: float = 0.0,
    model: OxidationModel = OxidationModel.DEAL_GROVE,
    params: Optional[DealGroveParams] = None,
    steam_fraction: float = 0.0,
) -> np.ndarray:
    """Compute oxide thickness at each axial position in the boat."""
    return np.array([
        oxide_thickness(T, t_hours, ox_type, orientation,
                        initial_oxide_A, model, params,
                        steam_fraction=steam_fraction).thickness_A
        for T in T_profile_celsius
    ])


def process_window_row(
    t_hours: float,
    T_arr: np.ndarray,
    ox_type: OxidationType,
    orientation: CrystalOrientation,
    initial_oxide_A: float,
    steam_fraction: float = 0.0,
) -> np.ndarray:
    """
    Compute one row of a process-window (T × t) thickness grid: thickness at a
    fixed time across a row of temperatures.

    This is a module-level function (not a closure/lambda) specifically so it
    can be pickled and dispatched to a worker process by ProcessPoolExecutor —
    the N×N grid in the Experiment Designer is N independent calls per row, and
    classic_deal_grove() is pure analytic Python/NumPy that does not release
    the GIL, so only process-based (not thread-based) parallelism gives real
    multi-core speedup here.
    """
    return np.array([
        oxide_thickness(T, t_hours, ox_type, orientation, initial_oxide_A,
                        steam_fraction=steam_fraction).thickness_A
        for T in T_arr
    ])


def auto_select_model(initial_oxide_A: float, target_thickness_A: float) -> OxidationModel:
    """
    Suggest the appropriate model based on oxide thickness range.
    < 250 Å  → Massoud (thin oxide regime)
    ≥ 250 Å  → Classic Deal-Grove
    """
    from src.config import THIN_OXIDE_THRESHOLD_A
    if max(initial_oxide_A, target_thickness_A) < THIN_OXIDE_THRESHOLD_A:
        return OxidationModel.MASSOUD
    return OxidationModel.DEAL_GROVE
