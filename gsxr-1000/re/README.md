# GSX-R1000 (M7) — reverse engineering (full decompile)

A full Ghidra decompile of the GSX-R1000 M7 ECU image, mirroring the Hayabusa's
[`../../hayabusa/re/`](../../hayabusa/re/) so the GSX-R has the same depth of code-level detail.

Produced from **`../M7/32990-48L00.bin`** (the base read). The code region is byte-identical across
all four reads (48L00, 48L10-US, 48L20-EU, 48L30) — only calibration bytes differ — so one decompile
covers every read, the same way the Hayabusa decompiled only 5JCZSJ40.

> Everything here is reverse-engineered and **unverified on hardware**. Use it as evidence, not gospel.

## Files

### `decompiled.zip`
| File | What it is |
|---|---|
| `all_functions.c` | Every function's decompiled C. **9,518 functions, 9,515 decompiled (3 failures)**, from 254,178 instructions. Delimiter: `// ===== <name> @ <space>:<addr> =====` (same as the Hayabusa file). |
| `cal_xrefs.tsv` | Code→calibration references in `0x150000–0x1B0000`: `from_addr  to_addr  refType  mnem  func_entry` (7,948 rows). The load mnemonic (`ld.bu`/`ld.hu`/`ld.w`) gives each scalar's width. |
| `ram_xrefs.tsv` | References into the sensor-RAM window `0xFEF02000–0xFEF03000`: `from_addr  to_ram  refType  mnem  func_entry` (3,992 rows). |
| `lookup_calls.tsv` | For every CALL, each argument resolved to a constant (`C:val`) or a RAM/ROM address (`M:addr`) via the decompiler's high p-code: `caller_entry  callsite  target  argidx  resolved` (22,098 rows). This is what links each map lookup to the RAM variable feeding its axis. |

The map→signal and RAM-variable summaries derived from these raw dumps already live in
[`../docs/map-inputs.csv`](../docs/map-inputs.csv) and [`../docs/variables.csv`](../docs/variables.csv)
(the GSX-R equivalents of the Hayabusa's `map_links.csv` / `ram_inputs.csv`).

### `ghidra.zip`
The saved Ghidra project (`gproj/gsxr.gpr` + `gproj/gsxr.rep`) with the analyzed program, so the
decompile can be reopened in the Ghidra GUI without re-importing or re-analyzing.

## How it was produced

- **Ghidra 11.1.2** (public), headless, JDK 21.
- Processor **`V850:LE:32:default`** (the RH850 G3 core = V850E3; base V850 decodes the standard
  address-forming code — a handful of RH850-only instructions remain undecoded, which is why a few
  decompiler `Unable to resolve constructor` warnings appear and 3 functions fail).
- Raw binary loader, base address **`0x0`**, full auto-analysis.
- Post-scripts (in [`../tools`](../tools)): `DumpAllFuncs.py` (→ `all_functions.c`),
  `DumpCalXrefs.py` (→ `cal_xrefs.tsv`), `DumpRam.py` (→ `ram_xrefs.tsv`),
  `DumpLookups.py` (→ `lookup_calls.tsv`).

### Regenerate

```
# with Ghidra 11.x on the path as $GH and this repo as cwd
MAXMEM=8G "$GH/support/analyzeHeadless" <projdir> gsxr \
  -import gsxr-1000/M7/32990-48L00.bin -processor V850:LE:32:default \
  -loader BinaryLoader -loader-baseAddr 0x0 -max-cpu 4

MAXMEM=8G "$GH/support/analyzeHeadless" <projdir> gsxr -process 32990-48L00.bin -noanalysis \
  -scriptPath gsxr-1000/tools \
  -postScript DumpAllFuncs.py  all_functions.c \
  -postScript DumpCalXrefs.py  cal_xrefs.tsv \
  -postScript DumpRam.py       ram_xrefs.tsv \
  -postScript DumpLookups.py   lookup_calls.tsv
```

## Spot-check

`FUN_00064506` (the rev-limit cut documented in [`../docs/tracing.md`](../docs/tracing.md) §3)
decompiles exactly as traced by hand: it reads engine RPM `_DAT_fef02622`, loads the three rev-limit
constants `0x172EA6` / `0x172EA8` / `0x172EAA` (`ld.hu`, confirmed in `cal_xrefs.tsv`), and applies the
hysteresis cut. The 2D/1D interpolation routines (`FUN_000a201e` / `FUN_000a1fca`) are present and
match the on-bin descriptor layout.
