// 180013df0  step_pipeline  size=3147
// The generic "run these steps" engine behind P0 and the module lifecycle.
// It registers a handler (a std::function-like closure with vtable) for each
// step id 1..0x12, then walks the caller-supplied id list and invokes only the
// handlers whose id appears, in list order. Handlers are invoked through
// (**(code**)(*(node+0x18) + 8)) -- i.e. a virtual call on the std::function.
// Raw Ghidra decompiler output, unedited.

void FUN_180013df0(longlong *param_1,undefined8 param_2,longlong *param_3)

{
  char cVar1;
  longlong *plVar2;
  code *pcVar3;
  char *pcVar4;
  undefined8 *puVar5;
  undefined8 *puVar6;
  undefined8 uVar7;
  longlong *plVar8;
  longlong lVar9;
  undefined8 *puVar10;
  undefined8 *puVar11;
  ulonglong uVar12;
  ulonglong uVar13;
  undefined1 auStack_198 [32];
  char acStack_178 [8];
  undefined8 *puStack_170;
  char acStack_168 [16];
  char *pcStack_158;
  longlong *plStack_150;
  longlong **pplStack_148;
  longlong *plStack_140;
  undefined1 auStack_138 [8];
  undefined8 *puStack_130;
  undefined8 uStack_128;
  longlong lStack_118;
  undefined8 uStack_110;
  undefined8 uStack_108;
  longlong lStack_f8;
  longlong *plStack_f0;
  longlong *plStack_e8;
  undefined8 uStack_e0;
  undefined8 uStack_d0;
  longlong *plStack_c8;
  undefined8 uStack_c0;
  undefined *apuStack_b8 [4];
  char *pcStack_98;
  longlong *plStack_90;
  longlong **pplStack_88;
  longlong *plStack_80;
  longlong **pplStack_78;
  undefined4 auStack_68 [2];
  longlong alStack_60 [3];
  longlong *plStack_48;
  ulonglong uStack_40;
  
  uStack_c0 = 0xfffffffffffffffe;
  uStack_40 = uRam00000001800b6c00 ^ (ulonglong)auStack_198;
  uVar12 = 0;
  lStack_f8 = 0;
  acStack_168[0] = '\0';
  acStack_178[0] = '\0';
  plStack_f0 = (longlong *)0x0;
  plStack_e8 = (longlong *)0x0;
  uStack_e0 = 0;
  lStack_118 = 0;
  uStack_110 = 0;
  uStack_108 = 0;
  uStack_128 = 0;
  plStack_c8 = param_3;
  puVar5 = (undefined8 *)FUN_18006d9e4(0x48);
  if (puVar5 != (undefined8 *)0x0) {
    *puVar5 = puVar5;
    puVar5[1] = puVar5;
    puVar5[2] = puVar5;
    *(undefined1 *)(puVar5 + 8) = 1;
    *(undefined1 *)((longlong)puVar5 + 0x41) = 1;
    cVar1 = *(char *)((longlong)puVar5[1] + 0x41);
    puVar6 = (undefined8 *)puVar5[1];
    puVar11 = puVar5;
    while (puVar10 = puVar6, cVar1 == '\0') {
      if (*(int *)(puVar10 + 3) < 1) {
        puVar6 = (undefined8 *)puVar10[2];
        puVar10 = puVar11;
      }
      else {
        puVar6 = (undefined8 *)*puVar10;
      }
      cVar1 = *(char *)((longlong)puVar6 + 0x41);
      puVar11 = puVar10;
    }
    puStack_130 = puVar5;
    if ((puVar11 == puVar5) || (1 < *(int *)(puVar11 + 3))) {
      plStack_140 = (longlong *)0x0;
      pcStack_98 = (char *)CONCAT44(pcStack_98._4_4_,1);
      pplStack_78 = (longlong **)0x0;
      uVar7 = FUN_180006060(auStack_138,&pcStack_98);
      FUN_180005e50(auStack_138,&puStack_170,puVar11,uVar7);
      puVar11 = puStack_170;
      if (pplStack_78 != (longlong **)0x0) {
        (*(code *)(*pplStack_78)[3])
                  (pplStack_78,
                   CONCAT71((int7)((ulonglong)&plStack_90 >> 8),pplStack_78 != &plStack_90));
        pplStack_78 = (longlong **)0x0;
      }
    }
    plVar8 = puVar11 + 4;
    plVar2 = (longlong *)puVar11[7];
    if (plVar2 != (longlong *)0x0) {
      (**(code **)(*plVar2 + 0x18))(plVar2,plVar2 != plVar8);
      puVar11[7] = 0;
    }
    *plVar8 = (longlong)&UNK_180095ad0;
    puVar11[5] = acStack_178;
    puVar11[7] = plVar8;
    cVar1 = *(char *)((longlong)puStack_130[1] + 0x41);
    puVar5 = (undefined8 *)puStack_130[1];
    puVar6 = puStack_130;
    while (puVar11 = puVar5, cVar1 == '\0') {
      if (*(int *)(puVar11 + 3) < 2) {
        puVar5 = (undefined8 *)puVar11[2];
        puVar11 = puVar6;
      }
      else {
        puVar5 = (undefined8 *)*puVar11;
      }
      cVar1 = *(char *)((longlong)puVar5 + 0x41);
      puVar6 = puVar11;
    }
    if ((puVar6 == puStack_130) || (2 < *(int *)(puVar6 + 3))) {
      plStack_140 = (longlong *)0x0;
      pcStack_98 = (char *)CONCAT44(pcStack_98._4_4_,2);
      pplStack_78 = (longlong **)0x0;
      uVar7 = FUN_180006060(auStack_138,&pcStack_98);
      FUN_180005e50(auStack_138,&puStack_170,puVar6,uVar7);
      puVar6 = puStack_170;
      if (pplStack_78 != (longlong **)0x0) {
        (*(code *)(*pplStack_78)[3])
                  (pplStack_78,
                   CONCAT71((int7)((ulonglong)&plStack_90 >> 8),pplStack_78 != &plStack_90));
        pplStack_78 = (longlong **)0x0;
      }
    }
    plVar8 = puVar6 + 4;
    plVar2 = (longlong *)puVar6[7];
    if (plVar2 != (longlong *)0x0) {
      (**(code **)(*plVar2 + 0x18))(plVar2,plVar2 != plVar8);
      puVar6[7] = 0;
    }
    *plVar8 = (longlong)&UNK_180095b00;
    puVar6[5] = acStack_178;
    puVar6[6] = &lStack_118;
    puVar6[7] = plVar8;
    cVar1 = *(char *)((longlong)puStack_130[1] + 0x41);
    puVar5 = (undefined8 *)puStack_130[1];
    puVar6 = puStack_130;
    while (puVar11 = puVar5, cVar1 == '\0') {
      if (*(int *)(puVar11 + 3) < 3) {
        puVar5 = (undefined8 *)puVar11[2];
        puVar11 = puVar6;
      }
      else {
        puVar5 = (undefined8 *)*puVar11;
      }
      cVar1 = *(char *)((longlong)puVar5 + 0x41);
      puVar6 = puVar11;
    }
    if ((puVar6 == puStack_130) || (3 < *(int *)(puVar6 + 3))) {
      plStack_140 = (longlong *)0x0;
      pcStack_98 = (char *)CONCAT44(pcStack_98._4_4_,3);
      pplStack_78 = (longlong **)0x0;
      uVar7 = FUN_180006060(auStack_138,&pcStack_98);
      FUN_180005e50(auStack_138,&puStack_170,puVar6,uVar7);
      puVar6 = puStack_170;
      if (pplStack_78 != (longlong **)0x0) {
        (*(code *)(*pplStack_78)[3])
                  (pplStack_78,
                   CONCAT71((int7)((ulonglong)&plStack_90 >> 8),pplStack_78 != &plStack_90));
        pplStack_78 = (longlong **)0x0;
      }
    }
    plVar8 = puVar6 + 4;
    plVar2 = (longlong *)puVar6[7];
    if (plVar2 != (longlong *)0x0) {
      (**(code **)(*plVar2 + 0x18))(plVar2,plVar2 != plVar8);
      puVar6[7] = 0;
    }
    *plVar8 = (longlong)&UNK_180095b30;
    puVar6[5] = acStack_178;
    puVar6[6] = &lStack_118;
    puVar6[7] = plVar8;
    cVar1 = *(char *)((longlong)puStack_130[1] + 0x41);
    puVar5 = (undefined8 *)puStack_130[1];
    puVar6 = puStack_130;
    while (puVar11 = puVar5, cVar1 == '\0') {
      if (*(int *)(puVar11 + 3) < 4) {
        puVar5 = (undefined8 *)puVar11[2];
        puVar11 = puVar6;
      }
      else {
        puVar5 = (undefined8 *)*puVar11;
      }
      cVar1 = *(char *)((longlong)puVar5 + 0x41);
      puVar6 = puVar11;
    }
    if ((puVar6 == puStack_130) || (4 < *(int *)(puVar6 + 3))) {
      plStack_140 = (longlong *)0x0;
      pcStack_98 = (char *)CONCAT44(pcStack_98._4_4_,4);
      pplStack_78 = (longlong **)0x0;
      uVar7 = FUN_180006060(auStack_138,&pcStack_98);
      FUN_180005e50(auStack_138,&puStack_170,puVar6,uVar7);
      puVar6 = puStack_170;
      if (pplStack_78 != (longlong **)0x0) {
        (*(code *)(*pplStack_78)[3])
                  (pplStack_78,
                   CONCAT71((int7)((ulonglong)&plStack_90 >> 8),pplStack_78 != &plStack_90));
        pplStack_78 = (longlong **)0x0;
      }
    }
    plVar8 = puVar6 + 4;
    plVar2 = (longlong *)puVar6[7];
    if (plVar2 != (longlong *)0x0) {
      (**(code **)(*plVar2 + 0x18))(plVar2,plVar2 != plVar8);
      puVar6[7] = 0;
    }
    *plVar8 = (longlong)&UNK_180095b60;
    puVar6[5] = acStack_178;
    puVar6[6] = acStack_168;
    puVar6[7] = plVar8;
    cVar1 = *(char *)((longlong)puStack_130[1] + 0x41);
    puVar5 = (undefined8 *)puStack_130[1];
    puVar6 = puStack_130;
    while (puVar11 = puVar5, cVar1 == '\0') {
      if (*(int *)(puVar11 + 3) < 5) {
        puVar5 = (undefined8 *)puVar11[2];
        puVar11 = puVar6;
      }
      else {
        puVar5 = (undefined8 *)*puVar11;
      }
      cVar1 = *(char *)((longlong)puVar5 + 0x41);
      puVar6 = puVar11;
    }
    if ((puVar6 == puStack_130) || (5 < *(int *)(puVar6 + 3))) {
      plStack_140 = (longlong *)0x0;
      pcStack_98 = (char *)CONCAT44(pcStack_98._4_4_,5);
      pplStack_78 = (longlong **)0x0;
      uVar7 = FUN_180006060(auStack_138,&pcStack_98);
      FUN_180005e50(auStack_138,&puStack_170,puVar6,uVar7);
      puVar6 = puStack_170;
      if (pplStack_78 != (longlong **)0x0) {
        (*(code *)(*pplStack_78)[3])
                  (pplStack_78,
                   CONCAT71((int7)((ulonglong)&plStack_90 >> 8),pplStack_78 != &plStack_90));
        pplStack_78 = (longlong **)0x0;
      }
    }
    plVar2 = (longlong *)puVar6[7];
    if (plVar2 != (longlong *)0x0) {
      (**(code **)(*plVar2 + 0x18))(plVar2,plVar2 != puVar6 + 4);
      puVar6[7] = 0;
    }
    puVar5 = (undefined8 *)FUN_18006d9e4(0x20);
    if (puVar5 != (undefined8 *)0x0) {
      *puVar5 = &UNK_180095b90;
      puVar5[1] = acStack_178;
      puVar5[2] = &lStack_118;
      puVar5[3] = &plStack_f0;
      puVar6[7] = puVar5;
      cVar1 = *(char *)((longlong)puStack_130[1] + 0x41);
      puVar5 = (undefined8 *)puStack_130[1];
      puVar6 = puStack_130;
      while (puVar11 = puVar5, cVar1 == '\0') {
        if (*(int *)(puVar11 + 3) < 6) {
          puVar5 = (undefined8 *)puVar11[2];
          puVar11 = puVar6;
        }
        else {
          puVar5 = (undefined8 *)*puVar11;
        }
        cVar1 = *(char *)((longlong)puVar5 + 0x41);
        puVar6 = puVar11;
      }
      if ((puVar6 == puStack_130) || (6 < *(int *)(puVar6 + 3))) {
        plStack_140 = (longlong *)0x0;
        pcStack_98 = (char *)CONCAT44(pcStack_98._4_4_,6);
        pplStack_78 = (longlong **)0x0;
        uVar7 = FUN_180006060(auStack_138,&pcStack_98);
        FUN_180005e50(auStack_138,&puStack_170,puVar6,uVar7);
        puVar6 = puStack_170;
        if (pplStack_78 != (longlong **)0x0) {
          (*(code *)(*pplStack_78)[3])
                    (pplStack_78,
                     CONCAT71((int7)((ulonglong)&plStack_90 >> 8),pplStack_78 != &plStack_90));
          pplStack_78 = (longlong **)0x0;
        }
      }
      plVar2 = (longlong *)puVar6[7];
      if (plVar2 != (longlong *)0x0) {
        (**(code **)(*plVar2 + 0x18))(plVar2,plVar2 != puVar6 + 4);
        puVar6[7] = 0;
      }
      puVar5 = (undefined8 *)FUN_18006d9e4(0x20);
      if (puVar5 == (undefined8 *)0x0) {
        puStack_170 = (undefined8 *)0x0;
        FUN_18006d2fc(&pcStack_158,&puStack_170);
        pcStack_158 = &UNK_180089448;
        FUN_18006ec5c(&pcStack_158,&UNK_1800b2430);
        pcVar3 = (code *)swi(3);
        (*pcVar3)();
        return;
      }
      *puVar5 = &UNK_180095bc0;
      puVar5[1] = acStack_178;
      puVar5[2] = &lStack_118;
      puVar5[3] = &plStack_f0;
      puVar6[7] = puVar5;
      pcStack_158 = acStack_178;
      plStack_150 = &lStack_118;
      pplStack_148 = &plStack_f0;
      cVar1 = *(char *)((longlong)puStack_130[1] + 0x41);
      puVar5 = (undefined8 *)puStack_130[1];
      puVar6 = puStack_130;
      while (puVar11 = puVar5, cVar1 == '\0') {
        if (*(int *)(puVar11 + 3) < 7) {
          puVar5 = (undefined8 *)puVar11[2];
          puVar11 = puVar6;
        }
        else {
          puVar5 = (undefined8 *)*puVar11;
        }
        cVar1 = *(char *)((longlong)puVar5 + 0x41);
        puVar6 = puVar11;
      }
      pcStack_98 = pcStack_158;
      plStack_90 = plStack_150;
      pplStack_88 = pplStack_148;
      if ((puVar6 == puStack_130) || (7 < *(int *)(puVar6 + 3))) {
        plStack_80 = (longlong *)0x0;
        auStack_68[0] = 7;
        plStack_48 = (longlong *)0x0;
        uVar7 = FUN_180006060(auStack_138,auStack_68);
        FUN_180005e50(auStack_138,&puStack_170,puVar6,uVar7);
        puVar6 = puStack_170;
        if (plStack_48 != (longlong *)0x0) {
          (**(code **)(*plStack_48 + 0x18))
                    (plStack_48,
                     CONCAT71((int7)((ulonglong)alStack_60 >> 8),plStack_48 != alStack_60));
          plStack_48 = (longlong *)0x0;
        }
      }
      FUN_180016ac0(puVar6 + 4,&pcStack_158);
      puStack_170 = (undefined8 *)CONCAT44(puStack_170._4_4_,8);
      plVar8 = (longlong *)FUN_180005ca0(auStack_138,&puStack_170);
      plVar2 = (longlong *)plVar8[3];
      if (plVar2 != (longlong *)0x0) {
        (**(code **)(*plVar2 + 0x18))(plVar2,plVar2 != plVar8);
        plVar8[3] = 0;
      }
      *plVar8 = (longlong)&UNK_180095c20;
      plVar8[1] = (longlong)acStack_178;
      plVar8[2] = (longlong)param_1;
      plVar8[3] = (longlong)plVar8;
      puStack_170 = (undefined8 *)CONCAT44(puStack_170._4_4_,9);
      plVar8 = (longlong *)FUN_180005ca0(auStack_138,&puStack_170);
      plVar2 = (longlong *)plVar8[3];
      if (plVar2 != (longlong *)0x0) {
        (**(code **)(*plVar2 + 0x18))(plVar2,plVar2 != plVar8);
        plVar8[3] = 0;
      }
      *plVar8 = (longlong)&UNK_180095c50;
      plVar8[1] = (longlong)acStack_178;
      plVar8[2] = (longlong)&lStack_f8;
      plVar8[3] = (longlong)plVar8;
      puStack_170._0_4_ = 10;
      pcStack_158 = acStack_178;
      pplStack_148 = (longlong **)&lStack_118;
      plStack_150 = param_1;
      pcStack_98 = pcStack_158;
      plStack_90 = param_1;
      pplStack_88 = pplStack_148;
      uVar7 = FUN_180005ca0(auStack_138,&puStack_170);
      FUN_180016b80(uVar7,&pcStack_158);
      puStack_170._0_4_ = 0xb;
      pcStack_158 = acStack_178;
      plStack_150 = &lStack_f8;
      pplStack_148 = (longlong **)&lStack_118;
      pcStack_98 = pcStack_158;
      plStack_90 = plStack_150;
      pplStack_88 = pplStack_148;
      uVar7 = FUN_180005ca0(auStack_138,&puStack_170);
      FUN_180016c40(uVar7,&pcStack_158);
      puStack_170 = (undefined8 *)CONCAT44(puStack_170._4_4_,0xc);
      plVar8 = (longlong *)FUN_180005ca0(auStack_138,&puStack_170);
      plVar2 = (longlong *)plVar8[3];
      if (plVar2 != (longlong *)0x0) {
        (**(code **)(*plVar2 + 0x18))(plVar2,plVar2 != plVar8);
        plVar8[3] = 0;
      }
      *plVar8 = (longlong)&UNK_180095ce0;
      plVar8[1] = (longlong)acStack_178;
      plVar8[3] = (longlong)plVar8;
      puStack_170 = (undefined8 *)CONCAT44(puStack_170._4_4_,0xd);
      plVar8 = (longlong *)FUN_180005ca0(auStack_138,&puStack_170);
      plVar2 = (longlong *)plVar8[3];
      if (plVar2 != (longlong *)0x0) {
        (**(code **)(*plVar2 + 0x18))(plVar2,plVar2 != plVar8);
        plVar8[3] = 0;
      }
      *plVar8 = (longlong)&UNK_180095d10;
      plVar8[1] = (longlong)acStack_178;
      plVar8[2] = (longlong)&lStack_f8;
      plVar8[3] = (longlong)plVar8;
      puStack_170._0_4_ = 0xe;
      pcStack_158 = acStack_178;
      plStack_150 = &lStack_118;
      pplStack_148 = &plStack_f0;
      plStack_140 = param_1;
      pcStack_98 = pcStack_158;
      plStack_90 = plStack_150;
      pplStack_88 = pplStack_148;
      plStack_80 = param_1;
      uVar7 = FUN_180005ca0(auStack_138,&puStack_170);
      FUN_180016d00(uVar7,&pcStack_98);
      puStack_170._0_4_ = 0xf;
      pcStack_158 = acStack_178;
      plStack_150 = &lStack_118;
      pplStack_148 = &plStack_f0;
      pcStack_98 = pcStack_158;
      plStack_90 = plStack_150;
      pplStack_88 = pplStack_148;
      uVar7 = FUN_180005ca0(auStack_138,&puStack_170);
      FUN_180016dc0(uVar7,&pcStack_158);
      puStack_170._0_4_ = 0x10;
      pcStack_158 = acStack_178;
      plStack_150 = &lStack_118;
      pplStack_148 = &plStack_f0;
      plStack_140 = param_1;
      pcStack_98 = pcStack_158;
      plStack_90 = plStack_150;
      pplStack_88 = pplStack_148;
      plStack_80 = param_1;
      uVar7 = FUN_180005ca0(auStack_138,&puStack_170);
      FUN_180016e80(uVar7,&pcStack_98);
      puStack_170._0_4_ = 0x11;
      pcStack_158 = acStack_178;
      plStack_150 = &lStack_118;
      pplStack_148 = &plStack_f0;
      pcStack_98 = pcStack_158;
      plStack_90 = plStack_150;
      pplStack_88 = pplStack_148;
      uVar7 = FUN_180005ca0(auStack_138,&puStack_170);
      FUN_180016f40(uVar7,&pcStack_158);
      puStack_170 = (undefined8 *)CONCAT44(puStack_170._4_4_,0x12);
      plVar8 = (longlong *)FUN_180005ca0(auStack_138,&puStack_170);
      plVar2 = (longlong *)plVar8[3];
      if (plVar2 != (longlong *)0x0) {
        (**(code **)(*plVar2 + 0x18))(plVar2,plVar2 != plVar8);
        plVar8[3] = 0;
      }
      *plVar8 = (longlong)&UNK_180095e00;
      plVar8[1] = (longlong)acStack_178;
      plVar8[2] = (longlong)&lStack_118;
      plVar8[3] = (longlong)plVar8;
      FUN_1800158d0(&pcStack_158,param_2);
      pcVar4 = pcStack_158;
      uVar13 = (longlong)plStack_150 - (longlong)pcStack_158 >> 3;
      if (uVar13 != 0) {
        if (uVar13 == 0) {
          FUN_18006cdd4(&UNK_180095a60);
          pcVar3 = (code *)swi(3);
          (*pcVar3)();
          return;
        }
        do {
          uVar7 = *(undefined8 *)(pcVar4 + uVar12 * 8);
          lVar9 = FUN_180015cc0(auStack_138,uVar7);
          if (*(longlong *)(lVar9 + 0x18) == 0) {
            FUN_18006ce70();
            pcVar3 = (code *)swi(3);
            (*pcVar3)();
            return;
          }
          (**(code **)(**(longlong **)(lVar9 + 0x18) + 8))(*(longlong **)(lVar9 + 0x18),uVar7);
          if (acStack_178[0] != '\0') goto code_r0x0001800148d4;
        } while ((acStack_168[0] == '\0') && (uVar12 = uVar12 + 1, uVar12 < uVar13));
      }
      plVar2 = (longlong *)param_3[3];
      if (plVar2 == (longlong *)0x0) {
        FUN_18006ce70();
        pcVar3 = (code *)swi(3);
        (*pcVar3)();
        return;
      }
      (**(code **)(*plVar2 + 8))(plVar2,&lStack_118);
code_r0x0001800148d4:
      if (pcVar4 != (char *)0x0) {
        func_0x00018006d954(pcVar4);
      }
      FUN_180016570(auStack_138,&uStack_d0,*puStack_130,puStack_130);
      func_0x00018006d954(puStack_130);
      if (lStack_118 != 0) {
        func_0x00018006d954();
      }
      plVar8 = plStack_e8;
      lStack_118 = 0;
      uStack_110 = 0;
      uStack_108 = 0;
      plVar2 = plStack_f0;
      if (plStack_f0 != (longlong *)0x0) {
        for (; plVar2 != plVar8; plVar2 = plVar2 + 1) {
          if (*plVar2 != 0) {
            func_0x00018006d954();
          }
        }
        func_0x00018006d954(plStack_f0);
      }
      plStack_f0 = (longlong *)0x0;
      plStack_e8 = (longlong *)0x0;
      uStack_e0 = 0;
      plVar2 = (longlong *)param_3[3];
      if (plVar2 != (longlong *)0x0) {
        (**(code **)(*plVar2 + 0x18))(plVar2,plVar2 != param_3);
        param_3[3] = 0;
      }
      goto code_r0x000180014a14;
    }
    puStack_170 = (undefined8 *)0x0;
    FUN_18006d2fc(&pcStack_158,&puStack_170);
    pcStack_158 = &UNK_180089448;
    FUN_18006ec5c(&pcStack_158,&UNK_1800b2430);
  }
  uStack_d0 = 0;
  FUN_18006d2fc(apuStack_b8,&uStack_d0);
  apuStack_b8[0] = &UNK_180089448;
  FUN_18006ec5c(apuStack_b8,&UNK_1800b2430);
code_r0x000180014a14:
  FUN_18006d210(uStack_40 ^ (ulonglong)auStack_198);
  return;
}
