#!/usr/bin/env python3
"""Build an Excel catalogue of every table, scalar and flag in the GSX-R1000 M7 XDF (base read 48L00)."""
import xml.etree.ElementTree as ET
import re
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

import os
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # gsxr-1000/
XDF = os.path.join(BASE, 'M7', '32990-48L00.xdf')
OUT = os.path.join(BASE, 'docs', 'xdf-catalogue.xlsx')

def clean(s):
    return (s or '').strip()

# hand-verified function names: addr(int) -> name (docs/function-names.csv)
import csv as _csv
FN = {}
try:
    for _r in _csv.DictReader(open(os.path.join(BASE, 'docs', 'function-names.csv'))):
        FN[int(_r['address'], 16)] = _r['name'].strip()
except Exception:
    pass

# routine references in descriptions: "FUN_xxxx", "fn 0xXXXX", and the role-trace's "reader 0a1b2c"
ROUTINE = re.compile(r'(?:FUN_|fn\s+0x|reader\s+)([0-9A-Fa-f]{4,8})')
def resolve_funcs(desc):
    seen = []
    for m in ROUTINE.findall(desc):
        a = int(m, 16)
        tok = '0x%06x' % a
        label = ('%s (%s)' % (tok, FN[a])) if a in FN else tok
        if label not in seen:
            seen.append(label)
    return '; '.join(seen)

def confidence(title, desc):
    # maps with no Hayabusa counterpart (auto-discovered descriptors) are GENERIC even after the
    # role-trace renames their title away from "Unknown Curve/Map"
    if 'AUTO-DISCOVERED' in desc or 'Unknown Map' in title or 'Unknown Curve' in title:
        return 'GENERIC'
    m = re.search(r'\b(HIGH|MEDIUM|MED|LOW|GENERIC)\b', desc)
    if m:
        v = m.group(1)
        return 'MEDIUM' if v == 'MED' else v
    if '[UNCONFIRMED]' in title:
        return 'MEDIUM'
    # proximity-inferred scalars are low-confidence educated guesses
    if 'INFERRED by proximity' in desc:
        return 'LOW'
    if 'UNVERIFIED' in desc:
        return 'UNVERIFIED'
    return ''

tree = ET.parse(XDF)
root = tree.getroot()

cat = {}
for c in root.iter('CATEGORY'):
    try:
        cat[int(c.get('index'), 16)] = c.get('name')
    except (TypeError, ValueError):
        pass

def cats_of(el):
    names = []
    for cm in el.findall('CATEGORYMEM'):
        try:
            key = int(cm.get('category')) - 1
        except (TypeError, ValueError):
            key = None
        nm = cat.get(key)
        if nm:
            names.append(nm)
    return names

def table_addr_size(el):
    addr = ''; cols = rows = None
    for ax in el.findall('XDFAXIS'):
        if ax.get('id') == 'z':
            ed = ax.find('EMBEDDEDDATA')
            if ed is not None:
                addr = ed.get('mmedaddress') or ''
                cols = ed.get('mmedcolcount'); rows = ed.get('mmedrowcount')
    size = ''
    if cols or rows:
        size = '%s x %s' % (cols or '1', rows or '1')
    return addr, size

def direct_addr(el):
    ed = el.find('EMBEDDEDDATA')
    return (ed.get('mmedaddress') or '') if ed is not None else ''

def units_of(el):
    u = el.find('units')
    if u is not None and u.text:
        return u.text.strip()
    for ax in el.findall('XDFAXIS'):
        if ax.get('id') == 'z':
            uu = ax.find('units')
            if uu is not None and uu.text:
                return uu.text.strip()
    return ''

tables, scalars, flags = [], [], []
for el in root:
    if el.tag == 'XDFTABLE':
        title = clean(el.findtext('title')); desc = clean(el.findtext('description'))
        addr, size = table_addr_size(el); cs = cats_of(el)
        tables.append([title, cs[0] if cs else '', ' | '.join(cs), addr, size,
                       units_of(el), confidence(title, desc), resolve_funcs(desc), desc])
    elif el.tag == 'XDFCONSTANT':
        title = clean(el.findtext('title')); desc = clean(el.findtext('description')); cs = cats_of(el)
        scalars.append([title, cs[0] if cs else '', ' | '.join(cs), direct_addr(el),
                        units_of(el), confidence(title, desc), resolve_funcs(desc), desc])
    elif el.tag == 'XDFFLAG':
        title = clean(el.findtext('title')); desc = clean(el.findtext('description')); cs = cats_of(el)
        flags.append([title, cs[0] if cs else '', ' | '.join(cs), direct_addr(el),
                      clean(el.findtext('mask')), confidence(title, desc), resolve_funcs(desc), desc])

tables.sort(key=lambda r: (r[1], r[0]))
scalars.sort(key=lambda r: (r[1], r[0]))
flags.sort(key=lambda r: (r[1], r[0]))

wb = openpyxl.Workbook()
HEAD_FILL = PatternFill('solid', fgColor='7F1D1D')   # GSX-R red
HEAD_FONT = Font(color='FFFFFF', bold=True, size=11)
TITLE_FONT = Font(bold=True, size=16, color='7F1D1D')
SUB_FONT = Font(italic=True, size=10, color='555555')
THIN = Side(style='thin', color='D9D9D9')
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical='top')
TOP = Alignment(vertical='top')

def style_sheet(ws, headers, rows, widths, desc_col):
    ws.freeze_panes = 'A2'
    ws.append(headers)
    for ci, h in enumerate(headers, 1):
        c = ws.cell(row=1, column=ci)
        c.fill = HEAD_FILL; c.font = HEAD_FONT
        c.alignment = Alignment(vertical='center', horizontal='left', wrap_text=True)
        c.border = BORDER
    for r in rows:
        ws.append(r)
    nrows = len(rows) + 1
    for ri in range(2, nrows + 1):
        for ci in range(1, len(headers) + 1):
            c = ws.cell(row=ri, column=ci)
            c.border = BORDER
            c.alignment = WRAP if ci == desc_col else TOP
    for ci, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(ci)].width = w
    ws.auto_filter.ref = 'A1:%s%d' % (get_column_letter(len(headers)), nrows)

ov = wb.active
ov.title = 'Overview'
ov.sheet_view.showGridLines = False
ov['A1'] = 'Suzuki GSX-R1000 (M7) — XDF Definition Catalogue'
ov['A1'].font = TITLE_FONT
ov['A2'] = ('Every table, scalar (constant) and flag defined in the GSX-R1000 M7 TunerPro/CalStudio XDF, '
            'with its folder, address, units/mask, confidence, the ECU routine(s) that reference it, '
            'and the full item description.')
ov['A2'].font = SUB_FONT
ov['A2'].alignment = Alignment(wrap_text=True, vertical='top')
ov.merge_cells('A2:F2'); ov.row_dimensions[2].height = 45

info = [
    ('', ''),
    ('Source definition', '32990-48L00.xdf  (base read; map layout identical across all 4 reads)'),
    ('Values shown for', 'Stock read 32990-48L00 (base)'),
    ('Applies to', 'All 4 M7 reads (48L00, 48L10-US, 48L20-EU, 48L30) — map addresses, sizes and axes are byte-identical across reads; stock values differ, and a couple of decompiler-found scalars/flags differ in count per read.'),
    ('ECU', 'Renesas RH850 (V850E3 core), M7 generation, 2 MB full read'),
    ('', ''),
    ('Tables (maps/curves)', str(len(tables))),
    ('Scalars (constants)', str(len(scalars))),
    ('Flags', str(len(flags))),
    ('Total items', str(len(tables) + len(scalars) + len(flags))),
    ('', ''),
    ('How it was built', 'Maps/curves are ported from the Hayabusa Gen 3 definitions via the GSX-R\'s own on-bin map descriptors. Scalars/flags were recovered by decompiling the GSX-R code in Ghidra, then each was re-traced through the FULL decompile (re/decompiled.zip -> all_functions.c, 9,518 functions) to classify its role and, where the code compares it against a known sensor variable, its physical quantity and value.'),
    ('Map confidence', 'HIGH = axis breakpoints byte-identical to the proven Hayabusa map;  MEDIUM = same type/size, aligned by order, breakpoints differ ([UNCONFIRMED] in title) - verify before trusting;  GENERIC = no Hayabusa counterpart, address/size real but role unknown.'),
    ('Scalar/flag confidence', 'HIGH = the code compares it directly against a known sensor variable, so the quantity (engine RPM, throttle, IAP, coolant temp, gear, ...) is proven and - for quantities with an established scale - the value is converted;  MEDIUM = a typed role (threshold / gain / offset / divisor / bit mask) is proven but the compared operand was not identified;  LOW = referenced only as a bare operand, or titled by address-proximity (marked "INFERRED by proximity"). Scales marked "Hayabusa-derived" are carried over and UNVERIFIED on the GSX-R.'),
    ('ECU routine(s) column', 'Routine addresses referenced in the description: map INPUTS lines cite the Hayabusa function; scalar/flag lines cite the GSX-R reading function ("reader 0x..." / "fn 0x...").'),
    ('Warning', 'Everything here is UNVERIFIED on hardware, and map LABELS are ported from a different model (the Hayabusa) - informed guesses, not confirmed on this ECU. Bench first, keep a stock read, log before trusting any value, and re-stamp the field-1 CRC after editing.'),
]
row = 4
for k, v in info:
    ov.cell(row=row, column=1, value=k).font = Font(bold=True, size=10)
    c = ov.cell(row=row, column=2, value=v)
    c.alignment = Alignment(wrap_text=True, vertical='top')
    row += 1
ov.column_dimensions['A'].width = 22
ov.column_dimensions['B'].width = 98
for r in range(4, row):
    ov.row_dimensions[r].height = 30

ws = wb.create_sheet('Tables')
style_sheet(ws,
    ['Title', 'Folder (home)', 'All Folders', 'Address', 'Size (cols x rows)', 'Units', 'Confidence', 'ECU routine(s) referenced', 'Description'],
    tables, [46, 24, 30, 11, 16, 14, 12, 26, 95], desc_col=9)

ws = wb.create_sheet('Scalars (Constants)')
style_sheet(ws,
    ['Title', 'Folder (home)', 'All Folders', 'Address', 'Units', 'Confidence', 'ECU routine(s) referenced', 'Description'],
    scalars, [46, 24, 30, 11, 14, 12, 26, 95], desc_col=8)

ws = wb.create_sheet('Flags')
style_sheet(ws,
    ['Title', 'Folder (home)', 'All Folders', 'Address', 'Bit Mask', 'Confidence', 'ECU routine(s) referenced', 'Description'],
    flags, [46, 24, 30, 11, 11, 12, 26, 95], desc_col=8)

wb.save(OUT)
print('wrote', OUT)
print('tables', len(tables), 'scalars', len(scalars), 'flags', len(flags))
nofolder = lambda L: sum(1 for r in L if not r[1])
print('no-folder t/s/f:', nofolder(tables), nofolder(scalars), nofolder(flags))
from collections import Counter
print('table confidence:', dict(Counter(r[6] for r in tables)))
