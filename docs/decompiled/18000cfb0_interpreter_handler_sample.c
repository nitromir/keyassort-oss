// 18000cfb0  interpreter_handler_sample  size=?
// One of the 254 handlers registered by FUN_18000a460 (table 1, entry 0).
// Representative shape of the whole family:
//   - byte transforms over `stack` (param_5) keyed by key material (param_2)
//   - local "slots" addressed by a hash: 0x9dc8 % (keylen-3), 0x2b29 % n, ...
//   - dispatch through ctx->table[((*op + K) & 0xffffff) % ctx->n]
// The `if ((mask & bit) != 0) *p ^= v` loops with a left-walking bit reduce to a
// plain XOR when popcount(mask) is odd -- deliberate obfuscation.
// Raw Ghidra decompiler output, unedited.

void FUN_18000cfb0(undefined8 param_1,longlong param_2,ulonglong param_3,undefined8 param_4,
                  byte *param_5,ulonglong param_6)

{
  uint uVar1;
  undefined1 auVar2 [16];
  undefined1 auVar3 [16];
  undefined1 auVar4 [16];
  undefined1 auVar5 [16];
  uint uVar6;
  byte *pbVar7;
  ulonglong uVar8;
  uint uVar9;
  
  auVar2._8_8_ = 0;
  auVar2._0_8_ = param_3 - 3;
  uVar9 = 1;
  uVar1 = *(uint *)(SUB168((ZEXT816(0) << 0x40 | ZEXT816(0x9dc8)) % auVar2,0) + param_2);
  uVar6 = 1;
  pbVar7 = param_5;
  for (uVar8 = param_6; uVar8 != 0; uVar8 = uVar8 - 1) {
    if ((uVar1 & uVar6) != 0) {
      *pbVar7 = *pbVar7 ^ (byte)uVar1;
    }
    pbVar7 = pbVar7 + 1;
    uVar6 = uVar6 << 1 | (uint)((int)uVar6 < 0);
  }
  auVar3._8_8_ = 0;
  auVar3._0_8_ = param_6;
  auVar4._8_8_ = 0;
  auVar4._0_8_ = param_3;
  param_5[SUB168((ZEXT416(0) << 0x40 | ZEXT816(0x2b29)) % auVar3,0)] =
       param_5[SUB168((ZEXT416(0) << 0x40 | ZEXT816(0x2b29)) % auVar3,0)] ^
       *(byte *)(SUB168((ZEXT816(0) << 0x40 | ZEXT816(0x52b9)) % auVar4,0) + param_2);
  auVar5._8_8_ = 0;
  auVar5._0_8_ = param_3 - 3;
  uVar1 = *(uint *)(SUB168((ZEXT816(0) << 0x40 | ZEXT816(0xa74a)) % auVar5,0) + param_2);
  for (; param_6 != 0; param_6 = param_6 - 1) {
    if ((uVar1 & uVar9) != 0) {
      *param_5 = *param_5 ^ (byte)uVar1;
    }
    param_5 = param_5 + 1;
    uVar9 = uVar9 << 1 | (uint)((int)uVar9 < 0);
  }
  return;
}
