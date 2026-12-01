// 18001e6f0  clr_host_bootstrap  size=355
// THE .NET boundary. Hosts the CLR from native code:
//   CorBindToRuntimeEx(L"v2.0.50727", L"wks", 0,
//                      &CLSID_CorRuntimeHost {CB2F6723-...},
//                      &IID_ICorRuntimeHost {CB2F6722-...}, &host, -2)
//   host->Start()                     // vtbl +0x50
//   GetModuleHandleW(L"mscoree.dll")
//   host-><+0xa8>(host, &unk)         // default domain
//   unk->QueryInterface(IID__AppDomain {05F696DC-2B29-3663-AD8B-C4389CF2A713}, &appDomain)
//   this->appDomain = appDomain       // ctx+0x10
//   this->clrReady  = 1               // ctx+0x8
// Raw Ghidra decompiler output, unedited.

void FUN_18001e6f0(longlong param_1)

{
  longlong *plVar1;
  code *pcVar2;
  int iVar3;
  longlong lVar4;
  longlong *plStackX_10;
  longlong *plStackX_18;
  longlong *plStackX_20;
  
  plStackX_20 = (longlong *)0x0;
  plStackX_18 = (longlong *)0x0;
  plStackX_10 = (longlong *)0x0;
  iVar3 = CorBindToRuntimeEx(&UNK_180096310,&UNK_180096328,0,&UNK_180096300,&UNK_180096490,
                             &plStackX_20,0xfffffffffffffffe);
  if (((-1 < iVar3) && (iVar3 = (**(code **)(*plStackX_20 + 0x50))(), -1 < iVar3)) &&
     (lVar4 = GetModuleHandleW(&UNK_180096330), lVar4 != 0)) {
    if (plStackX_18 != (longlong *)0x0) {
      (**(code **)(*plStackX_18 + 0x10))();
    }
    plStackX_18 = (longlong *)0x0;
    iVar3 = (**(code **)(*plStackX_20 + 0xa8))(plStackX_20,&plStackX_18);
    plVar1 = plStackX_18;
    if (-1 < iVar3) {
      if (plStackX_18 == (longlong *)0x0) {
        func_0x0001800805b0(0x80004003);
        pcVar2 = (code *)swi(3);
        (*pcVar2)();
        return;
      }
      if (plStackX_10 != (longlong *)0x0) {
        (**(code **)(*plStackX_10 + 0x10))();
      }
      plStackX_10 = (longlong *)0x0;
      iVar3 = (**(code **)*plVar1)(plVar1,&UNK_180096450,&plStackX_10);
      if (-1 < iVar3) {
        plVar1 = *(longlong **)(param_1 + 0x10);
        if (plVar1 != plStackX_10) {
          *(longlong **)(param_1 + 0x10) = plStackX_10;
          if (plStackX_10 != (longlong *)0x0) {
            (**(code **)(*plStackX_10 + 8))();
          }
          if (plVar1 != (longlong *)0x0) {
            (**(code **)(*plVar1 + 0x10))(plVar1);
          }
        }
        *(undefined1 *)(param_1 + 8) = 1;
      }
    }
  }
  if (plStackX_10 != (longlong *)0x0) {
    (**(code **)(*plStackX_10 + 0x10))();
  }
  if (plStackX_18 != (longlong *)0x0) {
    (**(code **)(*plStackX_18 + 0x10))();
  }
  return;
}
