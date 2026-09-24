`timescale 1ns/1ps
module dfx_demo_controller (
    input logic clk, rst_n, btn_start,
    input logic [1:0] rm_id,
    input logic core_busy, core_done, core_result_valid,
    input logic [5:0] core_result_index,
    input logic signed [64:0] core_result_data,
    output logic core_load_a, core_load_b,
    output logic [2:0] core_load_row, core_load_col,
    output logic signed [31:0] core_load_data,
    output logic core_start,
    output logic ready, pass_latched, fail_latched, done_latched,
    output logic signed [64:0] captured_c00,
    output logic [6:0] result_seen_count
);
    logic start_meta, start_sync, start_delay, start_pulse;
    typedef enum logic [1:0] {DEMO_LOAD_A, DEMO_LOAD_B, DEMO_READY, DEMO_WAIT} demo_state_t;
    demo_state_t demo_state;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            start_meta<=0; start_sync<=0; start_delay<=0;
        end else begin
            start_meta<=btn_start; start_sync<=start_meta; start_delay<=start_sync;
        end
    end
    assign start_pulse = start_sync && !start_delay;
    assign ready = (demo_state == DEMO_READY);

    function automatic logic signed [31:0] demo_a00(input logic [1:0] id);
        case(id) 2'b00:demo_a00=32'sd7; 2'b01:demo_a00=32'sd1000;
                 2'b10:demo_a00=32'sd70000; default:demo_a00=0; endcase
    endfunction
    function automatic logic signed [31:0] demo_b00(input logic [1:0] id);
        case(id) 2'b00:demo_b00=-32'sd3; 2'b01:demo_b00=-32'sd700;
                 2'b10:demo_b00=32'sd70000; default:demo_b00=0; endcase
    endfunction
    function automatic logic signed [64:0] expected_result(input logic [1:0] id,input logic [5:0] idx);
        if (idx != 0) expected_result=65'sd0;
        else case(id) 2'b00:expected_result=-65'sd21; 2'b01:expected_result=-65'sd700000;
                      2'b10:expected_result=65'sd4900000000; default:expected_result=0; endcase
    endfunction
    function automatic logic [6:0] expected_count(input logic [1:0] id);
        case(id) 2'b00:expected_count=7'd64; 2'b01:expected_count=7'd16;
                 2'b10:expected_count=7'd4; default:expected_count=0; endcase
    endfunction

    always_comb begin
        core_load_a=0; core_load_b=0; core_load_row=0; core_load_col=0; core_load_data=0; core_start=0;
        case(demo_state)
            DEMO_LOAD_A: begin core_load_a=1; core_load_data=demo_a00(rm_id); end
            DEMO_LOAD_B: begin core_load_b=1; core_load_data=demo_b00(rm_id); end
            DEMO_READY: if (rm_id != 2'b11) core_start=start_pulse;
            default: ;
        endcase
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            demo_state<=DEMO_LOAD_A; pass_latched<=0; fail_latched<=0; done_latched<=0;
            captured_c00<='0; result_seen_count<=0;
        end else case(demo_state)
            DEMO_LOAD_A: demo_state<=DEMO_LOAD_B;
            DEMO_LOAD_B: demo_state<=DEMO_READY;
            DEMO_READY: if(start_pulse) begin
                pass_latched<=0; fail_latched<=0; done_latched<=0; captured_c00<='0; result_seen_count<=0;
                if(rm_id==2'b11) begin fail_latched<=1; done_latched<=1; end
                else demo_state<=DEMO_WAIT;
            end
            DEMO_WAIT: begin
                if(core_result_valid) begin
                    result_seen_count<=result_seen_count+1'b1;
                    if(core_result_index==0) captured_c00<=$signed(core_result_data);
                    if($signed(core_result_data)!==expected_result(rm_id,core_result_index)) fail_latched<=1;
                end
                if(core_done) begin
                    done_latched<=1;
                    if(!fail_latched && result_seen_count==expected_count(rm_id)) pass_latched<=1;
                    else begin pass_latched<=0; fail_latched<=1; end
                    demo_state<=DEMO_READY;
                end
            end
            default: demo_state<=DEMO_LOAD_A;
        endcase
    end
endmodule
