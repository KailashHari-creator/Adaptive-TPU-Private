`timescale 1ns/1ps

// Reconstructed from the verified PS-controlled DFX milestone.
// Requires a Vivado block-design wrapper named ps_ctrl_wrapper.
// See recovery/RECOVERY_GUIDE.md for the block-design ports and build steps.

module ps_tpu_top (
    inout  wire [14:0] DDR_addr,
    inout  wire [2:0]  DDR_ba,
    inout  wire        DDR_cas_n,
    inout  wire        DDR_ck_n,
    inout  wire        DDR_ck_p,
    inout  wire        DDR_cke,
    inout  wire        DDR_cs_n,
    inout  wire [3:0]  DDR_dm,
    inout  wire [31:0] DDR_dq,
    inout  wire [3:0]  DDR_dqs_n,
    inout  wire [3:0]  DDR_dqs_p,
    inout  wire        DDR_odt,
    inout  wire        DDR_ras_n,
    inout  wire        DDR_reset_n,
    inout  wire        DDR_we_n,

    inout  wire        FIXED_IO_ddr_vrn,
    inout  wire        FIXED_IO_ddr_vrp,
    inout  wire [53:0] FIXED_IO_mio,
    inout  wire        FIXED_IO_ps_clk,
    inout  wire        FIXED_IO_ps_porb,
    inout  wire        FIXED_IO_ps_srstb
);

    wire        pl_clk;
    wire [0:0]  pl_resetn;
    wire [7:0]  ps_command;
    wire [7:0]  pl_status;

    ps_ctrl_wrapper u_ps (
        .DDR_addr           (DDR_addr),
        .DDR_ba             (DDR_ba),
        .DDR_cas_n          (DDR_cas_n),
        .DDR_ck_n           (DDR_ck_n),
        .DDR_ck_p           (DDR_ck_p),
        .DDR_cke            (DDR_cke),
        .DDR_cs_n           (DDR_cs_n),
        .DDR_dm             (DDR_dm),
        .DDR_dq             (DDR_dq),
        .DDR_dqs_n          (DDR_dqs_n),
        .DDR_dqs_p          (DDR_dqs_p),
        .DDR_odt            (DDR_odt),
        .DDR_ras_n          (DDR_ras_n),
        .DDR_reset_n        (DDR_reset_n),
        .DDR_we_n           (DDR_we_n),

        .FIXED_IO_ddr_vrn   (FIXED_IO_ddr_vrn),
        .FIXED_IO_ddr_vrp   (FIXED_IO_ddr_vrp),
        .FIXED_IO_mio       (FIXED_IO_mio),
        .FIXED_IO_ps_clk    (FIXED_IO_ps_clk),
        .FIXED_IO_ps_porb   (FIXED_IO_ps_porb),
        .FIXED_IO_ps_srstb  (FIXED_IO_ps_srstb),

        .pl_clk             (pl_clk),
        .pl_resetn          (pl_resetn),
        .pl_status_tri_i    (pl_status),
        .ps_command_tri_o   (ps_command)
    );

    wire isolate_active = ps_command[1];
    wire tpu_rst_n       = pl_resetn[0] & ~isolate_active;

    wire core_load_a;
    wire core_load_b;
    wire [2:0] core_load_row;
    wire [2:0] core_load_col;
    wire signed [31:0] core_load_data;
    wire core_start;

    wire core_busy;
    wire core_done;
    wire core_result_valid;
    wire [5:0] core_result_index;
    wire [2:0] core_result_row;
    wire [2:0] core_result_col;
    wire signed [64:0] core_result_data;
    wire [1:0] core_rm_id;

    wire demo_ready;
    wire pass_latched;
    wire fail_latched;
    wire done_latched;
    wire signed [64:0] captured_c00;
    wire [6:0] result_seen_count;

    dfx_demo_controller u_demo_controller (
        .clk                    (pl_clk),
        .rst_n                  (tpu_rst_n),
        .btn_start              (ps_command[0]),

        .rm_id                  (core_rm_id),
        .core_busy              (core_busy),
        .core_done              (core_done),
        .core_result_valid      (core_result_valid),
        .core_result_index      (core_result_index),
        .core_result_data       (core_result_data),

        .core_load_a            (core_load_a),
        .core_load_b            (core_load_b),
        .core_load_row          (core_load_row),
        .core_load_col          (core_load_col),
        .core_load_data         (core_load_data),
        .core_start             (core_start),

        .ready                  (demo_ready),
        .pass_latched           (pass_latched),
        .fail_latched           (fail_latched),
        .done_latched           (done_latched),
        .captured_c00           (captured_c00),
        .result_seen_count      (result_seen_count)
    );

    // IMPORTANT: keep this exact instance name. Vivado DFX marks u_tpu_rp
    // as the Reconfigurable Partition. INT8 is the initial RM.
    rm_int8_8x8 u_tpu_rp (
        .clk                    (pl_clk),
        .rst_n                  (tpu_rst_n),

        .load_a                 (core_load_a),
        .load_b                 (core_load_b),
        .load_row               (core_load_row),
        .load_col               (core_load_col),
        .load_data              (core_load_data),
        .start                  (core_start),

        .busy                   (core_busy),
        .done                   (core_done),
        .result_valid           (core_result_valid),
        .result_index           (core_result_index),
        .result_row             (core_result_row),
        .result_col             (core_result_col),
        .result_data            (core_result_data),
        .rm_id                  (core_rm_id)
    );

    // Status byte read by ARM via AXI GPIO channel 2:
    // [1:0] RM ID: 00=INT8, 01=INT16, 10=INT32
    // [2]   READY
    // [3]   BUSY
    // [4]   DONE latched
    // [5]   PASS latched
    // [6]   FAIL latched
    // [7]   isolate/reset active
    assign pl_status[1:0] = core_rm_id;
    assign pl_status[2]   = demo_ready;
    assign pl_status[3]   = core_busy;
    assign pl_status[4]   = done_latched;
    assign pl_status[5]   = pass_latched;
    assign pl_status[6]   = fail_latched;
    assign pl_status[7]   = isolate_active;

endmodule
