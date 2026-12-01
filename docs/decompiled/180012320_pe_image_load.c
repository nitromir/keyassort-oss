// 180012320  pe_image_load  size=580
// Memory-maps a file and parses its PE headers. Discriminates PE32 (0x10b) vs
// PE32+ (0x20b) and returns 0x8013141D (CLDB_E_READ_ERROR, a CLR metadata error)
// when neither is present -- i.e. the mapped image is expected to be a managed
// assembly. Helpers: FUN_180001070 (find NT headers), FUN_1800010e0 (RVA->offset).
// Raw Ghidra decompiler output, unedited.

undefined8 FUN_180012320(longlong *param_1,longlong param_2)

{
  longlong lVar1;
  undefined4 uVar2;
  uint uVar3;
  int iVar4;
  longlong lVar5;
  longlong lVar6;
  longlong lVar7;
  undefined4 uVar8;
  int aiStackX_10 [2];
  undefined8 in_stack_ffffffffffffffb8;
  ulonglong uVar9;
  ulonglong in_stack_ffffffffffffffc0;
  
  lVar7 = 0;
  if (param_2 == 0) {
    *(undefined1 *)((longlong)param_1 + 0x4d) = 1;
code_r0x000180012347:
    lVar5 = FUN_180001070(param_1[2],(int)param_1[3]);
    param_1[4] = lVar5;
    if (lVar5 != 0) {
      lVar1 = param_1[2];
      if (*(short *)(lVar5 + 0x18) == 0x10b) {
        lVar6 = FUN_1800010e0(lVar5,lVar1,*(undefined4 *)(lVar5 + 0xe8),(int)param_1[3]);
      }
      else if (*(short *)(lVar5 + 0x18) == 0x20b) {
        lVar6 = FUN_1800010e0(lVar5,lVar1,*(undefined4 *)(lVar5 + 0xf8),(int)param_1[3]);
      }
      else {
        lVar6 = 0;
      }
      param_1[5] = lVar6;
      if (lVar6 != 0) {
        if (*(short *)(lVar5 + 0x18) == 0x10b) {
          lVar7 = FUN_1800010e0(lVar5,lVar1,*(undefined4 *)(lVar6 + 0x20));
        }
        else if (*(short *)(lVar5 + 0x18) == 0x20b) {
          lVar7 = FUN_1800010e0(lVar5,lVar1,*(undefined4 *)(lVar6 + 0x20));
        }
        param_1[6] = lVar7;
        *(undefined4 *)(param_1 + 7) = *(undefined4 *)(lVar6 + 0x24);
        FUN_180011bb0(param_1);
        return 1;
      }
    }
    uVar3 = 0x8013141d;
  }
  else {
    param_1[1] = -1;
    param_1[2] = 0;
    uVar9 = CONCAT44((int)((ulonglong)in_stack_ffffffffffffffb8 >> 0x20),3);
    uVar3 = 0x40000000;
    if (*(char *)((longlong)param_1 + 0x4c) != '\0') {
      uVar3 = 0;
    }
    lVar5 = CreateFileW(param_2,uVar3 | 0x80000000,
                        2 - (uint)(*(char *)((longlong)param_1 + 0x4c) != '\0'),0,uVar9,
                        in_stack_ffffffffffffffc0 & 0xffffffff00000000,0);
    *param_1 = lVar5;
    if (((lVar5 != -1) && (iVar4 = GetFileSizeEx(lVar5,aiStackX_10), iVar4 != 0)) &&
       (*(int *)(param_1 + 3) = aiStackX_10[0], aiStackX_10[0] != -1)) {
      uVar8 = 2;
      uVar2 = 4;
      if (*(char *)((longlong)param_1 + 0x4c) != '\0') {
        uVar2 = uVar8;
      }
      lVar5 = CreateFileMappingW(*param_1,0,uVar2,0,uVar9 & 0xffffffff00000000,0);
      param_1[1] = lVar5;
      if (lVar5 != 0) {
        if (*(char *)((longlong)param_1 + 0x4c) != '\0') {
          uVar8 = 4;
        }
        lVar5 = MapViewOfFile(lVar5,uVar8,0,0,0);
        param_1[2] = lVar5;
        if (lVar5 != 0) goto code_r0x000180012347;
      }
    }
    uVar3 = GetLastError();
    if (uVar3 == 0) {
      uVar3 = 0x80004005;
    }
    else if (0 < (int)uVar3) {
      uVar3 = uVar3 & 0xffff | 0x80070000;
    }
  }
  if (*(char *)((longlong)param_1 + 0x4d) == '\0') {
    if (param_1[2] != 0) {
      UnmapViewOfFile();
    }
    if (param_1[1] != -1) {
      CloseHandle();
    }
    if (*param_1 != -1) {
      CloseHandle();
    }
  }
  SetLastError(uVar3);
  return 0;
}
