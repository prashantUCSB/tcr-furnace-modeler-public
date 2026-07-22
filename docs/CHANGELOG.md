# Changelog — TCR Furnace Modeler

All notable changes to this project will be documented in this file.
Format: [Version] — YYYY-MM-DD

---

## [1.5.0] — 2026-06-30

### Bug Fixes — Diffusion Engine (correctness)
- **Junction depth wrong for every model except Constant-D (erfc):** `concentration_dependent_profile()`
  (the PDE path used by Fair, Tsai, and OED-Coupled) seeded the diffusing dopant's
  concentration array at `C_background` everywhere instead of `0`. Physically the profile
  should decay to 0 far from the surface and cross `C_background` cleanly at the junction;
  instead it approached `C_background` asymptotically from above and could never actually
  cross it, so `junction_depth_cm()`'s crossing search was effectively undefined —
  results swung wildly and non-convergently with PDE step count (verified: one case moved
  from 0.16 µm → 5 µm → 1.65 µm purely from changing step count). Only the analytic erfc
  path (Constant-D pre-dep) was unaffected. Fixed by seeding the far-field state at 0; all
  models now converge cleanly and consistently with the analytic solution.
- **Downstream effect — Sheet resistance:** `sheet_resistance()` integrates the same
  concentration profile up to the (now-correct) junction depth, so Rsh values for
  Fair/Tsai/OED are corrected as a consequence.

### UI Fixes — Furnace Setup panel
- **Temperature input boxes truncated values** (e.g. "1000.0 °C" didn't fit): zone
  temperatures, end-effect drops, TC correction, load/unload temps, tube length/ID, and
  boat-start now display at whole-degree / whole-mm precision, matching real instrument
  precision. `slot_pitch` now shows 2 decimals so 6.35 mm (1/4" pitch) no longer rounds
  to 6.4 mm.
- **Misaligned input fields:** added a global `min-width: 100px` to all spin boxes
  (`theme.py`) as a floor against future truncation, and set right-aligned labels +
  `AllNonFixedFieldsGrow` field growth on every `QFormLayout` in the panel so value
  fields line up consistently within each group box.

### UI Fixes — Diffusion panel, Lateral Diffusion Cross-Section
- **Overlapping subplot titles:** the "As-processed" and "After HF strip" per-axes
  titles were long enough to overflow into each other near the top of the figure.
  Shared dopant/model/window info is now a single `suptitle`; each panel's own title is
  short enough to never overflow its column.
- **`$x_l$` label overlapping the oxide-thickness text:** the lateral-spread arrow label
  sat right under the "Drive-in {Å}" / "SiO₂ {Å}" text block. Pushed further into the
  silicon region and given an opaque background box (matching the pattern already used
  by the window-width annotation).
- **`$x_j$` label clipped behind the colorbar:** moved further from the right edge so
  the full string renders; also boxed for legibility over the doping-concentration
  gradient.
- **Colorbar exponent labels clipped to just "10"** (illegible — couldn't tell what
  power of ten): widened the colorbar columns in the `GridSpec`. The two panels share
  an identical color scale, so the inner (space-constrained) colorbar now shows only the
  gradient and the outer one carries the (now fully legible) numeric labels — removes
  redundant clutter as well.

### UI Fixes — Oxidation panel, Boat Uniformity cartoon
- **Headline PtV/NU% looked unrealistically tight:** these stats only ever reflected the
  deterministic temperature-gradient term, while the TC-calibration-uncertainty band
  (±3 °C default) was shown only as small per-slot error bars, never rolled into the
  summary number. The title now also reports `Total incl. TC: ±X Å`, the realistic
  worst-case combined spread an operator would actually see.
- Investigated whether gas-phase oxidant depletion was unrealistically excluded from the
  boat-uniformity calc; confirmed against PROMPT_ENGINEERING.md §7.3 that this was an
  intentional decision (mass-balance analysis at real MRL-906HT flow rates puts
  cumulative depletion at ≈0.03%, negligible next to the temperature term) rather than an
  oversight, so left as documented.

---

## [1.4.0] — 2026-06-18

### New — Calibration Fitting UI (Oxidation panel → Calibration tab)
- **Measurement table:** enter (T, time, atmosphere, measured thickness, weight) rows
  manually or load from a Filmetrics FILMeasure CSV export.  Multiple CSV rows
  (e.g. a mapping scan) are each added as a separate data point.
- **CSV auto-detection:** "Thickness (A)" / "Thickness (nm)" column headers parsed
  automatically; bare-number files with values ≤ 500 assumed nm and converted.
  A metadata dialog prompts for T, time, and atmosphere after CSV load.
- **scipy.optimize fit:** minimises weighted sum-of-squares between measured and
  predicted thicknesses by fitting two scale factors — f_B (scales B pre-exponential)
  and f_BA (scales B/A pre-exponential) — while keeping literature activation energies
  fixed.  Nelder-Mead optimisation in log-space guarantees positive-definite outputs.
- **Fit-quality scatter plot:** measured vs. predicted with 1:1 line, ±RMS band, and
  per-atmosphere colour coding.  Draggable legend.
- **Apply to session:** "Apply Calibration" button sends scale factors to the Oxidation
  panel via `calibration_applied` signal.  A `[CAL ×f_B/f_BA]` badge appears in the
  thickness result label.  "Revert to Literature Values" clears calibration instantly.
- **Save / Load calibration JSON:** persist fitted f_B, f_BA, orientation, model, RMS,
  and n-points to a JSON file for future sessions.
- **Calibration applied to all downstream calculations:**
  - Multi-step `oxide_thickness()` calls pass `params=` with pre-scaled pre-exponentials.
  - Boat uniformity scan applies the same scale factors at every slot temperature.
  - MIXED atmosphere handled correctly: f_B and f_BA applied separately to wet and dry
    library constants before interpolation; result re-encoded as flat-Arrhenius params.

### New — Sensitivity Tornado Chart (Oxidation panel → Sensitivity tab)
- Horizontal tornado bar chart showing dOx for ±20% B, ±20% B/A, ±5 °C, ±20% P_H₂O
  (wet/mixed steps only) perturbations applied to each recipe step independently.
- Bars sorted by total span (most influential at top).  Green = increase, red = decrease.
- Annotations show absolute change in Å at each bar tip.

### Bug Fixes
- **Recipe save crash (`OxidationType` not JSON serializable):** `recipe_manager.py`
  `save_recipe()` now passes `default=_json_default` to `json.dump()`; handles any
  Python enum, NumPy scalar, and NumPy array.
- **Wet atmosphere P_H₂O input:** `_StepRow` now shows the P_H₂O spinner for both
  "Wet (Steam)" and "Mixed (Steam + O₂)" atmosphere types.  Default steam fraction for
  pure wet steps is 100% (was 0%, which silently modelled dry O₂).
- **Legacy recipe load:** wet steps loaded from pre-v1.4 recipes with steam_frac=0 are
  corrected to steam_frac=1.0 automatically.
- **MIXED atmosphere ignoring `params` override:** `deal_grove.rate_constants()` now
  returns the calibration-scaled values immediately when `params is not None`, instead of
  re-fetching uncalibrated library constants.

---

## [1.3.0] — 2026-06-17

### Graph Quality
- IEEE publication-quality graphs: Computer Modern fonts via matplotlib mathtext
  (`mathtext.fontset = "cm"`, `font.family = "serif"`) — no external LaTeX binary needed.
  All axis labels, titles, and legend entries use `$...$` mathtext throughout every panel.
- All legends draggable on every graph (`.set_draggable(True)`); twinx graphs (Rsh vs.
  time) fixed with `ax.set_zorder()` so pick events reach the primary axis.

### UX / Accessibility
- All three panels fully resizable: `setMinimumWidth(260)` replaces former
  `setMaximumWidth` constraints; splitter defaults set via `setSizes()`.
- Boat uniformity graph title merged into a two-line `set_title()` — eliminates
  overlap with the figure text that occurred at small panel widths.
- Dimension spinboxes (wafer diameter, piece width/length) now show 1 decimal place.
- Ramp and cool rate spinboxes widened to 0.1–100 °C/min (was 0.5–30).
- Gas flow profile: `fig.clf()` replaces `ax.clear()` — eliminates stale twinx axis
  accumulation that caused blurred/doubled tick labels on repeated recalculation.
- xj vs. drive-in time axis now tight-ranged to actual data span so growth trends
  are visible even when junction deepens by only 10–20%.

### Physics Fixes
- **Piece profile — length direction:** temperature variation along the tube axis now
  interpolated from the real furnace temperature profile (T(z)), not the same
  parabolic edge-cooling model as the width direction. Width = edge cooling; length = furnace gradient.
- **Wafer 2D heatmap — along-tube axis:** same fix; furnace profile interpolated at
  each pixel row rather than applying edge cooling symmetrically.
- **Field oxide growth during drive-in:** computed correctly using Deal-Grove with
  `initial_oxide_A = field_ox_A_init`. Growth in the parabolic regime on thick
  existing oxide is much slower than bare-Si growth — not a linear sum.
- **Drive-in oxide for dry O₂:** `di_oxide_A` now computed for "Dry O₂" drive-in
  (was always zero before).
- **OED rate:** unchanged — correctly uses bare-Si wet oxidation to set interstitial
  injection rate for diffuse().

### Lateral Diffusion Cross-Section (New)
- Two side-by-side panels: **As-processed** (field oxide mask + drive-in oxide in
  window) and **After HF strip** (bare Si surface in window; field oxide intact).
- **Field oxide spinner** (Å) added to Lateral Diffusion group; user sets the
  pre-existing mask thickness.
- Field oxide label shows post-drive-in thickness as `SiO₂ / XXXX Å / (init+growth)`
  when Deal-Grove growth on the field oxide is non-negligible.
- **Drive-in oxide** in window shown as a distinct lighter-blue layer above Si surface.
  `mask_h` ensures drive-in oxide takes ≥ 20% of the oxide-region height for visibility.
- Field oxide blocks drawn to actual physical height (not plot scale height), so both
  layers display at correct relative thicknesses.
- Window width arrow: text centered on arrow with opaque dark background — no overlap.

### Bug Fixes
- `NameError: x_max` — `x_max` was referenced before assignment in
  `_plot_concentration` whenever a drive-in was present. Caused silent crash (exception
  swallowed by Qt signal dispatcher). Fixed by computing `x_max` before the
  `if drivein is not None:` block.

---

## [1.0.0] — 2026-06-13

### Added — Oxidation Engine
- Classic Deal-Grove (1965) analytical model with full Arrhenius temperature dependence
- Massoud et al. (1985) thin-oxide correction for x < 25 nm (numerical ODE integration)
- Han-Helms poly-Si grain-boundary enhancement model
- Hattangady stress-modified Deal-Grove (compressive stress correction)
- Crystal orientation corrections: <100>, <111>, <110> (B/A multipliers)
- Doped-silicon linear rate enhancement for n+ and p+ substrates
- Pre-existing oxide support (τ offset for HF-dipped or partially oxidized wafers)
- Oxide growth time-profile generation (thickness vs. time curve)
- `auto_select_model()` helper — recommends Massoud for thin oxides, Deal-Grove otherwise
- Boat uniformity scan: oxide thickness at every wafer slot accounting for T gradient
- Radial uniformity estimate across single wafer (parabolic T drop model)
- Oxidant depletion correction via plug-flow concentration profile

### Added — Diffusion Engine
- Constant-D erfc analytical solution (rapid preview mode)
- Fair (1975) concentration-dependent D for P, As, Sb: D = D_i + D(−)·(n/nᵢ) + D(2−)·(n/nᵢ)²
- Tsai (1978) modified model for high-[B] boron diffusion
- OED (Oxidation-Enhanced Diffusion) coupling factor (Fahey 1989)
- Masetti concentration-dependent mobility for accurate sheet resistance calculation
- Junction depth detection (erfc crossing of background doping)
- Lateral diffusion estimate (0.78× vertical, configurable)
- Misiakos & Tsamakis intrinsic carrier concentration model
- Solid solubility model for P, B, As, Sb (empirical fits to Trumbore/SIMS data)
- Method-of-lines PDE solver with BDF integrator for stiff concentration-dependent diffusion
- Sequential process support: pre-dep profile used as initial condition for drive-in

### Added — Saint-Gobain Source Model
- PH-1000N phosphorus source: activity vs. temperature, PSG growth rate
- BN-975 and BN-1000 boron sources: activity vs. temperature, BSG growth rate
- Hottel view factor calculation for parallel coaxial disks (source-to-sample flux)
- Radial flux uniformity profile across sample wafer
- Interleaved source-sample boat geometry with double-sided doping option
- PSG etch rate model in buffered HF (vs. P₂O₅ content)
- BSG etch rate model in buffered HF (vs. B₂O₃ content)
- Surface concentration C_s = C_solubility × f_activity × f_geometry

### Added — Furnace Models
- 3-zone horizontal tube furnace temperature model
- Gaussian end-effect tails with configurable drop and decay length
- TC-to-gas correction (wall thermocouple reads 8°C above gas temperature)
- Presets: MRL 906-HT, Lindberg Blue M, SH Furnace
- Flat zone detection (±2 °C tolerance)
- Boat uniformity statistics (mean, σ, PtV, %NU)
- Antoine equation bubbler steam model (100°C → ~1 atm P_steam)
- Condensation risk checker for transport line
- Plug flow and axial dispersion gas flow models
- Péclet number calculation with model recommendation
- Oxidant depletion along tube axis

### Added — Thermal Cycle Simulation
- Full thermal cycle time-stepper: load → ramp → hold → cool
- RK45 integration of oxidation ODE over variable-temperature profile
- Explicit Euler diffusion stepper with CFL sub-stepping
- Ramp contribution percentage reporting (how much oxide grows during heat-up)
- Thermal shock assessment (slip dislocation risk, slip zone 550–750 °C)
- Recommendations for safe ramp/cool rates for 4" wafers and Si pieces

### Added — PyQt6 Application
- Dark theme consistent with Keithley IV Suite aesthetic (COLORS dict + QSS)
- Main window with File / Tools / Help menus
- Tab-based navigation: Furnace Setup | Oxidation | Diffusion
- Furnace Setup panel: all geometry, zone temps, gas flows, thermal schedule
- Oxidation panel: process params, model selection, thickness-vs-time, boat uniformity, radial maps
- Diffusion panel: source params, predep + drive-in, concentration profile, cross-section schematic
- Recipe save/load (JSON) with versioning
- User Guide and Physics Reference accessible via Help menu
- Status bar with real-time result summaries
- Matplotlib-in-PyQt6 plots with dark backgrounds

### Added — Documentation
- `PROMPT_ENGINEERING.md` — physics model equations, parameters, references, limitations
- `CHANGELOG.md` — version history
- `USER_GUIDE.md` — step-by-step operating instructions for students and staff

### Physics Notes (v1.0.0)
- Deal-Grove rate constants from Plummer et al. (SVLSI Technology, 2nd ed.) — not yet calibrated to TCR furnaces
- Diffusivity parameters from Fahey et al. (1989) literature review
- Saint-Gobain source C_s model uses solid-solubility upper bound; actual values may be 30–70% lower for aged sources
- Recommend calibration runs after installation per PROMPT_ENGINEERING.md §8

---

## [Planned — 1.1.0]

- [ ] Measurement data import (Filmetrics F20 CSV, 4PP CSV)
- [ ] Automated model fitting (scipy.optimize) to measured thickness/Rsh data
- [ ] PDF report generation (ReportLab)
- [ ] Supabase upload for student web app integration
- [ ] Comparison tab (side-by-side two recipes)
- [ ] C++ extension (pybind11) for 10–100× speed on PDE solver
- [ ] NIST-calibrated deal-grove rate constants for TCR MRL 906-HT

## [Planned — 1.2.0]

- [ ] Web app (Next.js) with Supabase backend
- [ ] Multi-user recipe library
- [ ] Automated report generation and cleanroom log integration
- [ ] Monte Carlo uncertainty quantification
- [ ] Arsenic and antimony solid source support
- [ ] Oxidation of doped poly-Si (MOSFET gate oxide consideration)
