import inspect
import json
from pathlib import Path

from m4study.scheduler import choose_mode

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results" / "m4"
ASSETS = ROOT / "website" / "assets"
KEYS = (
    "active_native_trials", "public_evaluations", "heldout", "local_profile",
    "native_rows", "forecast_rows", "public_rows", "public_profiles", "native_effects",
)


def main():
    summary = json.loads((RESULTS / "summary.json").read_text())
    data = {key: summary[key] for key in KEYS}
    data["snippet"] = inspect.getsource(choose_mode)
    js = "window.M4_STUDY = " + json.dumps(data, separators=(",", ":")) + ";\n"
    (ASSETS / "study-data.js").write_text(js)


if __name__ == "__main__":
    main()
