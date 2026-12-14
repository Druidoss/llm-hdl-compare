// Known-bad design: Mealy output (detected rises in the same cycle as the last 1). Must FAIL.
module seq1011(input clk, input rst, input in, output detected);
  reg [1:0] state;
  always @(posedge clk) begin
    if (rst) state <= 2'd0;
    else case (state)
      2'd0: state <= in ? 2'd1 : 2'd0;
      2'd1: state <= in ? 2'd1 : 2'd2;
      2'd2: state <= in ? 2'd3 : 2'd0;
      2'd3: state <= in ? 2'd1 : 2'd2;
    endcase
  end
  assign detected = (state == 2'd3) && in;
endmodule
