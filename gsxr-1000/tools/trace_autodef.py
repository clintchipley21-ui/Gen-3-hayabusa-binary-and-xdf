#!/usr/bin/env python3
"""Re-trace every GSX-R scalar/flag through the FULL Ghidra decompile (re/decompiled.zip ->
all_functions.c) and emit docs/autodef-trace.csv + docs/autodef-roles.json.

For each calibration constant/flag (docs/scalar-index.csv) this finds every statement in the
decompiled C that uses it, classifies the use (threshold / gain / offset / divisor / bitmask /
flag-test / map-index / operand), and - where the code compares it against a RAM variable whose
meaning is known (docs/variables.csv; gp-relative accesses resolved via gp=0xFEBFC000, including the
very common Ghidra idiom of hoisting the constant and the sensor into locals first) - labels the
physical quantity (engine RPM, throttle, IAP, coolant temp, gear, ...) and, for quantities with an
established scale, the converted value. Confidence:
  HIGH  compared against a known sensor variable (quantity proven by the code)
  MED   a typed role (threshold/gain/offset/divisor/bitmask/flag-test), operand not identified
  LOW   only referenced as a bare operand / indirect index

Nothing is invented. Scales tagged "Hayabusa-derived" are carried over and UNVERIFIED on the GSX-R.

usage: python3 tools/trace_autodef.py <all_functions.c> [--out-json ...] [--out-csv ...]
"""
import os, re, sys, csv, json, argparse
from collections import defaultdict, Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DOCS = os.path.join(ROOT, 'docs')
GP_BASE = 0xFEBFC000  # tracing.md s3c

def quantity_of(role):
    r = role.lower()
    if 'rpm' in r:
        return ('engine RPM', 'rpm', lambda v: v / 2.56, 'raw/2.56')
    if 'coolant' in r or 'ect' in r:
        return ('coolant temp', 'degC', lambda v: v * 0.9375 - 30, 'raw*0.9375-30, Hayabusa-derived')
    if 'intake air temp' in r or 'iat' in r:
        return ('intake air temp', 'degC', lambda v: v * 0.9375 - 30, 'raw*0.9375-30, Hayabusa-derived')
    if 'barometric' in r or 'baro' in r:
        return ('barometric pressure', 'kPa', lambda v: (v - 7862) / 393.14, '(raw-7862)/393.14, Hayabusa-derived')
    if 'iap' in r or 'intake air pressure' in r:
        return ('IAP / load', 'kPa', lambda v: (v - 7862) / 393.14, '(raw-7862)/393.14, Hayabusa-derived')
    if 'throttle' in r or 'aps' in r or ' tp' in r or r.startswith('tp'):
        return ('throttle (TP/APS)', None, None, None)
    if 'gear' in r:
        return ('gear', None, None, None)
    if 'slip' in r or 'traction' in r:
        return ('traction-control slip', None, None, None)
    if 'wheel' in r or 'speed' in r:
        return ('wheel speed', None, None, None)
    if 'lean' in r or 'pitch' in r or 'rate' in r:
        return ('lean/pitch/rate (signed)', None, None, None)
    if 'load' in r:
        return ('load axis', None, None, None)
    return (None, None, None, None)

def load_sensor_vars():
    out = {}
    for row in csv.DictReader(open(os.path.join(DOCS, 'variables.csv'))):
        try:
            a = int(row['ram_addr'], 16)
        except (KeyError, ValueError):
            continue
        q = quantity_of(row.get('role', '') or '')
        if q[0]:
            out[a] = q
    return out

# ---- decompile -> {func_entry: body} ------------------------------------------------------------
FUNC_HDR = re.compile(r'^// ===== (\S+) @ \S+:([0-9a-fA-F]+) =====', re.M)
def parse_functions(path):
    text = open(path, encoding='utf-8', errors='replace').read()
    funcs = {}
    hdrs = list(FUNC_HDR.finditer(text))
    for i, h in enumerate(hdrs):
        start = h.end()
        end = hdrs[i + 1].start() if i + 1 < len(hdrs) else len(text)
        try:
            ent = int(h.group(2), 16)
        except ValueError:
            continue
        funcs[ent] = text[start:end]
    return funcs

TOK = r'(?:[A-Za-z_]\w*|_?DAT_00[0-9a-fA-F]{6}|_?DAT_[0-9a-fA-F]{8})'
CMP_RE = re.compile(r'(' + TOK + r')\s*(<=|>=|==|!=|<|>)\s*(' + TOK + r'|0x[0-9a-fA-F]+|\d+)')
ASSIGN_CAL = re.compile(r'\b([A-Za-z_]\w*)\s*=\s*_?DAT_00([0-9a-fA-F]{6})\s*;')
ASSIGN_SENS = re.compile(r'\b([A-Za-z_]\w*)\s*=\s*_?DAT_([0-9a-fA-F]{8})\s*;')
ASSIGN_GP = re.compile(r'\b([A-Za-z_]\w*)\s*=\s*\*\([^)]*\)\((?:unaff_)?gp \+ -0x([0-9a-fA-F]+)\)')
DAT6 = re.compile(r'_?DAT_00([0-9a-fA-F]{6})')
DAT8 = re.compile(r'_?DAT_([0-9a-fA-F]{8})')
GP_INLINE = re.compile(r'(?:unaff_)?gp \+ -0x([0-9a-fA-F]+)')

def resolve_token(t, local2cal, local2sens, scalarset, sensors):
    """-> ('cal',addr) | ('sensor',(qtuple)) | ('other',None)"""
    m = DAT6.fullmatch(t)
    if m:
        a = int(m.group(1), 16)
        if a in scalarset:
            return ('cal', a)
        return ('other', None)
    m = DAT8.fullmatch(t)
    if m:
        a = int(m.group(1), 16)
        if a in sensors:
            return ('sensor', sensors[a])
        return ('other', None)
    if t in local2cal and local2cal[t] in scalarset:
        return ('cal', local2cal[t])
    if t in local2sens:
        return ('sensor', local2sens[t])
    return ('other', None)

def line_role(line, addr):
    """Line-local role for arithmetic/bitmask/index (non-comparison)."""
    tok = '%06x' % addr
    mt = re.search(r'_?DAT_00' + tok, line)
    if not mt:
        return None
    i, j = mt.start(), mt.end()
    before, after = line[max(0, i - 20):i], line[j:j + 20]
    if '&DAT_00' + tok in line or ('&' + mt.group(0)) in line or '[' in after or ']' in after:
        return ('map', 'LOW')
    if re.search(r'&\s*$', before) or re.search(r'^\s*&', after) or ('& 0x' in after) or ('& 1' in after):
        if re.search(r'0x80|0x40|0x20|0x10|0x08|0x04|0x02|0x01|& 1\b', line):
            return ('flag-test', 'MED')
        return ('bitmask', 'MED')
    if re.search(r'\*\s*$', before) or (re.search(r'^\s*\*', after) and not re.search(r'^\s*\*\(', after)):
        return ('gain', 'MED')
    if re.search(r'/\s*$', before) or re.search(r'^\s*/', after):
        return ('divisor', 'MED')
    if re.search(r'[+\-]\s*$', before) or re.search(r'^\s*[+\-]', after):
        return ('offset', 'MED')
    return ('operand', 'LOW')

ROLE_RANK = {'unref': -1, 'operand': 0, 'map': 1, 'bitmask': 2, 'flag-test': 2, 'offset': 3,
             'divisor': 3, 'gain': 4, 'threshold': 5}
CONF_RANK = {'LOW': 0, 'MED': 1, 'HIGH': 2}
def better(a, b):
    if b is None:
        return True
    return (ROLE_RANK.get(a[0], 0), CONF_RANK[a[1]]) > (ROLE_RANK.get(b[0], 0), CONF_RANK[b[1]])

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('all_functions')
    ap.add_argument('--out-json', default=os.path.join(DOCS, 'autodef-roles.json'))
    ap.add_argument('--out-csv', default=os.path.join(DOCS, 'autodef-trace.csv'))
    args = ap.parse_args()

    sensors = load_sensor_vars()
    # old role trace (proximity-based inferred titles) - preserved for items the code-trace can
    # only call operand/unref, so prior subsystem-by-proximity work is not lost. Read BEFORE we
    # overwrite the file.
    old_roles = {}
    if os.path.exists(args.out_json):
        try:
            old_roles = json.load(open(args.out_json))
        except Exception:
            old_roles = {}
    scalars = {}
    for row in csv.DictReader(open(os.path.join(DOCS, 'scalar-index.csv'))):
        try:
            scalars[int(row['addr'], 16)] = row
        except (KeyError, ValueError):
            pass
    scalarset = set(scalars)
    funcs = parse_functions(args.all_functions)

    # best[addr] = (role, conf, qtuple, codeline, func_entry)
    best = {}
    def consider(addr, role, conf, q, line, fe):
        cur = best.get(addr)
        cand = (role, conf)
        if cur is None or better(cand, (cur[0], cur[1])):
            best[addr] = (role, conf, q, line.strip()[:200], fe)

    for fe, body in funcs.items():
        if 'DAT_00' not in body:
            continue
        local2cal, local2sens = {}, {}
        for m in ASSIGN_CAL.finditer(body):
            local2cal[m.group(1)] = int(m.group(2), 16)
        for m in ASSIGN_SENS.finditer(body):
            a = int(m.group(2), 16)
            if a in sensors:
                local2sens[m.group(1)] = sensors[a]
        for m in ASSIGN_GP.finditer(body):
            a = (GP_BASE - int(m.group(2), 16)) & 0xFFFFFFFF
            if a in sensors:
                local2sens[m.group(1)] = sensors[a]
        # which cal scalars does this function touch?
        touched = set(int(x, 16) for x in DAT6.findall(body)) & scalarset
        touched |= set(v for v in local2cal.values() if v in scalarset)
        if not touched:
            continue
        # 1) comparisons (dataflow-aware) -> thresholds
        for line in body.splitlines():
            if '<' not in line and '>' not in line and '==' not in line and '!=' not in line:
                continue
            for mm in CMP_RE.finditer(line):
                L, op, R = mm.group(1), mm.group(2), mm.group(3)
                lr = resolve_token(L, local2cal, local2sens, scalarset, sensors)
                rr = resolve_token(R, local2cal, local2sens, scalarset, sensors)
                cal = sensor = None
                if lr[0] == 'cal':
                    cal = lr[1]
                elif rr[0] == 'cal':
                    cal = rr[1]
                if lr[0] == 'sensor':
                    sensor = lr[1]
                elif rr[0] == 'sensor':
                    sensor = rr[1]
                if cal is None:
                    continue
                # also catch inline gp sensor / direct sensor on the opposite side of the line
                if sensor is None:
                    for gm in GP_INLINE.finditer(line):
                        a = (GP_BASE - int(gm.group(1), 16)) & 0xFFFFFFFF
                        if a in sensors:
                            sensor = sensors[a]; break
                if sensor is None:
                    for dm in DAT8.finditer(line):
                        a = int(dm.group(1), 16)
                        if a in sensors:
                            sensor = sensors[a]; break
                consider(cal, 'threshold', 'HIGH' if sensor else 'MED', sensor, line, fe)
        # 2) line-local arithmetic/bitmask/index for each touched scalar
        for a in touched:
            tok = '%06x' % a
            for line in body.splitlines():
                if ('DAT_00' + tok) not in line:
                    continue
                r = line_role(line, a)
                if r:
                    consider(a, r[0], r[1], None, line, fe)

    # ---- emit ----
    roles, trace_rows = {}, []
    ROLE_NAME = {'gain': 'Gain/Factor', 'offset': 'Offset', 'divisor': 'Divisor',
                 'bitmask': 'Bit mask', 'flag-test': 'Flag (tested)', 'map': 'Table/array base'}
    for a, row in sorted(scalars.items()):
        sub = (row.get('subsystem') or '').strip() or None
        b = best.get(a)
        if b is None:
            role, conf, q, line, fe = 'unref', 'LOW', None, '', (row.get('top_func') or '').replace('0x', '') or None
        else:
            role, conf, q, line, fe = b
            fe = ('%06x' % fe) if isinstance(fe, int) else fe
        qty = unit = scalenote = None; conv_val = None
        if q:
            qty, unit, conv, scalenote = q
            if conv is not None:
                try:
                    conv_val = conv(float(row.get('value') or 0))
                except Exception:
                    conv_val = None
        title_src = None
        if qty and role == 'threshold':
            it = '%s%s threshold @0x%06X' % ((sub + ' :: ') if sub else '', qty, a); title_src = 'code'
        elif role == 'threshold':
            it = '%sThreshold @0x%06X' % ((sub + ' :: ') if sub else '', a); title_src = 'code'
        elif role in ROLE_NAME:
            it = '%s%s @0x%06X' % ((sub + ' :: ') if sub else '', ROLE_NAME[role], a); title_src = 'code'
        else:
            # operand / unref: keep the old proximity-based inferred title if one exists
            it = None
            old = old_roles.get('0x%06X' % a)
            if old and old.get('inferred_title'):
                it = old['inferred_title']; title_src = 'proximity'
                if not sub and old.get('sub'):
                    sub = old['sub']
        roles['0x%06X' % a] = {'type': 'CONSTANT', 'role': role, 'conf': conf, 'sub': sub, 'func': fe,
                               'quantity': qty, 'unit': unit, 'scalenote': scalenote,
                               'conv_value': round(conv_val, 2) if conv_val is not None else None,
                               'inferred_title': it, 'title_src': title_src}
        trace_rows.append({'address': '0x%06X' % a, 'type': 'CONSTANT', 'subsystem': sub or '',
                           'role': role, 'quantity': qty or '', 'unit': unit or '',
                           'value_conv': ('%.2f' % conv_val) if conv_val is not None else '',
                           'reader_fn': fe or '', 'confidence': conf, 'code': line})

    json.dump(roles, open(args.out_json, 'w'), indent=0)
    with open(args.out_csv, 'w', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=['address', 'type', 'subsystem', 'role', 'quantity', 'unit',
                                           'value_conv', 'reader_fn', 'confidence', 'code'])
        w.writeheader(); w.writerows(trace_rows)
    print('scalars traced:', len(roles))
    print('  conf:', dict(Counter(v['conf'] for v in roles.values())))
    print('  role:', dict(Counter(v['role'] for v in roles.values())))
    print('  quantity resolved:', sum(1 for v in roles.values() if v['quantity']))
    print('  value converted:', sum(1 for v in roles.values() if v['conv_value'] is not None))

if __name__ == '__main__':
    main()
