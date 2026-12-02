import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main():
    for step in (
        "m4study.analyze",
        "m4study.figures",
        "m4study.release_analysis",
        "m4study.release_figures",
    ):
        subprocess.run([sys.executable, "-m", step], cwd=ROOT, check=True)
    compiler = shutil.which("tectonic")
    if compiler:
        paper = ROOT / "report_ieee"
        subprocess.run([compiler, "-C", "main.tex"], cwd=paper, check=True)
        shutil.copyfile(paper/"main.pdf", paper/"OS_Project_IEEE_Report_Apple_M4.pdf")
    else:
        print("Figures and tables rebuilt. Install Tectonic to compile the IEEE manuscript.")


if __name__ == "__main__":
    main()

