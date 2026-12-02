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

The analysis verifies matched trace fingerprints and kernel or inference digests. It rebuilds the timing and power analyses, numerical tables, and figures for the main experiment and the transfer study in the appendices. With Tectonic installed and IEEEtran available in its cache, the same command compiles the IEEE PDF. The saved logs contain the timing needed for analysis. The public audio and native build are used to collect fresh measurements.

## Repeat the independent-release and RNNoise experiment

Use Python 3.13, Apple Silicon macOS, and Xcode Command Line Tools. The study replays public clips. It does not capture microphone audio. The timed worker remains a normal user process. The calibration command checks the source archive and clip hashes and records the native fit. One complete date comprises four balanced sessions. Use a fresh directory for new acquisition. On a later calendar date, use the same directory, calibration and acquisition source for the replication.

~~~sh
python -m pip install -r requirements.txt 'soundfile==0.13.1'
python -m m4study.speech
python -m m4study.release_study --out ./new-release/raw --calibration ./new-release/raw/calibration.json --fit
python -m m4study.release_study --out ./new-release/raw --calibration ./new-release/raw/calibration.json --day 1 --sessions 1 2 3 4
~~~

For the second date, repeat the last command with `--day 2`. Keep the day-one files in place and use the original fit. Analyze the combined raw directory with `python -m m4study.release_analysis --raw ./new-release/raw --out ./new-release`. Each date has its own matched comparisons. The analysis checks completion, acquisition code checksums, treatment slots, and timestamp chains. The saved session manifests record the initial and final power source. For the 2 December acquisition, we also saved battery-controller snapshots at launch, between sessions, and at completion. See the [analysis plan](m4study/release_protocol.md) for the practical margin and decision rule.

## Repeat the earlier transfer and energy experiment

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
| [release/raw](results/m4/release/raw) | Independent-release and self-release job events, checked date/session manifests and isolated calibration |
| [release/raw/day2_power_conditions.jsonl](results/m4/release/raw/day2_power_conditions.jsonl) | Battery-controller snapshots and Low Power Mode readings for the 2 December acquisition |
| [release/trials.csv](results/m4/release/trials.csv) | One row per timed trial with deadline outcomes and summaries of each phase |
| [release/policy_summary.csv](results/m4/release/policy_summary.csv) | Per-policy deadline and timing summaries by workload, date, and release path |
| [release/summary.json](results/m4/release/summary.json) | Paired policy-gap changes, per-session estimates and practical verdicts by date |

The original four-capacity results are preserved in the [previous release](https://github.com/chandan3108/OS_level3_researchpaper/tree/59a4d5c). They used a different workload, service model and energy horizon.

