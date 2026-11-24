# LLM-for-HDL comparison harness (version 2)

Tested here with simulated model and simulator replies and with the extraction tests
(tests/test_extract.py, built from real replies of CodeV-R1, RTLCoder, SiliconMind and
VeriThoughts). Not yet run against real Ollama and Icarus: do that first with the adder task.

Setup (Ubuntu, inside ~/llm-hdl-compare):

    /usr/bin/python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt pytest
    python -m pytest -q tests
    python harness.py --model qwen2.5-coder:7b --task specs/adder4

Each task folder (specs/<name>/) needs:
  spec.txt   plain-English specification (the only description the model sees)
  header.v   the exact module line the model must use
  ref.v      gold design; its module name must end in _ref
  tb.v       hidden testbench; compares design with ref and prints exactly one line
             "PASS n/total" or "FAIL n/total" (plus up to 5 MISMATCH lines)

Prompt templates in prompts/ use {spec}, {header}, {stage} and {log}.
Fixed protocol settings are at the top of harness.py; change them only before the protocol is frozen.
