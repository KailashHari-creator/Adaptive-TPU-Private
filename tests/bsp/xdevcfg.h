#include "xil_types.h"
typedef struct { UINTPTR BaseAddr; } XDcfg_Config;
typedef struct { XDcfg_Config Config; } XDcfg;
static inline XDcfg_Config *XDcfg_LookupConfig(int id) { (void)id; static XDcfg_Config c; return &c; }
static inline int XDcfg_CfgInitialize(XDcfg *d, XDcfg_Config *c, UINTPTR x) { (void)c; d->Config.BaseAddr = x; return 0; }
#define XDcfg_SelfTest(d) ((void)(d), 0)
#define XDcfg_EnablePCAP(d) ((void)(d))
#define XDcfg_GetControlRegister(d) ((void)(d), 0)
#define XDcfg_SetControlRegister(d, r) ((void)(d), (void)(r))
#define XDcfg_IntrClear(d, bits) ((void)(d), (void)(bits))
#define XDcfg_ReadReg(a, o) ((void)(a), (void)(o), 0)
#define XDcfg_IntrGetStatus(d) ((void)(d), 3U)
int mock_pcap_transfer(UINTPTR source, u32 words);
#define XDcfg_Transfer(d, src, len, dst, dstlen, mode) \
    ((void)(d), (void)(dst), (void)(dstlen), (void)(mode), mock_pcap_transfer((UINTPTR)(src), len))
