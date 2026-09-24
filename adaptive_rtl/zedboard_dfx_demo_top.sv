`timescale 1ns/1ps
module zedboard_dfx_demo_top(
    input logic clk_100mhz, btn_reset, btn_start, sw_isolate,
    output logic [7:0] led
);
    wire async_reset = btn_reset | sw_isolate;
    logic [1:0] reset_pipe;
    always_ff @(posedge clk_100mhz or posedge async_reset)
        if(async_reset) reset_pipe<=2'b11; else reset_pipe<={reset_pipe[0],1'b0};
    wire rst_n = ~reset_pipe[1];

    logic core_load_a, core_load_b, core_start;
    logic [2:0] core_load_row, core_load_col;
    logic signed [31:0] core_load_data;
    logic core_busy, core_done, core_result_valid;
    logic [5:0] core_result_index;
    logic [2:0] core_result_row, core_result_col;
    logic signed [64:0] core_result_data;
    logic [1:0] core_rm_id;
    logic demo_ready, pass_latched, fail_latched, done_latched;
    logic signed [64:0] captured_c00;
    logic [6:0] result_seen_count;

    dfx_demo_controller u_demo_controller(
        .clk(clk_100mhz),.rst_n(rst_n),.btn_start(btn_start),.rm_id(core_rm_id),
        .core_busy(core_busy),.core_done(core_done),.core_result_valid(core_result_valid),
        .core_result_index(core_result_index),.core_result_data(core_result_data),
        .core_load_a(core_load_a),.core_load_b(core_load_b),.core_load_row(core_load_row),
        .core_load_col(core_load_col),.core_load_data(core_load_data),.core_start(core_start),
        .ready(demo_ready),.pass_latched(pass_latched),.fail_latched(fail_latched),
        .done_latched(done_latched),.captured_c00(captured_c00),.result_seen_count(result_seen_count)
    );

    rm_int8_8x8 u_tpu_rp(
        .clk(clk_100mhz),.rst_n(rst_n),.load_a(core_load_a),.load_b(core_load_b),
        .load_row(core_load_row),.load_col(core_load_col),.load_data(core_load_data),.start(core_start),
        .busy(core_busy),.done(core_done),.result_valid(core_result_valid),.result_index(core_result_index),
        .result_row(core_result_row),.result_col(core_result_col),.result_data(core_result_data),.rm_id(core_rm_id)
    );

    always_comb begin
        led='0; led[7]=pass_latched; led[6]=fail_latched; led[5]=core_busy; led[4]=demo_ready;
        led[3]=done_latched; led[2]=sw_isolate; led[1:0]=sw_isolate ? 2'b11 : core_rm_id;
    end
endmodule
