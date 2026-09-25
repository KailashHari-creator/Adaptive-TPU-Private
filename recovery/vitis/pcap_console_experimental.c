/*
 * EXPERIMENTAL PCAP version of the Adaptive TPU console.
 *
 * IMPORTANT RECOVERY NOTE (2026-09-25):
 * This was NOT yet a completed PCAP reconfiguration path.
 * On the last hardware attempt, DevC reported DMA_DONE / D_P_DONE, but
 * the PL still reported RM ID 0 (0x04 / 0x34), so the INT32 RM did not
 * actually replace INT8. The next diagnostic is to inspect the staged
 * image in DDR with XSCT:
 *
 *   connect
 *   targets -set -filter {name =~ "*Cortex-A9*#0"}
 *   stop
 *   mrd 0x10000000 40
 *   con
 *
 * Look for Xilinx sync word AA995566 versus byte-swapped 665599AA.
 *
 * Use recovery/vitis/ps_dfx_console_known_good.c for the reliable demo.
 */

#include "xparameters.h"
#include "xgpio.h"
#include "xil_printf.h"
#include "xstatus.h"
#include "xdevcfg.h"
#include "xdevcfg_hw.h"
#include "xil_cache.h"
#include "xil_io.h"

#define GPIO_DEVICE_ID       XPAR_AXI_GPIO_0_DEVICE_ID
#define DCFG_DEVICE_ID       XPAR_XDCFG_0_DEVICE_ID

#define CMD_START            0x01U
#define CMD_ISOLATE          0x02U

#define ST_RM_MASK           0x03U
#define ST_READY             0x04U
#define ST_BUSY              0x08U
#define ST_DONE              0x10U
#define ST_PASS              0x20U
#define ST_FAIL              0x40U
#define ST_ISOLATE           0x80U

/* DDR staging address used in the lab smoke test. */
#define INT32_PARTIAL_ADDR   0x10000000U

/*
 * Update this after regenerating pcap_int32.bin.
 * The last observed PCAP BIN size was 2,555,312 bytes.
 */
#define INT32_PARTIAL_SIZE   2555312U

#define SLCR_LOCK            0xF8000004U
#define SLCR_UNLOCK          0xF8000008U
#define SLCR_PCAP_CLK_CTRL   (XPAR_PS7_SLCR_0_S_AXI_BASEADDR + 0x168U)
#define SLCR_LOCK_VAL        0x0000767BU
#define SLCR_UNLOCK_VAL      0x0000DF0DU
#define SLCR_PCAP_CLK_EN     0x00000001U

static XGpio Gpio;
static XDcfg Dcfg;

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

static void run_test(void)
{
    u32 s;
    volatile unsigned int delay;
    unsigned int timeout = 100000000U;

    s = XGpio_DiscreteRead(&Gpio, 2);
    if (!(s & ST_READY)) {
        xil_printf("\r\nTPU is not READY.\r\n");
        print_status(s);
        return;
    }

    xil_printf("\r\nStarting active accelerator...\r\n");

    XGpio_DiscreteWrite(&Gpio, 1, CMD_START);
    for (delay = 0; delay < 10000U; ++delay) {
        ;
    }
    XGpio_DiscreteWrite(&Gpio, 1, 0x00U);

    do {
        s = XGpio_DiscreteRead(&Gpio, 2);
        if (s & ST_DONE)
            break;
    } while (--timeout);

    if (timeout == 0U) {
        xil_printf("\r\n*** TIMEOUT WAITING FOR TPU DONE ***\r\n");
        print_status(s);
        return;
    }

    print_status(s);

    if ((s & ST_PASS) && !(s & ST_FAIL))
        xil_printf("\r\n*** TPU HARDWARE TEST PASSED ***\r\n");
    else
        xil_printf("\r\n*** TPU HARDWARE TEST FAILED ***\r\n");
}

static int pcap_init(void)
{
    XDcfg_Config *cfg;
    int status;
    u32 reg;

    cfg = XDcfg_LookupConfig(DCFG_DEVICE_ID);
    if (cfg == NULL) {
        xil_printf("XDcfg_LookupConfig failed\r\n");
        return XST_FAILURE;
    }

    status = XDcfg_CfgInitialize(&Dcfg, cfg, cfg->BaseAddr);
    if (status != XST_SUCCESS) {
        xil_printf("XDcfg_CfgInitialize failed\r\n");
        return XST_FAILURE;
    }

    status = XDcfg_SelfTest(&Dcfg);
    if (status != XST_SUCCESS) {
        xil_printf("XDcfg self-test failed\r\n");
        return XST_FAILURE;
    }

    reg = Xil_In32(SLCR_PCAP_CLK_CTRL);
    if (!(reg & SLCR_PCAP_CLK_EN)) {
        Xil_Out32(SLCR_UNLOCK, SLCR_UNLOCK_VAL);
        Xil_Out32(SLCR_PCAP_CLK_CTRL, reg | SLCR_PCAP_CLK_EN);
        Xil_Out32(SLCR_LOCK, SLCR_LOCK_VAL);
    }

    XDcfg_EnablePCAP(&Dcfg);

    /*
     * Mark PCAP transaction as partial reconfiguration.
     * Preserve the rest of CTRL rather than clobbering it.
     */
    reg = XDcfg_GetControlRegister(&Dcfg);
    XDcfg_SetControlRegister(&Dcfg, reg | XDCFG_CTRL_PCAP_PR_MASK);

    xil_printf("PCAP initialized for partial reconfiguration\r\n");
    return XST_SUCCESS;
}

static int pcap_load_partial(UINTPTR addr, u32 size_bytes)
{
    u32 status_reg;
    u32 intr;
    u32 words;
    u32 timeout;
    int status;

    if ((addr & 0x3U) != 0U) {
        xil_printf("ERROR: bitstream address not word aligned\r\n");
        return XST_FAILURE;
    }

    if ((size_bytes & 0x3U) != 0U) {
        xil_printf("ERROR: bitstream size not multiple of 4\r\n");
        return XST_FAILURE;
    }

    words = size_bytes / 4U;

    xil_printf("\r\nPCAP partial reconfiguration\r\n");
    xil_printf("Address : 0x%08x\r\n", (unsigned int)addr);
    xil_printf("Bytes   : %u\r\n", (unsigned int)size_bytes);
    xil_printf("Words   : %u\r\n", (unsigned int)words);

    Xil_DCacheFlushRange(addr, size_bytes);

    XDcfg_IntrClear(&Dcfg,
                    XDCFG_IXR_PCFG_DONE_MASK |
                    XDCFG_IXR_D_P_DONE_MASK |
                    XDCFG_IXR_DMA_DONE_MASK);

    status_reg = XDcfg_ReadReg(Dcfg.Config.BaseAddr, XDCFG_STATUS_OFFSET);
    if (status_reg & XDCFG_STATUS_DMA_CMD_Q_F_MASK) {
        xil_printf("ERROR: DevC DMA command queue full\r\n");
        return XST_FAILURE;
    }

    /*
     * Low address bit 0 = 1 marks final source command for DevC DMA.
     * XDcfg_Transfer length is in 32-bit words.
     */
    status = XDcfg_Transfer(&Dcfg,
                            (u8 *)(addr | 0x1U),
                            words,
                            (u8 *)XDCFG_DMA_INVALID_ADDRESS,
                            0,
                            XDCFG_NON_SECURE_PCAP_WRITE);

    if (status != XST_SUCCESS) {
        xil_printf("ERROR: XDcfg_Transfer failed\r\n");
        return XST_FAILURE;
    }

    timeout = 100000000U;
    do {
        intr = XDcfg_IntrGetStatus(&Dcfg);
        if (intr & XDCFG_IXR_DMA_DONE_MASK)
            break;
    } while (--timeout);

    if (timeout == 0U) {
        xil_printf("ERROR: timeout waiting for DMA_DONE\r\n");
        return XST_FAILURE;
    }

    xil_printf("DMA_DONE received\r\n");

    timeout = 100000000U;
    do {
        intr = XDcfg_IntrGetStatus(&Dcfg);
        if (intr & XDCFG_IXR_D_P_DONE_MASK)
            break;
    } while (--timeout);

    if (timeout == 0U) {
        xil_printf("ERROR: timeout waiting for D_P_DONE\r\n");
        return XST_FAILURE;
    }

    xil_printf("*** PCAP PARTIAL RECONFIGURATION COMPLETE ***\r\n");
    return XST_SUCCESS;
}

int main(void)
{
    int status;
    char c;
    u32 s;

    xil_printf("\r\n====================================\r\n");
    xil_printf("Adaptive TPU PS + DFX Console\r\n");
    xil_printf("====================================\r\n");

    status = XGpio_Initialize(&Gpio, GPIO_DEVICE_ID);
    if (status != XST_SUCCESS) {
        xil_printf("GPIO initialization FAILED\r\n");
        return XST_FAILURE;
    }

    XGpio_SetDataDirection(&Gpio, 1, 0x00U);
    XGpio_SetDataDirection(&Gpio, 2, 0xFFU);
    XGpio_DiscreteWrite(&Gpio, 1, 0x00U);

    if (pcap_init() != XST_SUCCESS) {
        xil_printf("PCAP initialization FAILED\r\n");
        return XST_FAILURE;
    }

    xil_printf("\r\nCommands:\r\n");
    xil_printf("  p = print status\r\n");
    xil_printf("  t = run TPU test\r\n");
    xil_printf("  i = isolate/reset RP\r\n");
    xil_printf("  r = release RP\r\n");
    xil_printf("  3 = PCAP load INT32 (EXPERIMENTAL)\r\n");

    while (1) {
        xil_printf("\r\n> ");
        c = inbyte();
        xil_printf("%c\r\n", c);

        switch (c) {
        case 'p':
        case 'P':
            print_status(XGpio_DiscreteRead(&Gpio, 2));
            break;

        case 't':
        case 'T':
            run_test();
            break;

        case 'i':
        case 'I':
            XGpio_DiscreteWrite(&Gpio, 1, CMD_ISOLATE);
            xil_printf("RP ISOLATED / RESET ASSERTED\r\n");
            break;

        case 'r':
        case 'R':
            XGpio_DiscreteWrite(&Gpio, 1, 0x00U);
            xil_printf("RP RELEASED\r\n");
            break;

        case '3':
            xil_printf("\r\nSwitching to INT32 / 2x2 through PCAP...\r\n");
            XGpio_DiscreteWrite(&Gpio, 1, CMD_ISOLATE);
            xil_printf("RP isolated\r\n");

            if (pcap_load_partial(INT32_PARTIAL_ADDR,
                                  INT32_PARTIAL_SIZE) != XST_SUCCESS) {
                xil_printf("*** PCAP LOAD FAILED ***\r\n");
                break;
            }

            XGpio_DiscreteWrite(&Gpio, 1, 0x00U);
            xil_printf("RP released\r\n");

            s = XGpio_DiscreteRead(&Gpio, 2);
            print_status(s);
            break;

        default:
            xil_printf("Unknown command\r\n");
            break;
        }
    }
}
