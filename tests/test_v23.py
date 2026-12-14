"""Tests for the version 2.3 additions: PPA parsing, thinking count, raw mode, the run loop, the summary."""
import csv
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import harness
import summarise

STAT_NEW = r"""
=== adder4 ===

        +----------Local Count, excluding submodules.
        |        +-Local Area, excluding submodules.
        |        |
       26        - wires
       12  110.106 cells
        4   30.029   sky130_fd_sc_hd__maj3_1
        8   80.077   sky130_fd_sc_hd__xnor2_1

   Chip area for module '\adder4': 110.105600
"""

STAT_OLD = r"""
=== adder4 ===
   Number of wires:                 26
   Number of cells:                 12
     sky130_fd_sc_hd__maj3_1         4
     sky130_fd_sc_hd__xnor2_1        8
   Chip area for module '\adder4': 110.105600
"""

STA = """Startpoint: cin (input port clocked by vclk)
Endpoint: cout (output port clocked by vclk)
Path Group: vclk
Path Type: max

  Delay    Time   Description
---------------------------------------------------------
   0.00    0.00   clock vclk (rise edge)
   0.00    0.00 v input external delay
   0.00    0.00 v cin (in)
   1.48    1.48 v cout (out)
           1.48   data arrival time

  10.00   10.00   clock vclk (rise edge)
          10.00   data required time
---------------------------------------------------------
          10.00   data required time
          -1.48   data arrival time
---------------------------------------------------------
           8.52   slack (MET)

Group                  Internal  Switching    Leakage      Total
                          Power      Power      Power      Power (Watts)
----------------------------------------------------------------
Sequential             0.00e+00   0.00e+00   0.00e+00   0.00e+00   0.0%
Combinational          6.03e-06   4.17e-06   1.13e-10   1.02e-05 100.0%
----------------------------------------------------------------
Total                  6.03e-06   4.17e-06   1.13e-10   1.02e-05 100.0%
"""


def test_yosys_stat_both_layouts():
    assert harness.parse_yosys_stat(STAT_NEW) == (12, 110.1056)
    assert harness.parse_yosys_stat(STAT_OLD) == (12, 110.1056)


def test_sta_matches_adder_reference():
    delay, slack, power = harness.parse_sta(STA)
    assert (delay, slack) == (1.48, 8.52)
    assert abs(power - 10.2) < 1e-9
    assert abs(delay * power - 15.1) < 0.01          # PDP in fJ


def test_thinking_counted_both_ways():
    assert harness.thinking_length("answer", "abcd") == 4                     # separate field
    inline = "<think>abcdefgh</think>answer"
    assert harness.thinking_length(inline, "") == len(inline) - len("answer")  # SiliconMind / VeriThoughts
    assert harness.thinking_length("answer", "") == 0


def test_raw_mode_prompt_and_code():
    header = "module adder4(input [3:0] a, input [3:0] b, input cin, output [3:0] sum, output cout);"
    p = harness.raw_prompt("A 4-bit adder.", header)
    assert p.startswith("Please act as a professional verilog designer.") and p.endswith(header + "\n")
    code = harness.extract_verilog(harness.raw_reply_to_code(header, "  assign {cout, sum} = a + b + cin;\n"), "adder4")
    assert code.strip().startswith("module adder4(") and code.strip().endswith("endmodule")
    p2 = harness.raw_prompt("A 4-bit adder.", header, previous=code, log="FAIL 256/512")
    assert "does not work" in p2 and "FAIL 256/512" in p2 and p2.endswith(header + "\n")


def _fake_run(tmp_path, monkeypatch, model, replies, statuses):
    """Run run_task with the model, simulator, lint and synthesis replaced by fakes."""
    calls = {"chat": [], "raw": []}

    def ask(m, messages, seed):
        calls["chat"].append([dict(x) for x in messages])
        return replies.pop(0), "", 10, 5, 1.0

    def ask_raw(m, prompt, seed):
        calls["raw"].append(prompt)
        return replies.pop(0), "", 10, 5, 1.0

    def simulate(design, task_dir, work):
        s = statuses.pop(0)
        return s, f"{s.upper()} log", (512 if s == "pass" else 0), 512

    monkeypatch.setattr(harness, "ask", ask)
    monkeypatch.setattr(harness, "ask_raw", ask_raw)
    monkeypatch.setattr(harness, "simulate", simulate)
    monkeypatch.setattr(harness, "lint", lambda d, t: (0, ""))
    monkeypatch.setattr(harness, "synthesise", lambda d, t, o: {
        "synth_status": "ok", "cells": 12, "area_um2": 110.106, "delay_ns": 1.48,
        "slack_ns": 8.52, "power_uw": 10.2, "pdp_fj": 15.1})
    monkeypatch.setattr(harness, "RESULTS", tmp_path / "results.csv")
    root = pathlib.Path(__file__).resolve().parents[1]
    rows = harness.run_task(model, root / "specs" / "adder4", runs_dir=tmp_path / "runs",
                            prompts_dir=root / "prompts")
    return rows, calls


GOOD = "```verilog\nmodule adder4(input [3:0] a, input [3:0] b, input cin, output [3:0] sum, output cout);\n" \
       "  assign {cout, sum} = a + b + cin;\nendmodule\n```"


def test_chat_loop_strips_thinking_and_synthesises(tmp_path, monkeypatch):
    first = "<think>long reasoning</think>" + GOOD
    rows, calls = _fake_run(tmp_path, monkeypatch, "siliconmind-v1-8b", [first, GOOD], ["fail", "pass"])
    assert [r["status"] for r in rows] == ["fail", "pass"]
    history = calls["chat"][1]
    assert history[2]["role"] == "assistant" and "<think>" not in history[2]["content"]
    assert rows[0]["thinking_chars"] > 0 and rows[0]["synth_status"] == ""
    assert rows[1]["area_um2"] == 110.106 and rows[1]["mode"] == "chat"
    with open(tmp_path / "results.csv") as f:
        assert len(list(csv.DictReader(f))) == 2


def test_raw_mode_for_rtlcoder(tmp_path, monkeypatch):
    body = "  assign {cout, sum} = a + b + cin;\n"
    rows, calls = _fake_run(tmp_path, monkeypatch, "rtlcoder-6.7b", [body, body], ["fail", "pass"])
    assert rows[0]["mode"] == "raw" and len(calls["raw"]) == 2 and not calls["chat"]
    assert "does not work" in calls["raw"][1]


def test_five_rounds_then_stop(tmp_path, monkeypatch):
    rows, _ = _fake_run(tmp_path, monkeypatch, "qwen3:8b", [GOOD] * 5, ["fail"] * 5)
    assert len(rows) == harness.MAX_ROUNDS == 5


def test_summary_tables(tmp_path):
    path = tmp_path / "r.csv"
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=harness.FIELDS)
        w.writeheader()
        base = {k: "" for k in harness.FIELDS}
        # run 1: pass on round 0; run 2: fail then pass on round 1; run 3: never passes (2 rounds shown)
        # run 2 appears twice (rerun): only the latest copy may count
        for rep, statuses in (("1", ["pass"]), ("2", ["fail", "fail"]), ("2", ["fail", "pass"]), ("3", ["fail", "fail"])):
            for i, s in enumerate(statuses):
                w.writerow({**base, "model": "m", "task": "t", "repeat": rep, "round": i, "status": s,
                            "seconds": "2", "area_um2": "100" if s == "pass" else ""})
    table, curve = summarise.summarise(summarise.load_runs(path))
    assert table[0]["first_try"] == 0.33 and table[0]["pass_any"] == 0.67
    assert table[0]["prompts_to_pass"] == 1.5 and table[0]["area_um2"] == 100
    assert curve[0]["after_1"] == 0.33 and curve[0]["after_2"] == 0.67
