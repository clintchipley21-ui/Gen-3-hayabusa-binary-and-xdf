#!/usr/bin/env python3
"""Attribute every calibration-referencing GSX-R function to a subsystem, from code-proven evidence only.

Merges, in priority order:
  1. docs/function-names.csv      - hand-verified precise names (HIGH/MEDIUM/LOW)
  2. docs/tracing.md              - functions named with a role in the evidence trail
  3. docs/trace-*.c               - functions hand-decompiled into a per-subsystem trace file
  4. docs/function-index.csv      - subsystem column (where the earlier trace resolved one)
  5. docs/autodef-trace.csv       - reader_fn -> subsystem of the items it reads (+ role mix, code)
  6. docs/map-index.csv / docs/generic-map-trace.csv - map reader functions -> map subsystem
  7. M7/32990-48L00.xdf category  - majority category of the calibration items a function references
                                    (via re/ cal_xrefs.tsv), ignoring the "ZZ ... unverified" catch-all bins

A function is given a SUBSYSTEM only where one of these proves it. Functions that touch only the
auto-discovered "unverified scalar" bins get NO fabricated subsystem - they are characterised by their
role mix and a representative code line instead (basis = reads-only-unverified-scalars).

For the characterised-only functions a SEPARATE best-effort "probable" subsystem is then guessed
from two signals that do not depend on the unverified bins - the calibration address region a
function reads (the map layout is banked by subsystem) and the call graph (non-Core subsystems of
its callees/callers). It is labelled `probable` (>=2 signals agree) or `possible` (a lone lopsided
cal-region vote); the tool measures its own precision by leave-one-out over the proven set and
prints it (~92%% / ~90%%). These never enter the `subsystem` column or the proven count.

Outputs:
  docs/function-registry.csv    - one row per calibration-referencing function:
                                  address,name,subsystem,basis,confidence,reads,example,
                                  probable_subsystem,probable_confidence,probable_basis
  docs/function-attribution.csv - full detail (all subsystem votes) for auditing

Usage: python3 tools/attribute_functions.py [path/to/cal_xrefs.tsv]
       (cal_xrefs.tsv also lives inside re/decompiled.zip)
"""
import os, sys, csv, re, glob, bisect, zipfile, io
import xml.etree.ElementTree as ET
from collections import defaultdict, Counter

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XDF = os.path.join(BASE, 'M7', '32990-48L00.xdf')


def h(x):
    try:
        return int(str(x).strip().lower().replace('fun_', '').replace('0x', ''), 16)
    except (ValueError, AttributeError):
        return None


def load_entries():
    """Real function entry addresses, parsed from the decompile delimiters in re/decompiled.zip."""
    return set(load_bodies())


_BODIES = None
def load_bodies():
    """{entry_addr: decompiled body} for every function in re/decompiled.zip (cached)."""
    global _BODIES
    if _BODIES is not None:
        return _BODIES
    zf = zipfile.ZipFile(os.path.join(BASE, 're', 'decompiled.zip'))
    txt = zf.read('all_functions.c').decode('utf-8', 'replace')
    parts = re.split(r'(^// =====.*@\s*\w+:[0-9a-fA-F]+\s*=====$)', txt, flags=re.M)
    bodies = {}
    for i in range(1, len(parts), 2):
        m = re.search(r'@\s*\w+:([0-9a-fA-F]+)', parts[i])
        if m:
            bodies[int(m.group(1), 16)] = parts[i + 1]
    _BODIES = bodies
    return bodies


def build_callgraph(bodies):
    """callees[a] = functions a calls; callers[a] = functions that call a (entries only)."""
    entries = set(bodies)
    callees, callers = defaultdict(set), defaultdict(set)
    for a, body in bodies.items():
        for m in re.finditer(r'FUN_00([0-9a-fA-F]{6})\b', body):
            c = int(m.group(1), 16)
            if c in entries and c != a:
                callees[a].add(c); callers[c].add(a)
    return callees, callers


_STUB_RE = re.compile(r'halt_baddata|Bad instruction|Truncating control flow')
def is_stub(body):
    """Ghidra could not decode the function (bad/truncated instruction) - not real logic."""
    return bool(_STUB_RE.search(body or ''))


def repr_line(body):
    """A representative statement for a function with no autodef example: prefer a RAM write, then a
    calibration/global read, then the first real statement. Gives every characterised function a
    concrete 'what it does' hint even when no subsystem is proven."""
    if not body:
        return ''
    stmts = []
    for ln in body.splitlines():
        s = ln.strip()
        if (not s or s in '{}' or s.startswith(('//', '/*', '*', 'void ', 'int ', 'uint ', 'byte ',
                'char ', 'short ', 'bool ', 'undefined', 'ushort ', 'long ', 'float ', 'double ',
                'return;', 'return ', 'do {', '} while', 'else {', 'if (', 'for (', 'while ('))):
            continue
        stmts.append(s)
    def pick(pred):
        for s in stmts:
            if pred(s):
                return s
        return None
    cand = (pick(lambda s: re.match(r'_?DAT_fef[0-9a-f]+\s*=', s))            # RAM write
            or pick(lambda s: re.search(r'\(unaff_gp \+ -0x[0-9a-f]+\)\s*=', s))  # gp-RAM write
            or pick(lambda s: 'DAT_00' in s and '=' in s)                    # uses a calibration operand
            or (stmts[0] if stmts else None))
    return (cand or '')[:90]


def probable_pass(rows, calx):
    """Best-effort *probable* subsystem for the characterised-only functions, from structural
    evidence that is independent of the unverified-scalar bins:
      (A) calibration address region - the map layout is banked by subsystem, so the 0x100-page
          of the cal items a function reads votes for the subsystem that owns that page;
      (B) call graph - the non-Core subsystems of the functions it calls (callees) and that call
          it (callers).
    A function is labelled PROBABLE when >=2 of {region, callees, callers} agree, else POSSIBLE
    when a single signal fires. Precision is measured by leave-one-out over the proven-subsystem
    functions and printed, so the label carries its own honest error rate. These never touch the
    `subsystem` column or the proven count - they live in `probable_subsystem` only."""
    bodies = load_bodies()
    callees, callers = build_callgraph(bodies)
    fx = defaultdict(list)
    for cal, fn in calx:
        fx[fn].append(cal)
    sub = {h(r['address']): r['subsystem'] for r in rows if r['subsystem']}
    SHIFT = 8
    pagesub = defaultdict(Counter)
    for fn, s in sub.items():
        for c in fx.get(fn, []):
            pagesub[c >> SHIFT][s] += 1

    def signals(fn, loo=False):
        reg = Counter()
        for c in fx.get(fn, []):
            reg.update(pagesub[c >> SHIFT])
        if loo and fn in sub:                      # leave-one-out: remove own contribution
            for c in fx.get(fn, []):
                reg[sub[fn]] -= 1
        reg = Counter({k: v for k, v in reg.items() if v > 0})
        regtop = reg.most_common(1)[0][0] if reg else None
        regmargin = reg.most_common(1)[0][1] / sum(reg.values()) if reg else 0.0
        ce = Counter(sub[n] for n in callees.get(fn, ()) if n in sub and n != fn and sub[n] != 'Core')
        cr = Counter(sub[n] for n in callers.get(fn, ()) if n in sub and n != fn and sub[n] != 'Core')
        cetop = ce.most_common(1)[0][0] if ce else None
        crtop = cr.most_common(1)[0][0] if cr else None
        return regtop, regmargin, cetop, crtop, len(fx.get(fn, []))

    def decide(regtop, regmargin, cetop, crtop, nreads):
        # PROBABLE: >=2 of {cal-region, callees, callers} name the same subsystem (~92% precise)
        cand = [x for x in (regtop, cetop, crtop) if x]
        if cand:
            top, n = Counter(cand).most_common(1)[0]
            if n >= 2:
                return top, 'probable', 'region+callgraph agree'
        # POSSIBLE: a lopsided cal-region vote on its own (~82% precise). Lone call-graph votes are
        # too noisy (~36%) to use, so they are not emitted.
        if regtop and nreads >= 2 and regmargin >= 0.7:
            return regtop, 'possible', 'cal-region majority'
        return None, '', ''

    # measured precision (leave-one-out on the proven set)
    pc = {'probable': [0, 0], 'possible': [0, 0]}
    for fn, s in sub.items():
        p, tier, _ = decide(*signals(fn, loo=True))
        if tier:
            pc[tier][1] += 1
            if p == s:
                pc[tier][0] += 1
    prec = {t: (100.0 * c / n if n else 0.0) for t, (c, n) in pc.items()}

    counts = Counter()
    for r in rows:
        if r['subsystem']:
            continue
        p, tier, why = decide(*signals(h(r['address'])))
        if p:
            r['probable_subsystem'] = p
            r['probable_confidence'] = tier
            r['probable_basis'] = why
            counts[tier] += 1
    return prec, counts


def load_cal_xrefs():
    """Return list of (cal_addr, func_addr). Prefer an explicit path, else re/decompiled.zip."""
    if len(sys.argv) > 1 and os.path.exists(sys.argv[1]):
        lines = open(sys.argv[1])
    else:
        zf = zipfile.ZipFile(os.path.join(BASE, 're', 'decompiled.zip'))
        lines = io.StringIO(zf.read('cal_xrefs.tsv').decode('utf-8', 'replace'))
    out = []
    for ln in lines:
        p = ln.rstrip('\n').split('\t')
        if len(p) < 5:
            continue
        cal, fn = h(p[1]), h(p[4])
        if cal is not None and fn is not None:
            out.append((cal, fn))
    return out


# ---- XDF category intervals (the subsystem taxonomy) --------------------------------------------
def b2by(b):
    try:
        return max(1, int(b) // 8)
    except (TypeError, ValueError):
        return 1

def build_intervals():
    root = ET.parse(XDF).getroot()
    cat = {}
    for c in root.iter('CATEGORY'):
        try:
            cat[int(c.get('index'), 16)] = c.get('name')
        except (TypeError, ValueError):
            pass
    def item_cat(el):
        cm = el.find('CATEGORYMEM')
        if cm is None:
            return None
        try:
            return cat.get(int(cm.get('category')) - 1)
        except (TypeError, ValueError):
            return None
    iv = []
    def add(a, n, c):
        if a is not None and c:
            iv.append((a, a + max(1, n), c))
    for t in root.iter('XDFTABLE'):
        c = item_cat(t)
        for ax in t.findall('XDFAXIS'):
            ed = ax.find('EMBEDDEDDATA')
            if ed is None or not ed.get('mmedaddress'):
                continue
            cols = int(ed.get('mmedcolcount') or 1); rows = int(ed.get('mmedrowcount') or 1)
            add(int(ed.get('mmedaddress'), 16), cols * rows * b2by(ed.get('mmedelementsizebits')), c)
    for con in root.iter('XDFCONSTANT'):
        c = item_cat(con); ed = con.find('EMBEDDEDDATA')
        if ed is not None and ed.get('mmedaddress'):
            add(int(ed.get('mmedaddress'), 16), b2by(ed.get('mmedelementsizebits')), c)
    for fl in root.iter('XDFFLAG'):
        c = item_cat(fl); ed = fl.find('EMBEDDEDDATA')
        if ed is not None and ed.get('mmedaddress'):
            add(int(ed.get('mmedaddress'), 16), b2by(ed.get('mmedelementsizebits')), c)
    iv.sort()
    return iv

CANON = {
    'throttle by wire': 'Throttle By Wire', 'throttle/etv': 'Throttle By Wire',
    'other etv maps': 'Throttle By Wire', 'etv': 'Throttle By Wire', 'etv monitor': 'Throttle By Wire',
    'idle': 'Idle Control', 'idle control': 'Idle Control',
    'cruise': 'Cruise Control', 'cruise control': 'Cruise Control',
    'steering damper': 'Steering Damper', 'steering damper (esd)': 'Steering Damper',
    'sensor scaling': 'Sensor Scaling', 'sensor scaling (map/baro)': 'Sensor Scaling', 'sensor': 'Sensor Scaling',
    'ho2 / closed loop': 'HO2 / Closed Loop', 'ho2 monitor': 'HO2 / Closed Loop',
    'limiters': 'Limiters', 'accel enrichment': 'Fuel', 'cranking fuel': 'Fuel',
    'afterstart enrichment': 'Fuel', 'meter fuel consumption': 'Meter / Dash',
    'rider aids - traction control': 'Traction Control',
    'o2/closed-loop': 'HO2 / Closed Loop', 'ho2 feedback': 'HO2 / Closed Loop',
    'exhaust control valve (excv) - valve control': 'Exhaust Control Valve (EXCV)',
    'exhaust control valve (excv) - dtc control': 'Exhaust Control Valve (EXCV)',
    'injection timing': 'Fuel',
}

def norm_sub(c):
    """Normalise a category to a clean subsystem; None for the 'ZZ ... unverified' catch-all bins."""
    if not c or c.startswith('ZZ'):
        return None
    c = re.sub(r'^Scalars - ', '', c)
    c = re.sub(r'\s*\(decoded\)$', '', c)
    c = re.sub(r'\s*\(part \d+\)$', '', c)
    c = c.split('::')[0].split('|')[0].strip()   # drop map-title tail
    return CANON.get(c.lower(), c)


SUBMAP = {'fuel': 'Fuel', 'ignition': 'Ignition', 'etv': 'Throttle By Wire', 'pwr': 'Throttle By Wire',
          'ho2': 'HO2 / Closed Loop', 'tc': 'Traction Control', 'tc-controller': 'Traction Control',
          'launch': 'Launch Control', 'upshift': 'Quickshifter', 'engine-brake-blip': 'Engine Brake',
          'misc': 'Misc (traced)'}


def main():
    iv = build_intervals()
    starts = [s for s, _, _ in iv]
    def cat_of(a):
        i = bisect.bisect_right(starts, a) - 1
        for j in range(i, max(-1, i - 8), -1):
            if j < 0:
                break
            s, e, c = iv[j]
            if s <= a < e:
                return c
        return None

    # 1. curated names
    curated = {}
    for r in csv.DictReader(open(os.path.join(BASE, 'docs', 'function-names.csv'))):
        a = h(r['address'])
        if a is not None:
            curated[a] = (r['name'].strip(), r.get('subsystem', '').strip(), r.get('confidence', '').strip())

    # 3. trace-*.c membership
    trace_sub = {}
    for f in glob.glob(os.path.join(BASE, 'docs', 'trace-*.c')):
        key = os.path.basename(f)[6:-2]
        sub = SUBMAP.get(key, key)
        for m in re.finditer(r'FUN_([0-9a-fA-F]{4,8})', open(f).read()):
            a = h(m.group(1))
            if a is not None:
                trace_sub.setdefault(a, sub)

    # 4. function-index subsystem + registry membership
    idx_sub, registry = {}, []
    for r in csv.DictReader(open(os.path.join(BASE, 'docs', 'function-index.csv'))):
        a = h(r['address'])
        if a is None:
            continue
        registry.append(a)
        if (r.get('subsystem') or '').strip():
            idx_sub[a] = norm_sub(r['subsystem'].strip()) or r['subsystem'].strip()

    # 5. autodef-trace reader_fn -> subsystem votes + role mix + example code
    adt_sub = defaultdict(Counter)
    adt_role = defaultdict(Counter)
    adt_n = Counter()
    adt_code = {}
    for r in csv.DictReader(open(os.path.join(BASE, 'docs', 'autodef-trace.csv'))):
        a = h(r['reader_fn'])
        if a is None:
            continue
        adt_n[a] += 1
        s = norm_sub((r.get('subsystem') or '').strip())
        if s:
            adt_sub[a][s] += 1
        if (r.get('role') or '').strip():
            adt_role[a][r['role'].strip()] += 1
        if a not in adt_code and (r.get('code') or '').strip():
            adt_code[a] = r['code'].strip()[:80]

    # 6. map readers
    map_sub = defaultdict(Counter)
    for r in csv.DictReader(open(os.path.join(BASE, 'docs', 'map-index.csv'))):
        title = r.get('title', '') or ''
        sub = norm_sub(title.split('::')[0].strip() if '::' in title else title.strip())
        for m in re.finditer(r'FUN_([0-9a-fA-F]{4,8})', r.get('inputs_decompile', '') or ''):
            a = h(m.group(1))
            if a is not None and sub:
                map_sub[a][sub] += 1
    gmp = os.path.join(BASE, 'docs', 'generic-map-trace.csv')
    if os.path.exists(gmp):
        for r in csv.DictReader(open(gmp)):
            sub = norm_sub((r.get('subsystem') or '').strip())
            for m in re.finditer(r'FUN_([0-9a-fA-F]{4,8})|\b([0-9a-fA-F]{5,6})\b', r.get('reader_fns', '') or ''):
                a = h(m.group(1) or m.group(2))
                if a is not None and sub:
                    map_sub[a][sub] += 1

    # 7. XDF-category vote via cal_xrefs
    cx_mean = defaultdict(Counter)
    cx_any = Counter()
    calx = load_cal_xrefs()
    for cal, fn in calx:
        c = cat_of(cal)
        if not c:
            continue
        cx_any[fn] += 1
        s = norm_sub(c)
        if s:
            cx_mean[fn][s] += 1

    # ---- merge, priority order ----------------------------------------------------------------
    universe = set(registry) | set(curated) | set(trace_sub) | set(idx_sub) \
        | set(adt_sub) | set(map_sub) | set(cx_mean) | set(cx_any)
    # keep only real function entry points (drops stray numeric tokens from source CSVs)
    entries = load_entries()
    universe &= entries

    def best_vote(*counters):
        tot = Counter()
        for c in counters:
            tot.update(c)
        return tot.most_common(1)[0][0] if tot else None

    bodies = load_bodies()
    rows = []
    tally = Counter()
    for a in sorted(universe):
        name = subsystem = basis = conf = ''
        if a in curated:
            name, subsystem, conf = curated[a]
            subsystem = CANON.get(subsystem.lower(), subsystem)
            basis = 'curated'
        elif a in trace_sub:
            subsystem = trace_sub[a]; basis = 'hand-traced (trace-*.c)'; conf = 'MEDIUM'
        elif a in idx_sub and idx_sub[a]:
            subsystem = idx_sub[a]; basis = 'function-index subsystem'; conf = 'MEDIUM'
        else:
            v = best_vote(map_sub.get(a, Counter()), adt_sub.get(a, Counter()), cx_mean.get(a, Counter()))
            if v:
                subsystem = v; basis = 'attributed by items read'; conf = 'LOW'
        # role mix / example for the reads column
        rc = adt_role.get(a)
        reads = ''
        if rc:
            reads = '%d items: %s' % (adt_n[a], ', '.join('%d %s' % (n, r) for r, n in rc.most_common(4)))
        elif a in cx_any:
            reads = '%d calibration refs' % cx_any[a]
        body = bodies.get(a, '')
        if not subsystem:
            if is_stub(body):
                basis = 'decode-failed stub (Ghidra could not decode)'
            else:
                basis = 'reads-only-unverified-scalars' if a in cx_any else 'referenced; role unresolved'
            conf = ''
        # example code line: autodef's if present, else a representative statement from the body
        example = adt_code.get(a, '') or ('bad/truncated instruction' if is_stub(body) else repr_line(body))
        tally[basis or 'unidentified'] += 1
        rows.append({'address': '0x%06X' % a, 'name': name, 'subsystem': subsystem,
                     'basis': basis, 'confidence': conf, 'reads': reads,
                     'example': example,
                     'probable_subsystem': '', 'probable_confidence': '', 'probable_basis': ''})

    # best-effort probable subsystem for the characterised-only functions (separate columns)
    prec, pcounts = probable_pass(rows, calx)

    with open(os.path.join(BASE, 'docs', 'function-registry.csv'), 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['address', 'name', 'subsystem', 'basis', 'confidence',
                                          'reads', 'example',
                                          'probable_subsystem', 'probable_confidence', 'probable_basis'])
        w.writeheader()
        w.writerows(rows)

    # audit detail
    with open(os.path.join(BASE, 'docs', 'function-attribution.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['address', 'curated', 'trace_c', 'func_index', 'map_votes', 'autodef_votes', 'xref_votes'])
        for a in sorted(universe):
            w.writerow(['0x%06X' % a,
                        curated.get(a, ('', '', ''))[0],
                        trace_sub.get(a, ''), idx_sub.get(a, ''),
                        dict(map_sub.get(a, {})), dict(adt_sub.get(a, {})), dict(cx_mean.get(a, {}))])

    named = sum(1 for r in rows if r['name'])
    withsub = sum(1 for r in rows if r['subsystem'])
    print('functions (calibration-referencing): %d' % len(rows))
    print('  precise name (curated)      : %d' % named)
    print('  with a proven subsystem     : %d' % withsub)
    print('  characterised, no subsystem : %d' % (len(rows) - withsub))
    print('--- basis breakdown ---')
    for k, v in tally.most_common():
        print('  %5d  %s' % (v, k))
    print('--- probable subsystem (characterised functions; separate columns, NOT proven) ---')
    print('  probable (>=2 signals agree) : %d   [leave-one-out precision %.0f%%]'
          % (pcounts.get('probable', 0), prec.get('probable', 0)))
    print('  possible (single signal)     : %d   [leave-one-out precision %.0f%%]'
          % (pcounts.get('possible', 0), prec.get('possible', 0)))
    print('  no structural signal         : %d'
          % (len(rows) - withsub - sum(pcounts.values())))


if __name__ == '__main__':
    main()
