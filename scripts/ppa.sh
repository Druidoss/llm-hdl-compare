#!/usr/bin/env bash
# Synthesis + PPA for one design on SkyWater 130 nm (sky130_fd_sc_hd, typical corner, 1.8 V, 25 C).
# Run inside LibreLane's environment:  nix develop ~/librelane --command bash scripts/ppa.sh DESIGN TOP OUTDIR [PERIOD_NS] [ACTIVITY]
# Writes OUTDIR/stat.txt (Yosys cells + area), OUTDIR/sta.txt (OpenSTA timing + power), OUTDIR/<TOP>_net.v
set -euo pipefail
DESIGN=$1; TOP=$2; OUT=$3; PERIOD=${4:-10}; ACT=${5:-0.2}
LIB=${LIB:-$(find ~/.ciel -name "sky130_fd_sc_hd__tt_025C_1v80.lib" 2>/dev/null | head -1)}
if [ -z "$LIB" ]; then echo "sky130 liberty file not found under ~/.ciel" >&2; exit 2; fi
mkdir -p "$OUT"; cd "$OUT"

yosys -p "read_verilog -sv $DESIGN; synth -flatten -top $TOP; dfflibmap -liberty $LIB; abc -liberty $LIB; opt_clean; tee -o stat.txt stat -liberty $LIB; write_verilog -noattr ${TOP}_net.v" > yosys.log

cat > sta.tcl <<TCL
read_liberty $LIB
read_verilog ${TOP}_net.v
link_design $TOP
if {[llength [get_ports -quiet clk]] > 0} {
  create_clock -name clk -period $PERIOD [get_ports clk]
  set ck clk
} else {
  create_clock -name vclk -period $PERIOD
  set ck vclk
}
set_input_delay 0 -clock \$ck [all_inputs]
set_output_delay 0 -clock \$ck [all_outputs]
set_power_activity -input -activity $ACT
report_checks -path_delay max
report_power
exit
TCL
sta sta.tcl > sta.txt 2>&1
echo "done: $OUT"
