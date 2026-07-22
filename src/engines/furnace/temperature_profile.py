"""
3-zone horizontal furnace temperature profile model.

Models:
  - 3-zone flat-zone profile with Gaussian end-effect tails
  - External TC reading → gas/wafer temperature correction
  - Zone boundary interpolation
  - Wafer position → local temperature mapping

Geometry convention:
  z = 0      : closed end (gas inlet, back of furnace)
  z = L_tube : open end (loading end)
  Wafer position 0 = first wafer loaded (nearest open end)
  Wafer position N = last wafer (deepest into furnace)

Reference
---------
Sze, VLSI Technology, Chapter on diffusion/oxidation furnaces.
Internal furnace characterization is the most accurate approach;
this model provides a physics-based starting point.
"""
from __future__ import annotations

import numpy as np
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class FurnaceGeometry:
    """Physical dimensions of the furnace tube and boat."""
    tube_length_mm: float = 1200.0      # Total heated tube length (mm)
    tube_id_mm: float = 100.0           # Inner diameter (mm)
    flat_zone_length_mm: float = 400.0  # Flat zone (center) length (mm)
    flat_zone_offset_mm: float = 0.0    # Offset of flat zone from tube center (mm)
    zone1_length_mm: float = 400.0      # Zone 1 length (back, gas inlet side)
    zone2_length_mm: float = 400.0      # Zone 2 length (center, flat zone)
    zone3_length_mm: float = 400.0      # Zone 3 length (front, loading end)

    # Boat parameters
    n_slots: int = 25                   # Total slots in boat
    slot_pitch_mm: float = 6.35         # Slot-to-slot pitch (mm)
    boat_start_mm: float = 350.0        # Position of first slot from gas inlet end (mm)

    # TC positions (from gas inlet, z=0)
    tc1_pos_mm: float = 200.0           # TC for zone 1
    tc2_pos_mm: float = 600.0           # TC for zone 2 (center)
    tc3_pos_mm: float = 1000.0          # TC for zone 3


@dataclass
class FurnaceSetpoint:
    """
    Temperature setpoints and end-effect parameters.

    zone_setpoints_C : [T_zone1, T_zone2, T_zone3] in °C
    end_drop_C       : temperature drop at each tube end relative to zone setpoint (°C)
    end_decay_mm     : characteristic decay length of end effect (mm)
    tc_correction_C  : TC reads wall temp; gas/wafer is slightly cooler (°C)
    """
    zone_setpoints_C: list = field(default_factory=lambda: [1000.0, 1000.0, 1000.0])
    end_drop_inlet_C: float = 40.0     # ΔT at gas-inlet end (back of tube)
    end_drop_load_C: float = 60.0      # ΔT at loading end (front of tube)
    end_decay_mm: float = 80.0         # Exponential decay length for end effects
    tc_to_gas_correction_C: float = 8.0  # Subtract from TC reading to get gas temp


# Preset geometries for known furnaces
FURNACE_PRESETS: dict[str, FurnaceGeometry] = {
    "MRL 906-HT": FurnaceGeometry(
        tube_length_mm=1200, tube_id_mm=100,
        flat_zone_length_mm=400,
        zone1_length_mm=400, zone2_length_mm=400, zone3_length_mm=400,
        n_slots=25, slot_pitch_mm=6.35, boat_start_mm=350,
        tc1_pos_mm=200, tc2_pos_mm=600, tc3_pos_mm=1000,
    ),
    "Lindberg Blue M": FurnaceGeometry(
        tube_length_mm=1100, tube_id_mm=95,
        flat_zone_length_mm=380,
        zone1_length_mm=367, zone2_length_mm=366, zone3_length_mm=367,
        n_slots=25, slot_pitch_mm=6.35, boat_start_mm=320,
        tc1_pos_mm=184, tc2_pos_mm=550, tc3_pos_mm=917,
    ),
    "SH Furnace": FurnaceGeometry(
        tube_length_mm=1000, tube_id_mm=90,
        flat_zone_length_mm=350,
        zone1_length_mm=333, zone2_length_mm=334, zone3_length_mm=333,
        n_slots=20, slot_pitch_mm=6.35, boat_start_mm=300,
        tc1_pos_mm=167, tc2_pos_mm=500, tc3_pos_mm=833,
    ),
    "Custom": FurnaceGeometry(),
}


def temperature_at_position(
    z_mm: float,
    geometry: FurnaceGeometry,
    setpoint: FurnaceSetpoint,
) -> float:
    """
    Compute gas/wafer temperature at axial position z_mm from gas inlet.

    Model:
      1. Linear interpolation between TC positions using zone setpoints
      2. Subtract end-effect tails (Gaussian decay from each end)
      3. Apply TC-to-gas correction
    """
    L = geometry.tube_length_mm
    T1, T2, T3 = setpoint.zone_setpoints_C

    # --- Zone interpolation ---
    z1 = geometry.tc1_pos_mm
    z2 = geometry.tc2_pos_mm
    z3 = geometry.tc3_pos_mm

    if z_mm <= z1:
        T_base = T1
    elif z_mm <= z2:
        frac = (z_mm - z1) / (z2 - z1)
        T_base = T1 + frac * (T2 - T1)
    elif z_mm <= z3:
        frac = (z_mm - z2) / (z3 - z2)
        T_base = T2 + frac * (T3 - T2)
    else:
        T_base = T3

    # --- End-effect subtractions ---
    lam = setpoint.end_decay_mm
    drop_inlet = setpoint.end_drop_inlet_C * np.exp(-z_mm / lam)
    drop_load = setpoint.end_drop_load_C * np.exp(-(L - z_mm) / lam)

    T_tc = T_base - drop_inlet - drop_load

    # --- TC-to-gas correction ---
    T_gas = T_tc - setpoint.tc_to_gas_correction_C
    return T_gas


def wafer_positions_mm(geometry: FurnaceGeometry) -> np.ndarray:
    """Return axial positions (mm from gas inlet) of all wafer slots."""
    return np.array([
        geometry.boat_start_mm + i * geometry.slot_pitch_mm
        for i in range(geometry.n_slots)
    ])


def temperature_profile_boat(
    geometry: FurnaceGeometry,
    setpoint: FurnaceSetpoint,
    n_slots: Optional[int] = None,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Return (wafer_positions_mm, temperatures_C) for all boat slots.
    """
    n = n_slots or geometry.n_slots
    positions = wafer_positions_mm(geometry)[:n]
    temps = np.array([temperature_at_position(z, geometry, setpoint) for z in positions])
    return positions, temps


def temperature_profile_full_tube(
    geometry: FurnaceGeometry,
    setpoint: FurnaceSetpoint,
    n_points: int = 300,
) -> tuple[np.ndarray, np.ndarray]:
    """Return (z_mm, T_C) arrays across the full tube length."""
    z = np.linspace(0, geometry.tube_length_mm, n_points)
    T = np.array([temperature_at_position(zi, geometry, setpoint) for zi in z])
    return z, T


def flat_zone_range(
    geometry: FurnaceGeometry,
    setpoint: FurnaceSetpoint,
    tolerance_C: float = 2.0,
) -> tuple[float, float]:
    """
    Find the axial range (mm) where temperature stays within ±tolerance_C
    of the center zone setpoint.
    """
    z, T = temperature_profile_full_tube(geometry, setpoint, n_points=1000)
    T_target = setpoint.zone_setpoints_C[1] - setpoint.tc_to_gas_correction_C
    mask = np.abs(T - T_target) <= tolerance_C
    if not np.any(mask):
        return (0.0, 0.0)
    idx = np.where(mask)[0]
    return (z[idx[0]], z[idx[-1]])


def uniformity_across_boat(
    geometry: FurnaceGeometry,
    setpoint: FurnaceSetpoint,
    n_slots: Optional[int] = None,
) -> dict:
    """
    Compute temperature uniformity statistics across the loaded boat.

    Returns dict with mean, std, min, max, peak-to-valley (°C),
    and percent non-uniformity relative to center temp.
    """
    _, temps = temperature_profile_boat(geometry, setpoint, n_slots)
    if len(temps) == 0:
        return {}
    T_center = temps[len(temps) // 2]
    pnu = 100.0 * (temps.max() - temps.min()) / (2.0 * T_center) if T_center != 0 else 0.0
    return {
        "mean_C": float(np.mean(temps)),
        "std_C": float(np.std(temps)),
        "min_C": float(temps.min()),
        "max_C": float(temps.max()),
        "ptv_C": float(temps.max() - temps.min()),
        "pnu_pct": float(pnu),
    }


def time_averaged_temperature(
    z_mm: float,
    geometry: FurnaceGeometry,
    setpoint: FurnaceSetpoint,
    ramp_time_min: float,
    hold_time_min: float,
    T_load_C: float = 800.0,
) -> float:
    """
    Compute the time-averaged effective temperature at position z_mm during
    a ramp-then-hold oxidation cycle.

    Assumes linear ramp from T_load to T_process over ramp_time_min,
    then constant hold at T_process for hold_time_min.
    Used for estimating effective Deal-Grove time.
    """
    T_process = temperature_at_position(z_mm, geometry, setpoint)
    # Integrate T(t) over the cycle
    # Ramp: T(t) = T_load + (T_process - T_load) * t / ramp_time
    # Hold: T(t) = T_process
    total_min = ramp_time_min + hold_time_min
    if total_min <= 0:
        return T_process

    T_avg_ramp = (T_load_C + T_process) / 2.0
    T_avg = (T_avg_ramp * ramp_time_min + T_process * hold_time_min) / total_min
    return float(T_avg)
