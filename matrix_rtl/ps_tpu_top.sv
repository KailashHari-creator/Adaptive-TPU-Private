`timescale 1ns/1ps

// Adaptive TPU static shell with both the original deterministic self-test
// path and a processor-driven matrix load/result readback path.
//
// IMPORTANT DFX CONTRACT:
//   Keep the exact instance name u_tpu_rp.
//   The RM boundary is unchanged from the known-good design.
//
// ps_ctrl_wrapper must expose:
//   ps_command[7:0]       PS -> PL (existing AXI GPIO #0 ch1)
//   pl_status[7:0]        PL -> PS (existing AXI GPIO #0 ch2)
//   host_data[31:0]       PS -> PL (AXI GPIO #1 ch1)
//   host_ctrl[15:0]       PS -> PL (AXI GPIO #1 ch2)
//   host_result_lo[31:0]  PL -> PS (AXI GPIO #2 ch1)
//   host_result_hi[31:0]  PL -> PS (AXI GPIO #2 ch2)
//   host_result_meta[31:0] PL -> PS (AXI GPIO #3 ch1)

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

    wire       pl_clk;
    wire [0:0] pl_resetn;

    wire [7:0]  ps_command;
    wire [7:0]  pl_status;
    wire [31:0] host_data;
    wire [15:0] host_ctrl;
    wire [31:0] host_result_lo;
    wire [31:0] host_result_hi;
    wire [31:0] host_result_meta;

    ps_ctrl_wrapper u_ps (
        .DDR_addr             (DDR_addr),
        .DDR_ba               (DDR_ba),
        .DDR_cas_n            (DDR_cas_n),
        .DDR_ck_n             (DDR_ck_n),
        .DDR_ck_p             (DDR_ck_p),
        .DDR_cke              (DDR_cke),
        .DDR_cs_n             (DDR_cs_n),
        .DDR_dm               (DDR_dm),
        .DDR_dq               (DDR_dq),
        .DDR_dqs_n            (DDR_dqs_n),
        .DDR_dqs_p            (DDR_dqs_p),
        .DDR_odt              (DDR_odt),
        .DDR_ras_n            (DDR_ras_n),
        .DDR_reset_n          (DDR_reset_n),
        .DDR_we_n             (DDR_we_n),
        .FIXED_IO_ddr_vrn     (FIXED_IO_ddr_vrn),
        .FIXED_IO_ddr_vrp     (FIXED_IO_ddr_vrp),
        .FIXED_IO_mio         (FIXED_IO_mio),
        .FIXED_IO_ps_clk      (FIXED_IO_ps_clk),
        .FIXED_IO_ps_porb     (FIXED_IO_ps_porb),
        .FIXED_IO_ps_srstb    (FIXED_IO_ps_srstb),
        .pl_clk               (pl_clk),
        .pl_resetn            (pl_resetn),
        .ps_command           (ps_command),
        .pl_status            (pl_status),
        .host_data            (host_data),
        .host_ctrl            (host_ctrl),
        .host_result_lo       (host_result_lo),
        .host_result_hi       (host_result_hi),
        .host_result_meta     (host_result_meta)
    );

    wire isolate_active = ps_command[1];
    wire tpu_rst_n       = pl_resetn[0] & ~isolate_active;

    // ------------------------------------------------------------
    // Existing deterministic PL self-test controller.
    // ------------------------------------------------------------
    wire demo_load_a;
    wire demo_load_b;
    wire [2:0] demo_load_row;
    wire [2:0] demo_load_col;
    wire signed [31:0] demo_load_data;
    wire demo_start;

    wire demo_ready;
    wire pass_latched;
    wire fail_latched;
    wire done_latched;
    wire signed [64:0] captured_c00;
    wire [6:0] result_seen_count;

    // ------------------------------------------------------------
    // Common RM/DFX boundary signals.
    // ------------------------------------------------------------
    wire rm_load_a;
    wire rm_load_b;
    wire [2:0] rm_load_row;
    wire [2:0] rm_load_col;
    wire signed [31:0] rm_load_data;
    wire rm_start;

    wire core_busy;
    wire core_done;
    wire core_result_valid;
    wire [5:0] core_result_index;
    wire [2:0] core_result_row;
    wire [2:0] core_result_col;
    wire signed [64:0] core_result_data;
    wire [1:0] core_rm_id;

    // ------------------------------------------------------------
    // Processor-driven host path.
    // host_ctrl bit assignment:
    // [2:0] row, [5:3] col, [6] load_a, [7] load_b,
    // [8] start, [9] host_mode, [15:10] result_select.
    // ------------------------------------------------------------
    wire       host_mode       = host_ctrl[9];
    wire [2:0] host_load_row   = host_ctrl[2:0];
    wire [2:0] host_load_col   = host_ctrl[5:3];
    wire       host_load_a     = host_ctrl[6];
    wire       host_load_b     = host_ctrl[7];
    // AXI GPIO outputs can stay high for many PL clocks. Accept one
    // start per assertion, even if a small RM finishes before PS clears it.
    logic host_start_prev;
    wire host_start = host_mode & host_ctrl[8] & ~host_start_prev
                    & ~core_busy & ~core_done;

    always_ff @(posedge pl_clk) begin
        if (!tpu_rst_n)
            host_start_prev <= 1'b0;
        else
            host_start_prev <= host_mode & host_ctrl[8];
    end
    wire [5:0] host_result_sel = host_ctrl[15:10];

    assign rm_load_a    = host_mode ? host_load_a : demo_load_a;
    assign rm_load_b    = host_mode ? host_load_b : demo_load_b;
    assign rm_load_row  = host_mode ? host_load_row : demo_load_row;
    assign rm_load_col  = host_mode ? host_load_col : demo_load_col;
    assign rm_load_data = host_mode ? $signed(host_data) : demo_load_data;
    assign rm_start     = host_mode ? host_start : demo_start;

    dfx_demo_controller u_demo_controller (
        .clk                    (pl_clk),
        .rst_n                  (tpu_rst_n),
        .btn_start              (ps_command[0] & ~host_mode),
        .rm_id                  (core_rm_id),
        .core_busy              (core_busy),
        .core_done              (core_done),
        .core_result_valid      (core_result_valid),
        .core_result_index      (core_result_index),
        .core_result_data       (core_result_data),
        .core_load_a            (demo_load_a),
        .core_load_b            (demo_load_b),
        .core_load_row          (demo_load_row),
        .core_load_col          (demo_load_col),
        .core_load_data         (demo_load_data),
        .core_start             (demo_start),
        .ready                  (demo_ready),
        .pass_latched           (pass_latched),
        .fail_latched           (fail_latched),
        .done_latched           (done_latched),
        .captured_c00           (captured_c00),
        .result_seen_count      (result_seen_count)
    );

    // ------------------------------------------------------------
    // Reconfigurable partition. KEEP THIS INSTANCE NAME EXACTLY.
    // INT8 is the initial RM; Vivado DFX substitutes INT16/INT32.
    // ------------------------------------------------------------
    rm_int8_8x8 u_tpu_rp (
        .clk                    (pl_clk),
        .rst_n                  (tpu_rst_n),
        .load_a                 (rm_load_a),
        .load_b                 (rm_load_b),
        .load_row               (rm_load_row),
        .load_col               (rm_load_col),
        .load_data              (rm_load_data),
        .start                  (rm_start),
        .busy                   (core_busy),
        .done                   (core_done),
        .result_valid           (core_result_valid),
        .result_index           (core_result_index),
        .result_row             (core_result_row),
        .result_col             (core_result_col),
        .result_data            (core_result_data),
        .rm_id                  (core_rm_id)
    );

    // ------------------------------------------------------------
    // Static result capture buffer.
    // The RM emits results at PL clock rate, too fast for ARM polling.
    // Capture the whole stream in static PL, then let ARM select/read
    // entries over AXI at software speed.
    // ------------------------------------------------------------
    logic signed [64:0] host_result_mem [0:63];
    logic host_done_latched;
    logic host_epoch;
    logic [6:0] host_result_count;

    integer i;
    always_ff @(posedge pl_clk) begin
        if (!tpu_rst_n) begin
            host_done_latched <= 1'b0;
            host_epoch <= 1'b0;
            host_result_count <= 7'd0;
            for (i = 0; i < 64; i = i + 1)
                host_result_mem[i] <= '0;
        end else begin
            if (host_start) begin
                host_done_latched <= 1'b0;
                host_epoch <= ~host_epoch;
                host_result_count <= 7'd0;
            end

            if (host_mode && core_result_valid) begin
                host_result_mem[core_result_index] <= core_result_data;
                if (host_result_count < 7'd64)
                    host_result_count <= host_result_count + 1'b1;
            end

            if (host_mode && core_done)
                host_done_latched <= 1'b1;
        end
    end

    wire signed [64:0] selected_host_result =
        host_result_mem[host_result_sel];

    assign host_result_lo = selected_host_result[31:0];
    assign host_result_hi = selected_host_result[63:32];

    // Metadata returned to ARM.
    assign host_result_meta[0]     = core_busy;
    assign host_result_meta[1]     = host_done_latched;
    assign host_result_meta[3:2]   = core_rm_id;
    assign host_result_meta[4]     = selected_host_result[64];
    assign host_result_meta[10:5]  = host_result_sel;
    assign host_result_meta[17:11] = host_result_count;
    assign host_result_meta[18]    = host_mode;
    assign host_result_meta[19]    = host_epoch;
    assign host_result_meta[31:20] = 12'd0;

    // Existing compact status byte remains intact for the known-good demo.
    assign pl_status[1:0] = core_rm_id;
    assign pl_status[2]   = demo_ready;
    assign pl_status[3]   = core_busy;
    assign pl_status[4]   = done_latched;
    assign pl_status[5]   = pass_latched;
    assign pl_status[6]   = fail_latched;
    assign pl_status[7]   = isolate_active;

endmodule
