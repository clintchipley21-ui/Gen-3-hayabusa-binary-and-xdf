#!/usr/bin/env python3
"""Build an Excel "XDF development road map" for the GSX-R1000 M7 ECU: every function, map, scalar
and flag, what it does, and - the point of this file - its LOCATION in the binary and its SIZE, so
someone can define their own XDF from scratch.

Sheets: Overview | Functions | Maps & Curves | Scalars | Flags
Sources: the enriched XDF (M7/32990-48L00.xdf), docs/function-index.csv, and a func-sizes TSV from
the Ghidra project (tools/DumpFuncSizes.py). Addresses are for 32990-48L00; the code region and
map/scalar layout are byte-identical across all four reads.

usage: python3 tools/make_roadmap.py <func_sizes.tsv>
"""
import os, re, sys, csv
import xml.etree.ElementTree as ET
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # gsxr-1000/
XDF = os.path.join(BASE, 'M7', '32990-48L00.xdf')
FUNIDX = os.path.join(BASE, 'docs', 'function-index.csv')
FNAMES = os.path.join(BASE, 'docs', 'function-names.csv')
OUT = os.path.join(BASE, 'docs', 'xdf-roadmap.xlsx')

# hand-verified function names: addr(int) -> (name, subsystem, confidence, evidence)
FN = {}
if os.path.exists(FNAMES):
    for _r in csv.DictReader(open(FNAMES)):
        try:
            FN[int(_r['address'], 16)] = (_r['name'].strip(), _r.get('subsystem', '').strip(),
                                          _r.get('confidence', '').strip(), _r.get('evidence', '').strip())
        except (KeyError, ValueError):
            pass
# subsystem attribution for every calibration-referencing function (docs/function-registry.csv)
REG = {}
_regp = os.path.join(BASE, 'docs', 'function-registry.csv')
if os.path.exists(_regp):
    for _r in csv.DictReader(open(_regp)):
        try:
            REG[int(_r['address'], 16)] = {'subsystem': (_r.get('subsystem') or '').strip(),
                                           'basis': (_r.get('basis') or '').strip(),
                                           'conf': (_r.get('confidence') or '').strip(),
                                           'reads': (_r.get('reads') or '').strip(),
                                           'probable': (_r.get('probable_subsystem') or '').strip(),
                                           'probable_conf': (_r.get('probable_confidence') or '').strip()}
        except (KeyError, ValueError):
            pass

def subsystem_cell(cur, reg, row):
    """Proven subsystem if known; else the best-effort probable one, clearly flagged."""
    if cur and len(cur) > 1 and cur[1]:
        return cur[1]
    proven = reg.get('subsystem') or (row.get('subsystem') or '').strip() if row else reg.get('subsystem')
    if proven:
        return proven
    if reg.get('probable'):
        return '%s (%s)' % (reg['probable'], reg.get('probable_conf') or 'probable')
    return ''

def fn_name(addr_str):
    """'0x064506' -> 'rev limiter ...' appended, else unchanged."""
    if not addr_str:
        return addr_str
    try:
        t = FN.get(int(addr_str, 16))
    except ValueError:
        t = None
    return '%s (%s)' % (addr_str, t[0]) if t else addr_str

def clean(s):
    return re.sub(r'\s+', ' ', (s or '')).strip()

def conf_of(title, desc):
    if 'AUTO-DISCOVERED' in desc or 'Unknown Map' in title or 'Unknown Curve' in title:
        return 'GENERIC'
    m = re.search(r'\b(HIGH|MEDIUM|MED|LOW|GENERIC)\b', desc)
    if m:
        return 'MEDIUM' if m.group(1) == 'MED' else m.group(1)
    if '[UNCONFIRMED]' in title:
        return 'MEDIUM'
    if 'INFERRED by proximity' in desc:
        return 'LOW'
    return ''

# ---------- parse XDF ----------
tree = ET.parse(XDF)
root = tree.getroot()
DEF = root.find('.//DEFAULTS')
DEF_BITS = int(DEF.get('datasizeinbits')) if DEF is not None and DEF.get('datasizeinbits') else 8

cat = {}
for c in root.iter('CATEGORY'):
    try:
        cat[int(c.get('index'), 16)] = c.get('name')
    except (TypeError, ValueError):
        pass
def home_folder(el):
    for cm in el.findall('CATEGORYMEM'):
        try:
            nm = cat.get(int(cm.get('category')) - 1)
        except (TypeError, ValueError):
            nm = None
        if nm:
            return nm
    return ''

def ed_fields(ed):
    if ed is None:
        return None
    addr = ed.get('mmedaddress')
    bits = ed.get('mmedelementsizebits')
    bits = int(bits) if bits else DEF_BITS
    cols = ed.get('mmedcolcount'); rows = ed.get('mmedrowcount')
    flags = ed.get('mmedtypeflags')
    signed = bool(int(flags, 16) & 1) if flags else False
    return {'addr': addr, 'bits': bits, 'cols': int(cols) if cols else None,
            'rows': int(rows) if rows else None, 'signed': signed}

def axis(el, which):
    for ax in el.findall('XDFAXIS'):
        if ax.get('id') == which:
            ed = ed_fields(ax.find('EMBEDDEDDATA'))
            units = ax.findtext('units') or ''
            idxc = ax.findtext('indexcount')
            mathel = ax.find('MATH')
            eq = mathel.get('equation') if mathel is not None else ''
            return ed, clean(units), (int(idxc) if idxc else None), eq
    return None, '', None, ''

maps, scalars, flags = [], [], []
for el in root:
    if el.tag == 'XDFTABLE':
        title = clean(el.findtext('title')); desc = clean(el.findtext('description'))
        zed, zunits, zc, zeq = axis(el, 'z')
        xed, xunits, xc, _ = axis(el, 'x')
        yed, yunits, yc, _ = axis(el, 'y')
        cols = (zed and zed['cols']) or xc or 1
        rows = (zed and zed['rows']) or 1
        zbits = zed['bits'] if zed else DEF_BITS
        data_addr = zed['addr'] if zed else ''
        data_bytes = (cols or 1) * (rows or 1) * (zbits // 8)
        xsize = (xc * (xed['bits'] // 8)) if (xed and xc) else ''
        ysize = (yc * (yed['bits'] // 8)) if (yed and yc) else ''
        signed = 's' if (zed and zed['signed']) else 'u'
        maps.append({
            'title': title, 'folder': home_folder(el), 'conf': conf_of(title, desc),
            'what': desc,
            'data_addr': data_addr, 'cols': cols, 'rows': rows,
            'cell_type': '%s%d' % (signed, zbits), 'data_bytes': data_bytes,
            'x_addr': (xed['addr'] if xed else ''), 'x_n': xc or '', 'x_units': xunits, 'x_bytes': xsize,
            'y_addr': (yed['addr'] if yed else ''), 'y_n': yc or '', 'y_units': yunits, 'y_bytes': ysize,
            'z_units': zunits, 'equation': zeq,
        })
    elif el.tag in ('XDFCONSTANT', 'XDFFLAG'):
        title = clean(el.findtext('title')); desc = clean(el.findtext('description'))
        ed = el.find('EMBEDDEDDATA')
        addr = ed.get('mmedaddress') if ed is not None else ''
        bits = ed.get('mmedelementsizebits') if ed is not None else None
        bits = int(bits) if bits else DEF_BITS
        flagsattr = ed.get('mmedtypeflags') if ed is not None else None
        signed = 's' if (flagsattr and int(flagsattr, 16) & 1) else 'u'
        units = clean(el.findtext('units'))
        reader = ''
        rm = re.search(r'(?:reader|fn|FUN_)\s*0?x?([0-9A-Fa-f]{4,8})', desc)
        if rm:
            reader = fn_name('0x' + rm.group(1).lower())
        if el.tag == 'XDFCONSTANT':
            scalars.append({'title': title, 'folder': home_folder(el), 'conf': conf_of(title, desc),
                            'what': desc, 'addr': addr, 'cell_type': '%s%d' % (signed, bits),
                            'bytes': bits // 8, 'units': units, 'reader': reader})
        else:
            mask = clean(el.findtext('mask'))
            flags.append({'title': title, 'folder': home_folder(el), 'conf': conf_of(title, desc),
                          'what': desc, 'addr': addr, 'mask': mask, 'bytes': bits // 8, 'reader': reader})

# ---------- functions ----------
sizes = {}
names = {}
for ln in open(sys.argv[1] if len(sys.argv) > 1 else '/dev/stdin'):
    p = ln.rstrip('\n').split('\t')
    if len(p) >= 3:
        sizes[int(p[0], 16)] = int(p[1]); names[int(p[0], 16)] = p[2]
funcs = []
seen = set()
for row in csv.DictReader(open(FUNIDX)):
    try:
        a = int(row['address'], 16)
    except (KeyError, ValueError):
        continue
    seen.add(a)
    cur = FN.get(a); reg = REG.get(a, {})
    funcs.append({'addr': '0x%06X' % a, 'size': sizes.get(a, ''),
                  'name': (cur[0] if cur else names.get(a, row.get('fun_handle', ''))),
                  'conf': (cur[2] if cur else reg.get('conf', '')),
                  'evidence': (cur[3] if cur else reg.get('basis', '')),
                  'subsystem': subsystem_cell(cur, reg, row),
                  'role': clean(row.get('roles') or ''),
                  'what': clean(row.get('functional_note') or '') or reg.get('reads', ''),
                  'touches': (row.get('items_touched') or '').strip()})
# add functions present in the decompile but not in the index (so the list is complete)
for a in sorted(sizes):
    if a not in seen:
        cur = FN.get(a); reg = REG.get(a, {})
        funcs.append({'addr': '0x%06X' % a, 'size': sizes[a],
                      'name': (cur[0] if cur else names.get(a, '')),
                      'conf': (cur[2] if cur else reg.get('conf', '')),
                      'evidence': (cur[3] if cur else reg.get('basis', '')),
                      'subsystem': subsystem_cell(cur, reg, None),
                      'role': '', 'what': reg.get('reads', ''), 'touches': ''})
funcs.sort(key=lambda r: int(r['addr'], 16))
maps.sort(key=lambda r: (r['folder'], r['title']))
scalars.sort(key=lambda r: (r['folder'], r['addr']))
flags.sort(key=lambda r: (r['folder'], r['addr']))

# ---------- workbook ----------
wb = openpyxl.Workbook()
HFILL = PatternFill('solid', fgColor='7F1D1D'); HFONT = Font(color='FFFFFF', bold=True, size=11)
TITLEF = Font(bold=True, size=16, color='7F1D1D'); SUBF = Font(italic=True, size=10, color='555555')
THIN = Side(style='thin', color='D9D9D9'); BORDER = Border(THIN, THIN, THIN, THIN)
WRAP = Alignment(wrap_text=True, vertical='top'); TOP = Alignment(vertical='top')

def sheet(name, headers, rows, widths, wrapcols):
    ws = wb.create_sheet(name)
    ws.freeze_panes = 'A2'
    ws.append(headers)
    for ci, h in enumerate(headers, 1):
        c = ws.cell(1, ci); c.fill = HFILL; c.font = HFONT
        c.alignment = Alignment(vertical='center', wrap_text=True); c.border = BORDER
    for r in rows:
        ws.append([r.get(k, '') for k in headers_keys[name]])
    for ri in range(2, len(rows) + 2):
        for ci in range(1, len(headers) + 1):
            cc = ws.cell(ri, ci); cc.border = BORDER
            cc.alignment = WRAP if ci in wrapcols else TOP
    for ci, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(ci)].width = w
    ws.auto_filter.ref = 'A1:%s%d' % (get_column_letter(len(headers)), len(rows) + 1)
    return ws

headers_keys = {
    'Functions': ['addr', 'size', 'name', 'conf', 'subsystem', 'role', 'touches', 'what', 'evidence'],
    'Maps & Curves': ['title', 'folder', 'conf', 'data_addr', 'cols', 'rows', 'cell_type',
                      'data_bytes', 'x_addr', 'x_n', 'x_units', 'x_bytes', 'y_addr', 'y_n',
                      'y_units', 'y_bytes', 'z_units', 'equation', 'what'],
    'Scalars': ['title', 'folder', 'conf', 'addr', 'cell_type', 'bytes', 'units', 'reader', 'what'],
    'Flags': ['title', 'folder', 'conf', 'addr', 'mask', 'bytes', 'reader', 'what'],
}

# Overview
ov = wb.active; ov.title = 'Overview'; ov.sheet_view.showGridLines = False
ov['A1'] = 'GSX-R1000 (M7) — XDF Development Road Map'; ov['A1'].font = TITLEF
ov['A2'] = ('A build-your-own-XDF reference for the Suzuki GSX-R1000 M7 ECU: every function, map, '
            'scalar and flag, what it does, and its location (address) and size in the binary. '
            'Addresses are for 32990-48L00; the code and map/scalar layout are byte-identical across '
            'all four reads (48L00 / 48L10-US / 48L20-EU / 48L30).')
ov['A2'].font = SUBF; ov['A2'].alignment = WRAP; ov.merge_cells('A2:F2'); ov.row_dimensions[2].height = 55
info = [
    ('', ''),
    ('ECU', 'Renesas RH850 (V850E3 core), M7 generation, 2 MB full read, loaded at base 0x0.'),
    ('Functions', '%d (from the full Ghidra decompile, re/decompiled.zip). Entry address + byte size. %d are hand-named with evidence (docs/function-names.csv); %d carry a subsystem attributed from the calibration items they read (docs/function-registry.csv); the rest keep their FUN_ handle, characterised by the role mix of what they read. A Subsystem shown as "X (probable)" / "X (possible)" is NOT proven - it is a best-effort guess from the calibration address region and call graph, ~90%% accurate by leave-one-out (see docs/function-registry.csv probable_* columns and the README). Conf column: curated HIGH/MEDIUM, attributed LOW. Functions are context for the maps/scalars - they are not XDF items themselves.' % (len(funcs), len(FN), sum(1 for r in REG.values() if r.get('subsystem')))),
    ('Maps & curves', '%d. Each row has the data address, dimensions (cols x rows), cell type (u/s + bits), total data bytes, and each axis\'s address / point count / size, plus the scaling equation and units - everything needed to define the table in TunerPro/CalStudio.' % len(maps)),
    ('Scalars (constants)', '%d. Address, cell type, byte size, units/quantity, the reading function, and what the code does with it.' % len(scalars)),
    ('Flags', '%d. Address, bit mask, byte size, the reading function, and what the bit does.' % len(flags)),
    ('', ''),
    ('Descriptor format', 'The ECU stores 20-byte map descriptors: type, col count, row count, flag, then little-endian pointers to X axis, Y axis and data, plus last-index caches. The 2D interpolator is FUN_000A201E, the 1D is FUN_000A1FCA (see docs/tracing.md).'),
    ('Scaling', 'rpm = raw/2.56; throttle/grip angle = raw/364.08 deg; pressure kPa = (raw-7862)/393.14; 8-bit temp C = raw*0.9375-30; ignition deg = (raw-64)*0.3516; speed km/h = raw/128. Carried over from the Hayabusa and UNVERIFIED on the GSX-R - confirm against service data.'),
    ('Confidence', 'Maps: HIGH = axes byte-identical to the proven Hayabusa map; MEDIUM = aligned by order, verify; GENERIC = no Hayabusa counterpart. Scalars/flags: HIGH = code compares it against a known sensor (quantity proven); MEDIUM = typed role proven; LOW = bare operand / proximity guess.'),
    ('Checksum', 'Field-1 CRC-16/CCITT-FALSE over 0x10000-0x1FFAFB, stored big-endian at 0x1FFAFE. Re-stamp after editing (tools/fix_field1_crc.py). Field-3 at 0x1FFEF8 is unsolved.'),
    ('Warning', 'Everything here is reverse-engineered and UNVERIFIED on hardware; map labels are ported from the Hayabusa (a different model). Bench an ECM first, keep a stock read, and log before trusting any value.'),
]
row = 4
for k, v in info:
    ov.cell(row, 1, k).font = Font(bold=True, size=10)
    c = ov.cell(row, 2, v); c.alignment = WRAP
    row += 1
ov.column_dimensions['A'].width = 20; ov.column_dimensions['B'].width = 110
for r in range(4, row):
    ov.row_dimensions[r].height = 42

sheet('Functions',
      ['Entry Address', 'Size (bytes)', 'Name / Handle', 'Conf', 'Subsystem', 'Role(s)',
       'Items Touched', 'What it does', 'Evidence'],
      funcs, [15, 12, 40, 9, 20, 24, 12, 55, 34], wrapcols={6, 8})
sheet('Maps & Curves',
      ['Title', 'Folder', 'Conf', 'Data Addr', 'Cols', 'Rows', 'Cell', 'Data Bytes',
       'X Addr', 'X Pts', 'X Units', 'X Bytes', 'Y Addr', 'Y Pts', 'Y Units', 'Y Bytes',
       'Z Units', 'Scaling Equation', 'What it does'],
      maps, [40, 20, 9, 11, 6, 6, 7, 10, 11, 6, 14, 8, 11, 6, 14, 8, 12, 20, 70], wrapcols={19})
sheet('Scalars',
      ['Title', 'Folder', 'Conf', 'Address', 'Cell', 'Bytes', 'Units', 'Reader Fn', 'What it does'],
      scalars, [42, 22, 9, 11, 7, 7, 14, 12, 80], wrapcols={9})
sheet('Flags',
      ['Title', 'Folder', 'Conf', 'Address', 'Bit Mask', 'Bytes', 'Reader Fn', 'What it does'],
      flags, [42, 22, 9, 11, 10, 7, 12, 80], wrapcols={8})

wb.save(OUT)
print('wrote', OUT)
print('functions %d | maps %d | scalars %d | flags %d' % (len(funcs), len(maps), len(scalars), len(flags)))
