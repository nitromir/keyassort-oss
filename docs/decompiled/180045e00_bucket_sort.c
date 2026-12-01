// 180045e00  bucket_sort  size=1989
// Generic bucketing + bucket-sort helper. Takes an array of 0x28-byte records at
// param_4, derives a per-item count, maps it to one of 7 classes with the
// hard-coded ladder 18 / 25 / 71 / 198 / 540 / 1434, records a 256-bit class
// mask per item (1ull << (class-1) into a 4-qword bitset), then bucket-sorts by
// class. The comparator/key/advance operations are virtual calls on the policy
// object in param_1 (offsets +0x10, +0x18, +0x20, +0x28, +0x30, +0x40), so the
// routine itself is domain-agnostic.
// Records: 0x60-byte stride in the internal vector (FUN_180045990 growth policy
// is cap + cap/2), 0x28-byte input stride, 0x20-byte (4 qword) bucket vector.
// Raw Ghidra decompiler output, unedited.

void FUN_180045e00(longlong *param_1,longlong param_2,undefined8 param_3,longlong param_4,
                  uint param_5)

{
  code *pcVar1;
  bool bVar2;
  longlong *plVar3;
  longlong *plVar4;
  undefined1 uVar5;
  uint uVar6;
  int iVar7;
  undefined8 uVar8;
  longlong lVar9;
  longlong lVar10;
  ulonglong uVar11;
  undefined1 *puVar12;
  uint *puVar13;
  ulonglong uVar14;
  undefined1 *puVar15;
  undefined8 *puVar16;
  undefined8 *puVar17;
  undefined1 *puVar18;
  longlong *plVar19;
  undefined1 *puVar20;
  longlong lStackX_10;
  longlong lStackX_20;
  uint uStack_158;
  longlong lStack_150;
  undefined1 *puStack_148;
  undefined1 *puStack_140;
  undefined1 *puStack_138;
  undefined1 *puStack_128;
  undefined1 auStack_120 [16];
  longlong lStack_110;
  undefined8 *puStack_108;
  undefined1 auStack_f8 [16];
  longlong lStack_e8;
  undefined8 *puStack_e0;
  undefined8 uStack_d0;
  undefined4 uStack_c8;
  undefined1 uStack_c4;
  undefined2 uStack_c3;
  undefined1 uStack_c1;
  longlong *plStack_c0;
  longlong *plStack_b8;
  undefined8 uStack_b0;
  undefined1 *puStack_a0;
  undefined1 *puStack_98;
  undefined1 auStack_90 [16];
  longlong lStack_80;
  undefined8 *puStack_78;
  undefined8 uStack_68;
  undefined1 auStack_60 [40];
  
  uStack_68 = 0xfffffffffffffffe;
  plStack_c0 = (longlong *)0x0;
  plStack_b8 = (longlong *)0x0;
  uStack_b0 = 0;
  puStack_128 = (undefined1 *)(ulonglong)param_5;
  FUN_180045cd0(&plStack_c0,puStack_128);
  puStack_148 = (undefined1 *)0x0;
  puStack_140 = (undefined1 *)0x0;
  puStack_138 = (undefined1 *)0x0;
  FUN_180045990(&puStack_148,param_5);
  uStack_158 = 0;
  puVar12 = puStack_148;
  if (param_5 != 0) {
    lStack_150 = 0;
    puVar18 = puStack_140;
    puVar20 = puStack_138;
    lStackX_20 = param_4;
    do {
      uVar5 = (**(code **)(*param_1 + 0x28))(param_1);
      FUN_180054ca0(auStack_120,lStackX_20);
      uVar8 = func_0x000180051280();
      FUN_180054ca0(auStack_f8,uVar8);
      uStack_d0 = 0;
      uStack_c8 = 0;
      uStack_c3 = 0x100;
      uStack_c1 = 0;
      uStack_c4 = uVar5;
      uVar6 = func_0x000180051a60(auStack_120);
      if (uVar6 < 0x12) {
        iVar7 = 1;
      }
      else if (uVar6 < 0x19) {
        iVar7 = 2;
      }
      else if (uVar6 < 0x47) {
        iVar7 = 3;
      }
      else if (uVar6 < 0xc6) {
        iVar7 = 4;
      }
      else if (uVar6 < 0x21c) {
        iVar7 = 5;
      }
      else {
        iVar7 = (0x59a < uVar6) + 6;
      }
      uStack_d0 = CONCAT44(uStack_d0._4_4_,iVar7);
      FUN_1800542b0(auStack_f8,iVar7);
      if ((auStack_120 < puVar18) && (puVar12 <= auStack_120)) {
        lVar9 = (longlong)(auStack_120 + -(longlong)puVar12) / 6 +
                ((longlong)(auStack_120 + -(longlong)puVar12) >> 0x3f);
        if (puVar18 == puVar20) {
          lVar10 = ((longlong)puVar18 - (longlong)puVar12) / 6 +
                   ((longlong)puVar18 - (longlong)puVar12 >> 0x3f);
          uVar14 = (lVar10 >> 4) - (lVar10 >> 0x3f);
          if (0x2aaaaaaaaaaaaa9 < uVar14) {
            FUN_18006cd78(&UNK_180095a80);
            pcVar1 = (code *)swi(3);
            (*pcVar1)();
            return;
          }
          uVar14 = uVar14 + 1;
          uVar11 = ((longlong)puVar20 - (longlong)puVar12) / 0x60;
          if (uVar11 < uVar14) {
            if (0x2aaaaaaaaaaaaaa - (uVar11 >> 1) < uVar11) {
              uVar11 = 0;
            }
            else {
              uVar11 = uVar11 + (uVar11 >> 1);
            }
            if (uVar11 < uVar14) {
              uVar11 = uVar14;
            }
            FUN_180045990(&puStack_148,uVar11);
            puVar12 = puStack_148;
            puVar18 = puStack_140;
            puVar20 = puStack_138;
          }
        }
        puVar15 = puVar12 + ((lVar9 >> 4) - (lVar9 >> 0x3f)) * 0x60;
        puStack_a0 = puVar18;
        puStack_98 = puVar18;
        if (puVar18 != (undefined1 *)0x0) {
          FUN_180054ca0(puVar18,puVar15);
          FUN_180054ca0(puVar18 + 0x28,puVar15 + 0x28);
          *(undefined4 *)(puVar18 + 0x50) = *(undefined4 *)(puVar15 + 0x50);
          *(undefined4 *)(puVar18 + 0x54) = *(undefined4 *)(puVar15 + 0x54);
          *(undefined4 *)(puVar18 + 0x58) = *(undefined4 *)(puVar15 + 0x58);
          puVar18[0x5c] = puVar15[0x5c];
          puVar18[0x5d] = puVar15[0x5d];
          puVar18[0x5e] = puVar15[0x5e];
          puVar18[0x5f] = puVar15[0x5f];
        }
      }
      else {
        if (puVar18 == puVar20) {
          lVar9 = ((longlong)puVar18 - (longlong)puVar12) / 6 +
                  ((longlong)puVar18 - (longlong)puVar12 >> 0x3f);
          uVar14 = (lVar9 >> 4) - (lVar9 >> 0x3f);
          if (0x2aaaaaaaaaaaaa9 < uVar14) {
            FUN_18006cd78(&UNK_180095a80);
            puVar12 = puStack_148;
            break;
          }
          uVar14 = uVar14 + 1;
          uVar11 = ((longlong)puVar20 - (longlong)puVar12) / 0x60;
          if (uVar11 < uVar14) {
            if (0x2aaaaaaaaaaaaaa - (uVar11 >> 1) < uVar11) {
              uVar11 = 0;
            }
            else {
              uVar11 = uVar11 + (uVar11 >> 1);
            }
            if (uVar11 < uVar14) {
              uVar11 = uVar14;
            }
            FUN_180045990(&puStack_148,uVar11);
            puVar18 = puStack_140;
            puVar20 = puStack_138;
          }
        }
        puVar12 = puStack_148;
        puStack_a0 = puVar18;
        puStack_98 = puVar18;
        if (puVar18 != (undefined1 *)0x0) {
          FUN_180054ca0(puVar18,auStack_120);
          FUN_180054ca0(puVar18 + 0x28,auStack_f8);
          *(undefined4 *)(puVar18 + 0x50) = (undefined4)uStack_d0;
          *(undefined4 *)(puVar18 + 0x54) = uStack_d0._4_4_;
          *(undefined4 *)(puVar18 + 0x58) = uStack_c8;
          puVar18[0x5c] = uStack_c4;
          puVar18[0x5d] = (undefined1)uStack_c3;
          puVar18[0x5e] = uStack_c3._1_1_;
          puVar18[0x5f] = uStack_c1;
          puVar12 = puStack_148;
        }
      }
      puVar18 = puVar18 + 0x60;
      lStackX_20 = lStackX_20 + 0x28;
      puVar16 = puStack_e0;
      for (lVar9 = lStack_e8; lVar9 != 0; lVar9 = lVar9 + -1) {
        *puVar16 = 0;
        puVar16 = puVar16 + 1;
      }
      puStack_140 = puVar18;
      func_0x000180013cb0(puStack_e0);
      puVar16 = puStack_108;
      for (lVar9 = lStack_110; lVar9 != 0; lVar9 = lVar9 + -1) {
        *puVar16 = 0;
        puVar16 = puVar16 + 1;
      }
      func_0x000180013cb0(puStack_108);
      FUN_180042a40(puVar12 + (ulonglong)uStack_158 * 0x60);
      uVar8 = (**(code **)(*param_1 + 0x10))(param_1);
      uVar8 = FUN_180054ca0(auStack_60,uVar8);
      FUN_180044910(plStack_c0 + (ulonglong)uStack_158 * 4,
                    1L << ((char)*(undefined4 *)(puVar12 + lStack_150 + 0x50) - 1U & 0x3f),uVar8);
      uStack_158 = uStack_158 + 1;
      lStack_150 = lStack_150 + 0x60;
    } while (uStack_158 < param_5);
  }
  uStack_158 = 0;
  FUN_180054ca0(auStack_90,param_3);
  while( true ) {
    puVar18 = puStack_148;
    bVar2 = false;
    uVar14 = 0;
    if (param_5 == 0) break;
    puVar13 = (uint *)(puVar12 + 0x58);
    plVar19 = plStack_c0;
    do {
      if ((*(char *)((longlong)puVar13 + 7) == '\0') && (uStack_158 == puVar13[-1])) {
        lVar9 = *plVar19 + (ulonglong)(*puVar13 >> 1) * 0x28;
        if (*(char *)((longlong)puVar13 + 5) == '\0') {
          (**(code **)(*param_1 + 0x40))(param_1,lVar9,auStack_90);
        }
        else {
          lVar10 = *param_1;
          uVar8 = (**(code **)(lVar10 + 0x20))(param_1,auStack_90);
          (**(code **)(lVar10 + 0x40))(param_1,lVar9,uVar8);
        }
        FUN_180042a40(puVar18 + uVar14 * 0x60);
      }
      if ((bVar2) || (*(char *)((longlong)puVar13 + 7) == '\0')) {
        bVar2 = true;
      }
      uVar6 = (int)uVar14 + 1;
      uVar14 = (ulonglong)uVar6;
      plVar19 = plVar19 + 4;
      puVar13 = puVar13 + 0x18;
    } while (uVar6 < param_5);
    if (!bVar2) break;
    uVar8 = (**(code **)(*param_1 + 0x30))(param_1,auStack_90);
    FUN_180053b00(auStack_90,uVar8);
    uStack_158 = uStack_158 + 1;
    puVar12 = puStack_148;
  }
  puVar16 = puStack_78;
  plVar19 = plStack_c0;
  lStackX_10 = param_2;
  if (param_5 != 0) {
    do {
      FUN_180053b00(lStackX_10,*plVar19 + -0x28 + ((plVar19[1] - *plVar19) / 0x28) * 0x28);
      uVar14 = (plVar19[1] - *plVar19) / 0x28;
      if (1 < uVar14) {
        iVar7 = (int)uVar14;
        uVar6 = iVar7 - 2;
        if (0 < (int)uVar6) {
          lVar9 = (longlong)(int)uVar6 * 0x28;
          lVar10 = (longlong)(iVar7 + -1) * 0x28;
          uVar14 = (ulonglong)uVar6;
          do {
            (**(code **)(*param_1 + 0x40))(param_1,*plVar19 + lVar9,*plVar19 + lVar10);
            (**(code **)(*param_1 + 0x40))(param_1,lStackX_10,lVar9 + *plVar19);
            lVar10 = lVar10 + -0x28;
            lVar9 = lVar9 + -0x28;
            uVar14 = uVar14 - 1;
          } while (uVar14 != 0);
        }
        (**(code **)(*param_1 + 0x40))(param_1,*plVar19,*plVar19 + 0x28);
        lVar9 = *plVar19;
        lVar10 = *param_1;
        uVar8 = (**(code **)(lVar10 + 0x30))(param_1,lStackX_10);
        uVar8 = (**(code **)(lVar10 + 0x18))(param_1,uVar8,lVar9);
        FUN_180053b00(lStackX_10,uVar8);
      }
      puStack_128 = puStack_128 + -1;
      plVar19 = plVar19 + 4;
      lStackX_10 = lStackX_10 + 0x28;
    } while (puStack_128 != (undefined1 *)0x0);
    puStack_128 = (undefined1 *)0x0;
    puVar16 = puStack_78;
  }
  for (; puVar12 = puStack_140, lStack_80 != 0; lStack_80 = lStack_80 + -1) {
    *puVar16 = 0;
    puVar16 = puVar16 + 1;
  }
  func_0x000180013cb0(puStack_78);
  puVar20 = puStack_148;
  puVar18 = puStack_148;
  if (puStack_148 != (undefined1 *)0x0) {
    for (; puStack_128 = puVar18, puVar18 != puVar12; puVar18 = puVar18 + 0x60) {
      puVar16 = *(undefined8 **)(puVar18 + 0x40);
      puVar17 = puVar16;
      for (lVar9 = *(longlong *)(puVar18 + 0x38); lVar9 != 0; lVar9 = lVar9 + -1) {
        *puVar17 = 0;
        puVar17 = puVar17 + 1;
      }
      func_0x000180013cb0(puVar16);
      puVar16 = *(undefined8 **)(puVar18 + 0x18);
      puVar17 = puVar16;
      for (lVar9 = *(longlong *)(puVar18 + 0x10); lVar9 != 0; lVar9 = lVar9 + -1) {
        *puVar17 = 0;
        puVar17 = puVar17 + 1;
      }
      func_0x000180013cb0(puVar16);
    }
    func_0x00018006d954(puVar20);
  }
  plVar4 = plStack_b8;
  plVar3 = plStack_c0;
  plVar19 = plStack_c0;
  if (plStack_c0 != (longlong *)0x0) {
    for (; plVar19 != plVar4; plVar19 = plVar19 + 4) {
      puVar16 = (undefined8 *)*plVar19;
      if (puVar16 != (undefined8 *)0x0) {
        puVar17 = (undefined8 *)plVar19[1];
        for (; puVar16 != puVar17; puVar16 = puVar16 + 5) {
          (**(code **)*puVar16)(puVar16,0);
        }
        func_0x00018006d954(*plVar19);
      }
      *plVar19 = 0;
      plVar19[1] = 0;
      plVar19[2] = 0;
    }
    func_0x00018006d954(plVar3);
  }
  return;
}
