`timescale 1ns/1ps
// Hidden testbench: compares seq1011 with seq1011_ref. Starts with a fixed stream that has
// overlapping matches (1011011, 10111011), then 400 random bits with occasional resets.
// Inputs change on the falling edge; outputs are checked between edges and after each rising edge.
module tb;
  reg  clk = 0, rst = 1, in = 0;
  wire detected, detected_ref;
  integer cyc, errors, total, seed;
  reg [15:0] pattern;

  seq1011     dut (.clk(clk), .rst(rst), .in(in), .detected(detected));
  seq1011_ref gold(.clk(clk), .rst(rst), .in(in), .detected(detected_ref));

  always #5 clk = ~clk;

  task check;
    begin
      total = total + 1;
      if (detected !== detected_ref) begin
        errors = errors + 1;
        if (errors <= 5)
          $display("MISMATCH time=%0t rst=%b in=%b expected detected=%b got=%b",
                   $time, rst, in, detected_ref, detected);
      end
    end
  endtask

  initial begin
    errors = 0; total = 0; seed = 7;
    pattern = 16'b1011011_10111011_0;
    @(posedge clk); @(posedge clk); #1;
    check;
    @(negedge clk) rst = 0;
    for (cyc = 15; cyc >= 0; cyc = cyc - 1) begin
      @(negedge clk) in = pattern[cyc];
      #1 check;
      @(posedge clk); #1 check;
    end
    for (cyc = 0; cyc < 400; cyc = cyc + 1) begin
      @(negedge clk);
      in  = $random(seed);
      rst = (($random(seed) & 31) == 0);
      #1 check;
      @(posedge clk); #1 check;
    end
    if (errors == 0) $display("PASS %0d/%0d", total, total);
    else             $display("FAIL %0d/%0d", total - errors, total);
    $finish;
  end
endmodule
