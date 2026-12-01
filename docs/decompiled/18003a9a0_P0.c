// 18003a9a0  P0  size=1361   (exported "P0" / Ordinal_1)
// Sole export of KeyAssort64.dll. A job dispatcher: cmd selects the job,
// args is an opaque pointer handed to the step handlers.
// Raw Ghidra decompiler output, unedited.

uint P0(int param_1,undefined8 param_2)

{
  longlong *plVar1;
  longlong *plVar2;
  char cVar3;
  undefined8 *puVar4;
  undefined8 *puVar5;
  undefined8 *puVar6;
  undefined8 *puVar7;
  int aiStackX_8 [2];
  undefined8 uStackX_10;
  uint auStackX_18 [2];
  undefined8 uStackX_20;
  undefined *puStack_d8;
  undefined *puStack_d0;
  code *pcStack_c8;
  longlong *plStack_b0;
  longlong *plStack_a8;
  undefined8 uStack_a0;
  undefined *apuStack_88 [3];
  undefined8 *puStack_70;
  undefined8 uStack_68;
  undefined1 auStack_60 [24];
  undefined8 *puStack_48;
  
                    /* 0x3a9a0  1  P0 */
  uStack_68 = 0xfffffffffffffffe;
  puVar7 = (undefined8 *)0x0;
  auStackX_18[0] = 0;
  if (param_1 != -1) {
    puStack_d8 = &UNK_180095a98;
    plStack_b0 = (longlong *)0x0;
    plStack_a8 = (longlong *)0x0;
    uStack_a0 = 0;
    puStack_d0 = &UNK_180001160;
    pcStack_c8 = FUN_180018770;
    aiStackX_8[0] = param_1;
    uStackX_10 = param_2;
    puVar4 = (undefined8 *)FUN_18006d9e4(0x20);
    puVar6 = puVar7;
    if (puVar4 != (undefined8 *)0x0) {
      *puVar4 = 0;
      puVar4[1] = 0;
      puVar4[2] = 0;
      puVar6 = puVar4;
    }
    puStack_70 = puVar6;
    puVar5 = (undefined8 *)FUN_18006d9e4(0x10);
    puVar4 = puVar7;
    if (puVar5 != (undefined8 *)0x0) {
      *(undefined4 *)puVar5 = 1;
      *(undefined4 *)(puVar5 + 1) = 0;
      puVar4 = puVar5;
    }
    FUN_180018470(puVar6,puVar4);
    puVar5 = (undefined8 *)FUN_18006d9e4(0x10);
    puVar4 = puVar7;
    if (puVar5 != (undefined8 *)0x0) {
      *(undefined4 *)puVar5 = 0xd;
      *(undefined4 *)(puVar5 + 1) = 0;
      puVar4 = puVar5;
    }
    FUN_180018470(puVar6,puVar4);
    puVar5 = (undefined8 *)FUN_18006d9e4(0x10);
    puVar4 = puVar7;
    if (puVar5 != (undefined8 *)0x0) {
      *(undefined4 *)puVar5 = 0xb;
      *(undefined4 *)(puVar5 + 1) = 0;
      puVar4 = puVar5;
    }
    FUN_180018470(puVar6,puVar4);
    puVar5 = (undefined8 *)FUN_18006d9e4(0x10);
    puVar4 = puVar7;
    if (puVar5 != (undefined8 *)0x0) {
      *(undefined4 *)puVar5 = 4;
      *(undefined4 *)(puVar5 + 1) = 0;
      puVar4 = puVar5;
    }
    FUN_180018470(puVar6,puVar4);
    puStack_48 = (undefined8 *)FUN_18006d9e4(0x20);
    if (puStack_48 == (undefined8 *)0x0) {
      uStackX_20 = 0;
      FUN_18006d2fc(apuStack_88,&uStackX_20);
      apuStack_88[0] = &UNK_180089448;
      FUN_18006ec5c(apuStack_88,&UNK_1800b2430);
    }
    else {
      *puStack_48 = &UNK_180097878;
      puStack_48[1] = auStackX_18;
      puStack_48[2] = aiStackX_8;
      puStack_48[3] = &uStackX_10;
      cVar3 = FUN_180013df0(&puStack_d8,puVar6,auStack_60);
      puVar4 = (undefined8 *)(ulonglong)auStackX_18[0];
      if (cVar3 == '\0') {
        puVar4 = puVar7;
      }
      auStackX_18[0] = (uint)puVar4;
      if (puVar6 != (undefined8 *)0x0) {
        FUN_1800183d0(puVar6);
        func_0x00018006d954(puVar6);
      }
      plVar2 = plStack_a8;
      puStack_d8 = &UNK_180095a98;
      plVar1 = plStack_b0;
      if (plStack_b0 != (longlong *)0x0) {
        for (; plVar1 != plVar2; plVar1 = plVar1 + 1) {
          puVar7 = (undefined8 *)*plVar1;
          if (puVar7 != (undefined8 *)0x0) {
            (**(code **)*puVar7)(puVar7,1);
          }
        }
        func_0x00018006d954(plStack_b0);
      }
    }
  }
  return auStackX_18[0];
}
