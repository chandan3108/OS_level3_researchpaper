# Job Release and Runtime Correction on Apple M4

A Matched Study with Streaming Speech Inference

Chandan N · PES University, CSE (AIML)

## Abstract

In a speech replay on a MacBook Air M4, frames sometimes reached the worker's queue after their deadlines. We asked whether giving job release to a separate thread would also change which runtime controller met more deadlines. Across 2,304 native trials, we compared self-release with a producer that used a fixed quality-of-service request. We tested controlled CPU kernels and an RNNoise speech replay, with 48 matched blocks per workload on each date. With a 10-ms speech deadline, the producer cut misses under exponential smoothing from 66.26% to 0.10% on external power and from 73.59% to 0.04% on battery. The comparison with Batch 20, which updates every twenty completions, changed little. On both dates, the 97.5% interval for the change in their speech miss-rate difference lay within our prespecified five-point margin. For the CPU kernels, the first-date interval was inconclusive. On the battery date the difference shifted by −9.73 percentage points, with a 97.5% interval of [−14.22, −5.34], and exponential smoothing went from missing more deadlines than Batch 20 to missing fewer.

## Paper and evidence

- [Final IEEE manuscript](report_ieee/OS_Project_IEEE_Report_Apple_M4.pdf) and [LaTeX source](report_ieee/main.tex)
- [Release timing protocol](m4study/release_protocol.md), [summary with paired comparisons](results/m4/release/summary.json), and [policy results by date and workload](results/m4/release/policy_summary.csv)
- [Per-trial timing results](results/m4/release/trials.csv) and [raw RNNoise and kernel logs](results/m4/release/raw), including calibration and the [battery-run checkpoints](results/m4/release/raw/day2_power_conditions.jsonl)
- [Earlier transfer-study trials](results/m4/native_trials.csv), [power and job logs](results/m4/raw), [analysis summary](results/m4/summary.json), and [public measurement sources](m4study/source_data.json)
- [Companion literature review](literature_review/Energy_Aware_Scheduling_Review.pdf)

The release experiment includes four sessions on 29 November 2026 on external power with Low Power Mode on and four on 2 December 2026 on battery with Low Power Mode off. The paper's appendices report the earlier transfer experiment and its CPU-domain energy estimates.

## Reproduce the results

~~~sh
python3 -m pip install -r requirements.txt
python3 -m unittest discover
python3 reproduce.py
~~~

See the [reproduction guide](REPRODUCTION.md) to rebuild the plots and report from the released data or acquire a new native dataset.

## Earlier releases

- [Initial M4 transfer study, demo, and presentation](https://github.com/chandan3108/OS_level3_researchpaper/tree/2b47b5ee8b95f3d9ab174f3256c6f3e2e48f3301)
- [Original four-state simulation study](https://github.com/chandan3108/OS_level3_researchpaper/tree/59a4d5c)
