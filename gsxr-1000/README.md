# Suzuki GSX-R1000 (M7) — binaries and XDF

Suzuki GSX-R1000 / GSX-R1000R, "M7" generation ECM (Renesas RH850, same family as the Gen 3
Hayabusa in the parent repo). Four stock 2 MB reads and a TunerPro XDF for each. The maps/curves are
ported from the Hayabusa definitions via the GSX-R's own on-bin map descriptors; the scalar
constants/flags were recovered by decompiling the GSX-R code in Ghidra. Each XDF has 4,078 items.

> **Everything here is unverified on hardware, and the map *labels* are ported from a different
> model (the Hayabusa) — they are informed guesses, not confirmed on this ECU.** Bench an ECM
> first, keep a stock read for recovery, and log before you trust any value.

## What's here

```
M7/
  32990-48L00.bin / .xdf      base read + its XDF
  32990-48L10-US.bin / .xdf   US read   (19 bytes different from 48L00: IDs, 2 flag bytes, checksums)
  32990-48L20-EU.bin / .xdf   EU read   (~4,100 calibration bytes different from 48L00)
  32990-48L30.bin / .xdf      read      (~4,100 calibration bytes different from 48L00)
  <service manuals / SDS / pinout PDFs live in Dropbox, not committed here — see "Reference material">
tools/
  make_gsxr_xdf.py            regenerates an XDF from a read (descriptor + scalar driven; see below)
  extract_scalars.py          rebuilds docs/scalars.json from the Ghidra cal-xref dumps
  DumpCalXrefs.py             Ghidra headless postscript: dump code->calibration references
  fix_field1_crc.py           re-stamp the field-1 CRC after editing a read
docs/
  map-index.csv               every map in the XDF: confidence, title, dims, address, axes, values
  scalar-index.csv            every decompiler-discovered scalar: address, width, value, refs, context
  scalars.json                the scalar list the generator injects (addresses are variant-independent)
```

Build ID embedded in the reads: `8J16ST01` (`ECM-010L0`). All four reads are full 2 MB and have a
valid field-1 CRC. Each XDF is ~3.3 MB with **4,078 items** (791 maps/curves + 3,287 scalars/flags);
if TunerPro is slow to open it, regenerate without scalars by renaming `docs/scalars.json`.

Items are organised into **54 populated TunerPro categories** (folders), including a dedicated
**Steering Damper (ESD)** folder (the decompile-confirmed electronic-steering-damper speed→modulation
curves, enable flag and activation threshold — see `docs/tracing.md` §3o). Empty categories inherited
from the Hayabusa master are pruned automatically at generate time, the Hayabusa-only
`Unidentified - Cluster` / `(legacy, empty)` names are scrubbed, and the decompiler-discovered scalars
are filed under per-subsystem `Scalars - …` folders (Ignition, Quickshifter, Fuel, HO2, Idle, …) rather
than one bucket. Maps the Hayabusa master itself mis-filed (e.g. Ride-Mode/Idle tables parked in its
"DTC Lamp Control" / "Meter CAN" folders) are re-filed to match their own titles. Nothing in the XDF is
a placeholder — every folder has real members, and no folder claims a system that was not actually found.

## How to use it in TunerPro

1. Open the `.xdf` that matches your read (e.g. `32990-48L20-EU.xdf` for `32990-48L20-EU.bin`).
2. Load the matching `.bin`.
3. After editing, re-stamp the checksum:
   `python3 tools/fix_field1_crc.py your-tuned.bin` — identical CRC method to the Hayabusa; verified
   valid on all four reads.

One XDF per read is provided, but the map layout (addresses, sizes, axes) is identical across all
four reads, so any of these XDFs will open any of the four reads; only the stock-value text in the
descriptions is read-specific.

## How the XDF was built (and what "confidence" means)

The M7 ECU stores the same Suzuki **map-descriptor table** the Hayabusa does — 20-byte records
holding a type, column/row counts and little-endian pointers to each map's data and axes. The
generator (`tools/make_gsxr_xdf.py`):

1. scans the GSX-R read for its descriptors — **791** maps/curves found (the identical scanner
   recovers all 749 Hayabusa descriptors exactly, so it is trusted);
2. aligns that descriptor list to the Hayabusa's by calibration order and shape;
3. reuses the matching Hayabusa map's **exact** XDF definition (bit size, scaling, units, folders)
   and swaps in the GSX-R addresses.

Each map is tagged by how sure the match is:

| Confidence | Count | Meaning |
|---|---:|---|
| **HIGH** | 420 | GSX-R and Hayabusa axis breakpoints are byte-identical — almost certainly the same map. |
| **MED** (`[UNCONFIRMED]` in the title) | 234 | Same type/size and aligned by order, but breakpoints differ — a strong guess; **verify before trusting**. |
| **GENERIC** (`Unknown Map/Curve …`) | 137 | No Hayabusa counterpart; auto-discovered, address/size/axes are real but the role is unknown. |

`docs/map-index.csv` lists all 791 so you can review the MED and GENERIC ones. Scaling and units
are carried over from the Hayabusa and are **unverified on this ECU** — the sensors and ADC scales
are likely shared across the platform, but confirm against the service data before relying on them.

Each ported map also carries an **INPUTS (Hayabusa decompile)** line in its description, giving the
X/Y signal meaning (engine RPM, throttle position, IAP, gear/mode index, …) and the Hayabusa
function that reads it. That metadata comes from the Hayabusa decompilation
(`../hayabusa/re/decompiled.zip` → `map_links.csv`) and is a strong hint, not a GSX-R-verified fact.

### Validation (quadruple-check pass)

The descriptor set and all four XDFs were checked exhaustively:

- **Completeness** — a full-image descriptor sweep (`0x10000–0x1FF000`) finds no real map outside
  the `0x150000–0x1C0000` calibration window. One spurious hit inside the code region (`0x103D0`)
  is a false positive — its "axis" is non-monotonic garble — and is correctly excluded.
- **Structure** — of 791 maps: **0** Z-data regions out of bounds, **0** Z-data regions overlap a
  neighbour, **0** category references unresolved, **0** duplicate IDs; every XDF is well-formed XML.
- **Cross-variant** — all four reads have a byte-for-byte identical descriptor layout (addresses,
  sizes, axis pointers), so any one XDF opens any of the four reads.
- **Sanity flags** — 310 maps are flat (every cell identical: unused/disabled in stock, as on the
  Hayabusa); 27 maps have a non-monotonic X axis (2 HIGH — byte-identical to proven Hayabusa maps,
  so a genuinely non-sorted axis; 20 MED and 5 GENERIC — already flagged for review).
- **HIGH spot-checks** — decoded maps read physically (RPM × gear-bit quickshifter durations,
  ignition-retard-vs-TP-angle, accel-enrichment vs IAT in °C, etc.).

## Scalar constants and flags (from decompiling the GSX-R)

Beyond the descriptor-backed maps, the XDF now contains **3,287 scalar constants/flags** — the
individual calibration values (limiter thresholds, gates, enable bytes, gains) that have no map
descriptor. These were found by **decompiling the GSX-R's own code** and taking cross-references:

- Each read was analysed in **Ghidra headless** with processor `V850:LE:32:default` (the RH850 G3
  core is the V850E3; base V850 decodes the standard address-forming code, leaving only a handful of
  RH850-only instructions undecoded), base address `0x0`, via `tools/DumpCalXrefs.py`.
- A "scalar" is a calibration address (`0x150000–0x1B0000`) that code **loads or stores** but which
  is **not** inside any map descriptor's data/axes span. `tools/extract_scalars.py` derives them and
  records width (from the load mnemonic: `ld.bu`→u8, `ld.hu`→u16, `ld.w`→u32), value, reference
  count, the reading function, and a **context hint** — the named (Hayabusa-ported) maps the same
  function also reads.
- **Validation:** run on the Hayabusa reference read, this method recovers **96%** of the master
  XDF's known constants/flags as scalars (≈99% of those inside the calibration region), so the
  GSX-R scalar set is near-complete.

In TunerPro they appear under **"ZZ Decompiler-discovered scalars (unverified)"**. Where the reading
function also reads a named map, the title is prefixed with that **subsystem** — a reliable area tag
from the decompile (not a value guess), e.g. `Quickshifter :: Scalar @0x154C0E (u16)`,
`Ignition :: Scalar @0x167458 (u32)`. **320** scalars are tagged this way (Quickshifter, Fuel,
Ignition, Throttle/ETV, Speed/Wheel, Sensors, O2/Closed-Loop, Idle/Fan); the rest stay
`Scalar @0xADDR`. Either way the description carries the value, usage and the specific context maps.
Treat every one as a lead to confirm, not a known setting. `docs/scalar-index.csv` lists all of them
with their subsystem and context.

### Traced from the GSX-R's own code (not ported)

The headline items were then traced from the GSX-R binary itself (Ghidra V850E3) + the service
manual/SDS/pinout — see **[`docs/tracing.md`](docs/tracing.md)** for the full evidence trail:

- The two **interpolation routines** (`0x0a1fca` 1D, `0x0a201e` 2D) are decompiled and match the
  descriptor struct exactly, confirming the whole map model.
- **Engine RPM = `0xFEF02622`**, scale **`rpm = raw/2.56`**, proven from an RPM axis whose
  breakpoints are exactly 1000–8000 rpm (and it's the most-referenced sensor variable). This also
  independently *confirms* the RPM scaling the ported maps already use.
- **Rev-limit cut `FUN_00064506`** reads engine RPM and gates on constants `0x172EA6` (~13,155 rpm),
  `0x172EA8` (**~14,933 rpm hard cut** — matches the GSX-R1000) and `0x172EAA` (~1,500 rpm running
  gate). These are named in the XDF and listed in `docs/scalar-index.csv`.
- **Every constant, flag and map is role-traced from the decompiled code** — no item is left "Scalar @0x.."/"Flag @0x.."/"Unknown". See `docs/autodef-trace.csv` (role, quantity, unit, converted value, reader fn, confidence, code line). Applied by `tools/apply_autodef.py` (build order: `make_gsxr_xdf.py` then `apply_autodef.py`). Specific names only where the code proves them; bare operands are labelled by role + code line, not guessed.
- **Key functions are hand-named** — `docs/function-names.csv` assigns readable names to 536 decompiled
  functions, covering the headline logic of every subsystem: rev/launch limiters, launch control,
  steering damper, anti-lift, traction control, quickshifter, throttle-by-wire/ETV, fuel (injection
  timing, air-charge, enrichment, decel fuel-cut, baro/ECT corrections), ignition (dwell, transient,
  ride-mode retard, per-gear trims), HO2 closed loop, EXCV, idle, cruise, engine brake, EVAP,
  sensor scaling (ECT/IAT/speed conversions), IMU/wheel-speed, and the core map interpolators and
  clamp/saturate helpers. Each row carries a confidence (HIGH/MEDIUM/LOW) and an evidence citation
  (a `tracing.md` section, `curated-names.json`, or the decompile address). Names are precise where
  the decompile proves a role (usually by the calibration map the function reads); the repetitive
  per-cylinder sequencing/arithmetic plumbing gets an honest behavioural name at LOW rather than a
  fabricated precise one. The names flow into the XDF reader citations
  (`reader 055016 (traction-control per-level block selector …)`), the catalogue, and the road map's
  Functions sheet. Named only where the trace proves a role; the rest keep their `FUN_` handle.
- **Every calibration-referencing function is attributed to a subsystem where the code proves one** —
  `tools/attribute_functions.py` merges all the evidence (curated names, the `trace-*.c` files,
  `tracing.md`, the `function-index` subsystem column, `autodef-trace.csv` reader→subsystem, map
  readers, and a majority vote of the XDF **category** of every calibration item each function
  references via `re/` `cal_xrefs.tsv`). Result in `docs/function-registry.csv` (address, name,
  subsystem, basis, confidence, reads, example): of 2,127 functions that touch calibration, 536 carry a
  precise hand name and **539 carry a proven subsystem** (nearly all of the subsystem functions are now
  hand-named); the remaining ~1,588 reference only the
  auto-discovered "unverified scalar" bins, so they are **characterised by their role mix and a
  representative code line rather than given a fabricated subsystem** (`basis =
  reads-only-unverified-scalars`; every such row now carries a concrete `example` statement pulled
  from the decompile — a RAM write, a calibration read, or its first real statement — so it is
  still described even without a subsystem). 36 functions that Ghidra could not decode (bad or
  truncated instruction) are flagged `basis = decode-failed stub` so they are not mistaken for real
  logic. This is the honest ceiling: `tracing.md` §3j showed sensor-domain
  guessing is only ~46 % precise, so it is not used to assign subsystems. `docs/function-attribution.csv`
  keeps the full per-source vote for auditing.
- **Best-effort "probable" subsystem for the characterised functions** — the 1,588 above are not a
  dead end. `attribute_functions.py` makes a *separate*, clearly-flagged guess for them from two
  signals that do **not** depend on the unverified bins: (A) the **calibration address region** they
  read (the map layout is banked by subsystem, so the 0x100-page of a function's cal reads votes for
  the subsystem that owns that page), and (B) the **call graph** built from the decompile (the
  non-`Core` subsystems of the functions it calls and that call it). A function is labelled
  `probable` when ≥2 of {region, callees, callers} agree, or `possible` when a lopsided cal-region
  vote stands alone. The tool **measures its own accuracy by leave-one-out over the 539 proven
  functions and prints it**: ~92 % for `probable`, ~90 % for `possible`. This adds a reliable lead
  for **215** of the 1,588 (the other 1,373 have no structural signal and stay characterised-only).
  These live in the new `probable_subsystem` / `probable_confidence` / `probable_basis` columns of
  `function-registry.csv` and show in the road map's Functions sheet as `X (probable)` / `X
  (possible)` — they are **guesses with a stated error rate, never counted among the 539 proven**.
- **Full-decompile re-trace (this pass).** The scalar/flag role trace is now produced by
  `tools/trace_autodef.py` from the **complete** decompile in [`re/`](re/) (`all_functions.c`,
  9,518 functions) rather than a partial one. For each scalar it reads every statement that uses it
  — including the common idiom of hoisting the constant and a sensor into locals before comparing —
  and classifies the role; where the code compares it **directly against a known sensor variable**
  (`docs/variables.csv`, gp-relative accesses resolved via `gp=0xFEBFC000`) it labels the physical
  quantity and, for quantities with an established scale, the converted value. Result: **187 scalars
  HIGH (quantity proven by the code; 151 with a converted RPM / °C / kPa value), 1,150 thresholds,
  and 1,594 code-proven titles**, the rest kept honest (typed role, or address-proximity guess
  marked "INFERRED by proximity"). Confidence: HIGH = compared against a known sensor;
  MEDIUM = typed role, operand unidentified; LOW = bare operand / proximity guess.
- **Generic (no-Hayabusa-match) maps are traced from their own readers** — see `docs/generic-map-trace.csv` (137 maps: 48 air/torque IAP×RPM, ESD diagnostic, warmup, baro, gear-indexed, etc.; 15 are unreferenced data-only).
- **659 of the 791 maps** carry a **“GSX-R TRACED INPUTS”** line naming the actual X/Y variable from the code (raised from 378 by per-subsystem reader decompiles — fuel, ignition, traction control, ETV)
  (`docs/map-inputs.csv`); a 78-entry **variable dictionary** (`docs/variables.csv`) classifies each
  traced RAM input (RPM / throttle-load / gear index / signed chassis sensor); `docs/traced.json` is
  the machine-readable result the generator consumes.

The engage signal is `*(gp−0x5BD2)` = **`0xFEBF642E`** — resolved by reading `gp = 0xFEBFC000`
straight out of crt0 (`0x10C82: mov 0xFEBFC000,gp`). It's an RPM-domain value in the same sdata block
as the traced RPM axis variable `0xFEBF615E`, which closes the loop on `FUN_00064506` being the rev
limiter. Still, verify the exact cut rpm on a bench before trusting it to the digit.

## Regenerating

```
# 0. (once) full decompile -> re/decompiled.zip  (see re/README.md)
# 1. re-trace scalars/flags from the full decompile
python3 gsxr-1000/tools/trace_autodef.py all_functions.c          # -> docs/autodef-{roles.json,trace.csv}
# 2. build + enrich each read's XDF
python3 gsxr-1000/tools/make_gsxr_xdf.py M7/32990-48L00.bin M7/32990-48L00.xdf 32990-48L00 32990-48L00
python3 gsxr-1000/tools/apply_autodef.py M7/32990-48L00.xdf
# 3. rebuild the Excel catalogue
python3 gsxr-1000/tools/make_catalogue.py                          # -> docs/xdf-catalogue.xlsx
```

`make_gsxr_xdf.py` reads the Hayabusa master (`../hayabusa/stock/master/master-v9.xdf`) and reference
read (`../hayabusa/stock/5JCZSJ10/5JCZSJ10.bin`) from the sibling `hayabusa/` folder to source the map
definitions; the scalars come from `docs/scalars.json`. `trace_autodef.py` reads the decompile's
`all_functions.c` plus `docs/scalar-index.csv` and `docs/variables.csv`.

## Checksums

- **Field 1**: CRC-16/CCITT-FALSE over `0x10000–0x1FFAFB`, stored big-endian at `0x1FFAFE` — the
  same method as the Hayabusa, confirmed valid on all four reads. Re-stamp with
  `tools/fix_field1_crc.py`.
- **Field 3** (`0x1FFEF8`): not solved, not recomputed — same open question as the parent repo.

## Reference material

The Dropbox `Gsxr-1000/M7/` folder also holds the Suzuki GSX-R1000 A/R (L7-/M7-) service manual
ECU-pinout PDFs, the 2027 specification and service-data sheets, and the SDS-II model list. Those
are Suzuki's copyrighted documents and are **not** committed to this repo; keep them alongside in
Dropbox. The pinout and service data are useful for confirming sensor scalings on the MED/generic
maps.

## Next steps to raise confidence

1. **Pin the headline numeric limits (rev/speed limiter, launch hard-cut).** The safe way is a RAM
   cross-reference pass in Ghidra: find the engine-RPM RAM variable (the one indexed by every
   RPM-axis map lookup), then the function that compares it against a constant and triggers a
   fuel/ignition cut — that constant is the limiter. This resolves them from the GSX-R's own code
   instead of guessing by value. (Subsystem area tags on 320 scalars are already in place.)
2. Review `docs/map-index.csv`; sanity-check the 234 MED titles against the maps' axes and values.
3. Confirm sensor scalings (RPM, TPS/ETV angle, pressure, temperature) against the GSX-R service
   data — if any differ from the Hayabusa, update the ported equations.
4. Deepen the decompile: an RH850-accurate Ghidra processor variant (the `v850e3v5` the parent
   project used) would decode the handful of instructions base V850 misses and push scalar/xref
   coverage above the current 96%.
