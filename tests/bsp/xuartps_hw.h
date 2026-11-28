int mock_uart_ready(void);
#define XUartPs_IsReceiveData(addr) ((void)(addr), mock_uart_ready())
