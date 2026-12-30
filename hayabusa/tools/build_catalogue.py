#!/usr/bin/env python3
"""Rebuild the Hayabusa XDF catalogue (docs/xdf-catalogue.xlsx) from the current master-v9.xdf.

Tabs: Overview, Tables, Scalars (Constants), Flags, Functions, RAM Variables.
Run after the pipeline (make_stock_xdfs / xdf_userfriendly) so the registries are current."""
import xml.etree.ElementTree as ET
import csv, re, os, collections, html
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XDF = os.path.join(BASE, 'stock', 'master', 'master-v9.xdf')
FUNIDX = os.path.join(BASE, 'docs', 'function-registry.csv')
FUNNAMES = os.path.join(BASE, 'docs', 'function-names.csv')
RAMVARS = os.path.join(BASE, 'docs', 'ram-variables.csv')
OUT = os.path.join(BASE, 'docs', 'xdf-catalogue.xlsx')

funmap = {}
with open(FUNIDX, newline='', encoding='utf-8') as f:
    for row in csv.DictReader(f):
        name = (row.get('name') or '').strip()
        addr = (row.get('address') or '').strip()
        if name and addr:
            try: funmap[int(addr, 16)] = name
            except ValueError: pass

def resolve_funcs(desc):
    seen = []
    for m in re.findall(r'FUN_([0-9A-Fa-f]{1,8})', desc or ''):
        try: a = int(m, 16)
        except ValueError: continue
        label = funmap.get(a); handle = 'FUN_%x' % a
        entry = ('%s (%s)' % (label, handle)) if (label and label.lower() != 'unidentified') else handle
        if entry not in seen: seen.append(entry)
    return '; '.join(seen)

def confidence(desc):
    m = re.search(r'confidence\s+(HIGH|MEDIUM|LOW)', desc or '', re.I)
    return m.group(1).upper() if m else ''

def clean(s): return (s or '').strip()

root = ET.parse(XDF).getroot()
raw_master = open(XDF, encoding='utf-8').read()
cat = {}
for c in root.iter('CATEGORY'):
    try: cat[int(c.get('index'), 16)] = c.get('name')
    except (TypeError, ValueError): pass

def cats_of(el):
    names = []
    for cm in el.findall('CATEGORYMEM'):
        try: key = int(cm.get('category')) - 1
        except (TypeError, ValueError): key = None
        nm = cat.get(key)
        if nm: names.append(nm)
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
    if cols or rows: size = '%s x %s' % (cols or '1', rows or '1')
    return addr, size

def direct_addr(el):
    ed = el.find('EMBEDDEDDATA')
    return (ed.get('mmedaddress') or '') if ed is not None else ''

def units_of(el):
    u = el.find('units')
    if u is not None and u.text: return u.text.strip()
    for ax in el.findall('XDFAXIS'):
        if ax.get('id') == 'z':
            uu = ax.find('units')
            if uu is not None and uu.text: return uu.text.strip()
    return ''

# scalar compare-variables (decompile-extracted: the RAM var each raw threshold is compared against)
CMPCSV = os.path.join(BASE, 'docs', 'scalar-compare-vars.csv')
cmpvar = {}
if os.path.exists(CMPCSV):
    with open(CMPCSV, newline='', encoding='utf-8') as f:
        for row in csv.DictReader(f):
            v = (row.get('compare_var') or '').strip(); nm = (row.get('compare_var_name') or '').strip()
            cmpvar[(row.get('scalar_uid') or '').strip()] = ('%s (%s)' % (v, nm)) if nm else v

tables, scalars, flags = [], [], []
for el in root:
    if el.tag == 'XDFTABLE':
        desc = clean(el.findtext('description')); addr, size = table_addr_size(el); cs = cats_of(el)
        tables.append([clean(el.findtext('title')), cs[0] if cs else '', ' | '.join(cs),
                       addr, size, units_of(el), confidence(desc), resolve_funcs(desc), desc])
    elif el.tag == 'XDFCONSTANT':
        desc = clean(el.findtext('description')); cs = cats_of(el)
        scalars.append([clean(el.findtext('title')), cs[0] if cs else '', ' | '.join(cs),
                        direct_addr(el), units_of(el), confidence(desc), resolve_funcs(desc),
                        cmpvar.get(el.get('uniqueid') or '', ''), desc])
    elif el.tag == 'XDFFLAG':
        desc = clean(el.findtext('description')); cs = cats_of(el)
        flags.append([clean(el.findtext('title')), cs[0] if cs else '', ' | '.join(cs),
                      direct_addr(el), clean(el.findtext('mask')), confidence(desc), resolve_funcs(desc), desc])

tables.sort(key=lambda r: (r[1], r[0])); scalars.sort(key=lambda r: (r[1], r[0])); flags.sort(key=lambda r: (r[1], r[0]))

# ---- Axes tab: per-table X/Y axis breakpoint address, type (units), runtime input variable, readers, sharing ----
ramname = {}
with open(RAMVARS, newline='', encoding='utf-8') as f:
    for row in csv.DictReader(f):
        a = (row.get('ram_address') or '').strip().upper().replace('0X', '')
        if a: ramname[a] = clean(row.get('name'))

def ax_meta(el, axid):
    """Return (address, units, size) for axis x or y, or None if absent/degenerate."""
    for ax in el.findall('XDFAXIS'):
        if ax.get('id') == axid:
            ed = ax.find('EMBEDDEDDATA')
            if ed is None: return None
            addr = ed.get('mmedaddress') or ''
            cnt = ed.get('mmedcolcount') or ed.get('mmedrowcount') or ''
            u = ax.find('units'); u = (u.text.strip() if (u is not None and u.text) else '')
            if not addr or addr == '0x0': return None
            return addr, u, cnt
    return None

def axis_input(desc, axid):
    """The runtime RAM variable that indexes this axis, read only from explicit traced note forms:
    "X input = <name> (RAM 0x...)", "map(Xvar, Yvar)", or "X = 0x...". The loose "looked up by ..."
    form is deliberately NOT used - it names the reader, not reliably the axis variable."""
    d = html.unescape(desc)
    mm = re.search(r'\b%s\s*input\s*=\s*[^.(]*\(RAM\s+0x(fef[0-9a-f]{4,5})\)' % axid, d, re.I)
    if mm: return mm.group(1)
    mm = re.search(r'map\(\s*(?:0x)?(fef[0-9a-f]{4,5})\s*,\s*(?:0x)?(fef[0-9a-f]{4,5})', d, re.I)
    if mm: return mm.group(1 if axid == 'x' else 2)
    mm = re.search(r'\b%s\s*(?:input|axis)?\s*=\s*(?:RAM\s+)?0x(fef[0-9a-f]{4,5})' % axid, d, re.I)
    if mm: return mm.group(1)
    return ''

def ram_label(a):
    if not a: return ''
    key = a.upper()
    nm = ramname.get(key, '')
    return ('0x%s (%s)' % (key, nm)) if nm else '0x%s' % key

# decompile-verified axis inputs (tools/..._trace produced docs/table-axis-inputs.csv)
AXCSV = os.path.join(BASE, 'docs', 'table-axis-inputs.csv')
verified_axis = {}
if os.path.exists(AXCSV):
    with open(AXCSV, newline='', encoding='utf-8') as f:
        for row in csv.DictReader(f):
            verified_axis[(row.get('table_uid') or '').strip()] = (
                (row.get('x_input') or '').strip(), (row.get('y_input') or '').strip())

share = collections.Counter()
for el in root:
    if el.tag == 'XDFTABLE':
        for axid in ('x', 'y'):
            mt = ax_meta(el, axid)
            if mt: share[mt[0].upper()] += 1
axes_rows = []
for el in root:
    if el.tag != 'XDFTABLE': continue
    uid = el.get('uniqueid') or ''
    desc = clean(el.findtext('description')); title = clean(el.findtext('title'))
    reader = resolve_funcs(desc); cs = cats_of(el)
    xm = ax_meta(el, 'x'); ym = ax_meta(el, 'y')
    xa, xu, xc = xm if xm else ('', '', '')
    ya, yu, yc = ym if ym else ('', '', '')
    vx, vy = verified_axis.get(uid, ('', ''))
    # prefer the decompile-verified input; fall back to explicit note prose
    xraw = (vx[2:] if vx[:2].lower() == '0x' else vx) or axis_input(desc, 'x')
    yraw = (vy[2:] if vy[:2].lower() == '0x' else vy) or axis_input(desc, 'y')
    vmark = ' \u2713' if (uid in verified_axis and (vx or vy)) else ''
    xin = (ram_label(xraw) + (vmark if xraw and vx else '')) if (xm and xraw) else ''
    yin = (ram_label(yraw) + (vmark if yraw and vy else '')) if (ym and yraw) else ''
    sh = share.get(xa.upper(), 0) if xa else 0
    axes_rows.append([title, cs[0] if cs else '', xa, xu, xin, ya, yu, yin,
                      ('%s shared' % sh) if sh > 1 else '', reader])
axes_rows.sort(key=lambda r: (r[1], r[0]))
axis_in_known = sum(1 for r in axes_rows if r[4] or r[7])

# ---- Functions tab: every named/referenced routine, with subsystem, confidence, evidence and ref count ----
refcnt = {}
with open(FUNIDX, newline='', encoding='utf-8') as f:
    for row in csv.DictReader(f):
        try: refcnt[int(row['address'], 16)] = int(row['references_in_notes'])
        except (ValueError, KeyError, TypeError): pass
fnmeta = {}
with open(FUNNAMES, newline='', encoding='utf-8') as f:
    for row in csv.reader(f):
        if not row or not row[0].startswith('0x'): continue
        try: a = int(row[0], 16)
        except ValueError: continue
        fnmeta[a] = {'name': row[1] if len(row) > 1 else '',
                     'subsystem': row[2] if len(row) > 2 else '',
                     'confidence': row[3] if len(row) > 3 else '',
                     'evidence': row[4] if len(row) > 4 else ''}
func_rows = []
for a in sorted(set(refcnt) | set(fnmeta)):
    meta = fnmeta.get(a, {})
    name = meta.get('name', '') or funmap.get(a, '')
    if name.lower() == 'unidentified': name = ''
    func_rows.append(['FUN_%X' % a, name, meta.get('subsystem', ''), (meta.get('confidence') or '').upper(),
                      refcnt.get(a, 0), meta.get('evidence', '')])
func_rows.sort(key=lambda r: (-r[4], r[0]))
named_funcs = sum(1 for r in func_rows if r[1])

# ---- RAM Variables tab: named RAM vars with meaning/unit/conversion/confidence + note-reference count ----
ram_ref = collections.Counter(x.upper() for x in re.findall(r'fef[0-9a-f]{4,5}', html.unescape(raw_master), re.I))
ram_rows = []
with open(RAMVARS, newline='', encoding='utf-8') as f:
    for row in csv.DictReader(f):
        a = (row.get('ram_address') or '').strip()
        key = a.upper().replace('0X', '')
        ram_rows.append([a, clean(row.get('name')), clean(row.get('meaning')), clean(row.get('display_unit')),
                         clean(row.get('conversion')), (clean(row.get('confidence')) or '').upper(),
                         ram_ref.get(key, 0)])
ram_rows.sort(key=lambda r: (-r[6], r[0]))

# ---- RAM computed-intermediates: internal computed values, documented by write-op + writer (not tuning signals) ----
COMPCSV = os.path.join(BASE, 'docs', 'ram-computed-intermediates.csv')
comp_rows = []
if os.path.exists(COMPCSV):
    with open(COMPCSV, newline='', encoding='utf-8') as f:
        for row in csv.DictReader(f):
            comp_rows.append([clean(row.get('ram_address')), clean(row.get('write_op')),
                              clean(row.get('primary_writer')), int(row.get('references') or 0)])
comp_rows.sort(key=lambda r: (-r[3], r[0]))

wb = openpyxl.Workbook()
HEAD_FILL = PatternFill('solid', fgColor='1F3864'); HEAD_FONT = Font(color='FFFFFF', bold=True, size=11)
TITLE_FONT = Font(bold=True, size=16, color='1F3864'); SUB_FONT = Font(italic=True, size=10, color='555555')
THIN = Side(style='thin', color='D9D9D9'); BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical='top'); TOP = Alignment(vertical='top')

def style_sheet(ws, headers, rows, widths, desc_col):
    ws.freeze_panes = 'A2'; ws.append(headers)
    for ci, h in enumerate(headers, 1):
        c = ws.cell(row=1, column=ci); c.fill = HEAD_FILL; c.font = HEAD_FONT
        c.alignment = Alignment(vertical='center', horizontal='left', wrap_text=True); c.border = BORDER
    for r in rows: ws.append(r)
    nrows = len(rows) + 1
    for ri in range(2, nrows + 1):
        for ci in range(1, len(headers) + 1):
            c = ws.cell(row=ri, column=ci); c.border = BORDER
            c.alignment = WRAP if ci == desc_col else TOP
    for ci, w in enumerate(widths, 1): ws.column_dimensions[get_column_letter(ci)].width = w
    ws.auto_filter.ref = 'A1:%s%d' % (get_column_letter(len(headers)), nrows)

ov = wb.active; ov.title = 'Overview'; ov.sheet_view.showGridLines = False
ov['A1'] = 'Suzuki Hayabusa Gen 3 - XDF Definition Catalogue'; ov['A1'].font = TITLE_FONT
ov['A2'] = ('Every table, scalar (constant) and flag defined in the Hayabusa Gen 3 TunerPro/CalStudio XDF, '
            'with its folder, address, units/mask, trace confidence, the decompiled function(s) that use it, '
            'and the full item description. Functions and RAM Variables tabs index the named routines and signals.')
ov['A2'].font = SUB_FONT; ov['A2'].alignment = Alignment(wrap_text=True, vertical='top')
ov.merge_cells('A2:F2'); ov.row_dimensions[2].height = 45

def conf_counts(rows, ci):
    c = collections.Counter((r[ci] or 'untagged') for r in rows)
    return 'HIGH %d / MEDIUM %d / LOW %d / untagged %d' % (c.get('HIGH',0), c.get('MEDIUM',0), c.get('LOW',0), c.get('untagged',0))

info = [
    ('', ''),
    ('Source definition', 'stock/master/master-v9.xdf  (decompile-traced master, full inline notes)'),
    ('Applies to', 'All 8 Gen 3 stock reads - item definitions (address, size, axes, scaling, masks) are byte-identical across reads; only stock values differ.'),
    ('ECU', 'Renesas RH850/E1L, 2 MB full read'),
    ('', ''),
    ('Tables', '%d   (%s)' % (len(tables), conf_counts(tables, 6))),
    ('Scalars (constants)', '%d   (%s)' % (len(scalars), conf_counts(scalars, 5))),
    ('Flags', '%d   (%s)' % (len(flags), conf_counts(flags, 5))),
    ('Total items', str(len(tables) + len(scalars) + len(flags))),
    ('Functions indexed', '%d  (%d named)' % (len(func_rows), named_funcs)),
    ('RAM variables named', str(len(ram_rows))),
    ('Axes', '%d tables; axis input variable traced for %d' % (len(axes_rows), axis_in_known)),
    ('', ''),
    ('Confidence tags', 'HIGH = role read directly from a code comparison / axis / switch;  MEDIUM = role known, other operand or exact field unresolved;  LOW = referenced but use not fully resolved;  untagged = hand-named / no trace note.'),
    ('Functions column', 'Decompiled routine(s) that read the item. Readable name shown where identified, else the raw FUN_<addr> handle.'),
    ('Warning', 'Everything here is UNVERIFIED on hardware. Log before changing anything; change one thing at a time; re-stamp the field-1 CRC after editing.'),
]
row = 4
for k, v in info:
    ov.cell(row=row, column=1, value=k).font = Font(bold=True, size=10)
    c = ov.cell(row=row, column=2, value=v); c.alignment = Alignment(wrap_text=True, vertical='top'); row += 1
ov.column_dimensions['A'].width = 22; ov.column_dimensions['B'].width = 95
for r in range(4, row): ov.row_dimensions[r].height = 30

ws = wb.create_sheet('Tables')
style_sheet(ws, ['Title','Folder (home)','All Folders','Address','Size (cols x rows)','Units','Confidence','ECU routine(s) referenced','Description'],
    tables, [46,24,30,11,16,14,11,34,95], desc_col=9)
ws = wb.create_sheet('Scalars (Constants)')
style_sheet(ws, ['Title','Folder (home)','All Folders','Address','Units','Confidence','ECU routine(s) referenced','Compared against (RAM var)','Description'],
    scalars, [46,24,30,11,14,11,30,26,95], desc_col=9)
ws = wb.create_sheet('Flags')
style_sheet(ws, ['Title','Folder (home)','All Folders','Address','Bit Mask','Confidence','ECU routine(s) referenced','Description'],
    flags, [46,24,30,11,11,11,34,95], desc_col=8)
ws = wb.create_sheet('Functions')
style_sheet(ws, ['Function','Name','Subsystem','Confidence','References in notes','Evidence'],
    func_rows, [14,34,18,11,16,70], desc_col=6)
ws = wb.create_sheet('RAM Variables')
style_sheet(ws, ['RAM Address','Name','Meaning','Unit','Conversion','Confidence','References in notes'],
    ram_rows, [14,26,52,8,14,11,16], desc_col=3)
ws = wb.create_sheet('Axes')
style_sheet(ws, ['Table','Folder','X breakpoints @','X type','X input (RAM var)','Y breakpoints @','Y type','Y input (RAM var)','Shared','ECU routine(s)'],
    axes_rows, [44,22,14,18,26,14,14,26,10,34], desc_col=10)
ws = wb.create_sheet('RAM - Computed')
ws.append(['Internal computed/intermediate RAM values (not tuning signals): documented by the operation that '
           'writes them and the primary writer function, for completeness and traceability.'])
ws['A1'].font = SUB_FONT; ws['A1'].alignment = Alignment(wrap_text=True, vertical='top'); ws.merge_cells('A1:D1')
ws.row_dimensions[1].height = 30
hdr_r = 2
ws.append(['RAM Address','Write operation','Primary writer','References in notes'])
for ci in range(1, 5):
    c = ws.cell(row=hdr_r, column=ci); c.fill = HEAD_FILL; c.font = HEAD_FONT
    c.alignment = Alignment(vertical='center', horizontal='left'); c.border = BORDER
for r in comp_rows: ws.append(r)
for ri in range(hdr_r + 1, hdr_r + 1 + len(comp_rows)):
    for ci in range(1, 5): ws.cell(row=ri, column=ci).border = BORDER
for ci, w in enumerate([14, 18, 16, 16], 1): ws.column_dimensions[get_column_letter(ci)].width = w
ws.freeze_panes = 'A3'; ws.auto_filter.ref = 'A2:D%d' % (hdr_r + len(comp_rows))

wb.save(OUT)
print('wrote', OUT)
print('tables', len(tables), '| scalars', len(scalars), '| flags', len(flags),
      '| functions', len(func_rows), '(named %d)' % named_funcs, '| ram', len(ram_rows),
      '| computed', len(comp_rows), '| axes', len(axes_rows), '(input traced %d)' % axis_in_known)
