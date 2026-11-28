/*
 * Adaptive TPU: DFX + PCAP + FULL MATRIX AXI console
 * Target: Zynq-7000 / ZedBoard, Vitis 2020.1 standalone
 *
 * Required hardware from this bundle:
 *   axi_gpio_0 : ch1 command out, ch2 compact status in
 *   axi_gpio_1 : ch1 host_data out, ch2 host_ctrl out
 *   axi_gpio_2 : ch1 result_lo in, ch2 result_hi in
 *   axi_gpio_3 : ch1 result_meta in
 *
 * Commands:
 *   @ = versioned UART API (INFO and MATMUL)
 *   p = compact status
 *   t = reset/reload and run original deterministic PL self-test
 *   m = ARM loads complete A/B matrices over AXI, FPGA computes, ARM reads
 *       complete C matrix back and compares it against a CPU reference
 *   v = verify a rectangular, multi-tile multiplication against the CPU
 *   g = enter dimensions and operand values for a tiled multiplication
 *   d = return to deterministic-demo mode
 *   i = isolate/reset RP
 *   r = release RP
 *   3 = PCAP-load INT32 partial staged at 0x10000000
 *
 * IMPORTANT:
 * Regenerate full + partial bitstreams and the XSA after changing the static
 * shell. Regenerate pcap_int32.bin from the NEW INT32 partial bitstream.
 */

#include <ctype.h>
#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "xparameters.h"
#include "xgpio.h"
#include "xil_printf.h"
#include "xstatus.h"
#include "xdevcfg.h"
#include "xdevcfg_hw.h"
#include "xil_cache.h"
#include "xil_io.h"
#include "xil_types.h"
#include "xtime_l.h"
#include "xuartps_hw.h"

#define GPIO_CMD_DEVICE_ID     XPAR_AXI_GPIO_0_DEVICE_ID
#define GPIO_HOST_DEVICE_ID    XPAR_AXI_GPIO_1_DEVICE_ID
#define GPIO_RESULT_DEVICE_ID  XPAR_AXI_GPIO_2_DEVICE_ID
#define GPIO_META_DEVICE_ID    XPAR_AXI_GPIO_3_DEVICE_ID
#define DCFG_DEVICE_ID         XPAR_XDCFG_0_DEVICE_ID

#define CMD_START              0x01U
#define CMD_ISOLATE            0x02U

#define ST_RM_MASK             0x03U
#define ST_READY               0x04U
#define ST_BUSY                0x08U
#define ST_DONE                0x10U
#define ST_PASS                0x20U
#define ST_FAIL                0x40U
#define ST_ISOLATE             0x80U

#define HC_LOAD_A              (1U << 6)
#define HC_LOAD_B              (1U << 7)
#define HC_START               (1U << 8)
#define HC_HOST_MODE           (1U << 9)

#define HM_DONE                (1U << 1)
#define HM_BIT64               (1U << 4)
#define HM_COUNT_SHIFT         11
#define HM_COUNT_MASK          (0x7FU << HM_COUNT_SHIFT)
#define HM_EPOCH               (1U << 19)

#define INT32_PARTIAL_ADDR     0x10000000U
/* Verify/update after regenerating the NEW PCAP BIN. */
#define INT32_PARTIAL_SIZE     2555312U

#define SLCR_LOCK              0xF8000004U
#define SLCR_UNLOCK            0xF8000008U
#define SLCR_PCAP_CLK_CTRL     (XPAR_PS7_SLCR_0_S_AXI_BASEADDR + 0x168U)
#define SLCR_LOCK_VAL          0x0000767BU
#define SLCR_UNLOCK_VAL        0x0000DF0DU
#define SLCR_PCAP_CLK_EN       0x00000001U

static XGpio GpioCmd;
static XGpio GpioHost;
static XGpio GpioResult;
static XGpio GpioMeta;
static XDcfg Dcfg;

static void delay_cycles(unsigned int count)
{
    volatile unsigned int i;
    for (i = 0; i < count; ++i) {
        ;
    }
}

static void print_status(u32 s)
{
    xil_printf("\r\n--- TPU STATUS ---\r\n");
    xil_printf("Raw status : 0x%02x\r\n", (unsigned int)s);
    xil_printf("RM ID      : %d\r\n", (int)(s & ST_RM_MASK));
    xil_printf("READY      : %d\r\n", !!(s & ST_READY));
    xil_printf("BUSY       : %d\r\n", !!(s & ST_BUSY));
    xil_printf("DONE       : %d\r\n", !!(s & ST_DONE));
    xil_printf("PASS       : %d\r\n", !!(s & ST_PASS));
    xil_printf("FAIL       : %d\r\n", !!(s & ST_FAIL));
    xil_printf("ISOLATE    : %d\r\n", !!(s & ST_ISOLATE));
}

static u32 host_ctrl_word(u32 row, u32 col, u32 result_sel)
{
    return HC_HOST_MODE |
           (row & 7U) |
           ((col & 7U) << 3) |
           ((result_sel & 0x3FU) << 10);
}

static void host_write_ctrl(u32 value)
{
    XGpio_DiscreteWrite(&GpioHost, 2, value & 0xFFFFU);
}

static void host_enable(void)
{
    XGpio_DiscreteWrite(&GpioHost, 1, 0U);
    host_write_ctrl(HC_HOST_MODE);
}

static void host_disable(void)
{
    host_write_ctrl(0U);
}

static void host_load_element(int is_a, u32 row, u32 col, s32 value)
{
    u32 base = host_ctrl_word(row, col, 0U);
    u32 pulse = is_a ? HC_LOAD_A : HC_LOAD_B;

    XGpio_DiscreteWrite(&GpioHost, 1, (u32)value);
    host_write_ctrl(base | pulse);
    host_write_ctrl(base);
}

static void host_start(void)
{
    u32 base = host_ctrl_word(0U, 0U, 0U);
    host_write_ctrl(base | HC_START);
    host_write_ctrl(base);
}

static u32 host_meta(void)
{
    return XGpio_DiscreteRead(&GpioMeta, 1);
}

/* Maximum |product| is 2^62, and K is at most INT32_MAX.
 * Three unsigned 32-bit words hold the exact signed sum in two's complement.
 */
typedef struct {
    u32 word[3];
} MatrixSum;

enum { MAX_TILE = 8 };

static MatrixSum sum_add(MatrixSum a, MatrixSum b)
{
    u64 carry = 0U;
    unsigned int i;

    for (i = 0; i < 3; ++i) {
        u64 word = (u64)a.word[i] + b.word[i] + carry;
        a.word[i] = (u32)word;
        carry = word >> 32;
    }
    return a;
}

static void print_sum(MatrixSum value)
{
    const int negative = (value.word[2] >> 31) != 0U;
    char digits[32];
    char *start = digits + sizeof(digits);
    int i;

    if (negative) {
        const MatrixSum one = {{1U, 0U, 0U}};
        for (i = 0; i < 3; ++i)
            value.word[i] = ~value.word[i];
        value = sum_add(value, one);
    }

    *--start = '\0';
    do {
        u64 remainder = 0U;
        for (i = 2; i >= 0; --i) {
            u64 dividend = (remainder << 32) | value.word[i];
            value.word[i] = (u32)(dividend / 10U);
            remainder = dividend % 10U;
        }
        *--start = (char)('0' + remainder);
    } while (value.word[0] | value.word[1] | value.word[2]);

    if (negative)
        *--start = '-';
    xil_printf("%s", start);
}

static int host_tile_size(u32 rm)
{
    switch (rm) {
    case 0U: return 8;
    case 1U: return 4;
    case 2U: return 2;
    default: return 0;
    }
}

static int host_read_result(u32 index, u32 rm, MatrixSum *result)
{
    u32 meta;

    host_write_ctrl(host_ctrl_word(0U, 0U, index));
    meta = host_meta();
    if (((meta >> 5) & 0x3FU) != index ||
        ((meta >> 2) & ST_RM_MASK) != rm || !(meta & HM_DONE))
        return 0;

    result->word[0] = XGpio_DiscreteRead(&GpioResult, 1);
    result->word[1] = XGpio_DiscreteRead(&GpioResult, 2);
    result->word[2] = (meta & HM_BIT64) ? UINT32_MAX : 0U;
    return 1;
}

static int host_wait_tile(u32 rm, size_t tile, u32 epoch)
{
    u32 timeout = 100000000U;
    u32 meta;

    do {
        meta = host_meta();
        if (((meta >> 2) & ST_RM_MASK) != rm) {
            xil_printf("Active RM changed during multiplication.\r\n");
            return 0;
        }
        if ((meta & HM_EPOCH) == epoch && (meta & HM_DONE)) {
            if (((meta & HM_COUNT_MASK) >> HM_COUNT_SHIFT) == tile * tile)
                return 1;
            xil_printf("Wrong number of results captured from the TPU.\r\n");
            return 0;
        }
    } while (--timeout);

    xil_printf("Timed out waiting for TPU tile.\r\n");
    return 0;
}

static size_t tile_extent(size_t remaining, size_t tile)
{
    return remaining < tile ? remaining : tile;
}

typedef int (*LoadTile)(void *ctx, size_t row, size_t col, size_t inner,
                        size_t rows, size_t depth, size_t cols,
                        s32 a[MAX_TILE][MAX_TILE], s32 b[MAX_TILE][MAX_TILE]);
typedef int (*SaveTile)(void *ctx, size_t row, size_t col, size_t rows,
                        size_t cols, MatrixSum c[MAX_TILE][MAX_TILE]);

static int execute_tiles(size_t m, size_t k, size_t n, u32 rm, void *ctx,
                         LoadTile load, SaveTile save, u64 *core_ticks)
{
    size_t tile = (size_t)host_tile_size(rm);
    u32 status = XGpio_DiscreteRead(&GpioCmd, 2);
    int ok = 0;

    if (!tile || (status & (ST_BUSY | ST_ISOLATE)) ||
        (status & ST_RM_MASK) != rm)
        return 0;

    host_enable();
    for (size_t row = 0; row < m; row += tile) {
        size_t rows = tile_extent(m - row, tile);
        for (size_t col = 0; col < n; col += tile) {
            size_t cols = tile_extent(n - col, tile);
            MatrixSum sums[MAX_TILE][MAX_TILE] = {0};

            for (size_t inner = 0; inner < k; inner += tile) {
                size_t depth = tile_extent(k - inner, tile);
                s32 a[MAX_TILE][MAX_TILE] = {0};
                s32 b[MAX_TILE][MAX_TILE] = {0};
                XTime start, end;

                if (!load(ctx, row, col, inner, rows, depth, cols, a, b))
                    goto finish;

                if (core_ticks)
                    XTime_GetTime(&start);
                /* Overwrite every physical entry, including padding. */
                for (size_t i = 0; i < tile; ++i) {
                    for (size_t j = 0; j < tile; ++j) {
                        host_load_element(1, (u32)i, (u32)j, a[i][j]);
                        host_load_element(0, (u32)i, (u32)j, b[i][j]);
                    }
                }

                u32 epoch = (host_meta() & HM_EPOCH) ^ HM_EPOCH;
                host_start();
                if (!host_wait_tile(rm, tile, epoch))
                    goto finish;

                for (size_t i = 0; i < rows; ++i) {
                    for (size_t j = 0; j < cols; ++j) {
                        MatrixSum partial;
                        u32 index = (u32)(i * tile + j);
                        if (!host_read_result(index, rm, &partial)) {
                            xil_printf("Invalid TPU readback at index %d.\r\n",
                                       (int)index);
                            goto finish;
                        }
                        sums[i][j] = sum_add(sums[i][j], partial);
                    }
                }
                if (core_ticks) {
                    XTime_GetTime(&end);
                    *core_ticks += end - start;
                }
            }

            if (!save(ctx, row, col, rows, cols, sums))
                goto finish;
        }
    }
    ok = 1;

finish:
    host_disable();
    return ok;
}

typedef struct {
    const s32 *a;
    const s32 *b;
    MatrixSum *c;
    size_t k;
    size_t n;
} MatrixBuffers;

static int load_buffers(void *ctx, size_t row, size_t col, size_t inner,
                        size_t rows, size_t depth, size_t cols,
                        s32 a[MAX_TILE][MAX_TILE], s32 b[MAX_TILE][MAX_TILE])
{
    const MatrixBuffers *job = ctx;
    for (size_t i = 0; i < rows; ++i)
        for (size_t j = 0; j < depth; ++j)
            a[i][j] = job->a[(row + i) * job->k + inner + j];
    for (size_t i = 0; i < depth; ++i)
        for (size_t j = 0; j < cols; ++j)
            b[i][j] = job->b[(inner + i) * job->n + col + j];
    return 1;
}

static int save_buffers(void *ctx, size_t row, size_t col, size_t rows,
                        size_t cols, MatrixSum c[MAX_TILE][MAX_TILE])
{
    const MatrixBuffers *job = ctx;
    for (size_t i = 0; i < rows; ++i)
        for (size_t j = 0; j < cols; ++j)
            job->c[(row + i) * job->n + col + j] = c[i][j];
    return 1;
}

static int multiply_tiled(const s32 *a, const s32 *b, MatrixSum *c,
                          size_t m, size_t k, size_t n, u32 rm)
{
    MatrixBuffers buffers = {a, b, c, k, n};
    u32 status = XGpio_DiscreteRead(&GpioCmd, 2);
    if (!host_tile_size(rm) || (status & (ST_BUSY | ST_ISOLATE)) ||
        (status & ST_RM_MASK) != rm) {
        xil_printf("TPU is busy, isolated, or in a different mode.\r\n");
        return 0;
    }
    return execute_tiles(m, k, n, rm, &buffers, load_buffers, save_buffers, NULL);
}

static MatrixSum reference_element(const s32 *a, const s32 *b,
                                   size_t k, size_t n, size_t row, size_t col)
{
    MatrixSum sum = {{0U, 0U, 0U}};

    for (size_t j = 0; j < k; ++j) {
        s64 product = (s64)a[row * k + j] * b[j * n + col];
        u64 bits = (u64)product;
        MatrixSum term = {{
            (u32)bits, (u32)(bits >> 32), product < 0 ? UINT32_MAX : 0U
        }};
        sum = sum_add(sum, term);
    }
    return sum;
}

static void print_matrix(const MatrixSum *c, size_t m, size_t n)
{
    xil_printf("\r\nC =\r\n");
    for (size_t row = 0; row < m; ++row) {
        xil_printf("[ ");
        for (size_t col = 0; col < n; ++col) {
            if (col != 0)
                xil_printf(", ");
            print_sum(c[row * n + col]);
        }
        xil_printf(" ]\r\n");
    }
}

static void run_matrix_test(int tiled)
{
    enum { TEST_DIM = MAX_TILE + 3 };
    static s32 a[TEST_DIM * TEST_DIM];
    static s32 b[TEST_DIM * TEST_DIM];
    static MatrixSum c[TEST_DIM * TEST_DIM];
    u32 rm = XGpio_DiscreteRead(&GpioCmd, 2) & ST_RM_MASK;
    int tile = host_tile_size(rm);
    int m = tile + (tiled ? 1 : 0);
    int k = tile + (tiled ? 3 : 0);
    int n = tile + (tiled ? 2 : 0);
    int fail = 0;

    if (!tile) {
        xil_printf("Unknown RM ID %d\r\n", (int)rm);
        return;
    }

    if (!tiled && rm == 2U) {
        static const s32 demo_a[] = {70000, -100000, 200000, -350000};
        static const s32 demo_b[] = {50000, -80000, 90000, 120000};
        memcpy(a, demo_a, sizeof(demo_a));
        memcpy(b, demo_b, sizeof(demo_b));
    } else {
        for (int row = 0; row < m; ++row) {
            for (int col = 0; col < k; ++col) {
                int value = row - col + 3;
                a[row * k + col] = rm == 2U ? INT32_MIN :
                                   rm == 1U ? value * 100 : value;
            }
        }
        for (int row = 0; row < k; ++row) {
            for (int col = 0; col < n; ++col) {
                int value = (row + col) % 3 - 1;
                if (rm == 2U)
                    b[row * n + col] = col % 2 ? INT32_MAX : INT32_MIN;
                else if (rm == 1U)
                    b[row * n + col] = row == col ? 70 : value * 10;
                else
                    b[row * n + col] = row == col ? 2 : value;
            }
        }
    }

    xil_printf("\r\nRM %d (%dx%d): (%dx%d) x (%dx%d)\r\n",
               (int)rm, tile, tile, m, k, k, n);
    if (!multiply_tiled(a, b, c, m, k, n, rm))
        return;

    for (int row = 0; row < m; ++row) {
        for (int col = 0; col < n; ++col) {
            const MatrixSum actual = c[row * n + col];
            const MatrixSum expected = reference_element(a, b, k, n, row, col);
            if (memcmp(actual.word, expected.word, sizeof(actual.word)) != 0) {
                xil_printf("Mismatch at C[%d,%d].\r\n", row, col);
                fail = 1;
            }
        }
    }
    print_matrix(c, m, n);

    if (tiled)
        xil_printf(fail ? "*** TILED MATRIX HARDWARE TEST FAILED ***\r\n"
                        : "*** TILED MATRIX HARDWARE TEST PASSED ***\r\n");
    else
        xil_printf(fail ? "*** FULL MATRIX HARDWARE TEST FAILED ***\r\n"
                        : "*** FULL MATRIX HARDWARE TEST PASSED ***\r\n");
}

static int read_number(s32 *value)
{
    int ch;
    int negative;
    int valid;
    u32 magnitude = 0U;
    u32 limit;

    do {
        ch = (unsigned char)inbyte();
    } while (isspace(ch));

    negative = ch == '-';
    if (ch == '-' || ch == '+')
        ch = (unsigned char)inbyte();
    valid = ch >= '0' && ch <= '9';
    limit = negative ? (u32)INT32_MAX + 1U : INT32_MAX;

    while (!isspace(ch)) {
        if (ch < '0' || ch > '9' || magnitude > (limit - (u32)(ch - '0')) / 10U)
            valid = 0;
        if (valid)
            magnitude = magnitude * 10U + (u32)(ch - '0');
        ch = (unsigned char)inbyte();
    }
    if (!valid)
        return 0;

    *value = (s32)(negative ? -(s64)magnitude : (s64)magnitude);
    return 1;
}

static int read_operand(s32 *data, size_t rows, size_t cols, u32 rm)
{
    s32 lo = rm == 0U ? INT8_MIN : rm == 1U ? INT16_MIN : INT32_MIN;
    s32 hi = rm == 0U ? INT8_MAX : rm == 1U ? INT16_MAX : INT32_MAX;

    for (size_t i = 0; i < rows * cols; ++i) {
        if (!read_number(&data[i]) || data[i] < lo || data[i] > hi)
            return 0;
    }
    return 1;
}

static void *allocate_matrix(size_t rows, size_t cols, size_t element_size)
{
    if (rows > SIZE_MAX / element_size / cols)
        return NULL;
    return malloc(rows * cols * element_size);
}

static void run_user_matrix(void)
{
    u32 rm = XGpio_DiscreteRead(&GpioCmd, 2) & ST_RM_MASK;
    s32 m, k, n;
    s32 *a, *b;
    MatrixSum *c;

    if (!host_tile_size(rm)) {
        xil_printf("Unknown RM ID %d\r\n", (int)rm);
        return;
    }

    xil_printf("Enter M K N for A(M x K) and B(K x N), then press Enter.\r\n");
    if (!read_number(&m) || !read_number(&k) || !read_number(&n) ||
        m <= 0 || k <= 0 || n <= 0) {
        xil_printf("Expected three positive dimensions.\r\n");
        return;
    }

    a = allocate_matrix((size_t)m, (size_t)k, sizeof(*a));
    b = allocate_matrix((size_t)k, (size_t)n, sizeof(*b));
    c = allocate_matrix((size_t)m, (size_t)n, sizeof(*c));

    if (!a || !b || !c) {
        xil_printf("Matrices exceed the available heap.\r\n");
        goto finished;
    }

    xil_printf("Enter A (%d rows, %d columns) in row order.\r\n", (int)m, (int)k);
    if (!read_operand(a, (size_t)m, (size_t)k, rm)) {
        xil_printf("Invalid A operand for the active precision.\r\n");
        goto finished;
    }

    xil_printf("Enter B (%d rows, %d columns) in row order.\r\n", (int)k, (int)n);
    if (!read_operand(b, (size_t)k, (size_t)n, rm)) {
        xil_printf("Invalid B operand for the active precision.\r\n");
        goto finished;
    }

    if (multiply_tiled(a, b, c, (size_t)m, (size_t)k, (size_t)n, rm))
        print_matrix(c, (size_t)m, (size_t)n);

finished:
    free(c);
    free(b);
    free(a);
}

static void run_deterministic_test(void)
{
    u32 s;
    volatile unsigned int delay;
    unsigned int timeout;

    /* HOST_MODE may have overwritten the RM memories. Reset both the RM and
       deterministic controller so it reloads its known-good test vectors. */
    host_disable();
    XGpio_DiscreteWrite(&GpioCmd, 1, CMD_ISOLATE);
    delay_cycles(50000U);
    XGpio_DiscreteWrite(&GpioCmd, 1, 0U);

    timeout = 100000000U;
    do {
        s = XGpio_DiscreteRead(&GpioCmd, 2);
        if (s & ST_READY)
            break;
    } while (--timeout);

    if (timeout == 0U) {
        xil_printf("TPU did not become READY after reset.\r\n");
        return;
    }

    xil_printf("\r\nStarting deterministic PL self-test...\r\n");

    XGpio_DiscreteWrite(&GpioCmd, 1, CMD_START);
    for (delay = 0; delay < 10000U; ++delay) {
        ;
    }
    XGpio_DiscreteWrite(&GpioCmd, 1, 0U);

    timeout = 100000000U;
    do {
        s = XGpio_DiscreteRead(&GpioCmd, 2);
        if (s & ST_DONE)
            break;
    } while (--timeout);

    print_status(s);

    if (timeout == 0U)
        xil_printf("*** TIMEOUT WAITING FOR TPU DONE ***\r\n");
    else if ((s & ST_PASS) && !(s & ST_FAIL))
        xil_printf("*** TPU HARDWARE TEST PASSED ***\r\n");
    else
        xil_printf("*** TPU HARDWARE TEST FAILED ***\r\n");
}

static int pcap_init(void)
{
    XDcfg_Config *cfg;
    int status;
    u32 reg;

    cfg = XDcfg_LookupConfig(DCFG_DEVICE_ID);
    if (cfg == NULL)
        return XST_FAILURE;

    status = XDcfg_CfgInitialize(&Dcfg, cfg, cfg->BaseAddr);
    if (status != XST_SUCCESS)
        return XST_FAILURE;

    status = XDcfg_SelfTest(&Dcfg);
    if (status != XST_SUCCESS)
        return XST_FAILURE;

    reg = Xil_In32(SLCR_PCAP_CLK_CTRL);
    if (!(reg & SLCR_PCAP_CLK_EN)) {
        Xil_Out32(SLCR_UNLOCK, SLCR_UNLOCK_VAL);
        Xil_Out32(SLCR_PCAP_CLK_CTRL, reg | SLCR_PCAP_CLK_EN);
        Xil_Out32(SLCR_LOCK, SLCR_LOCK_VAL);
    }

    XDcfg_EnablePCAP(&Dcfg);
    reg = XDcfg_GetControlRegister(&Dcfg);
    XDcfg_SetControlRegister(&Dcfg, reg | XDCFG_CTRL_PCAP_PR_MASK);

    return XST_SUCCESS;
}

static int pcap_load_partial(UINTPTR addr, u32 size_bytes)
{
    u32 status_reg;
    u32 intr;
    u32 words;
    u32 timeout;
    int status;

    if ((addr & 3U) || !size_bytes || (size_bytes & 3U))
        return XST_FAILURE;

    words = size_bytes / 4U;

    xil_printf("\r\nPCAP partial reconfiguration\r\n");
    xil_printf("Address : 0x%08x\r\n", (unsigned int)addr);
    xil_printf("Bytes   : %u\r\n", (unsigned int)size_bytes);
    xil_printf("Words   : %u\r\n", (unsigned int)words);

    Xil_DCacheFlushRange(addr, size_bytes);

    XDcfg_IntrClear(&Dcfg,
                    XDCFG_IXR_PCFG_DONE_MASK |
                    XDCFG_IXR_D_P_DONE_MASK |
                    XDCFG_IXR_DMA_DONE_MASK |
                    XDCFG_IXR_ERROR_FLAGS_MASK);

    status_reg = XDcfg_ReadReg(Dcfg.Config.BaseAddr, XDCFG_STATUS_OFFSET);
    if (status_reg & XDCFG_STATUS_DMA_CMD_Q_F_MASK)
        return XST_FAILURE;

    status = XDcfg_Transfer(&Dcfg,
                            (u8 *)(addr | 1U),
                            words,
                            (u8 *)XDCFG_DMA_INVALID_ADDRESS,
                            0,
                            XDCFG_NON_SECURE_PCAP_WRITE);

    if (status != XST_SUCCESS)
        return XST_FAILURE;

    timeout = 100000000U;
    do {
        intr = XDcfg_IntrGetStatus(&Dcfg);
        if (intr & XDCFG_IXR_ERROR_FLAGS_MASK)
            return XST_FAILURE;
        if (intr & XDCFG_IXR_DMA_DONE_MASK)
            break;
    } while (--timeout);

    if (timeout == 0U)
        return XST_FAILURE;

    xil_printf("DMA_DONE received\r\n");

    timeout = 100000000U;
    do {
        intr = XDcfg_IntrGetStatus(&Dcfg);
        if (intr & XDCFG_IXR_ERROR_FLAGS_MASK)
            return XST_FAILURE;
        if (intr & XDCFG_IXR_D_P_DONE_MASK)
            break;
    } while (--timeout);

    if (timeout == 0U)
        return XST_FAILURE;

    xil_printf("*** PCAP PARTIAL RECONFIGURATION COMPLETE ***\r\n");
    return XST_SUCCESS;
}

/* The optional assembly file places all three compatible PCAP images in
 * the ELF's DDR-backed .rodata, so a single application load stages them.
 */
#ifdef TPU_EMBED_PARTIALS
extern const u8 tpu_int8_start[], tpu_int8_end[];
extern const u8 tpu_int16_start[], tpu_int16_end[];
extern const u8 tpu_int32_start[], tpu_int32_end[];
#endif

typedef struct {
    UINTPTR addr;
    u32 size;
} PartialImage;

static PartialImage partial_images[3];
static u64 switch_estimate_us[3] = {35000U, 35000U, 35000U};

static void init_partial_images(void)
{
#ifdef TPU_EMBED_PARTIALS
    const u8 *starts[] = {tpu_int8_start, tpu_int16_start, tpu_int32_start};
    const u8 *ends[] = {tpu_int8_end, tpu_int16_end, tpu_int32_end};
    for (u32 rm = 0; rm < 3U; ++rm) {
        UINTPTR start = (UINTPTR)starts[rm];
        UINTPTR end = (UINTPTR)ends[rm];
        if (end > start && end - start <= UINT32_MAX &&
            !(start & 63U) && !((end - start) & 3U)) {
            partial_images[rm].addr = start;
            partial_images[rm].size = (u32)(end - start);
        }
    }
#endif
}

static u64 ticks_to_us(u64 ticks)
{
    return ticks / COUNTS_PER_SECOND * 1000000U +
           (ticks % COUNTS_PER_SECOND) * 1000000U / COUNTS_PER_SECOND;
}

static int activate_rm(u32 rm, PartialImage image, u64 *switch_us)
{
    u32 status = XGpio_DiscreteRead(&GpioCmd, 2);
    XTime start, now;

    *switch_us = 0U;
    if (status & (ST_BUSY | ST_ISOLATE))
        return 0;
    if ((status & ST_RM_MASK) == rm && (status & ST_READY))
        return 1;
    if (!image.size)
        return 0;

    XTime_GetTime(&start);
    host_disable();
    XGpio_DiscreteWrite(&GpioCmd, 1, CMD_ISOLATE);
    if (pcap_load_partial(image.addr, image.size) != XST_SUCCESS)
        return 0;

    XGpio_DiscreteWrite(&GpioCmd, 1, 0U);
    do {
        status = XGpio_DiscreteRead(&GpioCmd, 2);
        XTime_GetTime(&now);
        if ((status & (ST_RM_MASK | ST_READY | ST_BUSY | ST_ISOLATE)) ==
            (rm | ST_READY)) {
            *switch_us = ticks_to_us(now - start);
            return 1;
        }
    } while (now - start < COUNTS_PER_SECOND);

    XGpio_DiscreteWrite(&GpioCmd, 1, CMD_ISOLATE);
    return 0;
}

enum {
    API_LINE_CAPACITY = 2 * MAX_TILE * MAX_TILE * 12 + 32,
    API_BAUD = 115200
};

typedef struct {
    s32 m, k, n, batches, lo, hi;
    s32 batch;
    char line[API_LINE_CAPACITY];
    const char *error;
} ApiJob;

static int api_discard_input;

static int api_read_line(char *line, size_t capacity)
{
    size_t size = 0;
    int overflow = 0;
    XTime start, now;
    XTime_GetTime(&start);

    for (;;) {
        XTime_GetTime(&now);
        if (now - start >= (u64)COUNTS_PER_SECOND * 5U) {
            api_discard_input = 1;
            return 0;
        }
        if (!XUartPs_IsReceiveData(STDIN_BASEADDRESS))
            continue;

        unsigned char ch = (unsigned char)inbyte();
        if (ch == '\n') {
            line[size] = '\0';
            return !overflow;
        }
        if (ch == '\r')
            continue;
        if (ch == '\0' || size + 1 >= capacity)
            overflow = 1;
        else if (!overflow)
            line[size++] = (char)ch;
    }
}

static int api_int(const char **cursor, s32 *value)
{
    const char *start = *cursor;
    char *end;
    long parsed;

    while (isspace((unsigned char)*start))
        ++start;
    errno = 0;
    parsed = strtol(start, &end, 10);
    if (start == end || errno == ERANGE || parsed < INT32_MIN ||
        parsed > INT32_MAX || (*end && !isspace((unsigned char)*end)))
        return 0;
    *cursor = end;
    *value = (s32)parsed;
    return 1;
}

static int api_end(const char *cursor)
{
    while (isspace((unsigned char)*cursor))
        ++cursor;
    return *cursor == '\0';
}

static int api_load_tile(void *ctx, size_t row, size_t col, size_t inner,
                         size_t rows, size_t depth, size_t cols,
                         s32 a[MAX_TILE][MAX_TILE], s32 b[MAX_TILE][MAX_TILE])
{
    ApiJob *job = ctx;
    xil_printf("\r\n@TILE %d %d %d %d %d %d %d\r\n", (int)job->batch,
               (int)row, (int)col, (int)inner, (int)rows, (int)depth, (int)cols);

    if (!api_read_line(job->line, sizeof(job->line))) {
        job->error = "tile_frame_timeout_or_too_long";
        return 0;
    }
    if (strcmp(job->line, "@CANCEL") == 0) {
        job->error = "cancelled";
        return 0;
    }
    job->error = "invalid_tile_payload";
    if (strncmp(job->line, "@DATA ", 6) != 0)
        return 0;

    const char *cursor = job->line + 6;
    for (size_t i = 0; i < rows; ++i) {
        for (size_t j = 0; j < depth; ++j) {
            if (!api_int(&cursor, &a[i][j]) || a[i][j] < job->lo || a[i][j] > job->hi)
                return 0;
        }
    }
    for (size_t i = 0; i < depth; ++i) {
        for (size_t j = 0; j < cols; ++j) {
            if (!api_int(&cursor, &b[i][j]) || b[i][j] < job->lo || b[i][j] > job->hi)
                return 0;
        }
    }
    if (!api_end(cursor))
        return 0;
    job->error = "accelerator_failed";
    return 1;
}

static int api_save_tile(void *ctx, size_t row, size_t col, size_t rows,
                         size_t cols, MatrixSum c[MAX_TILE][MAX_TILE])
{
    const ApiJob *job = ctx;
    xil_printf("\r\n@OUT %d %d %d %d %d", (int)job->batch,
               (int)row, (int)col, (int)rows, (int)cols);
    for (size_t i = 0; i < rows; ++i) {
        for (size_t j = 0; j < cols; ++j) {
            xil_printf(" ");
            print_sum(c[i][j]);
        }
    }
    xil_printf("\r\n");
    return 1;
}

static u32 choose_rm(const ApiJob *job, u32 active)
{
    u32 required = 0;
    u32 selected = 3U;
    double best = 0;

    if (job->lo < INT16_MIN || job->hi > INT16_MAX)
        required = 2U;
    else if (job->lo < INT8_MIN || job->hi > INT8_MAX)
        required = 1U;

    for (u32 rm = required; rm < 3U; ++rm) {
        if (rm != active && !partial_images[rm].size)
            continue;
        u32 tile = (u32)host_tile_size(rm);
        u32 row_tiles = ((u32)job->m + tile - 1U) / tile;
        u32 col_tiles = ((u32)job->n + tile - 1U) / tile;
        u32 inner_tiles = ((u32)job->k + tile - 1U) / tile;
        double pairs = (double)row_tiles * col_tiles * inner_tiles;
        double words = (double)job->m * job->k * col_tiles +
                       (double)job->n * job->k * row_tiles;
        /* Estimate only the mode-dependent UART bytes and AXI tile work.
         * Use the latest measured PCAP cost for each destination. */
        double cost = job->batches * ((pairs * 32.0 + words * 5.0) *
                      (10000000.0 / API_BAUD) + pairs * tile * tile);
        if (rm != active)
            cost += (double)switch_estimate_us[rm];

        if (selected == 3U || cost < best || (cost == best && rm == active)) {
            selected = rm;
            best = cost;
        }
    }
    return selected;
}

static void api_print_u64(u64 value)
{
    MatrixSum sum = {{(u32)value, (u32)(value >> 32), 0U}};
    print_sum(sum);
}

static void serve_api_request(void)
{
    ApiJob job;
    u32 status = XGpio_DiscreteRead(&GpioCmd, 2);
    u32 active = status & ST_RM_MASK;
    u64 core_ticks = 0;
    u64 switch_us;

    if (!api_read_line(job.line, sizeof(job.line))) {
        xil_printf("\r\n@ERR command_frame_timeout_or_too_long\r\n");
        return;
    }
    if (strcmp(job.line, "INFO") == 0) {
        u32 installed = 0;
        for (u32 rm = 0; rm < 3U; ++rm)
            if (partial_images[rm].size)
                installed |= 1U << rm;
        xil_printf("\r\n@INFO 1 %d %d %d\r\n", (int)active, (int)installed,
                   !!(status & ST_ISOLATE));
        return;
    }
    if (strncmp(job.line, "MATMUL ", 7) != 0) {
        xil_printf("\r\n@ERR unsupported_operation\r\n");
        return;
    }
    const char *cursor = job.line + 7;
    if (!api_int(&cursor, &job.m) || !api_int(&cursor, &job.k) ||
        !api_int(&cursor, &job.n) || !api_int(&cursor, &job.batches) ||
        !api_int(&cursor, &job.lo) || !api_int(&cursor, &job.hi) ||
        !api_end(cursor) || job.m <= 0 || job.k <= 0 || job.n <= 0 ||
        job.batches <= 0 || job.lo > job.hi) {
        xil_printf("\r\n@ERR invalid_matmul_header\r\n");
        return;
    }
    if (status & (ST_BUSY | ST_ISOLATE)) {
        xil_printf("\r\n@ERR accelerator_busy_or_isolated\r\n");
        return;
    }
    u32 rm = choose_rm(&job, active);
    if (rm >= 3U) {
        xil_printf("\r\n@ERR no_compatible_rm\r\n");
        return;
    }
    if (!activate_rm(rm, partial_images[rm], &switch_us)) {
        xil_printf("\r\n@ERR reconfiguration_failed\r\n");
        return;
    }
    if (switch_us)
        switch_estimate_us[rm] = switch_us;

    xil_printf("\r\n@RUN %d %d\r\n", (int)rm, host_tile_size(rm));
    for (job.batch = 0; job.batch < job.batches; ++job.batch) {
        job.error = "accelerator_failed";
        if (!execute_tiles((size_t)job.m, (size_t)job.k, (size_t)job.n, rm,
                           &job, api_load_tile, api_save_tile, &core_ticks)) {
            xil_printf("\r\n@ERR %s\r\n", job.error);
            return;
        }
    }

    xil_printf("\r\n@OK ");
    api_print_u64(switch_us);
    xil_printf(" ");
    api_print_u64(ticks_to_us(core_ticks));
    xil_printf("\r\n");
}

int main(void)
{
    int status;
    char ch;

    xil_printf("\r\n============================================\r\n");
    xil_printf("Adaptive TPU: DFX + PCAP + Matrix Console\r\n");
    xil_printf("============================================\r\n");

    status = XGpio_Initialize(&GpioCmd, GPIO_CMD_DEVICE_ID);
    if (status != XST_SUCCESS) return XST_FAILURE;
    status = XGpio_Initialize(&GpioHost, GPIO_HOST_DEVICE_ID);
    if (status != XST_SUCCESS) return XST_FAILURE;
    status = XGpio_Initialize(&GpioResult, GPIO_RESULT_DEVICE_ID);
    if (status != XST_SUCCESS) return XST_FAILURE;
    status = XGpio_Initialize(&GpioMeta, GPIO_META_DEVICE_ID);
    if (status != XST_SUCCESS) return XST_FAILURE;

    XGpio_SetDataDirection(&GpioCmd, 1, 0x00U);
    XGpio_SetDataDirection(&GpioCmd, 2, 0xFFU);
    XGpio_SetDataDirection(&GpioHost, 1, 0x00000000U);
    XGpio_SetDataDirection(&GpioHost, 2, 0x00000000U);
    XGpio_SetDataDirection(&GpioResult, 1, 0xFFFFFFFFU);
    XGpio_SetDataDirection(&GpioResult, 2, 0xFFFFFFFFU);
    XGpio_SetDataDirection(&GpioMeta, 1, 0xFFFFFFFFU);

    XGpio_DiscreteWrite(&GpioCmd, 1, 0U);
    XGpio_DiscreteWrite(&GpioHost, 1, 0U);
    XGpio_DiscreteWrite(&GpioHost, 2, 0U);

    if (pcap_init() != XST_SUCCESS) {
        xil_printf("PCAP initialization FAILED\r\n");
        return XST_FAILURE;
    }

    init_partial_images();
    xil_printf("PCAP initialized.\r\n");
    xil_printf("\r\nCommands:\r\n");
    xil_printf("  @INFO / @MATMUL = TPU UART API\r\n");
    xil_printf("  p = compact status\r\n");
    xil_printf("  t = deterministic PL self-test\r\n");
    xil_printf("  m = FULL matrix test via AXI\r\n");
    xil_printf("  v = tiled rectangular matrix test via AXI\r\n");
    xil_printf("  g = multiply user-supplied matrices via AXI\r\n");
    xil_printf("  d = deterministic-demo mode\r\n");
    xil_printf("  i = isolate/reset RP\r\n");
    xil_printf("  r = release RP\r\n");
    xil_printf("  3 = PCAP load INT32 from DDR\r\n");

    while (1) {
        xil_printf("\r\n> ");
        do {
            ch = inbyte();
            if (api_discard_input) {
                if (ch == '\n')
                    api_discard_input = 0;
                ch = ' ';
            }
        } while (isspace((unsigned char)ch));
        if (ch == '@') {
            serve_api_request();
            continue;
        }
        xil_printf("%c\r\n", ch);

        switch (ch) {
        case 'p': case 'P':
            print_status(XGpio_DiscreteRead(&GpioCmd, 2));
            break;

        case 't': case 'T':
            run_deterministic_test();
            break;

        case 'm': case 'M':
            run_matrix_test(0);
            break;

        case 'v': case 'V':
            run_matrix_test(1);
            break;

        case 'g': case 'G':
            run_user_matrix();
            break;

        case 'd': case 'D':
            host_disable();
            xil_printf("HOST_MODE disabled.\r\n");
            break;

        case 'i': case 'I':
            host_disable();
            XGpio_DiscreteWrite(&GpioCmd, 1, CMD_ISOLATE);
            xil_printf("RP ISOLATED / RESET ASSERTED\r\n");
            break;

        case 'r': case 'R':
            XGpio_DiscreteWrite(&GpioCmd, 1, 0U);
            xil_printf("RP RELEASED\r\n");
            break;

        case '3': {
            PartialImage image = partial_images[2];
            u64 elapsed;
            if (!image.size)
                image = (PartialImage){INT32_PARTIAL_ADDR, INT32_PARTIAL_SIZE};
            if (!activate_rm(2U, image, &elapsed)) {
                xil_printf("*** PCAP LOAD OR RM VERIFICATION FAILED ***\r\n");
                break;
            }
            print_status(XGpio_DiscreteRead(&GpioCmd, 2));
            break;
        }

        default:
            xil_printf("Unknown command\r\n");
            break;
        }
    }
}
