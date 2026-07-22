"""
Steam generator (bubbler) model for wet oxidation.

Models the water bubbler at ~100 °C, steam partial pressure in the
furnace tube, and condensation risk in the transport line.

Physics
-------
- Antoine equation for water vapor pressure P_sat(T)
- Steam partial pressure at tube inlet: depends on bubbler config
- For a boiler-style bubbler at 100 °C with no carrier N2 through water:
  P_steam ≈ P_atm (pure steam, saturated at 100 °C)
- If N2 is bubbled through water:
  P_steam = P_sat(T_bub) * Q_N2_out / (Q_N2_out + Q_steam)
  where Q_steam follows from evaporation rate

The TCR setup uses a heater-style bubbler at 100 °C with a
short transport line (< 30 cm). Effective P_steam ≈ 1 atm at tube inlet.
"""
from __future__ import annotations

import numpy as np
from dataclasses import dataclass


@dataclass
class BubblerConfig:
    """Configuration for the steam bubbler."""
    water_temp_C: float = 100.0           # Bubbler set temperature (°C)
    transport_length_mm: float = 300.0    # Transport line length (mm)
    transport_temp_C: float = 100.0       # Transport line temperature (°C); if < dew point → condensation
    tube_pressure_atm: float = 1.0        # Tube operating pressure
    n2_flow_slm: float = 0.0             # N2 bubbled through water (0 = boiler style)
    bubbler_style: str = "boiler"         # "boiler" or "bubbler_n2"


# Antoine equation constants for water (T in °C, P in mmHg → convert to atm)
# Valid range: 1–100 °C
_ANTOINE_A = 8.07131
_ANTOINE_B = 1730.63
_ANTOINE_C = 233.426


def sat_vapor_pressure_mmhg(T_celsius: float) -> float:
    """Saturated vapor pressure of water (mmHg) via Antoine equation."""
    return 10.0 ** (_ANTOINE_A - _ANTOINE_B / (T_celsius + _ANTOINE_C))


def sat_vapor_pressure_atm(T_celsius: float) -> float:
    """Saturated vapor pressure of water (atm)."""
    return sat_vapor_pressure_mmhg(T_celsius) / 760.0


def steam_partial_pressure_atm(config: BubblerConfig) -> float:
    """
    Effective steam partial pressure at the furnace tube inlet (atm).

    Boiler style (no N2 through water):
        P_steam = P_sat(T_bubbler)  [≈1 atm at 100 °C]
    Bubbler-N2 style:
        P_steam = P_sat * Q_N2 / (Q_N2 + Q_steam_evap)  -- approximation
    """
    P_sat = sat_vapor_pressure_atm(config.water_temp_C)

    if config.bubbler_style == "boiler" or config.n2_flow_slm == 0.0:
        # Pure steam source; transport line may dilute slightly with dead-volume N2
        # but for short lines at 100 °C the dilution is negligible
        P_steam = min(P_sat, config.tube_pressure_atm)
    else:
        # N2 bubbles through water: mole fraction of steam in exit stream
        # Q_steam (slm) ≈ Q_N2 * P_sat / (P_tube - P_sat)  [saturated exit]
        P_tube = config.tube_pressure_atm
        Q_steam_slm = config.n2_flow_slm * P_sat / max(P_tube - P_sat, 1e-6)
        mole_frac = Q_steam_slm / (Q_steam_slm + config.n2_flow_slm)
        P_steam = mole_frac * P_tube

    return float(np.clip(P_steam, 0.0, config.tube_pressure_atm))


def condensation_risk(config: BubblerConfig) -> dict:
    """
    Check if the transport line is cold enough to cause steam condensation.

    Returns dict with risk flag, dew point, and transport line temperature.
    """
    P_steam = steam_partial_pressure_atm(config)
    # Invert Antoine equation to find dew point for P_steam
    dew_point_C = _ANTOINE_B / (_ANTOINE_A - np.log10(P_steam * 760.0)) - _ANTOINE_C
    risk = config.transport_temp_C < dew_point_C
    return {
        "condensation_risk": risk,
        "dew_point_C": float(dew_point_C),
        "transport_temp_C": config.transport_temp_C,
        "P_steam_atm": P_steam,
        "P_sat_bubbler_atm": sat_vapor_pressure_atm(config.water_temp_C),
    }


def effective_oxidant_concentration(
    P_steam_atm: float,
    T_celsius: float,
) -> float:
    """
    Effective oxidant (H2O) concentration at the Si surface (molecules/cm³).

    C* = H * P_ox  where H is Henry's law constant for H2O in SiO2.
    H_wet = 3.0e16 molecules/(cm³·atm) at 1000 °C (Plummer et al.)
    Temperature dependence is weak and often neglected.
    """
    H_wet = 3.0e16  # molecules cm⁻³ atm⁻¹
    return H_wet * P_steam_atm


def steam_flow_rate_estimate(config: BubblerConfig, power_W: float = 250.0) -> float:
    """
    Estimate the steam mass flow rate from the bubbler heater power.

    Q_steam [g/min] = P_heater [W] / (L_vap [J/g]) * 60
    L_vap(100 °C) = 2257 J/g
    """
    L_vap = 2257.0  # J/g at 100 °C
    flow_g_per_min = power_W / L_vap * 60.0
    flow_slm = flow_g_per_min / 0.804  # steam density at 100 °C, 1 atm ≈ 0.597 g/L → ~0.804 g/L
    return float(flow_slm)


# Default TCR bubbler configuration
TCR_BUBBLER = BubblerConfig(
    water_temp_C=100.0,
    transport_length_mm=300.0,
    transport_temp_C=100.0,     # Line is assumed heated / short enough
    tube_pressure_atm=1.0,
    n2_flow_slm=0.0,
    bubbler_style="boiler",
)
