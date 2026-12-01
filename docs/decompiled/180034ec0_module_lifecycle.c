// 180034ec0  module lifecycle  size=1361
// Called from entry()/DllMain. Creates the three global singletons, builds the
// automation name registry, installs the interpreter handler tables, and drives
// the step runner. On detach it runs the teardown step subset.
// Raw Ghidra decompiler output, unedited.
//
// Attach step list observed: {1, 0xc, 1, 0xd, 1, 9(+arg), 0xb, 4}
// Detach step list observed: {0xd, 0xb, 4}
// Globals touched: 0x1800c2ed0 (hInstance), 0x1800c2ed8 (init flag),
//                  0x1800c2ee0 (0x1b0 singleton), 0x1800c2ee8 (0x58 singleton),
//                  0x1800c2ef0 (0x28 singleton)

void FUN_180034ec0(undefined8 param_1,int param_2)

{
  code *pcVar1;
  longlong *plVar2;
  longlong *plVar3;
  undefined8 *puVar4;
  undefined8 *puVar5;
  undefined8 *puVar6;
  undefined8 uVar7;
  undefined8 *puVar8;
  undefined1 auStack_158 [32];
  undefined8 *puStack_138;
  undefined8 *puStack_130;
  undefined *puStack_128;
  undefined *puStack_120;
  code *pcStack_118;
  longlong *plStack_100;
  longlong *plStack_f8;
  undefined8 uStack_f0;
  undefined1 auStack_d8 [8];
  undefined *apuStack_d0 [3];
  undefined **ppuStack_b8;
  undefined *apuStack_b0 [3];
  undefined **ppuStack_98;
  undefined8 uStack_90;
  undefined *puStack_88;
  undefined *puStack_80;
  code *pcStack_78;
  undefined8 uStack_60;
  undefined8 uStack_58;
  undefined8 uStack_50;
  undefined *apuStack_38 [3];
  undefined **ppuStack_20;
  ulonglong uStack_18;
  
  uStack_90 = 0xfffffffffffffffe;
  uStack_18 = uRam00000001800b6c00 ^ (ulonglong)auStack_158;
  if (param_2 == 0) {
    uRam00000001800c2ed8 = 1;
    puStack_128 = &UNK_180095a98;
    puVar8 = (undefined8 *)0x0;
    plStack_100 = (longlong *)0x0;
    plStack_f8 = (longlong *)0x0;
    uStack_f0 = 0;
    puStack_120 = &UNK_180001160;
    pcStack_118 = FUN_180018770;
    puVar5 = (undefined8 *)FUN_18006d9e4(0x20);
    puVar4 = puVar8;
    if (puVar5 != (undefined8 *)0x0) {
      *puVar5 = 0;
      puVar5[1] = 0;
      puVar5[2] = 0;
      puVar4 = puVar5;
    }
    puStack_130 = puVar4;
    puVar6 = (undefined8 *)FUN_18006d9e4(0x10);
    puVar5 = puVar8;
    if (puVar6 != (undefined8 *)0x0) {
      *(undefined4 *)puVar6 = 0xd;
      *(undefined4 *)(puVar6 + 1) = 0;
      puVar5 = puVar6;
    }
    FUN_180018470(puVar4,puVar5);
    puVar6 = (undefined8 *)FUN_18006d9e4(0x10);
    puVar5 = puVar8;
    if (puVar6 != (undefined8 *)0x0) {
      *(undefined4 *)puVar6 = 0xb;
      *(undefined4 *)(puVar6 + 1) = 0;
      puVar5 = puVar6;
    }
    FUN_180018470(puVar4,puVar5);
    puVar5 = (undefined8 *)FUN_18006d9e4(0x10);
    if (puVar5 != (undefined8 *)0x0) {
      *(undefined4 *)puVar5 = 4;
      *(undefined4 *)(puVar5 + 1) = 0;
      puVar8 = puVar5;
    }
    FUN_180018470(puVar4,puVar8);
    apuStack_b0[0] = &UNK_1800968d0;
    ppuStack_98 = apuStack_b0;
    FUN_180013df0(&puStack_128,puVar4,apuStack_b0);
    if (puVar4 != (undefined8 *)0x0) {
      FUN_1800183d0(puVar4);
      func_0x00018006d954(puVar4);
    }
    plVar3 = plStack_f8;
    puStack_128 = &UNK_180095a98;
    plVar2 = plStack_100;
    if (plStack_100 != (longlong *)0x0) {
      for (; plVar2 != plVar3; plVar2 = plVar2 + 1) {
        puVar8 = (undefined8 *)*plVar2;
        if (puVar8 != (undefined8 *)0x0) {
          (**(code **)*puVar8)(puVar8,1);
        }
      }
      func_0x00018006d954(plStack_100);
    }
    plStack_100 = (longlong *)0x0;
    plStack_f8 = (longlong *)0x0;
    uStack_f0 = 0;
    puStack_128 = &UNK_1800978a8;
    if (puRam00000001800c2ee8 != (undefined8 *)0x0) {
      FUN_180035420();
      puRam00000001800c2ee8 = (undefined8 *)0x0;
    }
    puVar8 = puRam00000001800c2ee0;
    if (puRam00000001800c2ee0 != (undefined8 *)0x0) {
      FUN_180036230(puRam00000001800c2ee0);
      func_0x00018006d954(puVar8);
      puRam00000001800c2ee0 = (undefined8 *)0x0;
    }
    puVar8 = puRam00000001800c2ef0;
    if (puRam00000001800c2ef0 != (undefined8 *)0x0) {
      puStack_130 = puRam00000001800c2ef0;
      FUN_180039d00(puRam00000001800c2ef0);
      FUN_18001b000(puVar8,auStack_d8,*(undefined8 *)puVar8[1],(undefined8 *)puVar8[1]);
      func_0x00018006d954(puVar8[1]);
      func_0x00018006d954(puVar8);
      puRam00000001800c2ef0 = (undefined8 *)0x0;
    }
  }
  else if (param_2 == 1) {
    puVar8 = (undefined8 *)0x0;
    uRam00000001800c2ed0 = param_1;
    puVar4 = puRam00000001800c2ef0;
    if ((puRam00000001800c2ef0 == (undefined8 *)0x0) &&
       (puStack_138 = (undefined8 *)FUN_18006d9e4(0x28), puVar4 = puVar8,
       puStack_138 != (undefined8 *)0x0)) {
      puVar4 = (undefined8 *)FUN_180039a00(puStack_138);
    }
    puRam00000001800c2ef0 = puVar4;
    if (puRam00000001800c2ee0 == (undefined8 *)0x0) {
      puStack_138 = (undefined8 *)FUN_18006d9e4(0x1b0);
      puVar4 = puVar8;
      if (puStack_138 != (undefined8 *)0x0) {
        puVar4 = (undefined8 *)FUN_180035760(puStack_138);
      }
      puRam00000001800c2ee0 = puVar4;
      FUN_180036440();
    }
    if (puRam00000001800c2ee8 == (undefined8 *)0x0) {
      puStack_138 = (undefined8 *)FUN_18006d9e4(0x58);
      puVar4 = puVar8;
      if (puStack_138 != (undefined8 *)0x0) {
        puVar4 = (undefined8 *)FUN_180039170(puStack_138);
      }
      puRam00000001800c2ee8 = puVar4;
      FUN_180039370();
      FUN_18000a460(*puRam00000001800c2ee8);
    }
    if (puRam00000001800c2ef0 != (undefined8 *)0x0) {
      apuStack_38[0] = &UNK_180096870;
      ppuStack_20 = apuStack_38;
      puStack_88 = &UNK_180095a98;
      uStack_60 = 0;
      uStack_58 = 0;
      uStack_50 = 0;
      puStack_80 = &UNK_180001160;
      pcStack_78 = FUN_180018770;
      puVar5 = (undefined8 *)FUN_18006d9e4(0x20);
      puVar4 = puVar8;
      if (puVar5 != (undefined8 *)0x0) {
        *puVar5 = 0;
        puVar5[1] = 0;
        puVar5[2] = 0;
        puVar4 = puVar5;
      }
      puStack_138 = puVar4;
      puVar6 = (undefined8 *)FUN_18006d9e4(0x10);
      puVar5 = puVar8;
      if (puVar6 != (undefined8 *)0x0) {
        *(undefined4 *)puVar6 = 1;
        *(undefined4 *)(puVar6 + 1) = 0;
        puVar5 = puVar6;
      }
      FUN_180018470(puVar4,puVar5);
      puVar6 = (undefined8 *)FUN_18006d9e4(0x10);
      puVar5 = puVar8;
      if (puVar6 != (undefined8 *)0x0) {
        *(undefined4 *)puVar6 = 0xc;
        *(undefined4 *)(puVar6 + 1) = 0;
        puVar5 = puVar6;
      }
      FUN_180018470(puVar4,puVar5);
      puVar6 = (undefined8 *)FUN_18006d9e4(0x10);
      puVar5 = puVar8;
      if (puVar6 != (undefined8 *)0x0) {
        *(undefined4 *)puVar6 = 1;
        *(undefined4 *)(puVar6 + 1) = 0;
        puVar5 = puVar6;
      }
      FUN_180018470(puVar4,puVar5);
      puVar6 = (undefined8 *)FUN_18006d9e4(0x10);
      puVar5 = puVar8;
      if (puVar6 != (undefined8 *)0x0) {
        *(undefined4 *)puVar6 = 0xd;
        *(undefined4 *)(puVar6 + 1) = 0;
        puVar5 = puVar6;
      }
      FUN_180018470(puVar4,puVar5);
      puVar6 = (undefined8 *)FUN_18006d9e4(0x10);
      puVar5 = puVar8;
      if (puVar6 != (undefined8 *)0x0) {
        *(undefined4 *)puVar6 = 1;
        *(undefined4 *)(puVar6 + 1) = 0;
        puVar5 = puVar6;
      }
      FUN_180018470(puVar4,puVar5);
      if (ppuStack_20 == (undefined **)0x0) {
        FUN_18006ce70();
        pcVar1 = (code *)swi(3);
        (*pcVar1)();
        return;
      }
      uVar7 = (**(code **)(*ppuStack_20 + 8))();
      puVar6 = (undefined8 *)FUN_18006d9e4(0x10);
      puVar5 = puVar8;
      if (puVar6 != (undefined8 *)0x0) {
        *(undefined4 *)puVar6 = 9;
        puVar6[1] = uVar7;
        puVar5 = puVar6;
      }
      FUN_180018470(puVar4,puVar5);
      puVar6 = (undefined8 *)FUN_18006d9e4(0x10);
      puVar5 = puVar8;
      if (puVar6 != (undefined8 *)0x0) {
        *(undefined4 *)puVar6 = 0xb;
        *(undefined4 *)(puVar6 + 1) = 0;
        puVar5 = puVar6;
      }
      FUN_180018470(puVar4,puVar5);
      puVar5 = (undefined8 *)FUN_18006d9e4(0x10);
      if (puVar5 != (undefined8 *)0x0) {
        *(undefined4 *)puVar5 = 4;
        *(undefined4 *)(puVar5 + 1) = 0;
        puVar8 = puVar5;
      }
      FUN_180018470(puVar4,puVar8);
      apuStack_d0[0] = &UNK_1800968a0;
      ppuStack_b8 = apuStack_d0;
      FUN_180013df0(&puStack_88,puVar4,apuStack_d0);
      if (puVar4 != (undefined8 *)0x0) {
        FUN_1800183d0(puVar4);
        func_0x00018006d954(puVar4);
      }
      FUN_180013d30(&puStack_88);
      if (ppuStack_20 != (undefined **)0x0) {
        (**(code **)(*ppuStack_20 + 0x18))
                  (ppuStack_20,
                   CONCAT71((int7)((ulonglong)apuStack_38 >> 8),ppuStack_20 != apuStack_38));
      }
    }
  }
  FUN_18006d210(uStack_18 ^ (ulonglong)auStack_158);
  return;
}
