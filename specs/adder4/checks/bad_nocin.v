// Known-bad design: ignores the carry-in. The testbench must report FAIL.
module adder4(input [3:0] a, input [3:0] b, input cin, output [3:0] sum, output cout);
  assign {cout, sum} = a + b;
endmodule
