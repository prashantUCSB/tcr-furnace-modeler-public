"""Global application configuration constants."""
import os

APP_NAME = "TCR Furnace Modeler"
APP_VERSION = "1.5.0"
APP_AUTHOR = "Prashant Srinivasan — UCSB ECE Teaching Cleanroom"

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "src", "data")
RECIPES_DIR = os.path.join(DATA_DIR, "recipes")
DOCS_DIR = os.path.join(BASE_DIR, "docs")

# Furnace models available as user presets
FURNACE_MODELS = ["MRL 906-HT", "Lindberg Blue M", "SH Furnace", "Custom"]

# Unit system options
UNIT_SYSTEMS = {
    "Semiconductor": {"thickness": "Å", "depth": "μm", "length": "mm", "temp": "°C",
                      "resistance": "Ω/sq", "resistivity": "Ω·cm", "conc": "cm⁻³",
                      "flow": "slm", "time_short": "min", "time_long": "hr"},
    "SI": {"thickness": "nm", "depth": "μm", "length": "m", "temp": "°C",
           "resistance": "Ω/□", "resistivity": "Ω·m", "conc": "m⁻³",
           "flow": "L/min", "time_short": "s", "time_long": "s"},
}
DEFAULT_UNIT_SYSTEM = "Semiconductor"

# Plot style
PLOT_STYLE = "dark_background"
PLOT_DPI = 120

# Simulation limits
MAX_DEPTH_POINTS = 1000
MAX_TIME_POINTS = 500
THIN_OXIDE_THRESHOLD_A = 250.0  # Å — below this, use Massoud correction by default

# Supabase (fill via .env file)
SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "")
