// Gold reference design. The module name must differ from the design under test.
module seq1011_ref(input clk, input rst, input in, output detected);
  localparam S0 = 3'd0,   // nothing useful seen
             S1 = 3'd1,   // "1"
             S2 = 3'd2,   // "10"
             S3 = 3'd3,   // "101"
             S4 = 3'd4;   // "1011" -> detected
  reg [2:0] state, next;
  always @(*) begin
    case (state)
      S0: next = in ? S1 : S0;
      S1: next = in ? S1 : S2;
      S2: next = in ? S3 : S0;
      S3: next = in ? S4 : S2;
      S4: next = in ? S1 : S2;   // overlap: trailing "1" restarts the match
      default: next = S0;
    endcase
  end
  always @(posedge clk) begin
    if (rst) state <= S0;
    else     state <= next;
  end
  assign detected = (state == S4);
endmodule
