#!/usr/bin/env python3
"""Summarise results.csv into the tables for reports and the demo.

    python summarise.py                 # reads results.csv, prints tables, writes summary.csv
    python summarise.py results_pilot.csv

Table 1, per model and task (one run = one model, task and repeat):
  runs, first-try pass rate, pass rate within all rounds, mean prompts to pass (passing runs only),
  mean seconds per run, and mean area / delay / power / PDP of the passing designs.
Table 2, per model: cumulative pass rate after round 1, 2, ... (any cut-off can be read off).
"""
import collections
import csv
import pathlib
import statistics
import sys


def load_runs(path):
    runs = collections.OrderedDict()
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            key = (r["model"], r["task"], r["repeat"])
            if r["round"] == "0":          # a new attempt at this run: keep only the latest one
                runs.pop(key, None)
            runs.setdefault(key, []).append(r)
    return runs


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def mean(values):
    values = [v for v in values if v is not None]
    return round(statistics.mean(values), 2) if values else ""


def summarise(runs):
    table, by_model_rounds = [], collections.defaultdict(list)
    groups = collections.OrderedDict()
    for (model, task, _), rows in runs.items():
        groups.setdefault((model, task), []).append(rows)
    for (model, task), group in groups.items():
        passed = [rows for rows in group if rows[-1]["status"] == "pass"]
        finals = [rows[-1] for rows in passed]
        table.append({
            "model": model, "task": task, "runs": len(group),
            "first_try": round(sum(rows[0]["status"] == "pass" for rows in group) / len(group), 2),
            "pass_any": round(len(passed) / len(group), 2),
            "prompts_to_pass": mean(len(rows) for rows in passed),
            "seconds": mean(sum(num(r["seconds"]) or 0 for r in rows) for rows in group),
            "area_um2": mean(num(r.get("area_um2")) for r in finals),
            "delay_ns": mean(num(r.get("delay_ns")) for r in finals),
            "power_uw": mean(num(r.get("power_uw")) for r in finals),
            "pdp_fj": mean(num(r.get("pdp_fj")) for r in finals),
        })
        for rows in group:
            # round index (0-based) at which the run passed, or None
            by_model_rounds[model].append(len(rows) - 1 if rows[-1]["status"] == "pass" else None)
    max_rounds = max((len(rows) for rows in runs.values()), default=0)
    curve = []
    for model, results in by_model_rounds.items():
        row = {"model": model, "runs": len(results)}
        for k in range(max_rounds):
            row[f"after_{k + 1}"] = round(sum(p is not None and p <= k for p in results) / len(results), 2)
        curve.append(row)
    return table, curve


def markdown(rows):
    if not rows:
        return "(no data)"
    keys = list(rows[0].keys())
    out = ["| " + " | ".join(keys) + " |", "|" + "---|" * len(keys)]
    out += ["| " + " | ".join(str(r.get(k, "")) for k in keys) + " |" for r in rows]
    return "\n".join(out)


if __name__ == "__main__":
    src = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "results.csv")
    table, curve = summarise(load_runs(src))
    print(f"Results from {src}\n\nPer model and task (pass rates are fractions of runs; PPA = mean of passing designs)\n")
    print(markdown(table))
    print("\nCumulative pass rate after each prompt (all tasks)\n")
    print(markdown(curve))
    if table:
        with open("summary.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(table[0].keys()))
            w.writeheader()
            w.writerows(table)
        print("\nwritten: summary.csv")
