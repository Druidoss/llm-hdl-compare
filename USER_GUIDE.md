# User guide: writing a task and reading the results

## 1. What a task is

A task is a folder in `specs/`. The model only ever sees `spec.txt` and `header.v`.

| File | Who sees it | What it holds |
|---|---|---|
| `spec.txt` | the model | the behaviour in plain English |
| `header.v` | the model | the exact module line, e.g. `module counter4(input clk, input rst, output reg [3:0] count);` |
| `ref.v` | hidden | a correct design, with `_ref` added to the module name (`counter4_ref`) |
| `tb.v` | hidden | a testbench that runs both designs side by side and prints `PASS n/total` or `FAIL n/total` |
| `checks/bad_*.v` | hidden | designs with typical mistakes; the testbench must catch each one |

## 2. Writing a good specification

- Say every behaviour the testbench checks: widths, signedness, reset type (synchronous or
  asynchronous, active high or low), what happens on overflow, when an output is valid.
- Name ports exactly as in the header and do not describe the implementation.
- Example (`specs/counter4/spec.txt`):

  > A 4-bit up counter with a synchronous, active-high reset. On every rising edge of clk: if rst
  > is 1, count becomes 0; otherwise count increases by 1. After 15 the count wraps around to 0.
  > The reset only takes effect on a rising clock edge: changing rst between clock edges must not change count.

## 3. Writing the testbench

Copy `specs/counter4/tb.v` (sequential) or `specs/adder4/tb.v` (combinational) and change the ports.

- Combinational: try every input if there are 16 bits or fewer, otherwise a few thousand random ones.
- Sequential: change inputs on the **falling** edge and compare outputs both between edges and
  just after each rising edge. This catches asynchronous-reset and Mealy/Moore mistakes.
- Print up to 5 `MISMATCH` lines (these are fed back to the model) and finish with exactly one
  `PASS n/total` or `FAIL n/total` line.
- Add at least one `checks/bad_*.v` with a realistic mistake, then run
  `python harness.py --check-tasks`. Every line must end in `OK`.

## 4. What one run produces

`runs/<model>/<task>/rep<N>/`:

| File | Content |
|---|---|
| `round0_reply.txt` … | the model's full answer in each round |
| `round0_thinking.txt` | its reasoning, if it sent it separately |
| `round0_prompt.txt` | raw-mode models only: the exact prompt |
| `round0_design.v` | the Verilog the harness extracted and tested |
| `round0_lint.txt`, `round0_log.txt` | Verilator warnings; compiler/simulator output (this is what the model is shown next round) |
| `synth/stat.txt`, `synth/sta.txt`, `synth/<top>_net.v` | Yosys cell/area report, OpenSTA timing/power report, gate-level netlist |
| `run.json` | everything above as one record |

`results.csv` gets one row per round:

| Column | Meaning |
|---|---|
| `status` | `pass`, `fail` (wrong behaviour), `compile` (syntax/port error), `no_code`, `timeout`, `sim_error` |
| `passed` / `total` | testbench checks passed |
| `lint_warnings` | Verilator warnings (e.g. width mismatches Icarus ignores) |
| `eval_tokens`, `prompt_tokens`, `seconds`, `thinking_chars` | cost of the reply |
| `synth_status`, `cells`, `area_um2`, `delay_ns`, `slack_ns`, `power_uw`, `pdp_fj` | PPA, for passing designs only |

## 5. Reading the summary

`python summarise.py` prints two tables.

- **Per model and task:** `first_try` (share of runs correct on the first prompt), `pass_any`
  (correct within 5 prompts), `prompts_to_pass` (average, passing runs only), time, and the
  average area, delay, power and power-delay product of the correct designs.
- **Pass rate after each prompt:** `after_1` … `after_5` per model, so you can see how much the
  feedback rounds help and read off any cut-off.

Delay is the worst path at a 10 ns clock (input to output for combinational designs); power is at
input switching activity 0.2. gpt-oss:20b partly runs on the CPU, so its times are not directly
comparable with the other models.
