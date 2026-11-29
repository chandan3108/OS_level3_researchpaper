# Reproduce the Apple M4 study

## Rebuild the analysis from the released data

Use Python 3.13. Install the dependencies, run the tests, then rebuild. No access to a Mac or administrator account is required for this step.

~~~sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover
python reproduce.py
~~~

The analysis verifies the matched trace fingerprints and kernel digests. It recomputes the power integration, held-out tests, paired comparisons, numerical tables, figures and website snapshot. With Tectonic installed and IEEEtran available in its cache, the same command compiles the IEEE PDF. The data analysis takes a short time. Figure and PDF metadata may vary by compiler or operating system.

## Native acquisition on a new Mac

Use Apple Silicon macOS and the Xcode Command Line Tools. Choose fresh output directories. On the test laptop the worker ran one thread of computation with repeated short windows and breaks. It stopped if macOS reported serious thermal pressure. Apple's read-only `powermetrics` sampler uses macOS administrator authentication. The worker itself runs as your current user.

~~~sh
python -m m4study.capture --out /path/to/new-main-run
python -m m4study.wakeup --fit /path/to/new-main-run/native.jsonl --out /path/to/new-wakeup-run
~~~

Copy `wakeup.jsonl` and `wakeup_environment.json` into the new main-run folder, keeping the released data separate. Run `python -m m4study.analyze --raw /path/to/new-main-run --out /path/to/new-analysis` to summarize the fresh measurement. Symbolic paths above are placeholders. The exact public input profiles live in [source_data.json](m4study/source_data.json). Fresh Mac results can differ.

## Data files

| File | Content |
| --- | --- |
| [raw/native.jsonl.gz](results/m4/raw/native.jsonl.gz) | All measured windows and per-job timing digest for the main acquisition |
| [raw/power_samples.csv.gz](results/m4/raw/power_samples.csv.gz) | Exported Apple CPU-domain power, elapsed samples and cluster diagnostics |
| [raw/environment.json](results/m4/raw/environment.json) | Device, OS, acquisition dates and source fingerprints |
| [raw/wakeup.jsonl.gz](results/m4/raw/wakeup.jsonl.gz) | Separate sleep and waiting-path timing study |
| [native_trials.csv](results/m4/native_trials.csv) | One row per measured main policy trial, with CPU-domain energy integrated |
| [heldout_windows.csv](results/m4/heldout_windows.csv) | Predicted and measured outcomes of the isolated validation windows |
| [matched_forecasts.csv](results/m4/matched_forecasts.csv) | Matched trial forecasts and prediction errors at both cost settings |
| [public_simulation_trials.csv](results/m4/public_simulation_trials.csv) | Public-profile simulation outcomes for all 20 seeds per cell |
| [sensitivity_surface.csv](results/m4/sensitivity_surface.csv) | Linear energy coefficients and deadline effects across rate anchors |
| [summary.json](results/m4/summary.json) | Final estimates, bootstrap intervals, diagnostics and Holm results |

The original four-capacity results are preserved in the [previous release](https://github.com/chandan3108/OS_level3_researchpaper/tree/59a4d5c). They used a different workload, service model and energy horizon.

