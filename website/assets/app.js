"use strict";

const data = window.M4_STUDY;
const id = (name) => document.getElementById(name);
const labels = {
  frozen: "Frozen",
  ewma: "EWMA",
  batch5: "Batch 5",
  batch20: "Batch 20",
  rolling20: "Rolling 20",
  family5: "Family Batch 5",
  always_high: "Always initiated",
};
const ordered = Object.keys(labels);
const frame = { single: null };
const evidence = id("evidence");
const scenario = id("scenario");
const profile = id("profile");
const costs = id("cost");

function format(value, digits = 2) {
  return Number(value).toFixed(digits);
}

function cellBar(value, scale, className = "") {
  return '<td class="' + className + '"><div class="value-bar"><span>' + format(value) +
    '</span><span class="track" aria-hidden="true"><span style="width:' +
    (100 * value / Math.max(scale, 0.001)) + '%"></span></span></div></td>';
}

function selectRows() {
  const mode = evidence.value;
  const current = scenario.value;
  if (frame.single) {
    return frame.single.rows.map(r => ({
      policy: r.policy, energy: r.energy_mj_per_job, miss: r.miss_pct,
      p95_ms: r.p95_ms, background_work_pct: 100 * r.background_work_fraction, n: 1,
    }));
  }
  if (mode === "native") return data.native_rows.filter(r => r.scenario === current);
  if (mode === "forecast") return data.forecast_rows.filter(r => r.scenario === current && r.cost === costs.value);
  return data.public_rows.filter(r => r.scenario === current && r.cost === costs.value && r.profile === profile.value);
}

function renderPaired() {
  const box = id("paired");
  box.hidden = evidence.value !== "native";
  if (box.hidden) return;
  const cohort = data.native_effects.filter(r => r.scenario === scenario.value &&
    r.target === "ewma" && (r.baseline === "batch5" || r.baseline === "batch20"));
  const effect = r => {
    const unit = r.metric === "miss_pct" ? " pp" : " mJ/job";
    const interval = r.ci_low === null ? "constant effect" :
      "95% interval " + format(r.ci_low) + " to " + format(r.ci_high);
    return format(r.delta) + unit + " (" + interval + ")";
  };
  box.innerHTML = "<p><strong>Paired comparisons.</strong> A negative difference favors EWMA.</p>" +
    cohort.map(r => "<p>EWMA minus " + labels[r.baseline] + " · " +
      (r.metric === "miss_pct" ? "misses" : "CPU energy") + " · " + effect(r) + "</p>").join("");
}

function render() {
  const mode = evidence.value;
  const rows = selectRows();
  const notes = {
    native: "CPU-domain estimates and deadlines recorded on the MacBook Air. CPU energy includes background activity.",
    forecast: "The matched forecast uses separate isolated M4 Air measurements to estimate service rates and power.",
    public: "These simulated profiles combine published benchmark observations with stated model assumptions.",
  };
  id("evidence-note").textContent = frame.single
    ? "One new synthetic trace. Seed " + frame.single.seed + "."
    : notes[mode] + " Each row uses " + rows[0].n + " matched workload blocks.";
  id("profile-control").hidden = mode !== "public";
  id("cost-control").hidden = mode === "native";
  id("run-row").hidden = mode !== "public" || location.protocol === "file:";
  id("reset").hidden = !frame.single;

  const largestEnergy = Math.max(...rows.map(r => r.energy));
  const largestMiss = Math.max(...rows.map(r => r.miss));
  const cells = ordered.map(key => {
    const row = rows.find(r => r.policy === key);
    return '<tr><td><strong>' + labels[key] + '</strong></td>' +
      cellBar(row.energy, largestEnergy) + cellBar(row.miss, largestMiss, "miss") +
      '<td>' + format(row.p95_ms) + '</td><td>' + format(row.background_work_pct, 1) + '%</td></tr>';
  });
  id("results").innerHTML = "<table><thead><tr><th scope='col'>Policy</th>" +
    "<th scope='col'>CPU energy (mJ/job)</th><th scope='col'>Deadline misses (%)</th>" +
    "<th scope='col'>P95 latency (ms)</th><th scope='col'>Work at background hint</th>" +
    "</tr></thead><tbody>" + cells.join("") + "</tbody></table>";
  renderPaired();
}

async function simulate() {
  const userSeed = Number(id("seed").value);
  if (!Number.isInteger(userSeed) || userSeed < 0 || userSeed > 9999999) {
    id("run-status").textContent = "Enter a whole-number seed between 0 and 9,999,999.";
    return;
  }
  const button = id("simulate");
  button.disabled = true;
  id("run-status").textContent = "Running the seven policies…";
  const params = new URLSearchParams({
    seed: String(userSeed), profile: profile.value, scenario: scenario.value, cost: costs.value,
  });
  try {
    const response = await fetch("/api/simulate?" + params);
    if (!response.ok) throw new Error("The simulation request failed.");
    const result = await response.json();
    if (evidence.value === "public" && profile.value === result.profile &&
        scenario.value === result.scenario && costs.value === result.cost) {
      frame.single = result;
      render();
      id("run-status").textContent = "Simulation complete.";
    } else {
      id("run-status").textContent = "The selection changed during the run.";
    }
  } catch (error) {
    id("run-status").textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

function init() {
  id("stat-native").textContent = data.active_native_trials.toLocaleString();
  id("stat-model").textContent = data.public_evaluations.toLocaleString();
  id("stat-check").textContent = data.heldout.reduce((a, b) => a + b.n, 0).toLocaleString();
  for (const [key, item] of Object.entries(data.public_profiles)) profile.add(new Option(item.label, key));
  profile.value = "background";
  id("fitted").innerHTML = "<table><thead><tr><th scope='col'>Kernel</th><th scope='col'>Background throughput</th></tr></thead><tbody>" +
    ["integer", "memory"].map(family => "<tr><td>" + (family === "integer" ? "Integer" : "Memory") +
      "</td><td>" + format(100 * data.local_profile.rate[family].background, 1) +
      "% of initiated</td></tr>").join("") + "</tbody></table>";
  id("snippet").textContent = data.snippet;
  for (const control of [evidence, scenario, profile, costs]) {
    control.addEventListener("change", () => {
      frame.single = null;
      id("run-status").textContent = "";
      render();
    });
  }
  id("simulate").addEventListener("click", simulate);
  id("reset").addEventListener("click", () => {
    frame.single = null;
    id("run-status").textContent = "";
    render();
  });
  render();
}
if (data) init();
else id("evidence-note").textContent = "Build the study data before opening this page.";
