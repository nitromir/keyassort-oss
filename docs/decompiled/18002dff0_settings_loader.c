// 18002dff0  settings_loader  size=13555   *** TRUNCATED ***
// Loads a ~0x2e0-byte native config record (param_1[0xd]) from an automation
// object (param_1[0xc]). ~50 properties are pulled one at a time; array-valued
// ones are read with SafeArrayGetLBound/SafeArrayGetUBound/SafeArrayGetElement
// and the elements are IDispatch pointers that are compared against a key object
// (FUN_1800331a0) and stored at offsets 0x18..0x1e8. Dispid values observed:
// 0x28 (40), 0x26 (38), 0x34 (52), 0x14 (20). IDispatch invoke helpers are at
// vtable +0x170 / +0x180 / +0x390. A matching writer exists at 0x18002b820.
// The excerpt below is the first ~1/6 of the function; the remainder is the same
// pattern continued for the rest of the property block.
// Raw Ghidra decompiler output, unedited (partial).

void FUN_18002dff0(longlong *param_1,longlong *param_2,longlong *param_3)

{
  char *pcVar1;
  longlong *plVar2;
  code *pcVar3;
  char cVar4;
  int iVar5;
  longlong lVar6;
  longlong lVar7;
  longlong ****pppplVar8;
  longlong *****ppppplVar9;
  longlong lVar10;
  longlong **pplVar11;
  undefined8 uVar12;
  undefined1 uVar13;
  bool bVar14;
  bool bVar15;
  undefined1 auStack_228 [32];
  longlong *plStack_208;
  longlong lStack_200;
  longlong ***ppplStack_1f8;
  longlong ***ppplStack_1f0;
  longlong lStack_1e8;
  longlong ****pppplStack_1e0;
  longlong *plStack_1d8;
  uint uStack_1d0;
  uint uStack_1cc;
  uint auStack_1c8 [2];
  longlong *plStack_1c0;
  longlong ****pppplStack_1b8;
  longlong *plStack_1b0;
  uint uStack_1a8;
  uint uStack_1a4;
  uint auStack_1a0 [2];
  longlong lStack_198;
  longlong lStack_190;
  longlong lStack_188;
  longlong lStack_180;
  longlong lStack_178;
  longlong ****pppplStack_170;
  longlong *plStack_168;
  longlong *plStack_160;
  longlong *plStack_158;
  longlong *plStack_148;
  longlong *plStack_140;
  longlong *plStack_138;
  longlong *plStack_130;
  longlong *plStack_128;
  longlong *plStack_120;
  undefined8 uStack_110;
  undefined8 uStack_108;
  longlong *plStack_100;
  longlong *plStack_f8;
  longlong *plStack_f0;
  longlong **pplStack_e0;
  longlong ***ppplStack_d8;
  longlong ****pppplStack_d0;
  longlong *plStack_c8;
  longlong ****pppplStack_c0;
  longlong ***ppplStack_b8;
  longlong *plStack_b0;
  code *pcStack_a8;
  longlong *plStack_a0;
  longlong *plStack_98;
  longlong *plStack_90;
  undefined8 uStack_88;
  undefined8 uStack_80;
  longlong **pplStack_68;
  longlong *plStack_60;
  longlong *plStack_58;
  longlong *plStack_50;
  longlong *plStack_48;
  ulonglong uStack_40;
  
  uStack_108 = 0xfffffffffffffffe;
  uStack_40 = uRam00000001800b6c00 ^ (ulonglong)auStack_228;
  pcVar1 = (char *)param_1[0xd];
  plStack_100 = param_2;
  if ((pcVar1 != (char *)0x0) && (*pcVar1 != '\0')) {
    param_2 = (longlong *)*param_2;
    goto code_r0x0001800314ae;
  }
  lVar10 = 0;
  if (pcVar1 == (char *)0x0) {
    lVar6 = FUN_18006d9e4(0x2e0);
    lVar7 = lVar10;
    if (lVar6 != 0) {
      ppplStack_1f0 = (longlong ***)*param_2;
      if ((longlong ****)ppplStack_1f0 != (longlong ****)0x0) {
        (*(code *)(*ppplStack_1f0)[1])();
      }
      lVar7 = FUN_18002b050(lVar6,&ppplStack_1f0);
    }
    param_1[0xd] = lVar7;
  }
  uVar13 = 0;
  if (*(char *)param_1[0xc] != '\0') {
    lStack_1e8 = 0;
    lStack_178 = 0;
    lStack_198 = 0;
    lStack_180 = 0;
    lStack_188 = 0;
    lStack_190 = 0;
    plVar2 = *(longlong **)(param_1[0xd] + 8);
    if (plVar2 == (longlong *)0x0) {
      func_0x0001800805b0(0x80004003);
      pcVar3 = (code *)swi(3);
      (*pcVar3)();
      return;
    }
    iVar5 = (**(code **)(*plVar2 + 0xa0))(plVar2,&lStack_1e8);
    if ((-1 < iVar5) &&
       (cVar4 = FUN_18002be50(param_1,lStack_1e8,FUN_180027ac0,param_1[0xd] + 0xf8), cVar4 != '\0'))
    {
      plVar2 = *(longlong **)(param_1[0xd] + 0x178);
      if (plVar2 != (longlong *)0x0) {
        *(undefined8 *)(param_1[0xd] + 0x178) = 0;
        (**(code **)(*plVar2 + 0x10))();
      }
      plVar2 = *(longlong **)(param_1[0xd] + 0x180);
      if (plVar2 != (longlong *)0x0) {
        *(undefined8 *)(param_1[0xd] + 0x180) = 0;
        (**(code **)(*plVar2 + 0x10))();
      }
      plVar2 = *(longlong **)(param_1[0xd] + 0xf8);
      if (plVar2 == (longlong *)0x0) {
        func_0x0001800805b0(0x80004003);
        pcVar3 = (code *)swi(3);
        (*pcVar3)();
        return;
      }
      iVar5 = (**(code **)(*plVar2 + 0x170))(plVar2,0x28,&lStack_198);
      if (-1 < iVar5) {
        SafeArrayGetLBound(lStack_198,1,auStack_1c8);
        SafeArrayGetUBound(lStack_198,1,&uStack_1d0);
        auStack_1a0[0] = auStack_1c8[0];
        if ((int)auStack_1c8[0] <= (int)uStack_1d0) {
          do {
            ppplStack_1f8 = (longlong ***)0x0;
            iVar5 = SafeArrayGetElement(lStack_198,auStack_1a0,&ppplStack_1f8);
            if (iVar5 < 0) goto code_r0x00018002e32b;
            pppplStack_1e0 = *(longlong *****)(param_1[0xc] + 0x68);
            if (pppplStack_1e0 != (longlong ****)0x0) {
              (*(code *)(*pppplStack_1e0)[1])();
            }
            plStack_1d8 = *(longlong **)(param_1[0xc] + 0x100);
            if (plStack_1d8 != (longlong *)0x0) {
              (**(code **)(*plStack_1d8 + 8))();
            }
            ppplStack_1f0 = *(longlong ****)(param_1[0xc] + 0x138);
            if ((longlong ****)ppplStack_1f0 != (longlong ****)0x0) {
              (*(code *)(*ppplStack_1f0)[1])();
            }
            cVar4 = FUN_1800331a0(&ppplStack_1f8,param_1[0xc] + 0x168,&pppplStack_1e0,2);
            if (cVar4 == '\0') {
              cVar4 = FUN_1800331a0(&ppplStack_1f8,param_1[0xc] + 0x168,&ppplStack_1f0,1);
              if (cVar4 != '\0') {
                pppplVar8 = *(longlong *****)(param_1[0xd] + 0x180);
                if (pppplVar8 != (longlong ****)ppplStack_1f8) {
                  *(longlong ****)(param_1[0xd] + 0x180) = ppplStack_1f8;
                  goto code_r0x00018002e2b2;
                }
              }
            }
            else {
              pppplVar8 = *(longlong *****)(param_1[0xd] + 0x178);
              if (pppplVar8 != (longlong ****)ppplStack_1f8) {
                *(longlong ****)(param_1[0xd] + 0x178) = ppplStack_1f8;
code_r0x00018002e2b2:
                if ((longlong ****)ppplStack_1f8 != (longlong ****)0x0) {
                  (*(code *)(*ppplStack_1f8)[1])();
                }
                if (pppplVar8 != (longlong ****)0x0) {
                  (*(code *)(*pppplVar8)[2])(pppplVar8);
                }
              }
            }
            FUN_18006e1a0(&ppplStack_1f0,8,1,FUN_18001ee90);
            FUN_18006e1a0(&pppplStack_1e0,8,2,FUN_18001ee90);
            if ((longlong ****)ppplStack_1f8 != (longlong ****)0x0) {
              (*(code *)(*ppplStack_1f8)[2])();
            }
            auStack_1a0[0] = auStack_1a0[0] + 1;
          } while ((int)auStack_1a0[0] <= (int)uStack_1d0);
        }
        cVar4 = FUN_18002be50(param_1,lStack_1e8,FUN_1800314f0,param_1[0xd] + 0x100);
        if ((((cVar4 != '\0') &&
             (cVar4 = FUN_18002be50(param_1,lStack_1e8,FUN_180031740,param_1[0xd] + 0x108),
             cVar4 != '\0')) &&
            (cVar4 = FUN_18002be50(param_1,lStack_1e8,FUN_180031890,param_1[0xd] + 0x110),
            cVar4 != '\0')) &&
           ((cVar4 = FUN_18002be50(param_1,lStack_1e8,FUN_180031a90,param_1[0xd] + 0x118),
            cVar4 != '\0' &&
            (cVar4 = FUN_18002be50(param_1,lStack_1e8,FUN_180031d70,param_1[0xd] + 0x120),
            cVar4 != '\0')))) {
          lStack_200 = param_1[0xd] + 0x18;
          plStack_208 = (longlong *)0x0;
          cVar4 = FUN_1800223a0(param_1,lStack_1e8,param_1[0xc] + 0x168,0);
          if (cVar4 != '\0') {
            lStack_200 = param_1[0xd] + 0x20;
            plStack_208 = (longlong *)0x0;
            cVar4 = FUN_1800223a0(param_1,lStack_1e8,param_1[0xc] + 0x138,0);
            if (cVar4 != '\0') {
              ppplStack_1f8 = *(longlong ****)(param_1[0xc] + 0x138);
              if ((longlong ****)ppplStack_1f8 != (longlong ****)0x0) {
                (*(code *)(*ppplStack_1f8)[1])();
              }
              lStack_200 = param_1[0xd] + 0x28;
              plStack_208 = (longlong *)0x1;
              cVar4 = FUN_1800223a0(param_1,lStack_1e8,param_1[0xc] + 0x138,&ppplStack_1f8);
              // ... and the same again for +0x30, +0x38, +0x40, +0x48, +0x50,
              //     +0x58, +0x60, +0x68, +0x70, +0x78, +0x80, +0x88, +0x90,
              //     +0x98, +0xa0, +0xa8, +0xb0, +0xb8, +0xc0, +0xc8, +0xd0,
              //     +0xd8, +0xe0, +0xe8, +0xf0 ... plus a second SafeArray walk
              //     at dispid 0x26 and a third at 0x34 ...
              if (cVar4 == '\0') {
code_r0x00018002e4c4:
                ppppplVar9 = (longlong *****)&ppplStack_1f8;
code_r0x00018002e4c9:
                uVar12 = 1;
              }
            }
          }
        }
      }
    }
  }
  // ... (function continues for another ~10 KB; see 0x18002e4c9-0x1800314ae)
  FUN_18006d210(uStack_40 ^ (ulonglong)auStack_228);
  return;
}
