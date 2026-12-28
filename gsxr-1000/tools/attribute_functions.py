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

Outputs:
  docs/function-registry.csv    - one row per calibration-referencing function:
                                  address,name,subsystem,basis,confidence,reads,example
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
    zf = zipfile.ZipFile(os.path.join(BASE, 're', 'decompiled.zip'))
    txt = zf.read('all_functions.c').decode('utf-8', 'replace')
    ent = set()
    for m in re.finditer(r'^// =====.*@\s*\w+:([0-9a-fA-F]+)\s*=====', txt, re.M):
        ent.add(int(m.group(1), 16))
    return ent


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
    for cal, fn in load_cal_xrefs():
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
        if not subsystem:
            basis = 'reads-only-unverified-scalars' if a in cx_any else 'referenced; role unresolved'
            conf = ''
        tally[basis or 'unidentified'] += 1
        rows.append({'address': '0x%06X' % a, 'name': name, 'subsystem': subsystem,
                     'basis': basis, 'confidence': conf, 'reads': reads,
                     'example': adt_code.get(a, '')})

    with open(os.path.join(BASE, 'docs', 'function-registry.csv'), 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['address', 'name', 'subsystem', 'basis', 'confidence', 'reads', 'example'])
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


if __name__ == '__main__':
    main()
