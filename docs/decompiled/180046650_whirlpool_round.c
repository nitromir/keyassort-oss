// 180046650  whirlpool_round  size=3216
// Whirlpool block-cipher round function (Crypto++ / statically linked).
// 8 x 64-bit state words (an 8x8 byte matrix), 4 x 256-entry 64-bit table lookups
// at 0x18008c2b0 / 0x18008cab0 / 0x18008d2b0 / 0x18008dab0, with
// (x >> 32 | x << 32) = ROTL64(x,32) deriving the other four tables.
// Round counter table at 0x18008e2b0. Verified by the "Whirlpool" string at
// 0x180094cc0 and by the table geometry (4 * 0x800 bytes = 256 * 8 bytes each).
// Raw Ghidra decompiler output, unedited.

void FUN_180046650(ulonglong *param_1,ulonglong *param_2)

{
  ulonglong uVar1;
  uint uVar2;
  uint uVar3;
  uint uVar4;
  uint uVar5;
  ulonglong uVar6;
  ulonglong uVar7;
  ulonglong uVar8;
  ulonglong uVar9;
  ulonglong uVar10;
  ulonglong uVar11;
  ulonglong uVar12;
  ulonglong uVar13;
  ulonglong uVar14;
  ulonglong uVar15;
  ulonglong uVar16;
  ulonglong uVar17;
  ulonglong uVar18;
  ulonglong uVar19;
  ulonglong uVar20;
  ulonglong uVar21;
  ulonglong uVar22;
  ulonglong uVar23;
  ulonglong uVar24;
  ulonglong uStack_a8;
  ulonglong uStack_a0;
  ulonglong uStack_98;
  ulonglong uStack_90;
  ulonglong uStack_88;
  ulonglong uStack_80;
  ulonglong uStack_78;
  ulonglong uStack_70;
  ulonglong uStack_68;
  ulonglong uStack_60;
  ulonglong uStack_58;
  ulonglong uStack_50;
  ulonglong *puStack_48;
  ulonglong uStack_40;
  ulonglong *puStack_38;
  ulonglong uStack_30;
  
  uStack_30 = uRam00000001800b6c00 ^ (ulonglong)&uStack_a8;
  uStack_58 = param_1[1];
  uStack_98 = *param_1;
  uVar23 = *param_2 ^ uStack_98;
  uStack_88 = param_1[5];
  *param_1 = uVar23;
  uVar24 = param_2[1] ^ uStack_58;
  param_1[1] = uVar24;
  uStack_70 = param_1[2];
  uVar1 = param_2[2] ^ uStack_70;
  uStack_80 = param_1[4];
  param_1[2] = uVar1;
  uStack_68 = param_1[3];
  uVar13 = param_2[3] ^ uStack_68;
  param_1[3] = uVar13;
  uStack_40 = param_2[4] ^ uStack_80;
  param_1[4] = uStack_40;
  uStack_78 = param_2[5] ^ uStack_88;
  uStack_60 = param_1[6];
  param_1[5] = uStack_78;
  uStack_50 = param_2[6] ^ uStack_60;
  param_1[6] = uStack_50;
  uStack_90 = param_1[7];
  uVar22 = param_2[7] ^ uStack_90;
  param_1[7] = uVar22;
  puStack_48 = (ulonglong *)&UNK_18008e2b0;
  while( true ) {
    uVar15 = uStack_80 >> 8 & 0xffffff;
    uVar17 = uStack_98 >> 8 & 0xffffff;
    uVar2 = (uint)(uStack_58 >> 8) & 0xffffff;
    uVar3 = (uint)(uStack_70 >> 8) & 0xffffff;
    uVar4 = (uint)(uStack_68 >> 8) & 0xffffff;
    uVar19 = *(ulonglong *)(&UNK_18008c2b0 + (uVar15 >> 0x10) * 8) ^
             *(ulonglong *)(&UNK_18008dab0 + (uStack_58 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008d2b0 + (uStack_70 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008cab0 + (ulonglong)(uVar4 >> 8 & 0xff) * 8);
    uVar20 = *(ulonglong *)(&UNK_18008dab0 + (uStack_98 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008d2b0 + (uStack_58 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008cab0 + (ulonglong)(uVar3 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008c2b0 + (ulonglong)(uVar4 >> 0x10) * 8);
    uVar4 = (uint)(uStack_88 >> 8) & 0xffffff;
    uVar18 = *(ulonglong *)(&UNK_18008cab0 + (uVar15 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008dab0 + (uStack_70 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008d2b0 + (uStack_68 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008c2b0 + (ulonglong)(uVar4 >> 0x10) * 8);
    uVar5 = (uint)(uStack_60 >> 8) & 0xffffff;
    uVar10 = *(ulonglong *)(&UNK_18008d2b0 + (uStack_80 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008dab0 + (uStack_68 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008cab0 + (ulonglong)(uVar4 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008c2b0 + (ulonglong)(uVar5 >> 0x10) * 8);
    uVar21 = *(ulonglong *)(&UNK_18008d2b0 + (uStack_98 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008cab0 + (ulonglong)(uVar2 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008c2b0 + (ulonglong)(uVar3 >> 0x10) * 8) ^
             *(ulonglong *)(&UNK_18008dab0 + (uStack_90 & 0xff) * 8);
    uVar3 = (uint)(uStack_90 >> 8) & 0xffffff;
    uVar11 = *(ulonglong *)(&UNK_18008cab0 + (uVar17 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008c2b0 + (ulonglong)(uVar2 >> 0x10) * 8) ^
             *(ulonglong *)(&UNK_18008dab0 + (uStack_60 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008d2b0 + (uStack_90 >> 8 & 0xff) * 8);
    uVar16 = *(ulonglong *)(&UNK_18008c2b0 + (uVar17 >> 0x10) * 8) ^
             *(ulonglong *)(&UNK_18008dab0 + (uStack_88 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008d2b0 + (uStack_60 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008cab0 + (ulonglong)(uVar3 >> 8 & 0xff) * 8);
    uVar14 = *(ulonglong *)(&UNK_18008dab0 + (uStack_80 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008d2b0 + (uStack_88 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008cab0 + (ulonglong)(uVar5 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008c2b0 + (ulonglong)(uVar3 >> 0x10) * 8);
    uVar6 = uStack_88 >> 0x20;
    uVar15 = uStack_60 >> 0x28;
    uVar7 = uStack_58 >> 0x20;
    uVar17 = uStack_58 >> 0x28;
    uVar8 = uStack_70 >> 0x20;
    uVar12 = uStack_70 >> 0x28;
    uVar9 = uStack_70 >> 0x30;
    uStack_70 = *(ulonglong *)(&UNK_18008dab0 + (uStack_90 >> 0x20 & 0xff) * 8) ^
                (uVar10 >> 0x20 | uVar10 << 0x20) ^
                *(ulonglong *)(&UNK_18008d2b0 + (uStack_98 >> 0x28 & 0xff) * 8) ^
                *(ulonglong *)(&UNK_18008cab0 + (uStack_58 >> 0x30 & 0xff) * 8) ^
                *(ulonglong *)(&UNK_18008c2b0 + (uStack_70 >> 0x38) * 8);
    uVar10 = uStack_90 >> 0x30;
    uStack_58 = *(ulonglong *)(&UNK_18008d2b0 + (uStack_90 >> 0x28 & 0xff) * 8) ^
                (uVar18 >> 0x20 | uVar18 << 0x20) ^
                *(ulonglong *)(&UNK_18008cab0 + (uStack_98 >> 0x30 & 0xff) * 8) ^
                *(ulonglong *)(&UNK_18008dab0 + (uStack_60 >> 0x20 & 0xff) * 8) ^
                *(ulonglong *)(&UNK_18008c2b0 + (uStack_58 >> 0x38) * 8);
    uStack_90 = *(ulonglong *)(&UNK_18008c2b0 + (uStack_90 >> 0x38) * 8) ^
                (uVar20 >> 0x20 | uVar20 << 0x20) ^
                *(ulonglong *)(&UNK_18008dab0 + (uStack_80 >> 0x20 & 0xff) * 8) ^
                *(ulonglong *)(&UNK_18008d2b0 + (uStack_88 >> 0x28 & 0xff) * 8) ^
                *(ulonglong *)(&UNK_18008cab0 + (uStack_60 >> 0x30 & 0xff) * 8);
    uStack_60 = *(ulonglong *)(&UNK_18008dab0 + (uStack_68 >> 0x20 & 0xff) * 8) ^
                (uVar21 >> 0x20 | uVar21 << 0x20) ^
                *(ulonglong *)(&UNK_18008d2b0 + (uStack_80 >> 0x28 & 0xff) * 8) ^
                *(ulonglong *)(&UNK_18008cab0 + (uStack_88 >> 0x30 & 0xff) * 8) ^
                *(ulonglong *)(&UNK_18008c2b0 + (uStack_60 >> 0x38) * 8);
    uStack_88 = *(ulonglong *)(&UNK_18008d2b0 + (uStack_68 >> 0x28 & 0xff) * 8) ^
                (uVar11 >> 0x20 | uVar11 << 0x20) ^
                *(ulonglong *)(&UNK_18008cab0 + (uStack_80 >> 0x30 & 0xff) * 8) ^
                *(ulonglong *)(&UNK_18008c2b0 + (uStack_88 >> 0x38) * 8) ^
                *(ulonglong *)(&UNK_18008dab0 + (uVar8 & 0xff) * 8);
    uStack_80 = *(ulonglong *)(&UNK_18008cab0 + (uStack_68 >> 0x30 & 0xff) * 8) ^
                (uVar16 >> 0x20 | uVar16 << 0x20) ^
                *(ulonglong *)(&UNK_18008c2b0 + (uStack_80 >> 0x38) * 8) ^
                *(ulonglong *)(&UNK_18008dab0 + (uVar7 & 0xff) * 8) ^
                *(ulonglong *)(&UNK_18008d2b0 + (uVar12 & 0xff) * 8);
    uStack_68 = *(ulonglong *)(&UNK_18008c2b0 + (uStack_68 >> 0x38) * 8) ^
                (uVar14 >> 0x20 | uVar14 << 0x20) ^
                *(ulonglong *)(&UNK_18008dab0 + (uStack_98 >> 0x20 & 0xff) * 8) ^
                *(ulonglong *)(&UNK_18008d2b0 + (uVar17 & 0xff) * 8) ^
                *(ulonglong *)(&UNK_18008cab0 + (uVar9 & 0xff) * 8);
    uStack_98 = *(ulonglong *)(&UNK_18008cab0 + (uVar10 & 0xff) * 8) ^
                (uVar19 >> 0x20 | uVar19 << 0x20) ^
                *(ulonglong *)(&UNK_18008c2b0 + (uStack_98 >> 0x38) * 8) ^
                *(ulonglong *)(&UNK_18008dab0 + (uVar6 & 0xff) * 8) ^
                *(ulonglong *)(&UNK_18008d2b0 + (uVar15 & 0xff) * 8) ^ *puStack_48;
    uVar15 = uStack_40 >> 8 & 0xffffff;
    uVar17 = uVar23 >> 8 & 0xffffff;
    uVar12 = uVar24 >> 8 & 0xffffff;
    uVar2 = (uint)(uVar1 >> 8) & 0xffffff;
    uVar9 = uVar13 >> 8 & 0xffffff;
    uVar6 = *(ulonglong *)(&UNK_18008c2b0 + (uVar15 >> 0x10) * 8) ^
            *(ulonglong *)(&UNK_18008dab0 + (uVar24 & 0xff) * 8) ^
            *(ulonglong *)(&UNK_18008d2b0 + (uVar1 >> 8 & 0xff) * 8) ^
            *(ulonglong *)(&UNK_18008cab0 + (uVar9 >> 8 & 0xff) * 8);
    uVar8 = *(ulonglong *)(&UNK_18008dab0 + (uVar23 & 0xff) * 8) ^
            *(ulonglong *)(&UNK_18008d2b0 + (uVar24 >> 8 & 0xff) * 8) ^
            *(ulonglong *)(&UNK_18008cab0 + (ulonglong)(uVar2 >> 8 & 0xff) * 8) ^
            *(ulonglong *)(&UNK_18008c2b0 + (uVar9 >> 0x10) * 8);
    uVar9 = uStack_78 >> 8 & 0xffffff;
    uVar7 = *(ulonglong *)(&UNK_18008cab0 + (uVar15 >> 8 & 0xff) * 8) ^
            *(ulonglong *)(&UNK_18008dab0 + (uVar1 & 0xff) * 8) ^
            *(ulonglong *)(&UNK_18008d2b0 + (uVar13 >> 8 & 0xff) * 8) ^
            *(ulonglong *)(&UNK_18008c2b0 + (uVar9 >> 0x10) * 8);
    uVar15 = uStack_50 >> 8 & 0xffffff;
    uVar9 = *(ulonglong *)(&UNK_18008d2b0 + (uStack_40 >> 8 & 0xff) * 8) ^
            *(ulonglong *)(&UNK_18008dab0 + (uVar13 & 0xff) * 8) ^
            *(ulonglong *)(&UNK_18008cab0 + (uVar9 >> 8 & 0xff) * 8) ^
            *(ulonglong *)(&UNK_18008c2b0 + (uVar15 >> 0x10) * 8);
    uVar11 = *(ulonglong *)(&UNK_18008d2b0 + (uVar23 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008cab0 + (uVar12 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008c2b0 + (ulonglong)(uVar2 >> 0x10) * 8) ^
             *(ulonglong *)(&UNK_18008dab0 + (uVar22 & 0xff) * 8);
    uVar10 = uVar22 >> 8 & 0xffffff;
    uVar12 = *(ulonglong *)(&UNK_18008cab0 + (uVar17 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008c2b0 + (uVar12 >> 0x10) * 8) ^
             *(ulonglong *)(&UNK_18008dab0 + (uStack_50 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008d2b0 + (uVar22 >> 8 & 0xff) * 8);
    uVar17 = *(ulonglong *)(&UNK_18008c2b0 + (uVar17 >> 0x10) * 8) ^
             *(ulonglong *)(&UNK_18008dab0 + (uStack_78 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008d2b0 + (uStack_50 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008cab0 + (uVar10 >> 8 & 0xff) * 8);
    uVar15 = *(ulonglong *)(&UNK_18008dab0 + (uStack_40 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008d2b0 + (uStack_78 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008cab0 + (uVar15 >> 8 & 0xff) * 8) ^
             *(ulonglong *)(&UNK_18008c2b0 + (uVar10 >> 0x10) * 8);
    // ... (the remaining ~60 % of the unrolled rounds are the same pattern:
    //      four table lookups XORed per output word, ROTL64(x,32) for the
    //      second half, one round-constant word XORed from the 0x18008e2b0
    //      table, and the "while(true)" loop bounded by the round counter)
    uVar17 = (uVa
