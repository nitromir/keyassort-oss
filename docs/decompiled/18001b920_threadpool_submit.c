// 18001b920  threadpool_submit  size=373
// The only QueueUserWorkItem call site in the binary is inside this function
// (at 0x18001ba78). Job bookkeeping uses two std::map<int,node> at ctx+0x60 and
// ctx+0x80 guarded by CRITICAL_SECTIONs at ctx+0x00 and ctx+0x28; a per-item
// byte at +4 is a cancel flag. Work item is 16 bytes {int job_id; int flags}.
// Raw Ghidra decompiler output, unedited.

undefined8 FUN_18001b920(longlong param_1,undefined4 param_2,int param_3)

{
  char cVar1;
  undefined8 **ppuVar2;
  undefined8 *puVar3;
  undefined8 *puVar4;
  undefined8 uVar5;
  longlong lVar6;
  bool bVar7;
  undefined8 *puStackX_8;
  undefined8 *puStackX_20;
  
  lVar6 = 0;
  EnterCriticalSection();
  puVar4 = (undefined8 *)(*(undefined8 **)(param_1 + 0x60))[1];
  cVar1 = *(char *)((longlong)puVar4 + 0x29);
  puStackX_8 = *(undefined8 **)(param_1 + 0x60);
  while (cVar1 == '\0') {
    if (*(int *)(puVar4 + 3) < param_3) {
      puVar3 = (undefined8 *)puVar4[2];
      puVar4 = puStackX_8;
    }
    else {
      puVar3 = (undefined8 *)*puVar4;
    }
    puStackX_8 = puVar4;
    puVar4 = puVar3;
    cVar1 = *(char *)((longlong)puVar3 + 0x29);
  }
  if ((puStackX_8 == *(undefined8 **)(param_1 + 0x60)) || (param_3 < *(int *)(puStackX_8 + 3))) {
    puStackX_20 = *(undefined8 **)(param_1 + 0x60);
    ppuVar2 = &puStackX_20;
  }
  else {
    ppuVar2 = &puStackX_8;
  }
  if (*ppuVar2 != *(undefined8 **)(param_1 + 0x60)) {
    lVar6 = (*ppuVar2)[4];
  }
  LeaveCriticalSection(param_1);
  if (lVar6 != 0) {
    *(undefined1 *)(lVar6 + 4) = 1;
  }
  bVar7 = false;
  EnterCriticalSection(param_1 + 0x28);
  if (*(longlong *)(param_1 + 0x88) != 0) {
    puVar4 = (undefined8 *)(*(undefined8 **)(param_1 + 0x80))[1];
    cVar1 = *(char *)((longlong)puVar4 + 0x1d);
    puStackX_8 = *(undefined8 **)(param_1 + 0x80);
    while (cVar1 == '\0') {
      if (*(int *)(puVar4 + 3) < param_3) {
        puVar3 = (undefined8 *)puVar4[2];
        puVar4 = puStackX_8;
      }
      else {
        puVar3 = (undefined8 *)*puVar4;
      }
      puStackX_8 = puVar4;
      puVar4 = puVar3;
      cVar1 = *(char *)((longlong)puVar3 + 0x1d);
    }
    if ((puStackX_8 == *(undefined8 **)(param_1 + 0x80)) || (param_3 < *(int *)(puStackX_8 + 3))) {
      puStackX_20 = *(undefined8 **)(param_1 + 0x80);
      ppuVar2 = &puStackX_20;
    }
    else {
      ppuVar2 = &puStackX_8;
    }
    if (*ppuVar2 != *(undefined8 **)(param_1 + 0x80)) {
      FUN_18001baa0(param_1 + 0x78,&puStackX_8);
    }
    bVar7 = *(longlong *)(param_1 + 0x88) == 0;
  }
  LeaveCriticalSection(param_1 + 0x28);
  if ((bVar7) && (*(char *)(param_1 + 0x54) == '\0')) {
    puVar4 = (undefined8 *)FUN_18006d9e4(8);
    if (puVar4 == (undefined8 *)0x0) {
      puVar4 = (undefined8 *)0x0;
    }
    else {
      *puVar4 = 0;
    }
    *(undefined4 *)puVar4 = param_2;
    *(undefined4 *)((longlong)puVar4 + 4) = *(undefined4 *)(param_1 + 0x50);
    uVar5 = QueueUserWorkItem(FUN_180039690,puVar4,0x10);
  }
  else {
    uVar5 = 0;
  }
  return uVar5;
}
