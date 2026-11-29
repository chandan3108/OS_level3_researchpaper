# Completion Feedback versus Periodic Recalibration on Apple M4

Chandan N and Dhruv · PES University, CSE (AIML)

## Abstract

Completion feedback can improve a deadline scheduler in simulation. On hardware, the same decision may only change a service hint. We compared runtime correction after every job with periodic and rolling recalibration on an M4 MacBook Air. The study used 6,720 simulations with public Apple Silicon inputs and 336 matched native policy trials. We fitted a separate M4 Air model to isolated kernel measurements. Background throughput was 0.249 of initiated for integer work and 0.165 for memory work. Yet the fitted model's mean absolute error in deadline-miss rate was 29.69 percentage points across native trials. After a common estimate shift, exponential smoothing used 0.63 mJ less estimated CPU energy per released job than Batch 20 and missed 1.76 percentage points more deadlines. Both paired intervals included zero. In a separate eight-block experiment, the same smoothing policy missed 10.29 percentage points fewer deadlines when the worker requested initiated quality of service during idle waits. The findings show why calibrating service rates alone can mislead when a scheduler's action also changes how promptly its worker wakes.

## Paper and evidence

- [Updated IEEE manuscript](report_ieee/OS_Project_IEEE_Report_Apple_M4.pdf) and [LaTeX source](report_ieee/main.tex)
- [Updated presentation](presentation/OS_Research_Presentation.pptx)
- [Native trial data](results/m4/native_trials.csv), [power and job logs](results/m4/raw) and [analysis summary](results/m4/summary.json)
- [Public measurement sources](m4study/source_data.json) and [experiment protocol](m4study/PROTOCOL.md)
- [Companion literature review](literature_review/Energy_Aware_Scheduling_Review.pdf)

The native energy figures are Apple CPU-domain estimates for the complete measurement window. The timing-only wakeup experiment is reported separately. The [previous simulation release](https://github.com/chandan3108/OS_level3_researchpaper/tree/59a4d5c) preserves the earlier paper, code and data.

## Run the demo

From the repository root:

~~~sh
python3 -m website.serve
~~~

Open http://127.0.0.1:8841. The website compares recorded M4 results, the matched forecast and the public-data simulation. You can run a new synthetic trace without starting a hardware benchmark. Opening [website/index.html](website/index.html) directly also shows the saved data.

## Reproduce the results

~~~sh
python3 -m pip install -r requirements.txt
python3 -m unittest discover
python3 reproduce.py
~~~

See the [reproduction guide](REPRODUCTION.md) to rebuild the plots and report from the released data or acquire a new native dataset.
