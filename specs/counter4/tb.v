`timescale 1ns/1ps
// Hidden testbench: compares counter4 with counter4_ref for 300 clock cycles.
// rst changes on the FALLING clock edge and the outputs are checked 1 ns later,
// so a design with an asynchronous reset (resets before the next rising edge) fails.
module tb;
  reg        clk = 0, rst = 1;
  wire [3:0] count, count_ref;
  integer    cyc, errors, total, seed;

  counter4     dut (.clk(clk), .rst(rst), .count(count));
  counter4_ref gold(.clk(clk), .rst(rst), .count(count_ref));

  always #5 clk = ~clk;              // rising edges at 5, 15, 25, ... ns

  task check;
    begin
      total = total + 1;
      if (count !== count_ref) begin
        errors = errors + 1;
        if (errors <= 5)
          $display("MISMATCH time=%0t rst=%b expected count=%0d got=%0d", $time, rst, count_ref, count);
      end
    end
  endtask

  initial begin
    errors = 0; total = 0; seed = 1;
    @(posedge clk); @(posedge clk); #1;   // two clocks in reset
    check;
    for (cyc = 0; cyc < 300; cyc = cyc + 1) begin
      @(negedge clk);
      if (cyc >= 100 && cyc < 140) rst = 0;          // long run: the count must wrap past 15
      else rst = (($random(seed) & 15) == 0);       // otherwise reset about 1 cycle in 16
      #1 check;                                     // between edges: count must not have changed
      @(posedge clk); #1 check;                     // after the edge
    end
    if (errors == 0) $display("PASS %0d/%0d", total, total);
    else             $display("FAIL %0d/%0d", total - errors, total);
    $finish;
  end
endmodule
