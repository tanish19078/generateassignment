"""Sample-style CN report, with no cover page or fabricated observations."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from functools import lru_cache
import io
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor
from .experiments import build_experiment
from .rendering import render_figure

_W_NS = nsdecls('w')
_W_W, _W_TBL_LAYOUT = qn('w:w'), qn('w:tblLayout')
_XML_SPACE = '{http://www.w3.org/XML/1998/namespace}space'
_ADDRESS_HEADERS = ['Device', 'Interface', 'IP Address', 'Subnet Mask', 'Gateway']
_ADDRESS_WIDTHS = (1.85, 2.8, 3.7, 3.9, 3.67)
_BORDER_EDGES = ('top', 'left', 'bottom', 'right', 'insideH', 'insideV')
_TBL_BORDERS = parse_xml(
    f'<w:tblBorders {_W_NS}>'
    + ''.join(f'<w:{e} w:val="single" w:sz="4" w:color="000000"/>' for e in _BORDER_EDGES)
    + '</w:tblBorders>'
)
_TR_PR_HEADER = parse_xml(f'<w:trPr {_W_NS}><w:cantSplit/><w:tblHeader/></w:trPr>')
_TR_PR_BODY = parse_xml(f'<w:trPr {_W_NS}><w:cantSplit/></w:trPr>')
_CELL_PPR_KEEP = parse_xml(f'<w:pPr {_W_NS}><w:keepNext/><w:spacing w:line="240" w:lineRule="auto" w:after="60"/><w:jc w:val="left"/></w:pPr>')
_CELL_PPR_LAST = parse_xml(f'<w:pPr {_W_NS}><w:spacing w:line="240" w:lineRule="auto" w:after="60"/><w:jc w:val="left"/></w:pPr>')


@lru_cache(maxsize=16)
def _rpr_template(size=12, bold=False):
    b = '<w:b/>' if bold else ''
    return parse_xml(f'<w:rPr {_W_NS}><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"/>{b}<w:sz w:val="{size * 2}"/></w:rPr>')


@lru_cache(maxsize=8)
def _cell_run_template(bold=False):
    b = '<w:b/>' if bold else ''
    return parse_xml(f'<w:r {_W_NS}><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"/>{b}<w:sz w:val="24"/></w:rPr><w:t/></w:r>')


@lru_cache(maxsize=8)
def _para_ppr_template(spacing=1.5):
    return parse_xml(f'<w:pPr {_W_NS}><w:spacing w:line="{int(round(spacing * 240))}" w:lineRule="auto" w:after="100"/><w:jc w:val="both"/></w:pPr>')


def _style_run(run, size=12, bold=False):
    run._r.insert(0, deepcopy(_rpr_template(size, bold)))
    return run


def paragraph(doc, text='', bold=False, size=12, spacing=1.5):
    p = doc.add_paragraph()
    p._p.insert(0, deepcopy(_para_ppr_template(spacing)))
    _style_run(p.add_run(text), size=size, bold=bold)
    return p


def heading(doc, text, major=False):
    p = paragraph(doc, text, bold=True, size=16 if major else 14, spacing=1)
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_before = Pt(5)
    return p


def table(doc, headers, rows, caption):
    cap = paragraph(doc, caption, spacing=1)
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cap.paragraph_format.keep_with_next = True
    total_rows = 1 + len(rows)
    t = doc.add_table(rows=total_rows, cols=len(headers))
    t.autofit = False
    tbl_pr = t._tbl.tblPr
    layout = tbl_pr.find(_W_TBL_LAYOUT)
    (layout.addprevious if layout is not None else tbl_pr.append)(deepcopy(_TBL_BORDERS))
    raw_widths = _ADDRESS_WIDTHS if headers == _ADDRESS_HEADERS else (15.92 / len(headers),) * len(headers)
    col_widths = [Cm(w) for w in raw_widths]
    col_twips = [str(w.twips) for w in col_widths]
    for column, width in zip(t.columns, col_widths):
        column.width = width
    hdr_run, body_run = _cell_run_template(True), _cell_run_template(False)
    for i, (tr, values) in enumerate(zip(t._tbl.tr_lst, (headers, *rows))):
        tr.insert(0, deepcopy(_TR_PR_HEADER if i == 0 else _TR_PR_BODY))
        p_pr = _CELL_PPR_KEEP if i < total_rows - 1 else _CELL_PPR_LAST
        run_tmpl = hdr_run if i == 0 else body_run
        for tc, value, width, twips in zip(tr.tc_lst, values, col_widths, col_twips):
            tc_w = tc.tcPr.tcW if tc.tcPr is not None else None
            if tc_w is not None:
                tc_w.set(_W_W, twips)
            else:
                tc.width = width
            p_el = tc.p_lst[0]
            p_el.insert(0, deepcopy(p_pr))
            text = str(value)
            r_el = deepcopy(run_tmpl)
            t_el = r_el[1]
            t_el.text = text
            if text.startswith(' ') or text.endswith(' '):
                t_el.set(_XML_SPACE, 'preserve')
            p_el.append(r_el)


def add_figure(doc, exp, figure, n, index):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.keep_together = True
    p.paragraph_format.space_after = Pt(5)
    with io.BytesIO(render_figure(exp, figure)) as buf:
        p.add_run().add_picture(buf, width=Cm(15.92))
    p.add_run().add_break()
    _style_run(p.add_run(f"Fig {n}.{index}: {figure['caption']}"))


def add_experiment(doc, exp, n, start_new_page=True):
    title = heading(doc, f'Experiment No. {n}', major=True)
    title.paragraph_format.page_break_before = n > 1 and start_new_page
    details = ' | '.join(exp['profile'][k] for k in ('name', 'roll', 'section') if exp['profile'][k])
    if details:
        paragraph(doc, details, spacing=1)
    p = paragraph(doc, spacing=1)
    _style_run(p.add_run('Aim: '), size=14, bold=True)
    _style_run(p.add_run(exp['aim']))
    heading(doc, 'Description')
    paragraph(doc, exp['concept'])
    heading(doc, 'Requirements')
    for item in exp['requirements']:
        paragraph(doc, '• ' + item, spacing=1)
    heading(doc, 'Network Topology')
    fig_no, tbl_no = 0, 0
    for figure in exp['figures']:
        if figure['kind'] in ('topology', 'subnets'):
            fig_no += 1
            add_figure(doc, exp, figure, n, fig_no)
    if exp['address_rows']:
        tbl_no += 1
        table(doc, _ADDRESS_HEADERS, exp['address_rows'], f'Table {n}.{tbl_no}: IP Address Configuration')
    if exp['topology']['links']:
        tbl_no += 1
        rows = [[f"{lk['a']} {lk['aport']}", f"{lk['b']} {lk['bport']}", lk['cable']] for lk in exp['topology']['links']]
        table(doc, ['From', 'To', 'Cable'], rows, f'Table {n}.{tbl_no}: Device Connections')
    heading(doc, 'Procedure/Commands')
    for i, step in enumerate(exp['procedure'], 1):
        paragraph(doc, f'{i}. {step}', spacing=1)
    for cfg in exp['configurations']:
        paragraph(doc, cfg['device'], bold=True, spacing=1).paragraph_format.keep_with_next = True
        # Long variants may flow over a page; individual lines stay intact.
        cmd_p = paragraph(doc, '\n'.join(cfg['commands']), spacing=1)
        cmd_p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        cmd_p.paragraph_format.left_indent = Cm(0.65)
    for data in exp['tables']:
        tbl_no += 1
        table(doc, data['headers'], data['rows'], f"Table {n}.{tbl_no}: {data['title']}")
    for figure in exp['figures']:
        if figure['kind'] == 'ip':
            fig_no += 1
            add_figure(doc, exp, figure, n, fig_no)
    paragraph(doc, 'Verification commands', bold=True, spacing=1).paragraph_format.keep_with_next = True
    paragraph(doc, '\n'.join(exp['verification']), spacing=1).alignment = WD_ALIGN_PARAGRAPH.LEFT
    for figure in exp['figures']:
        if figure['kind'] in ('connectivity', 'verification'):
            fig_no += 1
            add_figure(doc, exp, figure, n, fig_no)
    heading(doc, 'Result')
    paragraph(doc, exp['result'])


def configure_document(doc):
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.top_margin = sec.bottom_margin = sec.left_margin = sec.right_margin = Cm(2.54)
    st = doc.styles['Normal']
    st.font.name, st.font.size, st.font.color.rgb = 'Times New Roman', Pt(12), RGBColor(0, 0, 0)
    f = sec.footer.paragraphs[0]
    f.paragraph_format.tab_stops.clear_all()
    # Override the inherited centre tab stop so page numbers stay at the right.
    f.style = st
    f.paragraph_format.tab_stops.add_tab_stop(Cm(15.92), WD_TAB_ALIGNMENT.RIGHT)
    f._p.get_or_add_pPr().append(parse_xml(f'<w:pBdr {_W_NS}><w:top w:val="double" w:sz="6" w:space="6" w:color="773535"/></w:pBdr>'))
    _style_run(f.add_run('Computer Networks\tPage '), size=10)
    field = OxmlElement('w:fldSimple')
    field.set(qn('w:instr'), 'PAGE')
    f._p.append(field)


def canonical_experiment(raw, profile=None):
    """Never accept client-supplied figures as proof of an actual simulator run."""
    return build_experiment(raw.get('aim', ''), raw.get('profile') or profile)


def build_cn_document(experiments, settings=None):
    settings = settings or {}
    doc = Document()
    configure_document(doc)
    student = settings.get('student')
    canonical = [canonical_experiment(raw, student) for raw in experiments]
    fig_tasks = [(exp, fig) for exp in canonical for fig in exp['figures']]
    if len(fig_tasks) > 1:
        with ThreadPoolExecutor(max_workers=min(8, len(fig_tasks))) as pool:
            list(pool.map(lambda pair: render_figure(pair[0], pair[1]), fig_tasks))
    for i, exp in enumerate(canonical, 1):
        add_experiment(doc, exp, i)
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf
