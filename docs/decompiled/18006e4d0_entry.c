// 18006e4d0  entry  size=?  (PE entry point / DllMain)
// CRT-style DllMain: TLS init, _CRT_INIT, then the module lifecycle handler.
// Raw Ghidra decompiler output, unedited.

/* WARNING: Removing unreachable block (ram,0x00018006e468) */
/* WARNING: Removing unreachable block (ram,0x00018006e3ff) */
/* WARNING: Removing unreachable block (ram,0x00018006e4a3) */

uint entry(undefined8 param_1,int param_2,undefined8 param_3)

{
  int iVar1;
  uint uVar2;
  
  if (param_2 == 1) {
    FUN_180074840();
  }
  if ((param_2 == 0) && (iRam00000001800c1db8 == 0)) {
    uVar2 = 0;
  }
  else if (((param_2 == 1) || (param_2 == 2)) &&
          (iVar1 = FUN_18006e260(param_1,param_2,param_3), iVar1 == 0)) {
    uVar2 = 0;
  }
  else {
    uVar2 = FUN_180034ec0(param_1,param_2,param_3);
    if ((param_2 == 1) && (uVar2 == 0)) {
      FUN_180034ec0(param_1,0,param_3);
      FUN_18006e260(param_1,0,param_3);
    }
    if ((param_2 == 0) || (param_2 == 3)) {
      iVar1 = FUN_18006e260(param_1,param_2,param_3);
      uVar2 = -(uint)(iVar1 != 0) & uVar2;
    }
  }
  return uVar2;
}
