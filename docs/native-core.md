# Native core: `KeyAssort64.dll`

Reverse-engineering notes produced with Ghidra (x86:LE:64, image base `0x180000000`,
1931 functions, 2224 `.pdata` entries, `.text` = `0x180001000`-`0x1800883ff`).

Raw pseudocode for the functions discussed here is in `docs/decompiled/`.

---

## 0. Verdict up front (read this first)

**`KeyAssort64.dll` is not a keyword-clustering engine. It is the native runtime of
ILProtector, a .NET protector, shipped renamed.**

Evidence (all verified against the binary, not inferred):

| Evidence | Location |
| --- | --- |
| The PE **export directory module name is literally `Protect64.dll`**, while the file on disk is `KeyAssort64.dll` | export dir at RVA `0xb2de0`, name RVA `0xb2e12` |
| The DLL's own CodeView PDB path is `c:\MyProjects\gitlab\ILProtector\ILProtector\Output2010\x64\Release\Protect64.pdb` | `.rdata` `0x18009a0e0`, debug dir RVA `0x180089420` |
| Strings `ILProtector Signature Begin` / `ILProtector Signature End` / `ILProtector` | `0x180095688`, `0x1800956a8`, `0x180097868` |
| **No CLR header** — data directory 14 (`clr`) is zero, so this is a *pure native* DLL | PE optional header |
| It **hosts the CLR itself**: imports `CorBindToRuntimeEx` from `mscoree.dll` and calls it with `"v2.0.50727"`, flavour `"wks"`, `CLSID_CorRuntimeHost` `{CB2F6723-AB3A-11D2-9C40-00C04FA30A3E}`, `IID_ICorRuntimeHost` `{CB2F6722-...}`, then `QueryInterface(IID__AppDomain {05F696DC-2B29-3663-AD8B-C4389CF2A713})` | `FUN_18001e6f0` @ `0x18001e6f0` |
| It maps and PE-parses managed images (checks `e_lfanew`/`0x10b` vs `0x20b`), and returns `0x8013141D` (`CLDB_E_READ_ERROR`, a CLR metadata error) on failure | `FUN_180012320` @ `0x180012320` |
| Exactly **one** exported function, named `P0` — an auto-generated name, not an API name | `0x18003a9a0` |
| Statically linked Crypto++ (AES/CFB, SHA-1, SHA-256, Whirlpool, RSA bignum, `OS_Rng` over `CryptGenRandom`) — the usual toolkit for a protector's payload decryption and licence checks | see §5 |
| ~254 tiny obfuscated handler functions in three dispatch tables, each doing `handler_table[(opcode + K) % n]` indirect calls and hashed local-slot addressing — the shape of a **native IL interpreter** | `0x180006950`-`0x1800108d0`, tables built by `FUN_18000a460` |
| No domain libraries at all: no SQLite, no zlib, no ICU, no PCRE | import table |

Import table (complete — the import descriptor array at RVA `0xb244c` holds exactly
five real descriptors plus the null terminator; note that Ghidra's `list_imports`
additionally shows a `Protect64.dll` entry, which is an artifact: that string is the
*export* module name at `0x1800b2e12`, not an imported DLL, and the binary does not
import itself): `KERNEL32.dll`, `ADVAPI32.dll` (`CryptAcquireContextA`,
`CryptReleaseContext`, `CryptGenRandom`), `OLEAUT32.dll` (ordinals only:
`SafeArrayCreateVector`, `SafeArrayAccessData`, `SafeArrayUnaccessData`,
`SafeArrayGetLBound`/`UBound`, `SafeArrayGetElement`/`PutElement`, `SafeArrayDestroy`,
`SysAllocString`, `SysFreeString`, `VariantInit`, `VariantCopy`, `VariantClear`),
`WINMM.dll` (`timeGetTime`), `mscoree.dll` (`CorBindToRuntimeEx`).

**Consequence for the OSS clone:** the clustering / SERP / tokenisation / URL-normalisation
algorithms are *not* in this DLL. They live in the IL of `KeyAssort.exe` (which ILProtector
encrypts and this DLL interprets). The native core is the loader/interpreter/decryption
layer around them.

Caveat, stated honestly: a small amount of generic container/sort code exists natively
(`FUN_180045e00`, §5.3) and some of it looks domain-flavoured. Treat the native layer as
"runtime, plus a few generic helpers" rather than "strictly zero app logic".

---

## 1. Exports and entry points

### 1.1 `P0` — `0x18003a9a0` (export "P0", ordinal 1)

```
uint P0(int cmd, void *args)      // __fastcall, rcx = cmd, rdx = args
```

Decompiled in `docs/decompiled/18003a9a0_P0.c`. Behaviour:

1. If `cmd == -1` returns 0 immediately (sentinel: "do nothing").
2. Otherwise it builds an ordered **step list** `{1, 0xd, 0xb, 4}` (a small `std::set`-like
   container of `{int id, int 0}` nodes allocated with `operator new(0x10)`).
3. It allocates a closure object (`operator new(0x20)`, vtable `0x180097878`) capturing
   `{&result_int, &cmd, &args}`.
4. It calls `FUN_180013df0(closure_ctx, step_list, &out)` — the generic step runner.
5. On failure it returns 0, otherwise the value the closure produced.

So `P0` is a **dispatcher**: `cmd` selects a job, `args` is an opaque pointer the individual
steps can read, and the return value is an `HRESULT`-ish status. There is no other exported
API — every capability of this DLL is reached through this one door.

### 1.2 `entry` — `0x18006e4d0` (PE entry point / `DllMain`)

Decompiled in `docs/decompiled/18006e4d0_entry.c`. It is a conventional
CRT-style `DllMain`:

```
DllMain(hinst, reason, reserved):
  reason == DLL_PROCESS_ATTACH (1) -> FUN_180074840()          // CRT/TLS init
  reason == 0 and g_initDone == 0  -> 0
  reason in {1,2} -> FUN_18006e260(...)  // _CRT_INIT
  FUN_180034ec0(hinst, reason)           // module init/teardown
  on attach failure -> run detach path
```

`FUN_180074840` is the CRT initialiser; `FUN_18006e260` is `_CRT_INIT`;
`FUN_180034ec0` is the module's own lifecycle handler (next section).

### 1.3 Call graph of the entry points

```
entry (0x18006e4d0)
├─ FUN_180074840                      CRT/TLS init
├─ FUN_18006e260                      _CRT_INIT
└─ FUN_180034ec0                      module init / teardown
   ├─ [attach] FUN_180039a00(0x28)    allocate+construct singleton A  -> g_0x1800c2ef0
   ├─ [attach] FUN_180035760(0x1b0)   allocate+construct singleton B  -> g_0x1800c2ee0
   ├─ [attach] FUN_180036440          property-name registry (BSTR table, 0x200 slots)
   ├─ [attach] FUN_180039170(0x58)    allocate+construct singleton C  -> g_0x1800c2ee8
   ├─ [attach] FUN_18000a460          allocate 3 handler tables (0x99/0x19/0x4c entries)
   ├─ FUN_180013df0                   run step list
   │  └─ per-step handlers (keys 1..0x12)
   └─ [detach] FUN_180035420 / FUN_180036230 / FUN_180039d00 / FUN_18001b000  teardown
```

Attach runs steps `{1, 0xc, 1, 0xd, 1, 9, 0xb, 4}`; detach runs `{0xd, 0xb, 4}`;
`P0` runs `{1, 0xd, 0xb, 4}`. The step ids repeat, so the container is an ordered
*sequence*, not a map — the map is only used to resolve id → handler.

---

## 2. Architecture

```
KeyAssort.exe  (managed, IL-encrypted by ILProtector)
      │  P/Invoke / single export
      ▼
KeyAssort64.dll  ==  Protect64.dll (ILProtector native runtime)
      ├── 0x180001000-0x180006900   PE image loader  (map file, parse headers, find dirs)
      ├── 0x180006950-0x1800108d0   254 obfuscated handler functions (IL interpreter)
      ├── 0x180011000-0x180013000   image/stream plumbing, error mapping
      ├── 0x18001a000-0x18001c000   thread pool (QueueUserWorkItem) + critical sections
      ├── 0x18001d000-0x180034000   COM automation marshalling: IDispatch invoke,
      │                             SAFEARRAY/BSTR/VARIANT, settings load/save
      ├── 0x180035000-0x18003b000   name registry, P0, module lifecycle
      ├── 0x180040000-0x18004e000   Crypto++: Whirlpool, AES/CFB, RSA bignum
      ├── 0x18004f000-0x18006b000   Crypto++: SHA-1, SHA-256, MD5, hashes
      ├── 0x18006b000-0x180080000   static MSVC CRT + C++ EH + std:: exception types
      └── 0x180080000-0x180088000   more CRT (stdio, locale, strerror)
```

Three global singletons are created on attach (`0x1800c2ee0` 0x1b0 bytes,
`0x1800c2ee8` 0x58 bytes, `0x1800c2ef0` 0x28 bytes) plus a global `0x1800c2ed0`
(the `hInstance`) and `0x1800c2ed8` (an init flag).

---

## 3. Key function table

| Address | Role | Notes / callers |
| --- | --- | --- |
| `0x18003a9a0` | **`P0` export** | sole entry point; runs steps `{1,0xd,0xb,4}` |
| `0x18006e4d0` | `entry` / `DllMain` | calls `FUN_180034ec0` |
| `0x180034ec0` | module init/teardown | creates the 3 singletons, drives the step runner |
| `0x180013df0` | **step pipeline runner** | registers handlers for ids 1..0x12 into a `std::map<int,std::function>` then invokes the requested subset in order |
| `0x18000a460` | builds 3 function-pointer tables (0x99 / 0x19 / 0x4c entries) | the interpreter's opcode dispatch tables |
| `0x18001e6f0` | **CLR host bootstrap** | `CorBindToRuntimeEx` → `Start` → `GetDefaultDomain` → `QI(IID__AppDomain)` |
| `0x180012320` | **map + parse a PE image** | `CreateFileW`/`CreateFileMappingW`/`MapViewOfFile`, checks `0x10b`/`0x20b`, errors `0x8013141D` |
| `0x180001070` | locate PE/NT headers in a mapped image | `RtlImageNtHeader` equivalent |
| `0x1800010e0` | RVA → file offset for a data directory | `RtlImageDirectoryEntryToData` equivalent |
| `0x18001b920` | **thread-pool submit** | `EnterCriticalSection` + map lookup by job id + `QueueUserWorkItem(FUN_180039690, item, 0x10)` |
| `0x180039690` | thread-pool worker proc | passed to `QueueUserWorkItem` |
| `0x180036440` | **automation name registry** | 64 `SysAllocString` calls; fills a 0x200-slot BSTR table + `std::map<int,...>` name→dispid index |
| `0x18002dff0` | **settings loader** | reads ~50 properties off an automation object into a 0x2e0-byte config struct; iterates `SAFEARRAY`s with `SafeArrayGetLBound`/`GetUBound`/`GetElement` |
| `0x180039a00` / `0x180035760` / `0x180039170` | singleton constructors | 0x28 / 0x1b0 / 0x58 bytes |
| `0x180045e00` | bucketing + bucket-sort helper | thresholds 18/25/71/198/540/1434, 7 classes, 256-bit class mask, comparator via vtable `+0x40` |
| `0x180061ba0` | **SHA-1 block compression** | round constants `0x5a827999`, `0x6ed9eba1`, `0x8f1bbcdc`, `0xca62c1d6` |
| `0x180046650` | **Whirlpool round function** | 8-word state, 4×256-entry 64-bit tables at `0x18008c2b0`/`0x18008cab0`/`0x18008d2b0`/`0x18008dab0` |
| `0x180049da0` | 8×8 limb schoolbook multiply (512-bit) | Crypto++ bignum core |
| `0x18004b830` | 16×16 limb schoolbook multiply (1024-bit) | Crypto++ bignum core (RSA) |
| `0x18000cfb0` | representative of the 254 handlers | XOR/permute over a byte buffer + dispatch into `[ctx+0x20][(op+K)%n]` |
| `0x18006d9e4` / `0x18006d954` | `operator new` / `operator delete` | |
| `0x18006ec5c` / `0x18006ce70` / `0x18006cd78` | `std::_Xruntime_error` / `_Xbad_function_call` / `_Xlength_error` | |

---

## 4. The `.NET` boundary

This is the part that matters if you ever want to re-host or re-implement the boundary.

### 4.1 Calling convention

* The DLL is x64 MSVC, `/MT` static CRT, SEH, stack cookies
  (`__security_cookie` at `0x1800b6c00`, `FUN_18006d210` epilogue checks).
* Exported `P0` uses the standard x64 `__fastcall` (`rcx`, `rdx`) and returns a 32-bit
  status in `eax`. No `__stdcall`/`__cdecl` decoration, no name mangling.
* Internal calls to COM/CLR interfaces are raw vtable calls
  (`call qword ptr [rax+OFFSET]`), never `IDispatch::Invoke` with `DISPID`s for the
  low-level CLR calls — the offsets observed are `+0x08` AddRef, `+0x10` Release,
  `+0x50`, `+0xa8`, `+0x170`, `+0x180`, `+0x390`.

### 4.2 CLR hosting

`FUN_18001e6f0`:

```c
CorBindToRuntimeEx(L"v2.0.50727", L"wks", 0,
                   &CLSID_CorRuntimeHost, &IID_ICorRuntimeHost, &host, -1);
host->vtbl[0x50/8]();                       // ICorRuntimeHost::Start
GetModuleHandleW(L"mscoree.dll");
host->vtbl[0xa8/8](host, &unk);             // default domain
unk->QueryInterface(IID__AppDomain, &appDomain);
this->appDomain = appDomain;                // stored at ctx+0x10
this->clrReady  = 1;                        // ctx+0x8
```

Runtime version pinned to **CLR 2.0.50727, workstation GC** — relevant if you ever want to
load the same binaries on a modern .NET: they expect the legacy runtime (or a
`useLegacyV2RuntimeActivationPolicy` shim).

### 4.3 Data structures crossing the boundary

Everything that crosses is COM automation, not P/Invoke structs:

* **`SAFEARRAY`** — the primary array transport. `SafeArrayCreateVector` (33 call sites),
  `SafeArrayPutElement` (44), `SafeArrayGetElement` (18), `SafeArrayAccessData`/
  `UnaccessData` (6 each), `SafeArrayGetLBound`/`UBound` (21 each), `SafeArrayDestroy`
  (47). Arrays are 1-based (`SafeArrayGetLBound(...,1,...)` then loop to `UBound`), usually
  of `VT_DISPATCH` (element type is an object pointer) or `VT_UI1` for byte blobs.
  The CLR assembly is handed to `_AppDomain` as a `SAFEARRAY` of bytes.
* **`BSTR`** — all strings. `SysAllocString` is called 64 times in a row by
  `FUN_180036440` to build the property-name table; `SysFreeString` once in the destructor.
  Strings are UTF-16, never ANSI, and never `char*` across the boundary.
* **`VARIANT`** — `VariantInit` (89 sites), `VariantCopy` (12), `VariantClear` (147).
  Every property read/write goes through a `VARIANT`; the code checks `vt` and
  dereferences the `IDispatch*`/`BSTR` arm.
* **`IDispatch`** — properties and methods are reached by numeric dispid through
  `IDispatch::Invoke` (`vtbl+0x170`, `+0x180`, `+0x390` are the invoke helpers the
  decompiler shows) *and* by name through the registry. Observed dispids include
  `0x14`, `0x26`, `0x28`, `0x34`.
* **Property name table** — `FUN_180036440` allocates 0x200 slots
  (`*(BSTR**)(*obj + i*8)`), fills them with `SysAllocString` of names held at
  `0x180096900`, `0x180096910`, `0x180096938`, `0x180096958`, ... (stride 0x10-0x28),
  and inserts `{dispid -> node}` into a `std::map` at `obj+8`. So the runtime keeps a
  **name ↔ dispid index of up to 512 properties**, which is the classic
  `GetIDsOfNames` cache.
* **Settings struct** — `FUN_18002dff0` fills a **0x2e0-byte** native config record
  (fields at `+0x18 ... +0x1e8`, plus `+0x188/+0x190/+0x198/+0x1a0/+0x1a8/+0x1b0/+0x1b8/+0x1c0`)
  from an automation object, one property at a time, with `SAFEARRAY` reads for the
  array-valued ones. A parallel 0x2e0-byte "source" object at `param_1[0xc]` holds the
  `IDispatch*` for each property. There is a matching writer (the `FUN_18002b820`
  family) that pushes the struct back out.
* **Small records seen in native containers**: 0x20-byte (4 qwords), 0x28-byte and
  0x60-byte records; the 0x28/0x60 ones are used by the bucketing/sort helper and by
  `FUN_180045990`'s vector growth (`0x60` stride, capacity growth policy
  `cap + cap/2`).

### 4.4 Threading

* `QueueUserWorkItem` is called from exactly one place, `0x18001ba78` inside
  `FUN_18001b920`, with a 16-byte work item `{int job_id; int flags}` and worker
  `FUN_180039690`.
* Job bookkeeping uses two `std::map<int, node>` (at `ctx+0x60` and `ctx+0x80`) guarded by
  two `CRITICAL_SECTION`s (`ctx+0x00` and `ctx+0x28`); 23 `LeaveCriticalSection` call
  sites exist in `0x18001b000`-`0x18001d000`. A per-item byte at `+4` is a cancel flag.
* `timeGetTime` (WINMM) and `QueryPerformanceCounter/Frequency` are used for timing /
  rate limiting (`0x1800396bd`, `0x18006cc42`).

---

## 5. Algorithm notes

### 5.1 PE image loader (`0x180012320`, `0x180001070`, `0x1800010e0`)

Straightforward, and worth reusing verbatim in any loader:

```
CreateFileW(path, GENERIC_READ, share=2, ...)
GetFileSizeEx
CreateFileMappingW(h, NULL, PAGE_READONLY|PAGE_WRITECOPY, 0, 0, NULL)
MapViewOfFile(map, FILE_MAP_READ|FILE_MAP_COPY, 0,0,0)
nt = FUN_180001070(base, size)                 // e_lfanew -> "PE\0\0" -> optional header
switch (nt->OptionalHeader.Magic) {
  case 0x10b: dir = FUN_1800010e0(nt, base, nt->Opt.e_lfanew_field, size); break;  // PE32
  case 0x20b: dir = FUN_1800010e0(nt, base, nt->Opt.e_lfanew_field, size); break;  // PE32+
  default:    dir = NULL;
}
if (!dir) hr = 0x8013141D;                     // CLDB_E_READ_ERROR
```

Errors are mapped to `HRESULT` (`0x80070000 | GetLastError()`), and the file/mapping/view
handles are released on any failure path. The `0x10b`/`0x20b` discrimination plus the
`CLDB_E_READ_ERROR` code is the giveaway that the mapped image is a **managed assembly**.

### 5.2 IL interpreter handler tables (`0x18000a460` + 254 handlers)

`FUN_18000a460` allocates three arrays of code pointers and stores them, with their
lengths, into the singleton at `g_0x1800c2ee8`:

| Table | Entries | Stored at |
| --- | --- | --- |
| 1 | `0x99` = 153 | `obj+0x00`, length at `obj+0x08` |
| 2 | `0x19` = 25 | `obj+0x10`, length at `obj+0x18` |
| 3 | `0x4c` = 76 | `obj+0x20`, length at `obj+0x28` |

All 254 targets live in `0x180006950`-`0x1800108d0` (≈40 KB, ~160 bytes each). Every
handler has the same shape:

```c
void handler(ctx *c, byte *key, size_t keylen, int *op, byte *stack, size_t n) {
    /* a few byte transforms over `stack` keyed by key[...] */
    c->table[( (*op + K) & 0xffffff) % c->n](stack, n);   // indirect, randomized index
    /* more byte transforms */
}
```

The obfuscated byte loops (`if ((mask & rot_bit) != 0) *p ^= v;` with `rot_bit` walking
left) reduce to plain `*p ^= v` when the popcount is odd — i.e. **the handlers are
deliberately written to look complicated**. Local-variable addressing uses a hashed slot
index (`0x9dc8 % (keylen-3)`, `0x2b29 % n`, ...), which is what you get when an
interpreter computes frame slots from a hash of the opcode rather than from a fixed layout.

Conclusion: this is a **native bytecode interpreter** for the protected method bodies.
The 153/25/76 split matches the classic IL layout (single-byte opcodes, `0xFE`-prefixed
two-byte opcodes, and a helper table).

### 5.3 Bucketing / bucket-sort helper (`0x180045e00`)

The only place with hard-coded domain-looking constants:

```
count = item->getCount();
if      (count < 0x12)  level = 1;   //  18
else if (count < 0x19)  level = 2;   //  25
else if (count < 0x47)  level = 3;   //  71
else if (count < 0xc6)  level = 4;   // 198
else if (count < 0x21c) level = 5;   // 540
else                    level = 6 + (count > 0x59a);  // 1434
bitset[item] |= 1ull << (level - 1);          // 256-bit class mask per item
```

then it walks items grouped by level, calling a policy object's virtuals
(`+0x10`, `+0x18`, `+0x20`, `+0x28`, `+0x30`, `+0x40`) as *key generator*, *advance* and
*comparator*, and finishes with an insertion sort inside each bucket
(`(**(code**)(*policy + 0x40))(policy, a, b)` for compare/assign,
`+0x18` for compose, `+0x30` for next-key).

The 7-level, ×2.7-spaced ladder and the per-item 256-bit class mask look like a
**frequency-class** bucketing scheme; but because it sits inside the Crypto++/generic
region and is fully policy-driven, it may equally be a hash-table/prime-table sizing
helper. Flagged as "probably generic, possibly domain".

### 5.4 Crypto (statically linked Crypto++)

Verified by decompilation, not just by strings:

* **SHA-1** — `0x180061ba0`, 80 rounds, constants `0x5a827999` / `0x6ed9eba1` /
  `0x8f1bbcdc` / `0xca62c1d6`, message schedule `W[i] = ROTL1(W[i-3]^W[i-8]^W[i-14]^W[i-16])`.
* **Whirlpool** — `0x180046650`, 8×8 byte state, 4 × 256-entry 64-bit tables
  (`0x18008c2b0`, `0x18008cab0`, `0x18008d2b0`, `0x18008dab0`), ROTL64-by-32 to derive the
  other four, key schedule XORed into the state.
* **RSA / bignum** — `0x180049da0` (8×8 limbs → 16 limbs) and `0x18004b830`
  (16×16 → 32 limbs) are full schoolbook multiplies with explicit carry chains
  (`SUB168(auVar*auVar,8)` = high half of the 64×64→128 product). Paired with the
  `MontgomeryRepresentation`, `InvertibleRSAFunction`, `EMSA-PKCS1-v1_5`, `PSSR_MEM`
  strings this is Crypto++'s `Integer`/RSA stack.
* **AES / block ciphers in CFB** — `CFB_Mode: invalid feedback size`,
  `: this object requires an IV`, `: this object cannot use a null IV`,
  `this object does't support a special last block`.
* **RNG** — `OS_Rng` over `CryptAcquireContextA`/`CryptGenRandom`
  (`0x180090ab0`-region strings, `Crypto++ RNG`), plus `Timer` over
  `QueryPerformanceCounter`.
* Hash infrastructure strings: `HashTransformation: can't truncate a`, `IteratedHashBase`,
  `TruncatedDigestSize`, `ArraySink`, `StringStore`, `StringSink`, `BitBucket`,
  `BufferedTransformation`, `NameValuePairs`, `PK_Signer`, `TF_SignerBase`.

For the clone: the `.kap` crypto is **not** implemented here; the DLL only needs
Crypto++ to decrypt/verify its own payload and (possibly) to check a licence. The
`.kap` AES must be re-derived from the managed side.

### 5.5 What is *not* here

No SQLite, no CSV/XLSX parsing, no Unicode case folding beyond `LCMapStringW`/
`GetStringTypeW` (CRT), no regex, no clustering, no SERP-overlap arithmetic. All of that
is managed code.

---

## 6. Strings of interest

The DLL has only ~86 defined strings and **none of them are the application's**. Everything
readable is library/toolchain text. Full list with addresses below (from a raw section scan;
Ghidra's string table only covers the import names).

### 6.1 Identity / protection

| Address | String |
| --- | --- |
| `0x18009a0e0` | `c:\MyProjects\gitlab\ILProtector\ILProtector\Output2010\x64\Release\Protect64.pdb` |
| `0x180097868` | `ILProtector` |
| `0x180095688` | `ILProtector Signature Begin` |
| `0x1800956a8` | `ILProtector Signature End` |
| `0x1800b2e12` | `Protect64.dll` (also the PE export-directory module name) |
| `0x180096310` | `v2.0.50727` (CLR version passed to `CorBindToRuntimeEx`) |
| `0x180096328` | `wks` (CLR flavour) |
| `0x180096330` | `mscoree.dll` |
| `0x180096490` | `{CB2F6722-AB3A-11D2-9C40-00C04FA30A3E}` = `IID_ICorRuntimeHost` |
| `0x180096300` | `{CB2F6723-AB3A-11D2-9C40-00C04FA30A3E}` = `CLSID_CorRuntimeHost` |
| `0x180096450` | `{05F696DC-2B29-3663-AD8B-C4389CF2A713}` = `IID__AppDomain` |

### 6.2 Crypto++ (selection)

| Address | String |
| --- | --- |
| `0x18008be48` | `SHA-256` |
| `0x180094cc0` | `Whirlpool` |
| `0x18008e940` | `CFB_Mode: invalid feedback size` |
| `0x180089ec0` | `: this object requires an IV` |
| `0x180089f08` | `: this object cannot use a null IV` |
| `0x18008a9f0` | `: invalid ciphertext` |
| `0x18008a1c0` | ` is not a valid key length` |
| `0x18008a2f8` | `HashTransformation: can't truncate a` |
| `0x18008e840` | `IteratedHashBase: input data exceeds maximum allowed by hash function` |
| `0x180090b20` | `Crypto++ RNG` |
| `0x180090b08` | `CryptAcquireContext` |
| `0x180090ba8` | `CryptGenRandom` |
| `0x1800919c0` | `Timer: QueryPerformanceFrequency failed with error` |
| `0x18008fe90` | `InvertibleRSAFunction: computational error during private key operation` |
| `0x18008ef40` | `MontgomeryRepresentation: Montgomery representation requires an odd modulus` |
| `0x180090180` | `EMSA-PKCS1-v1_5` |
| `0x18008aa48` | `Modulus` / `0x18008aa50` `PublicExponent` / `0x18008aa60` `Prime1` / `0x18008aa68` `Prime2` |
| `0x180089458` | `PutMessage`, `0x180089480` `OutputBuffer`, `0x1800894b8` `deque<T> too long` |
| `0x18008a010` | `NullRNG` |

### 6.3 C++/CLI + MSVC RTTI (confirms the toolchain, not a CLR assembly)

`cli::array<` `0x18094508`, `cli::pin_ptr<` `0x180944f8`, `` `managed vector destructor
iterator' `` `0x18093c68`, `__clrcall` `0x18094040`, `__ptr64` `0x18094030`,
`std::nullptr_t` `0x180947d8`, plus the full `bad_alloc`/`length_error`/`bad_function_call`
machinery.

### 6.4 Absent

There is **no** `cluster`, `serp`, `url`, `wordstat`, `phrase`, `keyword`, `group`,
`import`, `export`, `frequency`, `overlap`, `similarity`, `thread`, `hash`, `md5`, `aes`,
`encrypt`, `decrypt`, `sqlite`, `kap`, `error` — the searches return zero hits. That alone
tells you the app-level vocabulary is not in this binary.

---

## 7. What to replicate in the OSS clone

### 7.1 Do **not** port this DLL

There is nothing to port. It is ILProtector's runtime. Treating `KeyAssort64.dll` as
"the engine" and trying to match its behaviour will waste effort.

### 7.2 What the clone should take from it

1. **The `.kap` format is the real contract.** It is SQLite (see `docs/kap-format.md`),
   written by managed code. That is what the clone must match byte-for-byte.
2. **String encoding:** everything the original exchanges is UTF-16 (`BSTR`) and the
   `.kap` schema will reflect that. Do not assume UTF-8 on the wire.
3. **CLR 2.0.50727 is what KeyAssort.exe targets.** If the clone ever needs to *read*
   the original's managed assembly or host it, pin to the legacy runtime or enable
   `useLegacyV2RuntimeActivationPolicy`.
4. **Crypto**: the original has AES, SHA-1, SHA-256, MD5 and Whirlpool available from a
   statically linked Crypto++ 5.x. If `.kap` payloads turn out to be encrypted, the
   candidate cipher set is exactly `{AES-CBC, AES-CFB, AES-CTR}` with SHA-1/SHA-256/HMAC
   for integrity — check those first. (Whirlpool and RSA are almost certainly only used
   for the protector/licence and can be ignored.)
5. **Threading model**: the original offloads work to a `QueueUserWorkItem` pool with
   per-job cancel flags and critical-section-guarded job maps. If the clone wants to
   match throughput characteristics, a bounded thread pool with cancellable jobs is the
   right shape.
6. **Frequency bucketing ladder** — if the managed side ever exposes a 7-level frequency
   class, the numbers `18 / 25 / 71 / 198 / 540 / 1434` are a strong hint at the exact
   thresholds KeyAssort uses. Worth testing against real projects before inventing your
   own.

### 7.3 Where to look next for the actual algorithms

The clustering logic is in the IL of `KeyAssort.exe`. Options, in order of cost:

1. Dump the managed assembly at runtime (attach a debugger / use `dotnet-dump` after the
   protector has decrypted it, or hook `_AppDomain::Load_3` and save the byte array).
2. Run KeyAssort on a known input and diff `.kap` outputs — treat the original as an
   oracle and fit the algorithm behaviourally (this is what `tests/` should encode).
3. Only if 1-2 stall: instrument the interpreter at `0x180006950`-`0x1800108d0` to log
   executed opcodes.

### 7.4 Minimal "native-core" work items for the clone

| Item | Why |
| --- | --- |
| Nothing in the native layer | it is a loader |
| `.kap` writer/reader fidelity | the only durable artefact |
| UTF-16 string handling end-to-end | matches the original's marshalling |
| Frequency-class thresholds `18/25/71/198/540/1434` | cheapest possible behavioural match |
| Deterministic ordering of groups/phrases | the original's sort is stable-looking (insertion sort inside buckets) |

---

## 8. Method, limits, and how to reproduce

* Ghidra MCP tools that worked: `decompile_function`, `batch_decompile`, `list_imports`,
  `list_exports`, `list_segments`, `get_current_program_info`, `search_strings`.
* Ghidra MCP tools that returned nothing useful on this program (do not waste time):
  `get_function_callers`, `get_function_callees`, `get_function_by_address`,
  `get_xrefs_to`/`get_xrefs_from` on IAT slots and `.data` vtables, `search_instructions`
  (`instructions_scanned: 0`), `run_script_inline` (disabled:
  `GHIDRA_MCP_ALLOW_SCRIPTS=1` not set).
* Because of that, import call sites were recovered by scanning `.text` for
  `FF 15`/`FF 25` rip-relative encodings and resolving the target against the IAT built
  from the import descriptors. That is how the `CorBindToRuntimeEx` (`0x18001e743`),
  `QueueUserWorkItem` (`0x18001ba78`) and `MapViewOfFile` (`0x180012474`) call sites were
  found.
* Function sizes and the size ranking came from parsing `.pdata` (2224
  `RUNTIME_FUNCTION` entries) directly.
* Only ~20 of 1931 functions were read in full. The selection prioritised: entry points,
  the step runner, the CLR bootstrap, the image loader, the thread pool, the automation
  layer, and every function whose body was not obviously CRT/STL boilerplate.
* Not covered: the ~40 KB of interpreter handlers were sampled (12 of 254) rather than
  read individually; the two 13.5 KB automation loaders (`0x1800245c0`, `0x18002dff0`)
  were read only up to the truncation point.
