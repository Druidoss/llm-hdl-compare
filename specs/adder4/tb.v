`timescale 1ns/1ps
// Hidden testbench: compares the model's adder4 with adder4_ref on all 512 inputs.
module tb;
  reg  [3:0] a, b;
  reg        cin;
  wire [3:0] sum, sum_ref;
  wire       cout, cout_ref;
  integer i, errors, total;

  adder4     dut (.a(a), .b(b), .cin(cin), .sum(sum),     .cout(cout));
  adder4_ref gold(.a(a), .b(b), .cin(cin), .sum(sum_ref), .cout(cout_ref));

  initial begin
    errors = 0; total = 0;
    for (i = 0; i < 512; i = i + 1) begin
      {a, b, cin} = i[8:0];
      #1;
      total = total + 1;
      if ({cout, sum} !== {cout_ref, sum_ref}) begin
        errors = errors + 1;
        if (errors <= 5)
          $display("MISMATCH a=%0d b=%0d cin=%0d expected=%0d got=%0d",
                   a, b, cin, {cout_ref, sum_ref}, {cout, sum});
      end
    end
    if (errors == 0) $display("PASS %0d/%0d", total, total);
    else             $display("FAIL %0d/%0d", total - errors, total);
    $finish;
  end
endmodule
