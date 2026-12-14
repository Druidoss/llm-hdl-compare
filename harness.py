#!/usr/bin/env python3
"""LLM-for-HDL evaluation harness, version 2.3.

New in 2.3: 5 rounds; synthesis + PPA (Yosys + OpenSTA on sky130, via LibreLane's nix
environment) for every passing design; raw completion mode for RTLCoder; thinking counted
for every model and removed from the chat history; several models/tasks/repeats per call;
--check-tasks and --ppa helper modes.

One run = one model, one task, one repeat: up to MAX_ROUNDS attempts with automatic
feedback from the compiler and simulator. Every reply, design and log is saved, and one
row per attempt is appended to results.csv.

Usage (inside ~/llm-hdl-compare, with the virtual environment active):
    python harness.py --check-tasks                      # gold designs pass, known-bad designs fail
    python harness.py --ppa specs/adder4/ref.v adder4_ref  # synthesis only (expect ~110 um2)
    python harness.py --model qwen2.5-coder:7b --task specs/adder4
    python harness.py --model qwen3:8b codev-r1-7b --task specs/adder4 specs/counter4 --repeats 3
"""
import argparse
import csv
import datetime as dt
import json
import os
import shutil
import pathlib
import re
import subprocess
import time

import requests

# ------------------------------------------------------------------ fixed protocol settings
OLLAMA_URL = "http://localhost:11434/api/chat"
OLLAMA_GENERATE_URL = "http://localhost:11434/api/generate"
TEMPERATURE = 0.2
TOP_P = 0.95
NUM_CTX = 16384          # context window requested for every model
NUM_PREDICT = 8192       # maximum tokens a model may write per reply
MAX_ROUNDS = 5           # first attempt + 4 feedback rounds (pass rate recorded after each)
SIM_TIMEOUT_S = 60       # per compile or simulation
MODEL_TIMEOUT_S = 1800   # per model reply
LOG_CHARS = 2000         # how much tool output is fed back to the model
RESULTS = pathlib.Path("results.csv")
FIELDS = ["timestamp", "model", "mode", "task", "repeat", "seed", "round", "status", "passed", "total",
          "lint_warnings", "eval_tokens", "prompt_tokens", "seconds", "thinking_chars", "code_found",
          "synth_status", "cells", "area_um2", "delay_ns", "slack_ns", "power_uw", "pdp_fj"]
SYNTH_FIELDS = FIELDS[-7:]

# Synthesis runs inside LibreLane's nix environment (Yosys 0.62 + OpenSTA, sky130 library).
LIBRELANE_DIR = pathlib.Path(os.environ.get("LIBRELANE_DIR", pathlib.Path.home() / "librelane"))
SYNTH_TIMEOUT_S = 600
CLOCK_PERIOD_NS = 10
INPUT_ACTIVITY = 0.2
HERE = pathlib.Path(__file__).resolve().parent

# Completion models that cannot hold a chat: prompted in raw mode with their own format.
RAW_MODELS = {"rtlcoder-6.7b"}
LINT_FLAGS = ["--lint-only", "-Wall", "-Wno-DECLFILENAME", "-Wno-UNUSEDSIGNAL", "-Wno-UNUSEDPARAM"]


# ------------------------------------------------------------------ model call
def ask(model, messages, seed):
    """Send the conversation to Ollama and return (content, thinking, eval_tokens, prompt_tokens, seconds)."""
    t0 = time.time()
    r = requests.post(OLLAMA_URL, timeout=MODEL_TIMEOUT_S, json={
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": TEMPERATURE, "top_p": TOP_P, "seed": seed,
                    "num_ctx": NUM_CTX, "num_predict": NUM_PREDICT},
    })
    r.raise_for_status()
    data = r.json()
    msg = data.get("message", {})
    return (msg.get("content", ""), msg.get("thinking", "") or "",
            data.get("eval_count", 0), data.get("prompt_eval_count", 0), round(time.time() - t0, 1))


def ask_raw(model, prompt, seed):
    """Raw completion (no chat template). Stops at `endmodule`, which Ollama leaves out of the text."""
    t0 = time.time()
    r = requests.post(OLLAMA_GENERATE_URL, timeout=MODEL_TIMEOUT_S, json={
        "model": model, "prompt": prompt, "raw": True, "stream": False,
        "options": {"temperature": TEMPERATURE, "top_p": TOP_P, "seed": seed,
                    "num_ctx": NUM_CTX, "num_predict": NUM_PREDICT, "stop": ["endmodule"]},
    })
    r.raise_for_status()
    data = r.json()
    return (data.get("response", ""), "", data.get("eval_count", 0), data.get("prompt_eval_count", 0),
            round(time.time() - t0, 1))


def raw_prompt(spec, header, previous=None, log=None):
    """RTLCoder's own instruction format, ending in the module header so the model writes the body."""
    p = f"Please act as a professional verilog designer.\n\n{spec}\n"
    if previous is not None:
        p += (f"\nThe following code does not work:\n{previous}\nTool output:\n{log}\n"
              "\nGive me the complete corrected code.\n\n")
    else:
        p += "\nGive me the complete code.\n\n"
    return p + header + "\n"


def raw_reply_to_code(header, completion):
    """Header + generated body + the `endmodule` that the stop sequence removed."""
    return header + "\n" + completion.rstrip() + "\nendmodule\n"


# ------------------------------------------------------------------ code extraction (same rule for every model)
THINK_BLOCK = re.compile(r"<think>.*?</think>", re.S | re.I)
FENCE = re.compile(r"```[^\n`]*\n(.*?)```", re.S)
CODE_MARK = re.compile(r"CODE:\s*(.*?)(?:CODE END|$)", re.S)
ANY_MODULE = re.compile(r"^[ \t]*module\s+\w+", re.M)   # declarations start a line


def strip_thinking(text):
    """Remove reasoning so draft code inside it is never graded."""
    text = THINK_BLOCK.sub("", text)
    if re.search(r"</think>", text, re.I):          # unmatched or doubled closing tag
        text = re.split(r"</think>", text, flags=re.I)[-1]
    if re.search(r"<think>", text, re.I):           # thinking never closed: nothing usable after it
        text = re.split(r"<think>", text, flags=re.I)[0]
    return text


def thinking_length(content, thinking_field):
    """Characters of reasoning, whether sent separately (Qwen3, Gemma, gpt-oss) or inline in <think> tags."""
    inline = len(content) - len(strip_thinking(content))
    return len(thinking_field) + max(inline, 0)


MODULE_BLOCK = re.compile(r"^[ \t]*module\s+(\w+).*?\bendmodule\b", re.S | re.M)


def module_span(segment):
    """Keep only complete `module ... endmodule` blocks, dropping any text between them.

    If the same module is defined more than once (a model repeating itself), the LAST
    definition is kept. Helper modules with other names are kept, in order.
    """
    last = {}
    for m in MODULE_BLOCK.finditer(segment):
        last[m.group(1)] = m.group(0)
    if not last:
        return None
    return "\n\n".join(last.values()).strip() + "\n"


def extract_verilog(reply, module_name):
    """Return the design to grade, or None.

    1. Drop any <think>...</think> reasoning.
    2. Candidate segments, in order: fenced code blocks, then CODE: ... CODE END blocks,
       then (if neither exists) the whole reply as plain text.
    3. Take the LAST segment that declares `module <module_name>`; if none does, the last
       segment that declares any module (it will then fail to compile against the testbench,
       and the model is told why).
    4. Within it, keep only complete module blocks (last definition of each name).
    """
    text = strip_thinking(reply)
    segments = FENCE.findall(text) + CODE_MARK.findall(text)
    if not segments:
        segments = [text]
    named = re.compile(r"^[ \t]*module\s+" + re.escape(module_name) + r"\b", re.M)
    for pattern in (named, ANY_MODULE):
        for seg in reversed(segments):
            if pattern.search(seg):
                code = module_span(seg)
                if code:
                    return code
    return None


# ------------------------------------------------------------------ simulation
def simulate(design_path, task_dir, work):
    """Compile design + gold reference + testbench with Icarus and run it.

    Returns (status, log, passed, total) with status one of:
    pass, fail, compile, timeout, sim_error.
    """
    sim_out = work / "sim.out"
    try:
        comp = subprocess.run(
            ["iverilog", "-g2012", "-o", str(sim_out), str(design_path),
             str(task_dir / "ref.v"), str(task_dir / "tb.v")],
            capture_output=True, text=True, timeout=SIM_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return "timeout", "Compilation did not finish in time.", 0, 0
    if comp.returncode != 0:
        return "compile", comp.stderr + comp.stdout, 0, 0
    try:
        run = subprocess.run(["vvp", "-n", str(sim_out)], capture_output=True, text=True, timeout=SIM_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return "timeout", f"Simulation did not finish within {SIM_TIMEOUT_S} seconds.", 0, 0
    out = run.stdout + run.stderr
    m = re.search(r"\b(PASS|FAIL) (\d+)/(\d+)", out)
    if not m:
        return "sim_error", out, 0, 0
    return ("pass" if m.group(1) == "PASS" else "fail"), out, int(m.group(2)), int(m.group(3))


def lint(design_path, top):
    """Verilator lint on the design alone. Returns (number of warnings/errors, their text)."""
    try:
        r = subprocess.run(["verilator", *LINT_FLAGS, "--top-module", top, str(design_path)],
                           capture_output=True, text=True, timeout=SIM_TIMEOUT_S)
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        return -1, f"lint not run: {e}"
    lines = [ln for ln in (r.stderr + r.stdout).splitlines() if ln.startswith(("%Warning", "%Error"))]
    issues = [ln for ln in lines if not ln.startswith("%Error: Exiting due to")]
    return len(issues), "\n".join(issues)


# ------------------------------------------------------------------ prompts
def fill(template, **values):
    """Replace {name} placeholders without touching other braces (Verilog uses {a, b})."""
    for k, v in values.items():
        template = template.replace("{" + k + "}", v)
    return template


def header_module_name(header):
    m = re.search(r"\bmodule\s+(\w+)", header)
    if not m:
        raise ValueError("header.v must contain the module line")
    return m.group(1)


# ------------------------------------------------------------------ synthesis and PPA
def parse_yosys_stat(text):
    """Cell count and area (um2) from `stat -liberty` (old and new Yosys layouts)."""
    area = re.search(r"Chip area for (?:top )?module[^:]*:\s*([\d.]+)", text)
    cells = (re.search(r"Number of cells:\s+(\d+)", text)
             or re.search(r"^\s*(\d+)\s+[\d.eE+-]+\s+cells\s*$", text, re.M)
             or re.search(r"^\s*(\d+)\s+cells\s*$", text, re.M))
    return (int(cells.group(1)) if cells else None, float(area.group(1)) if area else None)


def parse_sta(text):
    """Worst-path arrival time (ns), worst slack (ns) and total power (uW) from OpenSTA output."""
    arrival = re.search(r"^\s*(-?[\d.]+)\s+data arrival time", text, re.M)
    slack = re.search(r"^\s*(-?[\d.]+)\s+slack \((?:MET|VIOLATED)\)", text, re.M)
    power = re.search(r"^Total\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)", text, re.M)
    return (float(arrival.group(1)) if arrival else None,
            float(slack.group(1)) if slack else None,
            float(power.group(4)) * 1e6 if power else None)


def synthesise(design_path, top, out_dir):
    """Run scripts/ppa.sh inside LibreLane's nix environment. Returns a dict of SYNTH_FIELDS."""
    res = {k: "" for k in SYNTH_FIELDS}
    if shutil.which("nix") is None or not (LIBRELANE_DIR / "flake.nix").exists():
        res["synth_status"] = "not_run"
        return res
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = ["nix", "develop", str(LIBRELANE_DIR), "--command", "bash", str(HERE / "scripts" / "ppa.sh"),
           str(pathlib.Path(design_path).resolve()), top, str(out_dir.resolve()),
           str(CLOCK_PERIOD_NS), str(INPUT_ACTIVITY)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=SYNTH_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        res["synth_status"] = "timeout"
        return res
    (out_dir / "synth_log.txt").write_text(r.stdout + r.stderr)
    stat = (out_dir / "stat.txt").read_text() if (out_dir / "stat.txt").exists() else ""
    sta = (out_dir / "sta.txt").read_text() if (out_dir / "sta.txt").exists() else ""
    cells, area = parse_yosys_stat(stat)
    delay, slack, power = parse_sta(sta)
    if r.returncode != 0 or area is None:
        res["synth_status"] = "synth_fail"
        return res
    res.update(synth_status="ok" if None not in (delay, power) else "sta_fail",
               cells=cells if cells is not None else "", area_um2=round(area, 3),
               delay_ns="" if delay is None else round(delay, 3),
               slack_ns="" if slack is None else round(slack, 3),
               power_uw="" if power is None else round(power, 3),
               pdp_fj="" if None in (delay, power) else round(delay * power, 3))
    return res


# ------------------------------------------------------------------ one run
def save_row(rows):
    if RESULTS.exists() and RESULTS.read_text().splitlines()[0] != ",".join(FIELDS):
        raise SystemExit("results.csv has an older column layout: rename it (e.g. results_v2.2.csv) and rerun")
    new_file = not RESULTS.exists()
    with RESULTS.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            w.writeheader()
        w.writerows(rows)


def run_task(model, task_dir, repeat=1, seed=1, runs_dir="runs", prompts_dir="prompts", synth=True):
    task_dir, prompts = pathlib.Path(task_dir), pathlib.Path(prompts_dir)
    header = (task_dir / "header.v").read_text().strip()
    spec = (task_dir / "spec.txt").read_text().strip()
    name = header_module_name(header)
    raw = model in RAW_MODELS
    system = (prompts / "system.txt").read_text()
    first = fill((prompts / "first_attempt.txt").read_text(), spec=spec, header=header)
    feedback_t = (prompts / "feedback.txt").read_text()

    safe_model = re.sub(r"[^A-Za-z0-9._-]", "_", model)
    work = pathlib.Path(runs_dir) / safe_model / task_dir.name / f"rep{repeat}"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    messages = [{"role": "system", "content": system}, {"role": "user", "content": first}]
    prompt = raw_prompt(spec, header)
    rows = []
    for rnd in range(MAX_ROUNDS):
        if raw:
            (work / f"round{rnd}_prompt.txt").write_text(prompt)
            content, thinking, ev, pr, secs = ask_raw(model, prompt, seed)
            reply_for_extraction = raw_reply_to_code(header, content)
        else:
            content, thinking, ev, pr, secs = ask(model, messages, seed)
            reply_for_extraction = content
        (work / f"round{rnd}_reply.txt").write_text(content)
        if thinking:
            (work / f"round{rnd}_thinking.txt").write_text(thinking)
        code = extract_verilog(reply_for_extraction, name)
        n_lint = 0
        if code is None:
            status, log, passed, total = ("no_code", "No Verilog module was found in your reply. "
                                          f"Reply with the complete module `{name}`.", 0, 0)
        else:
            design = work / f"round{rnd}_design.v"
            design.write_text(code)
            n_lint, lint_text = lint(design, name)
            (work / f"round{rnd}_lint.txt").write_text(lint_text)
            status, log, passed, total = simulate(design, task_dir, work)
            if status != "pass" and n_lint > 0:
                log = "Lint warnings (Verilator):\n" + lint_text[:LOG_CHARS // 2] + "\n\nSimulation:\n" + log
        (work / f"round{rnd}_log.txt").write_text(log)
        row = {"timestamp": dt.datetime.now().isoformat(timespec="seconds"), "model": model,
               "mode": "raw" if raw else "chat", "task": task_dir.name, "repeat": repeat, "seed": seed,
               "round": rnd, "status": status, "passed": passed, "total": total, "lint_warnings": n_lint,
               "eval_tokens": ev, "prompt_tokens": pr, "seconds": secs,
               "thinking_chars": thinking_length(content, thinking), "code_found": code is not None,
               **{k: "" for k in SYNTH_FIELDS}}
        if status == "pass" and synth:
            row.update(synthesise(design, name, work / "synth"))
        rows.append(row)
        extra = f"  area {row['area_um2']} um2, delay {row['delay_ns']} ns, power {row['power_uw']} uW" \
            if row["synth_status"] == "ok" else (f"  synthesis: {row['synth_status']}" if row["synth_status"] else "")
        print(f"  round {rnd}: {status:9s} {passed}/{total}  {ev} tokens  {secs}s{extra}")
        if status == "pass":
            break
        fb_log = log[-LOG_CHARS:]
        if raw:
            prompt = raw_prompt(spec, header, previous=code or content, log=fb_log)
        else:
            # Thinking is never sent back: only the visible answer goes into the history.
            messages += [{"role": "assistant", "content": strip_thinking(content).strip() or content},
                         {"role": "user", "content": fill(feedback_t, stage=status, log=fb_log)}]

    save_row(rows)
    (work / "run.json").write_text(json.dumps({"model": model, "task": task_dir.name, "repeat": repeat,
                                               "seed": seed, "rounds": rows}, indent=2))
    return rows


# ------------------------------------------------------------------ helper modes
def gold_as_design(task_dir, work):
    """The reference design renamed to the module name the testbench expects."""
    task_dir = pathlib.Path(task_dir)
    name = header_module_name((task_dir / "header.v").read_text())
    text = re.sub(r"\bmodule\s+" + re.escape(name) + r"_ref\b", f"module {name}", (task_dir / "ref.v").read_text())
    path = pathlib.Path(work) / f"{name}_gold.v"
    path.write_text(text)
    return path


def check_tasks(spec_root="specs"):
    """Every gold design must PASS its testbench; every checks/bad_*.v must not. Returns True if all good."""
    ok = True
    for task in sorted(p for p in pathlib.Path(spec_root).iterdir() if (p / "tb.v").exists()):
        work = pathlib.Path("runs") / "_checks" / task.name
        work.mkdir(parents=True, exist_ok=True)
        status, log, passed, total = simulate(gold_as_design(task, work), task, work)
        good = status == "pass"
        ok &= good
        print(f"{task.name:12s} gold      {status:9s} {passed}/{total}  {'OK' if good else 'PROBLEM'}")
        if not good:
            print("   " + log.strip().replace("\n", "\n   "))
        for bad in sorted((task / "checks").glob("bad_*.v")):
            status, log, passed, total = simulate(bad, task, work)
            good = status != "pass"
            ok &= good
            print(f"{task.name:12s} {bad.stem:9s} {status:9s} {passed}/{total}  "
                  f"{'OK (caught)' if good else 'PROBLEM: testbench did not catch it'}")
    return ok


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Run models on tasks.")
    ap.add_argument("--model", nargs="+", help="Ollama model name(s), e.g. qwen2.5-coder:7b")
    ap.add_argument("--task", nargs="+", help="task folder(s), e.g. specs/adder4")
    ap.add_argument("--repeats", type=int, default=1, help="repeats 1..N, seed = repeat number")
    ap.add_argument("--repeat", type=int, help="run only this repeat (seed = repeat unless --seed)")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--no-synth", action="store_true", help="skip synthesis/PPA")
    ap.add_argument("--check-tasks", action="store_true", help="check gold and known-bad designs")
    ap.add_argument("--ppa", nargs=2, metavar=("DESIGN", "TOP"), help="synthesis + PPA of one file only")
    a = ap.parse_args()

    if a.check_tasks:
        raise SystemExit(0 if check_tasks() else 1)
    if a.ppa:
        out = pathlib.Path("runs") / "_ppa" / a.ppa[1]
        print(json.dumps(synthesise(a.ppa[0], a.ppa[1], out), indent=2), f"\n(files in {out})")
        raise SystemExit(0)
    if not (a.model and a.task):
        ap.error("--model and --task are needed (or use --check-tasks / --ppa)")
    reps = [a.repeat] if a.repeat else range(1, a.repeats + 1)
    for model in a.model:
        for task in a.task:
            for rep in reps:
                seed = a.seed if a.seed is not None else rep
                print(f"{model} on {task} (repeat {rep}, seed {seed})")
                rows = run_task(model, task, rep, seed, synth=not a.no_synth)
                print("result:", rows[-1]["status"], f"after {len(rows)} attempt(s)")
