// 180036440  property_name_registry  size=11563   *** TRUNCATED ***
// Builds the automation name table: for each of ~64 property names it
//   - allocates a 0x18-byte node, SysAllocString(name), stores it at
//     *(BSTR**)(*obj + slot*8) where slot < 0x200
//   - inserts {slot -> node} into the std::map at obj+8 (FUN_18001c4c0 /
//     FUN_18001c100)
// The name strings live at 0x180096900, 0x180096910, 0x180096938, 0x180096958,
// 0x180096978, 0x180096998, 0x1800969b0, 0x1800969c0, 0x1800969d0, 0x1800969e8,
// 0x180096a08, 0x180096a30, 0x180096a58, 0x180096a70, 0x180096a98, 0x180096ab0,
// 0x180096ae0, 0x180096af8, 0x180096b38, 0x180096b60, 0x180096b88, 0x180096ba0,
// 0x180096bc0, 0x180096be0, 0x180096c08, 0x180096c38, 0x180096c4c, 0x180096c58,
// 0x180096c70, 0x180096c88, 0x180096cb8, 0x180096cc8, 0x180096cf0, 0x180096d10,
// 0x180096d40, 0x180096d50, 0x180096d70, 0x180096d88, 0x180096da0, 0x180096db8,
// 0x180096de0, 0x180096e00, 0x180096e10, 0x180096e28, 0x180096e38, ...
// (the block below repeats until the table is full; output truncated by the
//  decompiler result budget after the 12th name)
// Raw Ghidra decompiler output, unedited (partial).

void FUN_180036440(void)

{
  int iVar1;
  code *pcVar2;
  longlong *plVar3;
  longlong *plVar4;
  longlong *plVar5;
  longlong lVar6;
  undefined8 uVar7;
  longlong lVar8;
  longlong *plVar9;
  longlong *plVar10;
  bool bVar11;
  int aiStackX_8 [2];
  longlong *plStackX_10;
  longlong *plStackX_18;
  undefined1 auStack_40 [24];
  
  plVar3 = plRam00000001800c2ee0;
  iVar1 = (int)plRam00000001800c2ee0[5];
  plVar10 = (longlong *)0x0;
  if (iVar1 < 0x200) {
    aiStackX_8[0] = iVar1;
    plVar4 = (longlong *)FUN_18006d9e4(8);
    plVar5 = plVar10;
    plStackX_10 = plVar4;
    if (plVar4 != (longlong *)0x0) {
      plVar5 = (longlong *)FUN_18006d9e4(0x18);
      plVar9 = plVar10;
      plStackX_18 = plVar5;
      if (plVar5 != (longlong *)0x0) {
        plVar5[1] = 0;
        *(undefined4 *)(plVar5 + 2) = 1;
        lVar6 = SysAllocString(&UNK_180096900);
        *plVar5 = lVar6;
        plVar9 = plVar5;
        if (lVar6 == 0) {
          func_0x0001800805b0(0x8007000e);
          pcVar2 = (code *)swi(3);
          (*pcVar2)();
          return;
        }
      }
      *plVar4 = (longlong)plVar9;
      plVar5 = plVar4;
      if (plVar9 == (longlong *)0x0) {
        func_0x0001800805b0(0x8007000e);
        pcVar2 = (code *)swi(3);
        (*pcVar2)();
        return;
      }
    }
    *(longlong **)(*plVar3 + (longlong)iVar1 * 8) = plVar5;
    uVar7 = FUN_18001c4c0(plVar3 + 1,aiStackX_8);
    FUN_18001c100(plVar3 + 1,auStack_40,uVar7);
  }
  aiStackX_8[0] = *(int *)((longlong)plVar3 + 0x2c);
  lVar6 = (longlong)aiStackX_8[0];
  if (aiStackX_8[0] < 0x200) {
    plVar4 = (longlong *)FUN_18006d9e4(8);
    plVar5 = plVar10;
    plStackX_10 = plVar4;
    if (plVar4 != (longlong *)0x0) {
      plVar5 = (longlong *)FUN_18006d9e4(0x18);
      plVar9 = plVar10;
      plStackX_18 = plVar5;
      if (plVar5 != (longlong *)0x0) {
        plVar5[1] = 0;
        *(undefined4 *)(plVar5 + 2) = 1;
        lVar8 = SysAllocString(&UNK_180096910);
        *plVar5 = lVar8;
        plVar9 = plVar5;
        if (lVar8 == 0) {
          func_0x0001800805b0(0x8007000e);
          pcVar2 = (code *)swi(3);
          (*pcVar2)();
          return;
        }
      }
      *plVar4 = (longlong)plVar9;
      plVar5 = plVar4;
      if (plVar9 == (longlong *)0x0) {
        func_0x0001800805b0(0x8007000e);
        pcVar2 = (code *)swi(3);
        (*pcVar2)();
        return;
      }
    }
    *(longlong **)(*plVar3 + lVar6 * 8) = plVar5;
    uVar7 = FUN_18001c4c0(plVar3 + 1,aiStackX_8);
    FUN_18001c100(plVar3 + 1,auStack_40,uVar7);
  }
  aiStackX_8[0] = (int)plVar3[6];
  lVar6 = (longlong)aiStackX_8[0];
  if (aiStackX_8[0] < 0x200) {
    plVar4 = (longlong *)FUN_18006d9e4(8);
    plVar5 = plVar10;
    plStackX_10 = plVar4;
    if (plVar4 != (longlong *)0x0) {
      plVar5 = (longlong *)FUN_18006d9e4(0x18);
      plVar9 = plVar10;
      plStackX_18 = plVar5;
      if (plVar5 != (longlong *)0x0) {
        plVar5[1] = 0;
        *(undefined4 *)(plVar5 + 2) = 1;
        lVar8 = SysAllocString(&UNK_180096938);
        *plVar5 = lVar8;
        plVar9 = plVar5;
        if (lVar8 == 0) {
          func_0x0001800805b0(0x8007000e);
          pcVar2 = (code *)swi(3);
          (*pcVar2)();
          return;
        }
      }
      *plVar4 = (longlong)plVar9;
      plVar5 = plVar4;
      if (plVar9 == (longlong *)0x0) {
        func_0x0001800805b0(0x8007000e);
        pcVar2 = (code *)swi(3);
        (*pcVar2)();
        return;
      }
    }
    *(longlong **)(*plVar3 + lVar6 * 8) = plVar5;
    uVar7 = FUN_18001c4c0(plVar3 + 1,aiStackX_8);
    FUN_18001c100(plVar3 + 1,auStack_40,uVar7);
  }
  // ... 61 more identical blocks, one per property name, ending with
  //     SysAllocString(&UNK_180096e38) ...
  return;
}
