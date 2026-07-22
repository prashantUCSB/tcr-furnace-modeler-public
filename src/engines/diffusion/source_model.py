"""
Saint-Gobain solid planar diffusion source model.

Sources modeled
---------------
PH-1000N  : Phosphorus nitride (P3N5) wafer, 2" diameter
             Rated 800–1000 °C; emits phosphorus vapor → PSG + Si doping
BN-975    : Boron nitride (BN) wafer, 2" diameter
             Rated 750–950 °C; emits boron vapor → BSG + Si doping
BN-1000   : Higher-purity BN variant

Geometry
--------
Interleaved source-sample configuration in a quartz boat:
  ... [S] [W] [S] [W] [S] [W] ...
  S = source wafer (2" disk, face-forward vertical)
  W = sample wafer (up to 4", face-forward vertical)
  Slot pitch = 6.35 mm (standard)

Both faces of sample receive dopant from adjacent sources.
Dopant flux ~ view factor × source vapor pressure × geometry correction.

Source concentration model
--------------------------
At typical temperatures, the surface concentration C_s achieved is
approximately the solid solubility of the dopant in Si at the wafer temperature.
This is the maximum (solid-solubility limited) surface concentration.
The actual C_s may be lower due to:
  - Source depletion / partial pressure below saturation
  - Mass-transport limitation (low flow rate)
  - Source age / condition

C_s = f_source(T_source) * f_geometry * C_solubility(T_wafer)

where f_source ∈ [0, 1] is the source activity factor and
f_geometry ∈ [0, 1] accounts for edge flux non-uniformity.

Reference
---------
Saint-Gobain Semiconductor Data Sheets (PH-1000N, BN-975/1000).
Tsai & Schimmel, J. Electrochem. Soc. 127, 2005 (1980).
Adams, Diffusion in Semiconductors (1961).
"""
from __future__ import annotations

import numpy as np
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from src.engines.diffusion.diffusion_engine import (
    DopantType, solid_solubility, K_B_EV
)

# -------------------------------------------------------------------
# Source catalog
# -------------------------------------------------------------------
class SourceType(Enum):
    PH_1000N = "Saint-Gobain PH-1000N (Phosphorus)"
    BN_975 = "Saint-Gobain BN-975 (Boron)"
    BN_1000 = "Saint-Gobain BN-1000 (Boron, high-purity)"
    CUSTOM = "Custom Source"


@dataclass
class SourceSpec:
    """Physical properties of a planar diffusion source."""
    name: str
    dopant: DopantType
    diameter_mm: float = 50.8             # 2" = 50.8 mm
    thickness_mm: float = 0.6            # Typical source wafer thickness
    min_temp_C: float = 800.0
    max_temp_C: float = 1000.0
    # Activity Arrhenius: f_source(T) = A_act * exp(-Ea_act / kT)
    # Normalized so f=1 at rated peak temperature
    A_activity: float = 1.0
    Ea_activity: float = 0.0             # eV; 0 → constant activity (at rated T)
    rated_temp_C: float = 950.0          # Temperature at which f_source = 1
    # Phosphorosilicate/Borosilicate glass growth rate coefficient
    glass_rate_A_per_min: float = 5.0    # Å/min at rated temp (rough estimate)
    glass_Ea_eV: float = 1.8             # eV
    reference: str = ""


SOURCE_CATALOG: dict[SourceType, SourceSpec] = {
    SourceType.PH_1000N: SourceSpec(
        name="PH-1000N",
        dopant=DopantType.PHOSPHORUS,
        diameter_mm=50.8,
        min_temp_C=800.0, max_temp_C=1000.0, rated_temp_C=950.0,
        A_activity=1.0, Ea_activity=0.4,
        glass_rate_A_per_min=8.0, glass_Ea_eV=1.8,
        reference="Saint-Gobain PH-1000N datasheet; Tsai & Schimmel 1980"
    ),
    SourceType.BN_975: SourceSpec(
        name="BN-975",
        dopant=DopantType.BORON,
        diameter_mm=50.8,
        min_temp_C=750.0, max_temp_C=950.0, rated_temp_C=900.0,
        A_activity=1.0, Ea_activity=0.6,
        glass_rate_A_per_min=6.0, glass_Ea_eV=2.0,
        reference="Saint-Gobain BN-975 datasheet"
    ),
    SourceType.BN_1000: SourceSpec(
        name="BN-1000",
        dopant=DopantType.BORON,
        diameter_mm=50.8,
        min_temp_C=800.0, max_temp_C=1000.0, rated_temp_C=950.0,
        A_activity=1.0, Ea_activity=0.55,
        glass_rate_A_per_min=7.0, glass_Ea_eV=2.0,
        reference="Saint-Gobain BN-1000 datasheet"
    ),
}


# -------------------------------------------------------------------
# Boat geometry helpers
# -------------------------------------------------------------------
@dataclass
class BoatGeometry:
    """Describes the source-sample arrangement in the diffusion boat."""
    pattern: str = "interleaved"         # "interleaved" | "bracketed" | "custom"
    n_sources: int = 6                   # Total source wafers loaded
    n_samples: int = 6                   # Total sample wafers
    slot_pitch_mm: float = 6.35          # Center-to-center distance
    source_diameter_mm: float = 50.8     # 2"
    sample_diameter_mm: float = 100.0    # 4"
    double_sided: bool = True            # Sources on both faces of each sample?
    orientation: str = "face_forward"    # "face_forward" | "face_to_face" | "back_to_back"


def view_factor_parallel_disks(
    R1_mm: float, R2_mm: float, gap_mm: float
) -> float:
    """
    Radiation view factor F12 between two coaxial parallel disks.
    Used as a proxy for dopant flux fraction reaching the sample.

    Hottel crossed-string formula:
    F12 = 0.5 * (S - sqrt(S² - 4*(r2/r1)²))
    where S = 1 + (1 + R2²) / R1²,  R = radius/gap

    Returns dimensionless factor in [0, 1].
    """
    if gap_mm <= 0:
        return 1.0
    r1 = R1_mm / gap_mm
    r2 = R2_mm / gap_mm
    S = 1.0 + (1.0 + r2**2) / r1**2
    arg = S**2 - 4.0 * (r2 / r1)**2
    if arg < 0:
        return 0.0
    F = 0.5 * (S - np.sqrt(arg))
    return float(np.clip(F, 0.0, 1.0))


def geometry_factor(boat: BoatGeometry) -> float:
    """
    Geometric flux correction: fraction of source emission reaching sample surface.
    For interleaved face-forward: ~view factor between adjacent source-sample.
    """
    gap_mm = boat.slot_pitch_mm
    F = view_factor_parallel_disks(
        boat.source_diameter_mm / 2.0,
        boat.sample_diameter_mm / 2.0,
        gap_mm,
    )
    if boat.double_sided:
        F = min(F * 2.0, 1.0)   # Two sources contribute, but can't exceed 1
    return float(F)


def flux_uniformity_profile(
    boat: BoatGeometry,
    sample_diameter_mm: Optional[float] = None,
    n_radial: int = 50,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Radial flux uniformity across the sample surface.

    Returns (r_mm, flux_normalized) where flux is normalized to center value.
    For 2" source / 4" sample / 6.35 mm gap the edge sees less flux.
    """
    D_s = boat.source_diameter_mm
    D_w = sample_diameter_mm or boat.sample_diameter_mm
    gap = boat.slot_pitch_mm

    r_max = D_w / 2.0
    r_arr = np.linspace(0, r_max, n_radial)
    flux = np.zeros(n_radial)

    for i, r in enumerate(r_arr):
        # Approximate: view factor from a finite disk to a point at radius r
        # Use Nusselt sphere analogy: F ∝ solid angle
        # Exact formula: integrate over source disk area
        # Here we use a fast approximation valid for r << L
        L = gap
        R_s = D_s / 2.0
        # Contribution from source area to point at (r, L)
        # Integrating over source: simplified by cosine law
        theta_max = np.arctan(R_s / L)   # max angle at center
        theta_at_r = np.arctan(R_s / np.sqrt(L**2 + r**2))
        # Flux ∝ solid angle subtended
        flux[i] = np.sin(theta_at_r)**2 / max(np.sin(theta_max)**2, 1e-10)

    # Normalize to center
    if flux[0] > 0:
        flux /= flux[0]
    return r_arr, flux


# -------------------------------------------------------------------
# Source activity and surface concentration
# -------------------------------------------------------------------

def source_activity_factor(
    T_celsius: float,
    spec: SourceSpec,
) -> float:
    """
    Source activity at temperature T relative to rated temperature.
    f = exp(-Ea * (1/T - 1/T_rated) / k)
    Clamped to [0, 1].
    """
    if spec.Ea_activity <= 0:
        return 1.0
    T_K = T_celsius + 273.15
    T_rated_K = spec.rated_temp_C + 273.15
    f = np.exp(-spec.Ea_activity / K_B_EV * (1.0 / T_K - 1.0 / T_rated_K))
    return float(np.clip(f, 0.0, 1.0))


def surface_concentration(
    T_wafer_C: float,
    T_source_C: float,
    source_type: SourceType,
    boat: BoatGeometry,
    user_activity: float = 1.0,
) -> float:
    """
    Effective surface concentration C_s delivered to the wafer (cm⁻³).

    C_s = C_solubility(T_wafer) * f_source(T_source) * f_geometry * user_activity

    Parameters
    ----------
    T_wafer_C    : wafer temperature (°C)
    T_source_C   : source temperature (°C) — often equal to T_wafer in same furnace
    source_type  : which Saint-Gobain source
    boat         : boat geometry describing source-sample arrangement
    user_activity: 0–1 override for source condition (1 = fresh, <1 = depleted)
    """
    spec = SOURCE_CATALOG[source_type]
    C_sol = solid_solubility(T_wafer_C, spec.dopant)
    f_act = source_activity_factor(T_source_C, spec) * user_activity
    f_geo = geometry_factor(boat)
    return float(C_sol * f_act * f_geo)


def glass_thickness_A(
    T_celsius: float,
    t_seconds: float,
    source_type: SourceType,
) -> float:
    """
    Estimate PSG/BSG glass thickness on wafer surface (Å).

    Uses empirical Arrhenius rate: rate = rate_0 * exp(-Ea / kT) [Å/min]
    Thickness grows linearly with time (surface-reaction limited).
    """
    spec = SOURCE_CATALOG.get(source_type)
    if spec is None:
        return 0.0
    T_K = T_celsius + 273.15
    T_rated_K = spec.rated_temp_C + 273.15
    rate_A_per_min = spec.glass_rate_A_per_min * np.exp(
        -spec.glass_Ea_eV / K_B_EV * (1.0 / T_K - 1.0 / T_rated_K)
    )
    t_min = t_seconds / 60.0
    return float(max(rate_A_per_min * t_min, 0.0))


def psg_etch_rate_bhf(P2O5_wt_pct: float = 8.0) -> float:
    """
    PSG etch rate in buffered HF (Å/min) as a function of P2O5 content.
    Rule of thumb: rate ≈ 350 + 55 * P2O5_wt_pct (Å/min) for dilute BHF.
    SiO2 reference etch rate ≈ 100 Å/min in standard BHF.
    """
    return 350.0 + 55.0 * P2O5_wt_pct


def bsg_etch_rate_bhf(B2O3_wt_pct: float = 5.0) -> float:
    """BSG etch rate in BHF (Å/min)."""
    return 500.0 + 80.0 * B2O3_wt_pct


# -------------------------------------------------------------------
# Drive-in oxidation coupling
# -------------------------------------------------------------------
@dataclass
class DriveInSpec:
    """Parameters for the drive-in oxidation step after pre-deposition."""
    T_celsius: float = 1000.0
    t_seconds: float = 3600.0
    oxide_target_A: float = 3000.0      # 300 nm wet oxide as specified
    oxidation_type: str = "wet"          # "wet" or "dry"
    strip_glass_before_drivein: bool = True  # Strip PSG/BSG before drive-in
