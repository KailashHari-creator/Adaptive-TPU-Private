# Wednesday milestone — manual DFX on ZedBoard

The physical ZedBoard demo succeeded for all three reconfigurable modules.

- INT8 8×8: RM ID `00` → PASS
- INT16 4×4: RM ID `01` → PASS
- INT32 2×2: RM ID `10` → PASS

The full INT8 image is loaded once. INT16 and INT32 are then loaded as partial bitstreams while the surrounding static logic remains resident.

The RP PBlock provides roughly 22,800 LUTs, 45,600 FFs, 60 BRAM tiles and 100 DSPs. All three configurations routed with zero failed routes.

Next milestone: Zynq PS ↔ PL control over AXI, UART status, then PS/PCAP-driven DFX.
