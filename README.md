# Independent Comparison of Open-Source LLMs for Verilog Circuit Design and Synthesis

Final-year Electronic&Computer engineering project, Daniel Szuflicki (supervisor: Rajkumar Sarma).

How good are small open-source large language models (LLM), running on one consumer graphics card,
at designing working digital circuits in Verilog? Does it make sense to repeat simulation runs to improve performance/correctness?
This repository holds the benchmark harness, the tasks and the results.

- **Install and reproduce the benchmark:** [section 5](#5-reproduce-the-benchmark) below.
- **Write your own task and read the outputs:** [USER_GUIDE.md](USER_GUIDE.md).

---

## 1. What the project measures

Each model gets a specification in plain English and a fixed module header, and must write the
Verilog module. The harness then checks the design automatically and, if it is wrong, tells the
model what the tools reported and asks again, for up to 5 prompts in total.

```
spec + header --> model --> extract Verilog --> Verilator lint --> Icarus simulation vs hidden testbench
                    ^                                                     |
                    |      fail: tool output fed back (max 5 prompts)     |
                    +-----------------------------------------------------+
                                                                          | pass
                                                                          v
                                  Yosys + OpenSTA on SkyWater 130 nm: area, delay, power, PDP
```

Research questions:

1. **Correctness:** how many prompts does each model need to reach a correct design, as tasks get harder?
2. **Feedback:** how much do the automatic repair rounds help, and which models use them?
3. **Specialisation:** do Verilog-fine-tuned models beat the general models they were built from?
4. **Hardware quality:** among correct designs, which models produce the smallest, fastest, lowest-power circuits?
5. **Cost:** time, tokens and reasoning length per correct design on one consumer GPU.

What is new: published studies each cover part of this. None combines small models that run on
one consumer GPU, matched base vs Verilog-fine-tuned pairs, an automatic simulator-feedback loop,
and sky130 power/performance/area for every correct design, with repeated, seeded runs.

## 2. The models

All run locally through Ollama at 4-bit precision (Q4_K_M; gpt-oss uses its native MXFP4).
Details of every import, including the template fixes, are in `models.yaml`.

| Model | Size | Type | Built on | Thinks before answering |
|---|---|---|---|---|
| qwen2.5-coder:7b | 7.6B | general code | | no |
| codev-r1-7b | 7.6B | Verilog fine-tune | Qwen2.5-Coder-7B (pair A) | no visible thinking |
| qwen3:8b | 8.2B | general | | yes |
| siliconmind-v1-8b | 8.2B | Verilog fine-tune | Qwen3-8B (pair B) | yes |
| verithoughts-14b | 14.8B | Verilog fine-tune | Qwen3-14B | yes |
| deepseek-coder:6.7b-instruct-q4_K_M | 6.7B | general code | base of RTLCoder (see below) | no |
| gemma4:12b | 11.9B | general | | yes |
| gpt-oss:20b | 20.9B | general (mixture of experts) | | yes |

**RTLCoder-6.7B was replaced after the pilot.** It is a completion model, not a chat model.
Even in raw completion mode with its own prompt format it returned the identical design in every
repair round (0/512 on the adder five times), so it cannot take part in a feedback loop. Its pilot
results are kept as a finding, and DeepSeek-Coder-6.7B, the model RTLCoder was fine-tuned from,
took its place.

The comparison uses equal conditions, not equal sizes: same prompts, settings, tasks and tools for
every model, with results reported by size group. gpt-oss:20b does not fit fully in 12 GB and runs
partly on the CPU, so its times are not directly comparable.

## 3. Tasks

Each task is a folder in `specs/` with the specification, the module header, a hidden gold design,
a hidden self-checking testbench, and known-bad designs the testbench must catch
(`python harness.py --check-tasks`).

| Task | Kind | Testbench |
|---|---|---|
| adder4 | combinational | all 512 input combinations |
| counter4 | sequential, synchronous reset | 300 cycles; reset changed between clock edges, so an asynchronous reset is caught |
| seq1011 | Moore finite-state machine (FSM), overlapping 1011 detector | fixed overlapping stream + 400 random bits with resets |

The main set will follow a complexity ladder (gates, adders, counters and FSMs, small datapaths
such as an ALU, FIFO or UART), drawn from VerilogEval v2 and ResBench plus our own tasks, with
benchmark-derived and own tasks reported separately.

## 4. Pilot results (December 2026)

8 original models plus DeepSeek-Coder x 3 tasks x 1 repeat. Run twice with the same seed: identical results, round for round.
Synthesis of the gold adder: 12 cells, 110.1 µm², 1.48 ns, 10.2 µW, matching a manual LibreLane run.

Prompt on which the design first passed (– = not within 5):

| Model | adder4 | counter4 | seq1011 |
|---|---|---|---|
| gemma4:12b | 1 | 1 | 1 |
| siliconmind-v1-8b | 1 | 1 | 2 |
| verithoughts-14b | 3 | 1 | – (token limit every round) |
| qwen2.5-coder:7b | 1 | 1 | – |
| codev-r1-7b | 1 (larger: 116.4 µm², 11.0 µW) | 1 | – |
| qwen3:8b | 1 | 1 | – |
| gpt-oss:20b | 1 | 1 | – |
| deepseek-coder:6.7b-instruct (added) | – (compile error x5) | 2 | – (compile error x5) |
| rtlcoder-6.7b (replaced) | – | 1 | – |

Early observations:
- The FSM separates the models, while the adder and counter mostly do not, so harder tasks are needed.
- SiliconMind passed the FSM where its base model Qwen3 did not.
- Correct is not the same as efficient: CodeV-R1's correct adder is 6% larger and uses 8% more power.
- Reasoning models sometimes spend the whole 8,192-token reply budget thinking and return no code.
- Models without visible reasoning tend to repeat the same wrong FSM in every repair round.
- DeepSeek-Coder never got past compilation on the adder or the FSM: it assigned to `wire` outputs inside
  an `always` block and used SystemVerilog enum states, and did not fix either from the compiler messages.
- Qwen3 used a SystemVerilog construct (`for (genvar i ...)`) although the prompt asked for Verilog-2005;
  the simulator and synthesis both accept SystemVerilog, so it is counted as correct.

Full per-round data: `results/`. Summary tables: `python summarise.py results/<file>.csv`.

## 5. Reproduce the benchmark

### Hardware and software used

| | |
|---|---|
| PC | Intel i7-8700K, 32 GB RAM, NVIDIA RTX 4070 12 GB, Windows 11 + WSL2 Ubuntu |
| Ollama | 0.40.16 (Windows), reached from WSL at `localhost:11434` |
| OSS CAD Suite | 2026-11-12: Icarus Verilog 14 devel, Verilator 5.055 devel (lint + simulation) |
| LibreLane | in `~/librelane` via nix: Yosys 0.62, OpenSTA 2.7.0 (synthesis + PPA) |
| PDK | sky130A via ciel 8afc8346, `sky130_fd_sc_hd__tt_025C_1v80.lib` |
| Python | 3.12, packages in `requirements.txt` |

### Steps

1. Install the tools above. `iverilog`, `verilator` and `nix` must be on the PATH in Ubuntu.
2. Install the models: `ollama pull` for the library models; the converted fine-tunes are built
   as described in `models.yaml` (llama.cpp conversion to GGUF, Q4_K_M, then `ollama create`).
3. Set up the harness:
   ```bash
   git clone https://github.com/Druidoss/llm-hdl-compare.git && cd llm-hdl-compare
   /usr/bin/python3 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt pytest
   python -m pytest -q tests                              # 17 tests, no models needed
   python harness.py --check-tasks                        # every line ends in OK
   python harness.py --ppa specs/adder4/ref.v adder4_ref  # expect ~110.1 um2, 1.48 ns, 10.2 uW
   ```
4. Run and summarise:
   ```bash
   python harness.py --model gemma4:12b --task specs/seq1011
   python harness.py --model qwen2.5-coder:7b codev-r1-7b qwen3:8b siliconmind-v1-8b verithoughts-14b \
       deepseek-coder:6.7b-instruct-q4_K_M gemma4:12b gpt-oss:20b \
       --task specs/adder4 specs/counter4 specs/seq1011 --repeats 3
   python summarise.py
   ```

### Fixed protocol settings (top of `harness.py`)

| Setting | Value |
|---|---|
| temperature / top_p | 0.2 / 0.95, seed = repeat number |
| context / max reply | 16,384 / 8,192 tokens |
| prompts per run | 5 (first attempt + 4 repair rounds) |
| feedback | Verilator lint + Icarus output, last 2,000 characters |
| reasoning in history | removed before the next round, for every model |
| synthesis | Yosys `synth`, `dfflibmap` + `abc` to sky130_fd_sc_hd, typical corner 25 °C 1.8 V |
| timing / power | OpenSTA, 10 ns clock, input activity 0.2; delay = worst path |

### Repository layout

```
harness.py        the loop: prompt -> extract -> lint -> simulate -> feedback -> synthesise
summarise.py      results.csv -> tables (summary.csv)
scripts/ppa.sh    Yosys + OpenSTA recipe
prompts/          system, first-attempt and feedback prompts, shared by all models
specs/<task>/     spec.txt, header.v, ref.v, tb.v, checks/bad_*.v
tests/            extraction tests from real model replies, tests of the loop and parsers
models.yaml       the models, their sources and import notes
results/          saved results of each campaign
```
