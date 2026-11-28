#include "xil_types.h"
typedef struct { int id; } XGpio;
int XGpio_Initialize(XGpio *, int);
void XGpio_SetDataDirection(XGpio *, int, u32);
void XGpio_DiscreteWrite(XGpio *, int, u32);
u32 XGpio_DiscreteRead(XGpio *, int);
