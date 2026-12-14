// Known-bad design: does not count overlapping sequences. Must FAIL.
module seq1011(input clk, input rst, input in, output detected);
  reg [2:0] state, next;
  always @(*) begin
    case (state)
      3'd0: next = in ? 3'd1 : 3'd0;
      3'd1: next = in ? 3'd1 : 3'd2;
      3'd2: next = in ? 3'd3 : 3'd0;
      3'd3: next = in ? 3'd4 : 3'd2;
      3'd4: next = in ? 3'd1 : 3'd0;
      default: next = 3'd0;
    endcase
  end
  always @(posedge clk) state <= rst ? 3'd0 : next;
  assign detected = (state == 3'd4);
endmodule
