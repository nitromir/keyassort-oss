// 180061ba0  sha1_compress  size=4411
// SHA-1 block compression function (Crypto++ / statically linked).
// Decisive markers: round constants 0x5a827999 (rounds 0-19), 0x6ed9eba1 (20-39),
// 0x8f1bbcdc (40-59, shown as -0x70e44324), 0xca62c1d6 (60-79, shown as -0x359d3e2a),
// and the message schedule W[i] = ROTL1(W[i-3]^W[i-8]^W[i-14]^W[i-16]).
// Raw Ghidra decompiler output, unedited.

void FUN_180061ba0(uint *param_1,uint *param_2)

{
  uint uVar1;
  uint uVar2;
  uint uVar3;
  uint uVar4;
  uint uVar5;
  uint uVar6;
  uint uVar7;
  uint uVar8;
  uint uVar9;
  uint uVar10;
  uint uVar11;
  uint uVar12;
  uint uVar13;
  uint uVar14;
  uint uVar15;
  uint uVar16;
  uint uVar17;
  uint uVar18;
  uint uVar19;
  uint uVar20;
  uint uVar21;
  uint uVar22;
  uint uVar23;
  uint uVar24;
  uint uVar25;
  uint uVar26;
  uint uVar27;
  uint uVar28;
  
  uVar7 = *param_1;
  uVar4 = param_1[2];
  uVar27 = param_1[1];
  uVar14 = param_1[3];
  uVar6 = param_2[2];
  uVar24 = param_2[4];
  uVar5 = param_2[5];
  uVar13 = param_2[6];
  uVar1 = uVar27 << 0x1e | uVar27 >> 2;
  uVar27 = ((uVar14 ^ uVar4) & uVar27 ^ uVar14) + (uVar7 << 5 | uVar7 >> 0x1b) + param_1[4] +
           0x5a827999 + *param_2;
  uVar8 = uVar7 << 0x1e | uVar7 >> 2;
  uVar7 = uVar14 + 0x5a827999 +
          ((uVar4 ^ uVar1) & uVar7 ^ uVar4) + (uVar27 * 0x20 | uVar27 >> 0x1b) + param_2[1];
  uVar14 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar4 + 0x5a827999 +
           ((uVar1 ^ uVar8) & uVar27 ^ uVar1) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar6;
  uVar4 = param_2[3];
  uVar17 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar1 + 0x5a827999 +
          ((uVar14 ^ uVar8) & uVar7 ^ uVar8) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar4;
  uVar1 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar8 + 0x5a827999 +
           ((uVar14 ^ uVar17) & uVar27 ^ uVar14) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar24;
  uVar2 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar14 + 0x5a827999 +
          ((uVar17 ^ uVar1) & uVar7 ^ uVar17) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar5;
  uVar14 = param_2[8];
  uVar9 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar17 + 0x5a827999 +
           ((uVar1 ^ uVar2) & uVar27 ^ uVar1) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar13;
  uVar17 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar1 + 0x5a827999 +
          ((uVar2 ^ uVar9) & uVar7 ^ uVar2) + (uVar27 * 0x20 | uVar27 >> 0x1b) + param_2[7];
  uVar1 = param_2[10];
  uVar8 = param_2[9];
  uVar18 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar2 + 0x5a827999 +
           ((uVar17 ^ uVar9) & uVar27 ^ uVar9) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar14;
  uVar21 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar9 + 0x5a827999 +
          ((uVar17 ^ uVar18) & uVar7 ^ uVar17) + (uVar27 * 0x20 | uVar27 >> 0x1b) + param_2[9];
  uVar2 = param_2[0xb];
  uVar3 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar17 + 0x5a827999 +
           ((uVar18 ^ uVar21) & uVar27 ^ uVar18) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar1;
  uVar9 = param_2[0xc];
  uVar10 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar18 + 0x5a827999 +
          ((uVar21 ^ uVar3) & uVar7 ^ uVar21) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar2;
  uVar17 = param_2[0xd];
  uVar15 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar21 + 0x5a827999 +
           ((uVar3 ^ uVar10) & uVar27 ^ uVar3) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar9;
  uVar18 = param_2[0xe];
  uVar19 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar3 + 0x5a827999 +
          ((uVar15 ^ uVar10) & uVar7 ^ uVar10) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar17;
  uVar3 = param_2[0xf];
  uVar22 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar10 + 0x5a827999 +
           ((uVar15 ^ uVar19) & uVar27 ^ uVar15) + (uVar7 * 0x20 | uVar7 >> 0x1b) + param_2[0xe];
  uVar21 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar15 + 0x5a827999 +
          ((uVar19 ^ uVar22) & uVar7 ^ uVar19) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar3;
  uVar10 = uVar17 ^ uVar14 ^ uVar6 ^ *param_2;
  uVar16 = uVar10 << 1 | (uint)((int)uVar10 < 0);
  uVar6 = uVar3 ^ uVar1 ^ uVar24 ^ uVar6;
  uVar10 = uVar18 ^ uVar8 ^ uVar4 ^ param_2[1];
  uVar11 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar10 = uVar10 << 1 | (uint)((int)uVar10 < 0);
  uVar27 = uVar19 + 0x5a827999 +
           ((uVar22 ^ uVar21) & uVar27 ^ uVar22) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar16;
  uVar15 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar19 = uVar6 << 1 | (uint)((int)uVar6 < 0);
  uVar7 = uVar22 + 0x5a827999 +
          ((uVar21 ^ uVar11) & uVar7 ^ uVar21) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar10;
  uVar6 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar21 + 0x5a827999 +
           ((uVar15 ^ uVar11) & uVar27 ^ uVar11) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar19;
  uVar4 = uVar2 ^ uVar5 ^ uVar4 ^ uVar16;
  uVar21 = uVar4 << 1 | (uint)((int)uVar4 < 0);
  uVar20 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar11 + 0x5a827999 +
          ((uVar15 ^ uVar6) & uVar7 ^ uVar15) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar21;
  uVar4 = uVar9 ^ uVar13 ^ uVar24 ^ uVar10;
  uVar12 = uVar4 << 1 | (uint)((int)uVar4 < 0);
  uVar23 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar15 + 0x6ed9eba1 + (uVar6 ^ uVar20 ^ uVar27) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar12
  ;
  uVar4 = uVar17 ^ param_2[7] ^ uVar5 ^ uVar19;
  uVar22 = uVar4 << 1 | (uint)((int)uVar4 < 0);
  uVar4 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar6 + 0x6ed9eba1 + (uVar20 ^ uVar23 ^ uVar7) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar22
  ;
  uVar6 = uVar18 ^ uVar14 ^ uVar13 ^ uVar21;
  uVar11 = uVar6 << 1 | (uint)((int)uVar6 < 0);
  uVar6 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar20 + 0x6ed9eba1 + (uVar27 ^ uVar23 ^ uVar4) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar11
  ;
  uVar24 = uVar3 ^ uVar8 ^ param_2[7] ^ uVar12;
  uVar25 = uVar24 << 1 | (uint)((int)uVar24 < 0);
  uVar24 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar23 + 0x6ed9eba1 + (uVar6 ^ uVar7 ^ uVar4) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar25;
  uVar14 = uVar1 ^ uVar14 ^ uVar22 ^ uVar16;
  uVar26 = uVar14 << 1 | (uint)((int)uVar14 < 0);
  uVar20 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar4 + 0x6ed9eba1 + (uVar6 ^ uVar24 ^ uVar27) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar26;
  uVar4 = uVar2 ^ uVar8 ^ uVar11 ^ uVar10;
  uVar4 = uVar4 << 1 | (uint)((int)uVar4 < 0);
  uVar23 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar6 + 0x6ed9eba1 + (uVar24 ^ uVar20 ^ uVar7) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar4;
  uVar14 = uVar9 ^ uVar1 ^ uVar25 ^ uVar19;
  uVar14 = uVar14 << 1 | (uint)((int)uVar14 < 0);
  uVar5 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar24 + 0x6ed9eba1 +
           (uVar20 ^ uVar23 ^ uVar27) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar14;
  uVar6 = uVar17 ^ uVar2 ^ uVar26 ^ uVar21;
  uVar6 = uVar6 << 1 | (uint)((int)uVar6 < 0);
  uVar24 = uVar18 ^ uVar9 ^ uVar4 ^ uVar12;
  uVar13 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar15 = uVar24 << 1 | (uint)((int)uVar24 < 0);
  uVar7 = uVar20 + 0x6ed9eba1 + (uVar7 ^ uVar23 ^ uVar5) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar6;
  uVar8 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar23 + 0x6ed9eba1 + (uVar13 ^ uVar27 ^ uVar5) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar15
  ;
  uVar24 = uVar3 ^ uVar17 ^ uVar14 ^ uVar22;
  uVar1 = uVar3 ^ uVar15 ^ uVar25 ^ uVar10;
  uVar24 = uVar24 << 1 | (uint)((int)uVar24 < 0);
  uVar2 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar5 + 0x6ed9eba1 + (uVar13 ^ uVar8 ^ uVar7) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar24;
  uVar5 = uVar18 ^ uVar6 ^ uVar11 ^ uVar16;
  uVar16 = uVar24 ^ uVar26 ^ uVar19 ^ uVar16;
  uVar5 = uVar5 << 1 | (uint)((int)uVar5 < 0);
  uVar9 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar23 = uVar1 << 1 | (uint)((int)uVar1 < 0);
  uVar27 = uVar13 + 0x6ed9eba1 + (uVar8 ^ uVar2 ^ uVar27) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar5;
  uVar1 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar16 = uVar16 << 1 | (uint)((int)uVar16 < 0);
  uVar7 = uVar8 + 0x6ed9eba1 + (uVar2 ^ uVar9 ^ uVar7) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar23;
  uVar8 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar2 + 0x6ed9eba1 + (uVar27 ^ uVar9 ^ uVar1) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar16;
  uVar10 = uVar5 ^ uVar4 ^ uVar21 ^ uVar10;
  uVar13 = uVar10 << 1 | (uint)((int)uVar10 < 0);
  uVar2 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar9 + 0x6ed9eba1 + (uVar8 ^ uVar7 ^ uVar1) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar13;
  uVar19 = uVar23 ^ uVar14 ^ uVar12 ^ uVar19;
  uVar20 = uVar19 << 1 | (uint)((int)uVar19 < 0);
  uVar3 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar1 + 0x6ed9eba1 + (uVar8 ^ uVar2 ^ uVar27) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar20;
  uVar1 = uVar6 ^ uVar22 ^ uVar21 ^ uVar16;
  uVar1 = uVar1 << 1 | (uint)((int)uVar1 < 0);
  uVar21 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar8 + 0x6ed9eba1 + (uVar2 ^ uVar3 ^ uVar7) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar1;
  uVar8 = uVar15 ^ uVar11 ^ uVar12 ^ uVar13;
  uVar8 = uVar8 << 1 | (uint)((int)uVar8 < 0);
  uVar9 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar2 + 0x6ed9eba1 + (uVar3 ^ uVar21 ^ uVar27) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar8;
  uVar2 = uVar24 ^ uVar25 ^ uVar22 ^ uVar20;
  uVar2 = uVar2 << 1 | (uint)((int)uVar2 < 0);
  uVar17 = uVar5 ^ uVar26 ^ uVar11 ^ uVar1;
  uVar18 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar10 = uVar17 << 1 | (uint)((int)uVar17 < 0);
  uVar7 = uVar3 + 0x6ed9eba1 + (uVar7 ^ uVar21 ^ uVar9) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar2;
  uVar19 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar21 + 0x6ed9eba1 + (uVar18 ^ uVar27 ^ uVar9) + (uVar7 * 0x20 | uVar7 >> 0x1b) + uVar10
  ;
  uVar17 = uVar23 ^ uVar4 ^ uVar25 ^ uVar8;
  uVar21 = uVar17 << 1 | (uint)((int)uVar17 < 0);
  uVar11 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = uVar9 + 0x6ed9eba1 + (uVar18 ^ uVar19 ^ uVar7) + (uVar27 * 0x20 | uVar27 >> 0x1b) + uVar21
  ;
  uVar9 = uVar14 ^ uVar26 ^ uVar2 ^ uVar16;
  uVar9 = uVar9 << 1 | (uint)((int)uVar9 < 0);
  uVar22 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = ((uVar11 | uVar27) & uVar19 | uVar11 & uVar27) + uVar9 + uVar18 + -0x70e44324 +
           (uVar7 * 0x20 | uVar7 >> 0x1b);
  uVar4 = uVar6 ^ uVar4 ^ uVar10 ^ uVar13;
  uVar17 = uVar4 << 1 | (uint)((int)uVar4 < 0);
  uVar3 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = ((uVar22 | uVar7) & uVar11 | uVar22 & uVar7) + uVar17 + uVar19 + -0x70e44324 +
          (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar4 = uVar15 ^ uVar14 ^ uVar21 ^ uVar20;
  uVar14 = uVar4 << 1 | (uint)((int)uVar4 < 0);
  uVar19 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = ((uVar27 | uVar3) & uVar22 | uVar27 & uVar3) + uVar14 + uVar11 + -0x70e44324 +
           (uVar7 * 0x20 | uVar7 >> 0x1b);
  uVar4 = uVar24 ^ uVar6 ^ uVar9 ^ uVar1;
  uVar6 = uVar4 << 1 | (uint)((int)uVar4 < 0);
  uVar11 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = ((uVar19 | uVar7) & uVar3 | uVar19 & uVar7) + uVar6 + uVar22 + -0x70e44324 +
          (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar4 = uVar5 ^ uVar15 ^ uVar17 ^ uVar8;
  uVar18 = uVar4 << 1 | (uint)((int)uVar4 < 0);
  uVar4 = ((uVar11 | uVar27) & uVar19 | uVar11 & uVar27) + uVar18 + uVar3 + -0x70e44324 +
          (uVar7 * 0x20 | uVar7 >> 0x1b);
  uVar24 = uVar23 ^ uVar24 ^ uVar14 ^ uVar2;
  uVar15 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar24 = uVar24 << 1 | (uint)((int)uVar24 < 0);
  uVar27 = uVar5 ^ uVar6 ^ uVar10 ^ uVar16;
  uVar22 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar26 = uVar27 << 1 | (uint)((int)uVar27 < 0);
  uVar27 = ((uVar15 | uVar7) & uVar11 | uVar15 & uVar7) + uVar24 + uVar19 + -0x70e44324 +
           (uVar4 * 0x20 | uVar4 >> 0x1b);
  uVar3 = uVar4 * 0x40000000 | uVar4 >> 2;
  uVar7 = ((uVar22 | uVar4) & uVar15 | uVar22 & uVar4) + uVar26 + uVar11 + -0x70e44324 +
          (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar4 = uVar23 ^ uVar18 ^ uVar21 ^ uVar13;
  uVar5 = uVar4 << 1 | (uint)((int)uVar4 < 0);
  uVar19 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = ((uVar27 | uVar3) & uVar22 | uVar27 & uVar3) + uVar5 + uVar15 + -0x70e44324 +
           (uVar7 * 0x20 | uVar7 >> 0x1b);
  uVar16 = uVar24 ^ uVar9 ^ uVar20 ^ uVar16;
  uVar13 = uVar26 ^ uVar17 ^ uVar1 ^ uVar13;
  uVar23 = uVar16 << 1 | (uint)((int)uVar16 < 0);
  uVar16 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = ((uVar19 | uVar7) & uVar3 | uVar19 & uVar7) + uVar23 + uVar22 + -0x70e44324 +
          (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar13 = uVar13 << 1 | (uint)((int)uVar13 < 0);
  uVar20 = uVar5 ^ uVar14 ^ uVar8 ^ uVar20;
  uVar4 = uVar6 ^ uVar2 ^ uVar1 ^ uVar23;
  uVar11 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = ((uVar16 | uVar27) & uVar19 | uVar16 & uVar27) + uVar13 + uVar3 + -0x70e44324 +
           (uVar7 * 0x20 | uVar7 >> 0x1b);
  uVar3 = uVar20 << 1 | (uint)((int)uVar20 < 0);
  uVar1 = uVar18 ^ uVar10 ^ uVar8 ^ uVar13;
  uVar22 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar15 = uVar4 << 1 | (uint)((int)uVar4 < 0);
  uVar7 = ((uVar11 | uVar7) & uVar16 | uVar11 & uVar7) + uVar3 + uVar19 + -0x70e44324 +
          (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar4 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar12 = uVar1 << 1 | (uint)((int)uVar1 < 0);
  uVar27 = ((uVar22 | uVar27) & uVar11 | uVar22 & uVar27) + uVar15 + uVar16 + -0x70e44324 +
           (uVar7 * 0x20 | uVar7 >> 0x1b);
  uVar8 = uVar24 ^ uVar21 ^ uVar2 ^ uVar3;
  uVar1 = uVar26 ^ uVar9 ^ uVar10 ^ uVar15;
  uVar10 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = ((uVar7 | uVar4) & uVar22 | uVar7 & uVar4) + uVar12 + uVar11 + -0x70e44324 +
          (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar2 = uVar8 << 1 | (uint)((int)uVar8 < 0);
  uVar8 = uVar5 ^ uVar17 ^ uVar21 ^ uVar12;
  uVar16 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar1 = uVar1 << 1 | (uint)((int)uVar1 < 0);
  uVar27 = ((uVar10 | uVar27) & uVar4 | uVar10 & uVar27) + uVar2 + uVar22 + -0x70e44324 +
           (uVar7 * 0x20 | uVar7 >> 0x1b);
  uVar19 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar20 = uVar8 << 1 | (uint)((int)uVar8 < 0);
  uVar7 = ((uVar16 | uVar7) & uVar10 | uVar16 & uVar7) + uVar1 + uVar4 + -0x70e44324 +
          (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar11 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = ((uVar19 | uVar27) & uVar16 | uVar19 & uVar27) + uVar20 + uVar10 + -0x70e44324 +
           (uVar7 * 0x20 | uVar7 >> 0x1b);
  uVar4 = uVar14 ^ uVar9 ^ uVar2 ^ uVar23;
  uVar21 = uVar4 << 1 | (uint)((int)uVar4 < 0);
  uVar8 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = ((uVar11 | uVar7) & uVar19 | uVar11 & uVar7) + uVar21 + uVar16 + -0x70e44324 +
          (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar4 = uVar6 ^ uVar17 ^ uVar1 ^ uVar13;
  uVar9 = uVar4 << 1 | (uint)((int)uVar4 < 0);
  uVar4 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = ((uVar27 | uVar8) & uVar11 | uVar27 & uVar8) + uVar9 + uVar19 + -0x70e44324 +
           (uVar7 * 0x20 | uVar7 >> 0x1b);
  uVar14 = uVar18 ^ uVar14 ^ uVar20 ^ uVar3;
  uVar28 = uVar14 << 1 | (uint)((int)uVar14 < 0);
  uVar14 = uVar24 ^ uVar6 ^ uVar21 ^ uVar15;
  uVar6 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar25 = uVar14 << 1 | (uint)((int)uVar14 < 0);
  uVar7 = ((uVar4 | uVar7) & uVar8 | uVar4 & uVar7) + uVar28 + uVar11 + -0x70e44324 +
          (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar17 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = ((uVar6 | uVar27) & uVar4 | uVar6 & uVar27) + uVar25 + uVar8 + -0x70e44324 +
           (uVar7 * 0x20 | uVar7 >> 0x1b);
  uVar14 = uVar26 ^ uVar18 ^ uVar9 ^ uVar12;
  uVar8 = uVar14 << 1 | (uint)((int)uVar14 < 0);
  uVar14 = uVar5 ^ uVar24 ^ uVar28 ^ uVar2;
  uVar19 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = (uVar6 ^ uVar17 ^ uVar7) + uVar8 + uVar4 + -0x359d3e2a + (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar22 = uVar14 << 1 | (uint)((int)uVar14 < 0);
  uVar4 = (uVar17 ^ uVar19 ^ uVar27) + uVar22 + uVar6 + -0x359d3e2a + (uVar7 * 0x20 | uVar7 >> 0x1b)
  ;
  uVar24 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = uVar26 ^ uVar25 ^ uVar1 ^ uVar23;
  uVar18 = uVar27 << 1 | (uint)((int)uVar27 < 0);
  uVar14 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar27 = (uVar7 ^ uVar19 ^ uVar24) + uVar18 + uVar17 + -0x359d3e2a +
           (uVar4 * 0x20 | uVar4 >> 0x1b);
  uVar7 = uVar5 ^ uVar8 ^ uVar20 ^ uVar13;
  uVar10 = uVar7 << 1 | (uint)((int)uVar7 < 0);
  uVar16 = uVar4 * 0x40000000 | uVar4 >> 2;
  uVar7 = (uVar14 ^ uVar4 ^ uVar24) + uVar10 + uVar19 + -0x359d3e2a +
          (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar23 = uVar22 ^ uVar21 ^ uVar3 ^ uVar23;
  uVar6 = uVar23 << 1 | (uint)((int)uVar23 < 0);
  uVar13 = uVar18 ^ uVar9 ^ uVar15 ^ uVar13;
  uVar19 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = (uVar14 ^ uVar16 ^ uVar27) + uVar6 + uVar24 + -0x359d3e2a +
           (uVar7 * 0x20 | uVar7 >> 0x1b);
  uVar24 = uVar13 << 1 | (uint)((int)uVar13 < 0);
  uVar3 = uVar10 ^ uVar28 ^ uVar12 ^ uVar3;
  uVar11 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar17 = uVar3 << 1 | (uint)((int)uVar3 < 0);
  uVar7 = (uVar16 ^ uVar19 ^ uVar7) + uVar24 + uVar14 + -0x359d3e2a +
          (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar5 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = (uVar19 ^ uVar11 ^ uVar27) + uVar17 + uVar16 + -0x359d3e2a +
           (uVar7 * 0x20 | uVar7 >> 0x1b);
  uVar4 = uVar25 ^ uVar2 ^ uVar15 ^ uVar6;
  uVar3 = uVar4 << 1 | (uint)((int)uVar4 < 0);
  uVar14 = uVar8 ^ uVar1 ^ uVar12 ^ uVar24;
  uVar15 = uVar22 ^ uVar20 ^ uVar2 ^ uVar17;
  uVar4 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar13 = uVar14 << 1 | (uint)((int)uVar14 < 0);
  uVar7 = (uVar7 ^ uVar11 ^ uVar5) + uVar3 + uVar19 + -0x359d3e2a + (uVar27 * 0x20 | uVar27 >> 0x1b)
  ;
  uVar2 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar14 = uVar15 << 1 | (uint)((int)uVar15 < 0);
  uVar27 = (uVar4 ^ uVar27 ^ uVar5) + uVar13 + uVar11 + -0x359d3e2a + (uVar7 * 0x20 | uVar7 >> 0x1b)
  ;
  uVar15 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = (uVar4 ^ uVar2 ^ uVar7) + uVar14 + uVar5 + -0x359d3e2a + (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar5 = uVar18 ^ uVar21 ^ uVar1 ^ uVar3;
  uVar19 = uVar5 << 1 | (uint)((int)uVar5 < 0);
  uVar5 = uVar10 ^ uVar9 ^ uVar20 ^ uVar13;
  uVar16 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar11 = uVar5 << 1 | (uint)((int)uVar5 < 0);
  uVar27 = (uVar2 ^ uVar15 ^ uVar27) + uVar19 + uVar4 + -0x359d3e2a + (uVar7 * 0x20 | uVar7 >> 0x1b)
  ;
  uVar5 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = (uVar15 ^ uVar16 ^ uVar7) + uVar11 + uVar2 + -0x359d3e2a +
          (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar4 = uVar28 ^ uVar21 ^ uVar14 ^ uVar6;
  uVar4 = uVar4 << 1 | (uint)((int)uVar4 < 0);
  uVar2 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = (uVar27 ^ uVar16 ^ uVar5) + uVar4 + uVar15 + -0x359d3e2a + (uVar7 * 0x20 | uVar7 >> 0x1b)
  ;
  uVar1 = uVar25 ^ uVar9 ^ uVar19 ^ uVar24;
  uVar9 = uVar1 << 1 | (uint)((int)uVar1 < 0);
  uVar1 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = (uVar2 ^ uVar7 ^ uVar5) + uVar9 + uVar16 + -0x359d3e2a + (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar17 = uVar8 ^ uVar28 ^ uVar11 ^ uVar17;
  uVar3 = uVar22 ^ uVar25 ^ uVar4 ^ uVar3;
  uVar17 = uVar17 << 1 | (uint)((int)uVar17 < 0);
  uVar13 = uVar18 ^ uVar8 ^ uVar9 ^ uVar13;
  uVar9 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar4 = uVar3 << 1 | (uint)((int)uVar3 < 0);
  uVar27 = (uVar2 ^ uVar1 ^ uVar27) + uVar17 + uVar5 + -0x359d3e2a + (uVar7 * 0x20 | uVar7 >> 0x1b);
  uVar3 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar8 = uVar13 << 1 | (uint)((int)uVar13 < 0);
  uVar7 = (uVar1 ^ uVar9 ^ uVar7) + uVar4 + uVar2 + -0x359d3e2a + (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar5 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = (uVar9 ^ uVar3 ^ uVar27) + uVar8 + uVar1 + -0x359d3e2a + (uVar7 * 0x20 | uVar7 >> 0x1b);
  uVar14 = uVar10 ^ uVar22 ^ uVar17 ^ uVar14;
  uVar13 = uVar7 * 0x40000000 | uVar7 >> 2;
  uVar7 = (uVar7 ^ uVar3 ^ uVar5) + (uVar14 << 1 | (uint)((int)uVar14 < 0)) + uVar9 + -0x359d3e2a +
          (uVar27 * 0x20 | uVar27 >> 0x1b);
  uVar6 = uVar18 ^ uVar4 ^ uVar19 ^ uVar6;
  uVar24 = uVar10 ^ uVar8 ^ uVar11 ^ uVar24;
  uVar4 = uVar27 * 0x40000000 | uVar27 >> 2;
  uVar27 = (uVar13 ^ uVar27 ^ uVar5) + (uVar6 << 1 | (uint)((int)uVar6 < 0)) + uVar3 + -0x359d3e2a +
           (uVar7 * 0x20 | uVar7 >> 0x1b);
  *param_1 = *param_1 +
             (uVar13 ^ uVar4 ^ uVar7) + uVar5 + -0x359d3e2a +
             (uVar24 << 1 | (uint)((int)uVar24 < 0)) + (uVar27 * 0x20 | uVar27 >> 0x1b);
  param_1[1] = param_1[1] + uVar27;
  param_1[2] = (uVar7 * 0x40000000 | uVar7 >> 2) + param_1[2];
  param_1[3] = param_1[3] + uVar4;
  param_1[4] = param_1[4] + uVar13;
  return;
}
