// 180049da0  bignum_mul_8x8  size=1834   *** TRUNCATED ***
// Crypto++ bignum core: full schoolbook multiply of two 8-limb (512-bit) numbers
// producing 16 limbs (1024 bits), with explicit carry chains built from the high
// half of each 64x64 -> 128 product (SUB168(x*y,8)). Sibling at 0x18004b830 does
// the 16x16 -> 32 limb (1024x1024 -> 2048 bit) version.
// Used by the RSA / Montgomery machinery (see the
// "MontgomeryRepresentation" / "InvertibleRSAFunction" strings).
// Raw Ghidra decompiler output, unedited (partial: first ~30 % shown; the rest
// is the identical pattern continued for output limbs 6..15).

void FUN_180049da0(undefined8 *param_1,ulonglong *param_2,ulonglong *param_3)

{
  undefined1 auVar1 [16];
  undefined1 auVar2 [16];
  undefined1 auVar3 [16];
  // ... 190 auVarN locals elided ...
  ulonglong uVar191;
  ulonglong uVar192;
  ulonglong uVar193;
  ulonglong uVar194;
  ulonglong uVar195;
  ulonglong uVar196;
  ulonglong uVar197;
  ulonglong uVar198;
  ulonglong uVar199;
  ulonglong uVar200;
  ulonglong uVar201;
  ulonglong uVar202;
  ulonglong uVar203;
  ulonglong uVar204;
  ulonglong uVar205;
  ulonglong uVar206;
  ulonglong uVar207;
  
  auVar1._8_8_ = 0;
  auVar1._0_8_ = *param_3;
  auVar65._8_8_ = 0;
  auVar65._0_8_ = *param_2;
  uVar191 = SUB168(auVar1 * auVar65,8);
  *param_1 = SUB168(auVar1 * auVar65,0);
  auVar2._8_8_ = 0;
  auVar2._0_8_ = param_3[1];
  auVar66._8_8_ = 0;
  auVar66._0_8_ = *param_2;
  uVar193 = uVar191 + SUB168(auVar2 * auVar66,0);
  auVar129._8_8_ = 0;
  auVar129._0_8_ = uVar193;
  auVar3._8_8_ = 0;
  auVar3._0_8_ = *param_3;
  auVar67._8_8_ = 0;
  auVar67._0_8_ = param_2[1];
  auVar129 = auVar3 * auVar67 + auVar129;
  param_1[1] = auVar129._0_8_;
  uVar192 = auVar129._8_8_;
  uVar191 = SUB168(auVar2 * auVar66,8) + (ulonglong)(uVar193 < uVar191) + uVar192;
  auVar143._8_8_ = 0;
  auVar143._0_8_ = uVar191;
  auVar4._8_8_ = 0;
  auVar4._0_8_ = param_3[2];
  auVar68._8_8_ = 0;
  auVar68._0_8_ = *param_2;
  auVar143 = auVar4 * auVar68 + auVar143;
  auVar144._8_8_ = 0;
  auVar144._0_8_ = auVar143._0_8_;
  uVar193 = auVar143._8_8_;
  uVar195 = (uVar191 < uVar192) + uVar193;
  auVar5._8_8_ = 0;
  auVar5._0_8_ = param_3[1];
  auVar69._8_8_ = 0;
  auVar69._0_8_ = param_2[1];
  auVar144 = auVar5 * auVar69 + auVar144;
  auVar130._8_8_ = 0;
  auVar130._0_8_ = auVar144._0_8_;
  uVar191 = auVar144._8_8_;
  uVar196 = uVar195 + uVar191;
  auVar6._8_8_ = 0;
  auVar6._0_8_ = *param_3;
  auVar70._8_8_ = 0;
  auVar70._0_8_ = param_2[2];
  auVar130 = auVar6 * auVar70 + auVar130;
  param_1[2] = auVar130._0_8_;
  uVar192 = auVar130._8_8_;
  uVar197 = uVar196 + uVar192;
  auVar145._8_8_ = 0;
  auVar145._0_8_ = uVar197;
  auVar7._8_8_ = 0;
  auVar7._0_8_ = param_3[3];
  auVar71._8_8_ = 0;
  auVar71._0_8_ = *param_2;
  auVar145 = auVar7 * auVar71 + auVar145;
  auVar146._8_8_ = 0;
  auVar146._0_8_ = auVar145._0_8_;
  uVar194 = auVar145._8_8_;
  uVar196 = (ulonglong)(uVar195 < uVar193) + (ulonglong)(uVar196 < uVar191) +
            (ulonglong)(uVar197 < uVar192) + uVar194;
  auVar8._8_8_ = 0;
  auVar8._0_8_ = param_3[2];
  auVar72._8_8_ = 0;
  auVar72._0_8_ = param_2[1];
  auVar146 = auVar8 * auVar72 + auVar146;
  auVar147._8_8_ = 0;
  auVar147._0_8_ = auVar146._0_8_;
  uVar193 = auVar146._8_8_;
  uVar197 = uVar196 + uVar193;
  auVar9._8_8_ = 0;
  auVar9._0_8_ = param_3[1];
  auVar73._8_8_ = 0;
  auVar73._0_8_ = param_2[2];
  auVar147 = auVar9 * auVar73 + auVar147;
  auVar131._8_8_ = 0;
  auVar131._0_8_ = auVar147._0_8_;
  uVar191 = auVar147._8_8_;
  uVar202 = uVar197 + uVar191;
  auVar10._8_8_ = 0;
  auVar10._0_8_ = *param_3;
  auVar74._8_8_ = 0;
  auVar74._0_8_ = param_2[3];
  auVar131 = auVar10 * auVar74 + auVar131;
  uVar192 = auVar131._8_8_;
  uVar203 = uVar202 + uVar192;
  auVar148._8_8_ = 0;
  auVar148._0_8_ = uVar203;
  param_1[3] = auVar131._0_8_;
  auVar11._8_8_ = 0;
  auVar11._0_8_ = param_3[4];
  auVar75._8_8_ = 0;
  auVar75._0_8_ = *param_2;
  auVar148 = auVar11 * auVar75 + auVar148;
  auVar149._8_8_ = 0;
  auVar149._0_8_ = auVar148._0_8_;
  uVar195 = auVar148._8_8_;
  uVar197 = (ulonglong)(uVar196 < uVar194) + (ulonglong)(uVar197 < uVar193) +
            (ulonglong)(uVar202 < uVar191) + (ulonglong)(uVar203 < uVar192) + uVar195;
  auVar12._8_8_ = 0;
  auVar12._0_8_ = param_3[3];
  auVar76._8_8_ = 0;
  auVar76._0_8_ = param_2[1];
  auVar149 = auVar12 * auVar76 + auVar149;
  auVar150._8_8_ = 0;
  auVar150._0_8_ = auVar149._0_8_;
  uVar193 = auVar149._8_8_;
  uVar202 = uVar197 + uVar193;
  auVar13._8_8_ = 0;
  auVar13._0_8_ = param_3[2];
  auVar77._8_8_ = 0;
  auVar77._0_8_ = param_2[2];
  auVar150 = auVar13 * auVar77 + auVar150;
  auVar151._8_8_ = 0;
  auVar151._0_8_ = auVar150._0_8_;
  uVar191 = auVar150._8_8_;
  uVar203 = uVar202 + uVar191;
  auVar14._8_8_ = 0;
  auVar14._0_8_ = param_3[1];
  auVar78._8_8_ = 0;
  auVar78._0_8_ = param_2[3];
  auVar151 = auVar14 * auVar78 + auVar151;
  auVar132._8_8_ = 0;
  auVar132._0_8_ = auVar151._0_8_;
  uVar192 = auVar151._8_8_;
  uVar198 = uVar203 + uVar192;
  auVar15._8_8_ = 0;
  auVar15._0_8_ = *param_3;
  auVar79._8_8_ = 0;
  auVar79._0_8_ = param_2[4];
  auVar132 = auVar15 * auVar79 + auVar132;
  param_1[4] = auVar132._0_8_;
  uVar194 = auVar132._8_8_;
  uVar199 = uVar198 + uVar194;
  // ... pattern continues: for output limb k, sum over i+j==k of
  //     (hi128(a[j]*b[i]) + carry) and store the low limb in param_1[k],
  //     up to param_1[0xf] for the 8x8 case ...
  return;
}
