#include <assert.h>
#include <inttypes.h>
#include <stdio.h>
#include <poll.h>
#include <time.h>
#include "xtime_l.h"
#include <stdlib.h>
#include <string.h>
#include "xgpio.h"

static int rm, side, stopped, starts;
static u32 isolate, ctrl, data, done, epoch, count, loaded_a, loaded_b;
static int pending;

void XTime_GetTime(XTime *now)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    *now = (u64)ts.tv_sec * 1000000U + (u64)ts.tv_nsec / 1000U;
}

int mock_uart_ready(void)
{
    struct pollfd fd = {0, POLLIN, 0};
    return poll(&fd, 1, 1) > 0;
}

int mock_pcap_transfer(UINTPTR source, u32 words)
{
    assert(isolate && (source & 1U) && words == 1U);
    if (getenv("TPU_TEST_PCFAIL"))
        return 1;
    if (!getenv("TPU_TEST_WRONG_RM")) {
        rm = *(const u8 *)(source & ~(UINTPTR)1U);
        assert(rm >= 0 && rm < 3);
        side = 8 >> rm;
    }
    return 0;
}
static uint64_t a_written, b_written;
static s32 a[8][8], b[8][8];
static __int128 c[8][8];

static void accept_start(void)
{
    int row, col, k;
    uint64_t mask = side == 8 ? UINT64_MAX : (UINT64_C(1) << (side * side)) - 1;
    assert(a_written == mask && b_written == mask);
    assert(loaded_a == (u32)(side * side) && loaded_b == (u32)(side * side));
    a_written = b_written = 0;
    loaded_a = loaded_b = 0;
    ++starts;
    for (row = 0; row < side; ++row) {
        for (col = 0; col < side; ++col) {
            c[row][col] = 0;
            for (k = 0; k < side; ++k)
                c[row][col] += (__int128)a[row][k] * b[k][col];
        }
    }
    pending = 3;
}

char inbyte(void)
{
    int ch = getchar();
    if (ch == EOF) {
        fprintf(stderr, "starts=%d\n", starts);
        exit(0);
    }
    return (char)ch;
}

int XGpio_Initialize(XGpio *gpio, int id)
{
    gpio->id = id;
    if (id == 0) {
        setvbuf(stdin, NULL, _IONBF, 0);
        setvbuf(stdout, NULL, _IONBF, 0);
        const char *initial_rm = getenv("TPU_TEST_RM");
        rm = initial_rm ? atoi(initial_rm) : 0;
        side = 8 >> rm;
        stopped = getenv("TPU_TEST_BAD_COUNT") != NULL;
    }
    return 0;
}

void XGpio_SetDataDirection(XGpio *gpio, int channel, u32 mask)
{
    (void)gpio;
    (void)channel;
    (void)mask;
}

void XGpio_DiscreteWrite(XGpio *gpio, int channel, u32 value)
{
    if (gpio->id == 0 && channel == 1) {
        isolate = value & 2U;
        return;
    }
    if (gpio->id != 1)
        return;
    if (channel == 1) {
        data = value;
        return;
    }

    ctrl = value;
    unsigned row = ctrl & 7U;
    unsigned col = (ctrl >> 3) & 7U;
    if (ctrl & 0xc0U) {
        assert(row < (unsigned)side && col < (unsigned)side);
        s32 operand = (s32)data;
        if (rm == 0)
            assert(operand >= INT8_MIN && operand <= INT8_MAX);
        if (rm == 1)
            assert(operand >= INT16_MIN && operand <= INT16_MAX);
        if (ctrl & 0x40U) {
            a[row][col] = operand;
            a_written |= UINT64_C(1) << (row * side + col);
            ++loaded_a;
        } else {
            b[row][col] = operand;
            b_written |= UINT64_C(1) << (row * side + col);
            ++loaded_b;
        }
    }
    if (ctrl & 0x100U)
        accept_start();
}

u32 XGpio_DiscreteRead(XGpio *gpio, int channel)
{
    unsigned index = ctrl >> 10;
    unsigned row = index / side;
    unsigned col = index % side;
    unsigned __int128 result = row < (unsigned)side ? (unsigned __int128)c[row][col] : 0;
    if (gpio->id == 0)
        return rm | (isolate ? 0x80U : 4U);
    if (gpio->id == 2) {
        assert(!pending);
        return (u32)(result >> (channel == 1 ? 0 : 32));
    }
    assert(gpio->id == 3);
    /* First read after START can return the preceding tile's DONE/count. */
    if (pending == 2) {
        epoch ^= 1U;
        count = 0;
        done = 0;
    }
    if (pending == 1) {
        count = side * side - (stopped != 0);
        done = 1;
    }
    if (pending)
        --pending;
    return (epoch << 19) | (count << 11) | (index << 5) |
           ((u32)((result >> 64) & 1U) << 4) | ((u32)rm << 2) | (done << 1);
}
