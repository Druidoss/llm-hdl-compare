// Gold reference design. The module name must differ from the design under test.
module adder4_ref(input [3:0] a, input [3:0] b, input cin,
                  output [3:0] sum, output cout);
  assign {cout, sum} = a + b + cin;
endmodule
