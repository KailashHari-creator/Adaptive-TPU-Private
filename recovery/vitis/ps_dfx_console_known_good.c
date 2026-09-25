/*
 * Adaptive TPU PS + DFX UART console
 * KNOWN-GOOD CONTROL PATH from the September 2026 hardware milestone.
 *
 * Vivado/PL requirements:
 *   AXI GPIO instance = axi_gpio_0
 *   Channel 1: 8-bit output PS -> PL (ps_command)
 *   Channel 2: 8-bit input  PL -> PS (pl_status)
 *
 * Commands:
 *   p = print current TPU/RM status
 *   t = run deterministic self-test in the active RM
 *   i = assert isolate/reset before partial reconfiguration
 *   r = release isolate/reset after partial reconfiguration
 *
 * This program does NOT perform PCAP itself. It is the safe program for
 * demonstrating live DFX while loading partial bitstreams from Vivado Tcl.
 */

#include "xparameters.h"
#include "xgpio.h"
#include "xil_printf.h"
#include "xstatus.h"

#define GPIO_DEVICE_ID  XPAR_AXI_GPIO_0_DEVICE_ID

#define CMD_START       0x01U
#define CMD_ISOLATE     0x02U

#define ST_RM_MASK      0x03U
#define ST_READY        0x04U
#define ST_BUSY         0x08U
#define ST_DONE         0x10U
#define ST_PASS         0x20U
#define ST_FAIL         0x40U
#define ST_ISOLATE      0x80U

static XGpio Gpio;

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

    /* Keep START high long enough to cross the PL synchronizer. */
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

    /* Channel 1 is output, channel 2 is input. */
    XGpio_SetDataDirection(&Gpio, 1, 0x00U);
    XGpio_SetDataDirection(&Gpio, 2, 0xFFU);
    XGpio_DiscreteWrite(&Gpio, 1, 0x00U);

    xil_printf("\r\nCommands:\r\n");
    xil_printf("  p = print status\r\n");
    xil_printf("  t = run TPU test\r\n");
    xil_printf("  i = isolate/reset RP\r\n");
    xil_printf("  r = release RP\r\n");

    while (1) {
        xil_printf("\r\n> ");
        c = inbyte();
        xil_printf("%c\r\n", c);

        switch (c) {
        case 'p':
        case 'P':
            s = XGpio_DiscreteRead(&Gpio, 2);
            print_status(s);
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

        default:
            xil_printf("Unknown command\r\n");
            break;
        }
    }
}
