#!/usr/bin/env python3
"""LLM-for-HDL evaluation harness, version 2.2 (Verilator lint; module-by-module extraction).

One run = one model, one task, one repeat: up to MAX_ROUNDS attempts with automatic
feedback from the compiler and simulator. Every reply, design and log is saved, and one
row per attempt is appended to results.csv.

Usage (inside ~/llm-hdl-compare, with the virtual environment active):
    python harness.py --model qwen2.5-coder:7b --task specs/adder4
    python harness.py --model rtlcoder-6.7b --task specs/adder4 --repeat 2 --seed 2
"""
import argparse
import csv
import datetime as dt
import json
import pathlib
import re
import subprocess
import time

import requests

# ------------------------------------------------------------------ fixed protocol settings
OLLAMA_URL = "http://localhost:11434/api/chat"
TEMPERATURE = 0.2
TOP_P = 0.95
NUM_CTX = 16384          # context window requested for every model
NUM_PREDICT = 8192       # maximum tokens a model may write per reply
MAX_ROUNDS = 4           # first attempt + 3 feedback rounds
SIM_TIMEOUT_S = 60       # per compile or simulation
MODEL_TIMEOUT_S = 1800   # per model reply
LOG_CHARS = 2000         # how much tool output is fed back to the model
RESULTS = pathlib.Path("results.csv")
FIELDS = ["timestamp", "model", "task", "repeat", "seed", "round", "status", "passed", "total",
          "lint_warnings", "eval_tokens", "prompt_tokens", "seconds", "thinking_chars", "code_found"]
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


# ------------------------------------------------------------------ one run
def run_task(model, task_dir, repeat=1, seed=1, runs_dir="runs", prompts_dir="prompts"):
    task_dir, prompts = pathlib.Path(task_dir), pathlib.Path(prompts_dir)
    header = (task_dir / "header.v").read_text().strip()
    name = header_module_name(header)
    system = (prompts / "system.txt").read_text()
    first = fill((prompts / "first_attempt.txt").read_text(),
                 spec=(task_dir / "spec.txt").read_text().strip(), header=header)
    feedback_t = (prompts / "feedback.txt").read_text()

    safe_model = re.sub(r"[^A-Za-z0-9._-]", "_", model)
    work = pathlib.Path(runs_dir) / safe_model / task_dir.name / f"rep{repeat}"
    work.mkdir(parents=True, exist_ok=True)

    messages = [{"role": "system", "content": system}, {"role": "user", "content": first}]
    rows = []
    for rnd in range(MAX_ROUNDS):
        content, thinking, ev, pr, secs = ask(model, messages, seed)
        (work / f"round{rnd}_reply.txt").write_text(content)
        if thinking:
            (work / f"round{rnd}_thinking.txt").write_text(thinking)
        code = extract_verilog(content, name)
        n_lint, lint_text = 0, ""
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
        rows.append({"timestamp": dt.datetime.now().isoformat(timespec="seconds"), "model": model,
                     "task": task_dir.name, "repeat": repeat, "seed": seed, "round": rnd, "status": status,
                     "passed": passed, "total": total, "lint_warnings": n_lint, "eval_tokens": ev, "prompt_tokens": pr,
                     "seconds": secs, "thinking_chars": len(thinking), "code_found": code is not None})
        print(f"  round {rnd}: {status:9s} {passed}/{total}  {ev} tokens  {secs}s")
        if status == "pass":
            break
        messages += [{"role": "assistant", "content": content},
                     {"role": "user", "content": fill(feedback_t, stage=status, log=log[-LOG_CHARS:])}]

    if RESULTS.exists() and RESULTS.read_text().splitlines()[0] != ",".join(FIELDS):
        raise SystemExit("results.csv has an older column layout: rename it (e.g. results_v2.csv) and rerun")
    new_file = not RESULTS.exists()
    with RESULTS.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            w.writeheader()
        w.writerows(rows)
    (work / "run.json").write_text(json.dumps({"model": model, "task": task_dir.name, "repeat": repeat,
                                               "seed": seed, "rounds": rows}, indent=2))
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Run one model on one task.")
    ap.add_argument("--model", required=True, help="Ollama model name, e.g. qwen2.5-coder:7b")
    ap.add_argument("--task", required=True, help="task folder, e.g. specs/adder4")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    print(f"{a.model} on {a.task} (repeat {a.repeat}, seed {a.seed})")
    rows = run_task(a.model, a.task, a.repeat, a.seed)
    print("result:", rows[-1]["status"], f"after {len(rows)} attempt(s)")
