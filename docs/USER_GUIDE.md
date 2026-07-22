# TCR Furnace Modeler — User Guide

**Version 1.5.0 | UCSB ECE Teaching Cleanroom**

---

## What's New in v1.5.0

| Feature | Where |
|---------|-------|
| **Junction depth / Rsh correctness fix** — Fair, Tsai, and OED-Coupled models previously gave junction depths (and downstream sheet resistance) that varied wildly and non-physically depending on PDE step count, because the solver's far-field initial condition was wrong. All models now converge to consistent, physically sensible values. Constant-D (erfc) was never affected. | Diffusion panel — all results using a model other than "Constant D (erfc)" |
| **Boat uniformity headline now includes TC uncertainty** — the PtV/NU% figures used to reflect only the temperature-gradient term, making the displayed spread look unrealistically tight; the title now also reports the realistic combined total including the ±TC calibration band | Oxidation → Boat Uniformity cartoon |
| **Input field legibility fixes** — temperature/dimension boxes no longer truncate values (e.g. "1000 °C"); labels and fields now line up consistently | Furnace Setup panel |
| **Lateral Diffusion Cross-Section legibility fixes** — overlapping subplot titles, an `$x_l$` label colliding with oxide-thickness text, a clipped `$x_j$` label, and illegible (clipped) colorbar exponent labels are all fixed | Diffusion → Lateral Diffusion Cross-Section tab |

See [What's New in v1.4.0](#whats-new-in-v140) below for the previous release.

---

## What's New in v1.4.0

| Feature | Where |
|---------|-------|
| **Calibration Fitting UI** — enter measured oxide thicknesses, fit f_B and f_BA scale factors with scipy, visualise measured vs. predicted, then apply calibration to all subsequent calculations | Oxidation → Calibration tab |
| **Filmetrics FILMeasure CSV import** — load measured thickness data directly from the AutoEL-IV or F20 export; units (Å / nm) detected automatically | Calibration tab → Load CSV |
| **Sensitivity tornado chart** — shows dOx for ±20% B, ±20% B/A, ±5 °C, ±20% P_H₂O per recipe step, sorted by influence | Oxidation → Sensitivity tab |
| **Wet atmosphere P_H₂O input** — steam partial pressure spinner now visible for both Wet and Mixed atmosphere steps; default 100% for pure steam | Oxidation panel step rows |
| **Recipe save bug fixed** — saving oxidation or diffusion recipes no longer crashes with `OxidationType not JSON serializable` | File → Save Recipe |

See [What's New in v1.3.0](#whats-new-in-v130) below for the previous release.

---

## Calibration Workflow (v1.4.0)

This section explains how to calibrate the Deal-Grove model to your specific furnace.

### When to calibrate

The default rate constants (Plummer et al., SVLSI Technology) are general literature
values.  A 10–20% mismatch between predicted and measured oxide thickness is normal for
any real tube furnace.  Run a calibration when:

- you first install the software and have any historical run data
- after a furnace tube change, major cleaning, or gas plumbing modification
- whenever the F20 or AutoEL-IV disagrees with the model by more than ~5%

### Step 1 — Run calibration oxidations

Run 3–6 oxidation experiments that span the range of temperatures and times you normally
use.  Good practice:

| T (°C) | Time (min) | Atmosphere | Target range |
|--------|-----------|-----------|-------------|
| 950    | 30        | Wet       | thin oxide baseline |
| 1000   | 60        | Wet       | typical process |
| 1000   | 120       | Wet       | parabolic regime |
| 1050   | 30        | Wet       | high-T sensitivity |
| 1000   | 30        | Dry O₂    | if you run dry steps |

Measure each wafer with the AutoEL-IV ellipsometer or Filmetrics F20.

### Step 2 — Enter measurements

1. Open **Oxidation → Calibration tab**.
2. Click **+ Add Row** for each run and fill in T (°C), hold time (min), atmosphere, and
   measured thickness (Å).
   - **Load CSV…** imports a Filmetrics FILMeasure export directly.  A dialog appears to
     set the T, time, and atmosphere shared by all measurements in that file.
3. Set **Initial oxide** to 0 Å for bare silicon (unless the wafer had a pre-existing
   oxide before the calibration run).
4. Set **Orientation** to match the wafers you measured (Si(100) is typical for the TCR).

### Step 3 — Fit

Click **Fit B and B/A to Data**.  The fit:

- adjusts B (parabolic rate constant, controls thick-oxide growth) via factor f_B
- adjusts B/A (linear rate constant, controls initial thin-oxide growth) via factor f_BA
- keeps activation energies at literature values (only magnitude scales, not T-dependence)

The scatter plot updates with measured vs. predicted (1:1 line = perfect fit, ±RMS band
shown).  RMS residuals below ~50 Å are good; below ~20 Å is excellent.

### Step 4 — Apply

Click **Apply Calibration to Session**.  The thickness result label will show
`[CAL ×f_B/f_BA]` to confirm calibration is active.  All subsequent calculations —
including the boat uniformity scan — use the fitted constants.

Click **Revert to Literature Values** at any time to switch back to uncalibrated mode.

### Step 5 — Save for future sessions

Click **Save Calibration JSON…** to save f_B, f_BA, and fit metadata to a file.
Load it next session with **Load Calibration JSON…** and click **Apply**.

---

## What's New in v1.3.0

| Feature | Where |
|---------|-------|
| **IEEE publication-quality graphs** — Computer Modern serif fonts rendered via matplotlib mathtext; all axes, legends, and titles use proper mathematical notation | App-wide |
| **Two lateral cross-section views** — side-by-side "As-processed" (with drive-in oxide in window) and "After HF strip" (bare Si, field oxide intact) | Diffusion → Lateral Diffusion Cross-Section tab |
| **Field oxide growth correctly modelled** — Deal-Grove on existing thick oxide (parabolic regime) replaces incorrect linear sum; label shows `(init + growth)` breakdown | Diffusion → Lateral Diffusion Cross-Section tab |
| **Dry O₂ drive-in oxide** — oxide grown on bare Si during dry drive-in now shown in the cross-section (was always zero before) | Diffusion panel |
| **Piece profile physics fix** — length direction uses real furnace T(z) gradient; width direction keeps parabolic edge cooling; 2D heatmap updated the same way | Oxidation → Piece Profile / 2D Wafer Map tabs |
| **xj axis scaling** — junction depth curve on Rsh vs. time now tight-ranged to actual data span; no longer appears as a flat line | Diffusion → Sheet Resistance vs. Time tab |
| **Fully resizable panels** — drag splitter freely; no more hidden buttons | All panels |
| **Ramp/cool rates** — widened to 0.1–100 °C/min | Furnace Setup → Thermal Schedule |
| **1 decimal place on dimensions** — piece width/length and wafer diameter spinboxes | Oxidation panel |
| **Gas flow bug fixed** — repeated calculations no longer accumulate stale axes (blurred ticks) | Furnace Setup → Gas Flow Profile |

See [What's New in v1.2.0](#whats-new-in-v120) below for the previous release.

---

## What's New in v1.2.0

| Feature | Where |
|---------|-------|
| **Higher-resolution presets** — Standard/High/Research grids raised, new **Ultra** tier added | Model Accuracy widget, every panel |
| **Multi-core acceleration** — the R_sh-vs-time sweep and the Designer's process-window grid run across all CPU cores at High accuracy and above | Diffusion panel, Experiment Designer |
| **Higher-accuracy Quick Calc** — diffusion Quick Calc raised from the coarsest "Fast" tier to a dedicated mid-tier preset | Diffusion ⚡ Quick Calc tab |
| **Denser plot curves** — smoother thickness-vs-time, radial, and lateral cross-section curves | Oxidation, Diffusion panels |
| **Export Results…** — save the active tab's last calculation (summary CSV + full-data JSON + recipe JSON + every plot PNG) into one timestamped folder | File menu, ⚡ Quick Calc "Save" buttons |
| **Auto-save** — automatically export every calculation as it completes | Checkbox in Oxidation/Diffusion panels; bulk toggle in Tools menu |

See [What's New in v1.1.0](#whats-new-in-v110) below for the previous release (Quick Calc tabs, movable legends, mouse coordinates, visual polish).

---

## What's New in v1.1.0

| Feature | Where |
|---------|-------|
| **⚡ Quick Calc tab** — interactive sliders + inverse solver for Oxidation and Diffusion | First tab in each panel's plot area |
| **Movable legends** — drag any graph legend to any position | All graphs |
| **Minor axis ticks** — 5 sub-divisions per major tick on all axes | All graphs |
| **Mouse coordinate display** — live (x, y) overlay + crosshair cursor | All graphs |
| **Spinner arrow visibility** — white SVG triangles, larger hit targets | All parameter spin boxes |
| **Adjustable splitter** — drag the divider between parameter panel and plots; 6 px handle with hover accent | Every panel |
| **Higher-contrast theme** — 120 DPI matplotlib canvas, brighter palette, larger fonts | App-wide |

---

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Launch app
python main.py
```

---

## Application Overview

The TCR Furnace Modeler has four main panels accessed via the tab bar:

| Tab | Purpose |
|-----|---------|
| **⚙ Furnace Setup** | Configure furnace geometry, temperatures, gas flows, thermal schedule |
| **🔥 Oxidation** | Predict oxide thickness using Deal-Grove and advanced models |
| **⚗ Diffusion/Doping** | Predict sheet resistance, junction depth, and dopant profiles |
| **🧪 Experiment Designer** | Inverse design: given a target thickness/R_sh/x_j, find recommended T/t/atmosphere |

**Workflow:** Configure Furnace Setup first → it feeds temperature and flow data to Oxidation and Diffusion panels automatically.

---

## Panel 1: Furnace Setup

### Furnace Preset
Select **MRL 906-HT**, **Lindberg Blue M**, or **SH Furnace** to auto-load that furnace's geometry.
Choose **Custom** to enter dimensions manually.

### Tube Geometry
| Parameter | Description |
|-----------|-------------|
| Tube length | Total heated length (mm) |
| Inner diameter | Tube ID (mm) — affects gas velocity |
| Boat slots | Number of wafer slots loaded |
| Slot pitch | Center-to-center wafer spacing (mm) |
| Boat start z | Distance from gas inlet to first slot (mm) |

### Zone Temperatures
- **Zone 1 (inlet):** Temperature at thermocouple nearest the gas inlet
- **Zone 2 (center):** Center zone — this is your "process temperature" setpoint
- **Zone 3 (front):** Temperature at thermocouple nearest the loading end
- **End drop (inlet/load):** Temperature decrease at tube ends vs. zone setpoints (°C)
- **TC→gas correction:** TC reads tube wall; gas temperature is typically 8 °C cooler

**Tip:** Flat zone range is displayed in the stats bar — the zone where T stays within ±2 °C of center.

### Gas Flows
| Parameter | Typical Value | Notes |
|-----------|---------------|-------|
| O₂ flow | 2 slm | Oxidant for dry; not used for wet (steam only) |
| N₂ purge | 5 slm | Purge — does not participate in oxidation |
| Bubbler temp | 100 °C | At 100 °C, P_steam ≈ 1 atm (full wet oxidation) |

### Thermal Schedule
Configure the complete furnace cycle:

| Parameter | Description | TCR Typical |
|-----------|-------------|-------------|
| Load temp | Push-in temperature (°C) | 800 °C |
| Ramp rate | °C/min from load→process | 5 °C/min |
| Hold time | Time at process temperature (min) | Varies |
| Cool rate | °C/min from process→unload (0=pull) | 3 °C/min |
| Unload temp | Pull temperature (°C) | 800 °C |

#### ⚠ Thermal Shock Warning
The app will warn you if ramp or cool rates exceed **5 °C/min** through the
**550–750 °C slip zone**. Recommendations:
- For 4" wafers: ≤ 5 °C/min ramp, ≤ 3 °C/min cool
- For 1" pieces (high thermal mass difference): ≤ 3 °C/min through slip zone
- Uncontrolled pull is acceptable if tube unload temp ≤ 800 °C and pieces are small

### Plots
- **Temperature Profile:** Axial T(z) with wafer slot positions and ±2 °C flat zone
- **Gas Flow Profile:** Oxidant partial pressure at each wafer slot (depletion effect)
- **Thermal Schedule:** Full T(t) cycle for visual confirmation

---

## Panel 2: Oxidation

### Process Conditions
| Parameter | Options / Range | Notes |
|-----------|----------------|-------|
| Oxidation type | Dry O₂ / Wet (Steam) | Wet uses bubbler at 100 °C |
| Temperature | 400–1150 °C | TCR uses 900–1000 °C |
| Hold time | 0.1–600 min | Measured from when target T is reached |

### Model Selection
| Model | Best For | Speed |
|-------|----------|-------|
| **Classic Deal-Grove** | Field oxides > 25 nm; most reliable for TCR conditions | Instant |
| **Massoud (Thin Oxide)** | Gate oxides < 25 nm; more accurate thin regime | Fast (ODE) |
| **Han-Helms Poly-Si** | Oxidation of undoped/doped poly-Si | Fast |
| **Hattangady Stress** | Research; estimates stress-retarded growth in thick films | Instant |
| **Deal-Grove Doped** | n+ or p+ substrate (doped enhancement mode) | Instant |

**Auto-recommendation:** The app flags oxide thickness < 250 Å and suggests Massoud.

### Simulation Mode
| Mode | Description |
|------|-------------|
| **Steady-State** | Computes growth at constant T for hold time only |
| **Full Thermal Cycle** | Integrates growth over ramp + hold + cool using furnace schedule |

**Use Full Thermal Cycle** for accurate results — ramp typically adds 10–20% more oxide.

### ⚡ Quick Calc Tab (Oxidation)

The **⚡ Quick Calc** tab (first tab in the plot area) lets you interactively explore
growth without running the full simulation.

| Slider | Range | Effect |
|--------|-------|--------|
| Temperature | 700–1150 °C | Overrides process T for all three steps |
| Initial dry O₂ (x1) | 0–60 min | First dry anneal step |
| Wet steam (x2) | 0–180 min | Wet oxidation step |
| Final dry anneal (x3) | 0–60 min | Final densification step |

**Live results** (per step): thickness grown in each segment, total thickness.

**Inverse solver:** Enter a target thickness (Å) and click **Find Wet Time →**.
Uses Brent's method to solve for the wet time that achieves your target,
then sets the wet slider to that value.

### Running a Full Calculation
1. Set process conditions and model
2. Click **Calculate**
3. Read results in the summary panel (left)
4. View **Thickness vs. Time** tab — growth curve and final value
5. View **Boat Uniformity** tab — oxide thickness at every slot (ΔT-driven)
6. View **Radial Uniformity** tab — center-to-edge variation on single wafer

### Results Interpretation
| Value | Meaning |
|-------|---------|
| Final thickness | Predicted oxide at end of process (Å and nm) |
| B (μm²/hr) | Parabolic rate constant at your process T |
| B/A (μm/hr) | Linear rate constant (surface reaction limited) |
| A (μm) | Transition thickness between linear and parabolic regimes |
| NU % | Non-uniformity across boat: std/mean × 100 |

### Importing Measurements (F20 / Ellipsometer)
1. Measure 5–9 wafers from different boat positions with Filmetrics F20 or Rudolf Ellipsometer
2. **Tools → Import Measurement Data** → select CSV (columns: position_mm, thickness_A)
3. Measured points appear overlaid on the boat uniformity plot
4. **Tools → Fit Model to Measurements** → adjusts B and B/A for best fit

---

## Panel 3: Diffusion / Doping

### Dopant Source
| Parameter | Options | Notes |
|-----------|---------|-------|
| Dopant | P (n), B (p), As (n), Sb (n) | TCR uses P and B |
| Source | PH-1000N, BN-975, BN-1000 | See source specs below |
| Source activity | 0.1–1.0 | 1.0 = fresh/conditioned; reduce for aged sources |

#### Source Specifications
| Source | Dopant | Temp Range | 2" wafer |
|--------|--------|------------|---------|
| PH-1000N | P | 800–1000 °C | Yes |
| BN-975 | B | 750–950 °C | Yes |
| BN-1000 | B | 800–1000 °C | Yes |

#### Source Conditioning (BN Sources)
BN sources should be annealed at 950 °C for 20 min in N₂ before first use or after
long storage. This removes surface contamination and establishes consistent B₂O₃ layer.

#### ⚠ BN Source Note
Boron nitride sources require **trace O₂** or **N₂O** to activate — pure N₂ does not
form B₂O₃. If using BN-975/1000 in a pure N₂ atmosphere, actual C_s may be significantly
lower than predicted. Consider ≤ 1% O₂ addition or use the source activity factor to tune.

### Substrate
Enter your p-type substrate resistivity (typically 100–160 Ω·cm for TCR IWS wafers).
The app converts to background doping:
```
N_A = 1 / (q · μ_p · ρ)
```
At 130 Ω·cm p-type: N_A ≈ 1.07×10¹⁴ cm⁻³ (very lightly doped)

### Pre-Deposition
| Parameter | TCR Typical | Notes |
|-----------|-------------|-------|
| Temperature | 900 °C | 800–950 °C range; higher → more C_s |
| Time | 30 min | 10–60 min typical |
| N sources | 6 | Interleaved with 6 samples |
| Double-sided | Yes | Sources on both faces |

**C_surface** is displayed and updates automatically — this is the predicted surface
concentration delivered by the sources at your specified temperature.

### Drive-In
After pre-dep, strip PSG/BSG in BHF, then drive-in in the oxidation furnace.

| Parameter | TCR Typical | Notes |
|-----------|-------------|-------|
| Temperature | 1000 °C | Higher T → deeper x_j, lower R_sh |
| Time | 60 min | Adjust for target x_j |
| Oxide target | 3000 Å | 300 nm wet oxide per TCR process |
| Atmosphere | Wet (Steam) | OED enhances diffusion by 1.5–3× vs N₂ |
| Strip PSG | Yes | Always strip before drive-in |

### Diffusion Models
| Model | Best For |
|-------|----------|
| **Constant D (erfc)** | Quick estimates; low dopant concentration |
| **Fair (Concentration-Dependent)** | Most processes; phosphorus in particular |
| **Tsai (Modified)** | High boron concentration (> 5×10¹⁹ cm⁻³) |
| **OED-Coupled** | Wet oxidation drive-in; accounts for enhanced diffusion |

### Lateral Diffusion
- **Lateral factor:** 0.78 default (standard for oxide-masked junction)
  - 0.65: thick oxide mask (> 300 nm)
  - 0.78: typical gate oxide mask
  - 0.80: nitride mask or bare surface
- **Min feature size:** half-width of the mask opening window (μm) — used for the
  cross-section geometry and for the lateral punch-through warning.
- **Field oxide:** thickness of the pre-existing SiO₂ mask (Å). During a wet or dry
  drive-in, the app computes how much the field oxide grows using Deal-Grove with the
  existing oxide as the initial condition (parabolic regime — significantly slower than
  bare-Si growth). The post-drive-in thickness and breakdown `(initial + growth)` are
  shown in the cross-section label.
- **Warning:** If x_j,lateral > 50% of minimum feature size, the app warns you.
  For 3 μm gate length with x_j = 1.5 μm: lateral = 1.17 μm → acceptable (39%)
  For 1 μm gate with x_j = 1 μm: lateral = 0.78 μm → punch-through risk!

### Results
| Result | Meaning |
|--------|---------|
| Rsh after pre-dep | Sheet resistance immediately after pre-deposition |
| x_j after pre-dep | Shallow junction after pre-dep (~0.1–0.5 μm) |
| Rsh after drive-in | Final sheet resistance target (< 6 Ω/sq for TCR) |
| x_j after drive-in | Final junction depth (target 1–5 μm) |
| x_j lateral | Lateral junction extent under mask |
| PSG/BSG thickness | Glass layer thickness (for etch time estimation) |

### ⚡ Quick Calc Tab (Diffusion)

The **⚡ Quick Calc** tab in the Diffusion panel runs a Fast-accuracy PDE solve
(~100 ms) in a background thread every time you move a slider.

| Slider | Range | Effect |
|--------|-------|--------|
| Pre-dep time | 5–120 min | Pre-deposition duration at the temperature set in the main panel |
| Drive-in time | 0–300 min | Drive-in duration |
| Drive-in temp | 800–1150 °C | Drive-in temperature |

**Live results:** C_surface, Rsh and x_j after pre-dep, Rsh and x_j after drive-in.

**Inverse solver:** Select **Target Rsh (Ω/sq)** or **Target x_j (μm)**, enter the
desired value, and click **Find Drive-In Time →**. Brent's method is run in a
background thread; the drive-in time slider is updated automatically when a solution
is found.

### Plots
- **Concentration Profile:** C(x) on semilog scale, pre-dep and drive-in overlaid; x_j marked in green
- **Sheet Resistance vs. Time:** R_sh and x_j vs. drive-in time on dual y-axes; x_j axis tight-ranged to show growth trends clearly
- **Lateral Diffusion Cross-Section:** Two side-by-side panels
  - *As-processed:* field oxide mask on sides + drive-in oxide grown in window + doped junction below Si surface
  - *After HF strip:* same geometry with the drive-in oxide in the window removed; field oxide mask intact (too thick to strip in a brief HF dip)

---

## Recipe Management

### Save a Recipe
**File → Save Oxidation Recipe** or **File → Save Diffusion Recipe**
Recipes are stored as JSON in `src/data/recipes/`

### Load a Recipe
**File → Load Recipe** → browse to any `.json` recipe file
The appropriate panel (oxidation or diffusion) is populated and activated.

### Recipe Format
```json
{
  "name": "Standard P-doping 900C 30min",
  "category": "diffusion",
  "version": "1.2",
  "created": "2026-06-13T10:00:00",
  "parameters": {
    "dopant": "Phosphorus (n-type)",
    "predep_temp_C": 900,
    "predep_time_min": 30,
    ...
  }
}
```

---

## Model Accuracy & Performance

Every calculation panel (Oxidation, Diffusion, Experiment Designer) has a **Model
Accuracy** widget with a preset dropdown:

| Preset | Diffusion grid pts | PDE/thin-ox steps | Designer N×N | R_sh time points | Use for |
|--------|--------------------|--------------------|--------------|-------------------|---------|
| Fast | 150 | 80 | 15 | 8 | Quick iteration while setting up a process |
| Standard | 500 | 350 | 40 | 20 | Default for class use |
| High | 800 | 600 | 60 | 30 | Thin oxides, shallow junctions, SIMS comparison |
| Research | 1500 | 1000 | 85 | 50 | Publication-quality figures |
| **Ultra** | 2000 | 1500 | 100 | 60 | Final report figures only — slowest setting |

**Multi-core acceleration:** at **High accuracy and above**, two of the most
expensive computations automatically split across all CPU cores:
- The Diffusion panel's **R_sh vs. drive-in time** sweep (each time point is an
  independent PDE solve)
- The Experiment Designer's **process-window N×N grid** (each grid cell is an
  independent oxide-thickness calculation)

Below High accuracy, these run as a simple loop on the calculation thread —
the per-call cost is too small for the ~0.5 s cost of starting a worker pool
to be worth it. At Ultra accuracy, multi-core acceleration cuts the R_sh
sweep from ~15 s to ~2 s on a 16-core machine.

The ⚡ **Quick Calc** tabs (interactive sliders) use a dedicated mid-tier
accuracy internally — more accurate than Fast, but light enough to keep
slider dragging responsive.

---

## Saving Calculation Data (Export / Auto-save)

Every panel can save its last result as a self-contained, timestamped folder
under `exports/` in the project directory:

```
exports/2026-06-16_143200_diffusion/
├── summary.csv      ← key numbers (Rsh, xj, C_s, …) — opens in Excel
├── data.json        ← full structured dump, including raw profile arrays
├── recipe.json       ← exact process parameters used
├── concentration_profile.png
├── rsh_vs_time.png
└── lateral_xsection.png
```

### Manual export
**File → Export Results…** (Ctrl+E) exports whichever tab is currently
active. If nothing has been calculated yet on that tab, you'll be told to run
a calculation first. After saving, you're offered the option to open the
folder immediately.

### Auto-save
The **Oxidation** and **Diffusion** panels each have a
**"📁 Auto-save results to exports/"** checkbox near the Calculate button.
When checked, every successful calculation is saved automatically — no
extra click needed. **Tools → Auto-save All Calculations** is a bulk on/off
switch for both checkboxes at once; each can still be toggled individually
afterward.

### Quick Calc Save
Both ⚡ Quick Calc tabs have their own lightweight **💾 Save this calculation**
button, which exports the current slider settings, readouts, and mini-plot —
independent of the main Calculate button's auto-save setting.

---

## Measurement Correlation

### Filmetrics F20 (Reflectometry)
- Export as CSV with columns: wavelength_nm, R_measured
- Or use the thickness result directly from F20 software
- Import 5–9 wafers across boat for uniformity comparison

### Rudolf Auto-EL IV Ellipsometer
- More accurate for thin oxides < 100 nm
- Records Ψ and Δ; use F20 thickness for model input
- Import as: position_mm, thickness_A CSV

### Veeco / Keithley 4PP (Sheet Resistance)
- After diffusion, measure R_sh at 5 points across wafer
- Import as: x_mm, y_mm, Rsh_ohm_sq CSV
- Overlay on simulation results in Diffusion panel

---

## Troubleshooting

| Symptom | Likely Cause | Fix |
|---------|-------------|-----|
| Oxide much thicker than predicted | TC reads low (cold junction drift) | Increase TC correction |
| Oxide much thinner than predicted | O₂ being consumed upstream | Check plug-flow depletion in Flow Profile tab |
| R_sh higher than predicted (too resistive) | Source activity low / source aged | Reduce source activity factor to 0.5–0.7 |
| R_sh lower than predicted (too conductive) | Higher C_s than expected / double-sided counted once | Check double-sided checkbox |
| BN source shows no doping | Pure N₂ atmosphere — B source not activated | Add trace O₂ or use N₂O |
| Thermal shock warning | Ramp rate > 5°C/min through slip zone | Reduce ramp rate |

---

## Physical Limits and Valid Ranges

| Parameter | Valid Model Range | Notes |
|-----------|------------------|-------|
| Oxidation temperature | 800–1100 °C | Deal-Grove validated 850–1100°C |
| Dry oxide thickness | 5 Å – 50 μm | Massoud for < 250 Å |
| Wet oxide thickness | 50 Å – 20 μm | Standard furnace range |
| Diffusion temperature | 700–1150 °C | Fair model validated 900–1100°C |
| Pre-dep time | 5–120 min | Solid-solubility saturation assumed |
| Drive-in time | 10–600 min | ODE solver accuracy verified |
| Junction depth range | 0.05–20 μm | Grid auto-scaled |
| Sheet resistance range | 1–10⁶ Ω/sq | Accurate for 1–1000 Ω/sq |

---

---

## References

The models implemented in this application are based on the following peer-reviewed literature.
Full citations with DOIs are in `docs/PROMPT_ENGINEERING.md §9`.

### Oxidation
1. **Deal & Grove (1965)** — J. Appl. Phys. 36, 3770. *The foundational linear-parabolic oxidation model.*
2. **Massoud, Plummer & Irene (1985)** — J. Electrochem. Soc. 132, 2685. *Thin-oxide correction for oxides < 25 nm.*
3. **Han & Helms (1988)** — J. Electrochem. Soc. 135, 1824. *Poly-Si grain-boundary oxidation enhancement.*
4. **Kao, McVittie, Nix & Saraswat (1986)** — Appl. Phys. Lett. 48, 786. *Stress-modified oxidation model.*
5. **Irene & Ghez (1977)** — J. Electrochem. Soc. 124, 1757. *Doped-silicon oxidation rate enhancement.*

### Diffusion and Doping
6. **Fahey, Griffin & Plummer (1989)** — Rev. Mod. Phys. 61, 289. *Point defects and dopant diffusion; source of D parameters and OED coupling coefficients.*
7. **Fair (1975)** — J. Electrochem. Soc. 122, 800. *Concentration-dependent phosphorus diffusivity model.*
8. **Masetti, Severi & Solmi (1983)** — IEEE Trans. Electron Devices 30, 764. *Carrier mobility model used for sheet resistance calculation.*
9. **Misiakos & Tsamakis (1993)** — J. Appl. Phys. 74, 3293. *Silicon intrinsic carrier concentration n_i(T).*
10. **Trumbore (1960)** — Bell Syst. Tech. J. 39, 205. *Solid solubility data for dopant surface concentration limits.*

### Textbooks and Handbooks
11. **Plummer, Deal & Griffin (2000)** — *Silicon VLSI Technology*. Prentice Hall. *Primary parameter source for rate constants and diffusivity tables.*
12. **Jaeger (2002)** — *Introduction to Microelectronic Fabrication*, 2nd ed. Prentice Hall.
13. **Howell, Mengüç & Siegel (2015)** — *Thermal Radiation Heat Transfer*, 6th ed. CRC Press. *Hottel view factor for source-to-wafer flux.*
14. **Danckwerts (1953)** — Chem. Eng. Sci. 2, 1. *Axial dispersion boundary conditions for gas flow model.*

---

---

## Graph Interaction

All graphs support the following interactions:

| Action | Effect |
|--------|--------|
| Hover cursor over graph | Live **(x, y)** coordinates appear in the top-right corner; crosshair lines track the cursor |
| Drag legend | Click and drag any legend box to reposition it |
| Resize parameter panel | Drag the 6 px splitter handle between the parameter panel and the plot area |

---

*TCR Furnace Modeler v1.5.0 | UCSB ECE Teaching Cleanroom | Prashant Srinivasan*
*Support: prashant@ucsb.edu | GitHub: github.com/prashantUCSB/tcr-furnace-modeler*
