"""Convention-locked Word reports for Frontend and DBMS Project File modes."""

import base64
import binascii
import io

from PIL import Image, UnidentifiedImageError
from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .reports import ProjectContextError, _image_key
from .diagrams import ERD_SECTIONS, build_erd_figures


MAX_IMAGES = 16
MAX_IMAGE_BYTES = 1_000_000
MAX_TOTAL_IMAGE_BYTES = 2_500_000
MAX_IMAGE_PIXELS = 16_000_000
ALLOWED_IMAGE_TYPES = {'image/png': 'PNG', 'image/jpeg': 'JPEG'}


def _set_run_font(run, size=12, bold=False, italic=False):
    run.font.name = 'Times New Roman'
    run._element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), 'Times New Roman')
    run.font.size = Pt(size)
    run.bold = bold
    run.italic = italic


def _body(doc, text='', bold=False, align=WD_ALIGN_PARAGRAPH.JUSTIFY, spacing=1.5):
    paragraphs = str(text or '').split('\n\n') or ['']
    created = None
    for block in paragraphs:
        block = block.strip()
        if not block:
            continue
        created = doc.add_paragraph()
        created.alignment = align
        created.paragraph_format.line_spacing = spacing
        created.paragraph_format.space_after = Pt(6)
        _set_run_font(created.add_run(block), 12, bold)
    return created


def _heading(doc, text, level=1):
    paragraph = doc.add_paragraph(style=f'Heading {level}')
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    paragraph.paragraph_format.line_spacing = 1.5
    paragraph.paragraph_format.keep_with_next = True
    paragraph.paragraph_format.space_before = Pt(10 if level == 1 else 7)
    paragraph.paragraph_format.space_after = Pt(5)
    run = paragraph.add_run(text)
    _set_run_font(run, 16 if level == 1 else 14, True)
    return paragraph


def _bullet_list(doc, items):
    for item in items:
        paragraph = doc.add_paragraph(style='List Bullet')
        paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        paragraph.paragraph_format.line_spacing = 1.5
        paragraph.paragraph_format.space_after = Pt(3)
        _set_run_font(paragraph.add_run(str(item)), 12)


def _numbered_list(doc, items):
    for index, item in enumerate(items, 1):
        paragraph = doc.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        paragraph.paragraph_format.line_spacing = 1.5
        paragraph.paragraph_format.space_after = Pt(3)
        _set_run_font(paragraph.add_run(f'{index}. {item}'), 12)


def _code(doc, text):
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    paragraph.paragraph_format.line_spacing = 1
    paragraph.paragraph_format.left_indent = Cm(0.5)
    paragraph.paragraph_format.right_indent = Cm(0.5)
    paragraph.paragraph_format.space_after = Pt(7)
    shading = OxmlElement('w:shd')
    shading.set(qn('w:fill'), 'F2F2F2')
    paragraph._p.get_or_add_pPr().append(shading)
    _set_run_font(paragraph.add_run(str(text or '')), 12)
    return paragraph


def _caption(doc, text, size):
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.line_spacing = 1
    paragraph.paragraph_format.space_after = Pt(6)
    paragraph.paragraph_format.keep_with_next = True
    _set_run_font(paragraph.add_run(text), size, bold=False, italic=False)
    return paragraph


def _table(doc, headers, rows, caption, caption_size, counters):
    counters['table'] += 1
    _caption(doc, f"Table {counters['table']}: {caption}", caption_size)
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = 'Table Grid'
    table.autofit = True

    def fill_row(row, values, is_header):
        tr_pr = row._tr.get_or_add_trPr()
        tr_pr.append(OxmlElement('w:cantSplit'))
        if is_header:
            tr_pr.append(OxmlElement('w:tblHeader'))
        for cell, value in zip(row.cells, values):
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            paragraph = cell.paragraphs[0]
            paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
            paragraph.paragraph_format.line_spacing = 1
            paragraph.paragraph_format.space_after = Pt(2)
            text = str(value) if is_header else str(value or '')
            _set_run_font(paragraph.add_run(text), 12, is_header)

    fill_row(table.rows[0], headers, True)
    for row_values in rows:
        fill_row(table.add_row(), row_values, False)
    doc.add_paragraph('')
    return table


def _decode_images(raw_images):
    if raw_images is None:
        return {}
    if not isinstance(raw_images, list):
        raise ProjectContextError('images must be an array.')
    if len(raw_images) > MAX_IMAGES:
        raise ProjectContextError(f'No more than {MAX_IMAGES} screenshots can be exported at once.')

    total = 0
    decoded = {}
    for index, item in enumerate(raw_images):
        if not isinstance(item, dict):
            raise ProjectContextError(f'images[{index}] must be an object.')
        filename = str(item.get('filename') or '').strip()
        media_type = str(item.get('media_type') or '').strip().lower()
        payload = item.get('data_base64')
        if not filename or len(filename) > 260:
            raise ProjectContextError(f'images[{index}].filename is invalid.')
        if media_type not in ALLOWED_IMAGE_TYPES:
            raise ProjectContextError(f'images[{index}] must be PNG or JPEG.')
        if not isinstance(payload, str) or not payload:
            raise ProjectContextError(f'images[{index}].data_base64 is required.')
        if payload.startswith('data:'):
            payload = payload.split(',', 1)[-1]
        try:
            raw = base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError) as err:
            raise ProjectContextError(f'images[{index}] is not valid base64 image data.') from err
        if len(raw) > MAX_IMAGE_BYTES:
            raise ProjectContextError(f'{filename} exceeds the 1 MB image limit.')
        total += len(raw)
        if total > MAX_TOTAL_IMAGE_BYTES:
            raise ProjectContextError('Combined screenshots exceed the 2.5 MB export limit.')

        try:
            with io.BytesIO(raw) as raw_buf, Image.open(raw_buf) as image:
                if image.format != ALLOWED_IMAGE_TYPES[media_type]:
                    raise ProjectContextError(f'{filename} does not match its declared image type.')
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise ProjectContextError(f'{filename} has too many pixels.')
                image.load()
                image.thumbnail((1600, 1200))
                normalized_width, normalized_height = image.size
                target_mode = 'RGB' if media_type == 'image/jpeg' else ('RGBA' if image.mode == 'RGBA' else 'RGB')
                prepared = image if image.mode == target_mode else image.convert(target_mode)
                with io.BytesIO() as output:
                    if media_type == 'image/jpeg':
                        prepared.save(output, format='JPEG', quality=88)
                    else:
                        prepared.save(output, format='PNG', compress_level=1)
                    normalized = output.getvalue()
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as err:
            raise ProjectContextError(f'{filename} could not be verified as an image.') from err

        key = _image_key(filename)
        if key in decoded:
            raise ProjectContextError(f'Duplicate screenshot filename: {filename}.')
        decoded[key] = {
            'bytes': normalized,
            'filename': filename,
            'caption': str(item.get('caption') or '').strip()[:1_000],
            'section': str(item.get('section') or '').strip().lower()[:100],
            'use_case_id': str(item.get('use_case_id') or '').strip()[:100],
            'width': normalized_width,
            'height': normalized_height,
        }
    return decoded


def _canonicalize_images(report, images):
    declarations = {}

    def declare(filename, caption, section, use_case_id=''):
        key = _image_key(filename)
        if not key:
            return
        current = declarations.get(key, {})
        declarations[key] = {
            'filename': filename,
            'caption': caption or current.get('caption', ''),
            'section': section or current.get('section', ''),
            'use_case_id': use_case_id or current.get('use_case_id', ''),
        }

    context = report['context']
    for figure in context.get('figures', []):
        declare(figure['filename'], figure['caption'], figure['section'], figure['use_case_id'])
    if report['submode'] == 'frontend':
        for result in context['project']['results']:
            declare(result['screenshot_filename'], result['title'], 'results', result['id'])
    else:
        for use_case in context['dbms']['use_cases']:
            declare(
                use_case['screenshot_filename'], use_case['title'], 'use_case', use_case['id'],
            )

    undeclared = sorted(image['filename'] for key, image in images.items() if key not in declarations)
    if undeclared:
        raise ProjectContextError(
            'Uploaded images were not declared by the context pack: ' + ', '.join(undeclared)
        )
    missing = sorted(item['filename'] for key, item in declarations.items()
                     if key not in images and not (
                         report['submode'] == 'dbms' and item['section'].lower() in ERD_SECTIONS))
    if missing:
        raise ProjectContextError('Missing uploaded images declared by the context pack: ' + ', '.join(missing))

    for key, image in images.items():
        declaration = declarations[key]
        image['caption'] = declaration['caption'] or image['filename']
        image['section'] = declaration['section']
        image['use_case_id'] = declaration['use_case_id']
    return images


def _add_image(doc, image, caption, caption_size, counters):
    counters['figure'] += 1
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.keep_together = True
    paragraph.paragraph_format.keep_with_next = True
    with io.BytesIO(image['bytes']) as buffer:
        scale = min(15.4 / image['width'], 18.5 / image['height'])
        paragraph.add_run().add_picture(
            buffer,
            width=Cm(image['width'] * scale),
            height=Cm(image['height'] * scale),
        )
    caption_paragraph = _caption(doc, f"Figure {counters['figure']}: {caption}", caption_size)
    caption_paragraph.paragraph_format.keep_with_next = False


def _find_image(images, filename):
    key = _image_key(filename)
    return images.get(key) if key else None


def _add_screenshot_or_note(doc, images, used, filename, fallback_caption, caption_size, counters):
    image = _find_image(images, filename)
    if image:
        _add_image(doc, image, image['caption'] or fallback_caption or image['filename'], caption_size, counters)
        used.add(_image_key(image['filename']))
    elif filename:
        paragraph = _body(
            doc, f'Screenshot not supplied for export: {filename}',
            align=WD_ALIGN_PARAGRAPH.CENTER, spacing=1,
        )
        if paragraph:
            for run in paragraph.runs:
                run.italic = True


def _add_unmatched_images(doc, images, used, sections, caption_size, counters):
    for key, image in images.items():
        if key in used or image['section'] not in sections:
            continue
        _add_image(doc, image, image['caption'] or image['filename'], caption_size, counters)
        used.add(key)


def _configure_document(doc):
    section = doc.sections[0]
    section.page_width = Cm(21)
    section.page_height = Cm(29.7)
    section.top_margin = section.bottom_margin = section.left_margin = section.right_margin = Cm(2.54)

    for style_name, size, bold, align in (
        ('Normal', 12, False, WD_ALIGN_PARAGRAPH.JUSTIFY),
        ('List Bullet', 12, False, WD_ALIGN_PARAGRAPH.JUSTIFY),
        ('Heading 1', 16, True, WD_ALIGN_PARAGRAPH.LEFT),
        ('Heading 2', 14, True, WD_ALIGN_PARAGRAPH.LEFT),
        ('Heading 3', 14, True, WD_ALIGN_PARAGRAPH.LEFT),
    ):
        style = doc.styles[style_name]
        style.font.name = 'Times New Roman'
        style._element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), 'Times New Roman')
        style.font.size = Pt(size)
        style.font.bold = bold
        style.font.color.rgb = RGBColor(0, 0, 0)
        style.paragraph_format.line_spacing = 1.5
        style.paragraph_format.alignment = align

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_run_font(footer.add_run('Page '), 10)
    field = OxmlElement('w:fldSimple')
    field.set(qn('w:instr'), 'PAGE')
    field_run = OxmlElement('w:r')
    field_rpr = OxmlElement('w:rPr')
    field_rfonts = OxmlElement('w:rFonts')
    for attr in ('w:ascii', 'w:hAnsi', 'w:eastAsia'):
        field_rfonts.set(qn(attr), 'Times New Roman')
    field_sz = OxmlElement('w:sz')
    field_sz.set(qn('w:val'), '20')
    field_rpr.append(field_rfonts)
    field_rpr.append(field_sz)
    field_run.append(field_rpr)
    field.append(field_run)
    footer._p.append(field)

    settings = doc.settings._element
    update_fields = OxmlElement('w:updateFields')
    update_fields.set(qn('w:val'), 'true')
    settings.append(update_fields)


def _format_team_member(member):
    name = member.get('name') or ''
    roll = member.get('roll_number') or ''
    section = member.get('class_section') or ''
    line = name
    if roll:
        line = f'{line} ({roll})' if line else roll
    if section:
        line = f'{line} — {section}' if line else section
    return line


def _add_title_page(doc, report):
    student = report['student']
    for _ in range(3):
        doc.add_paragraph('')
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_run_font(paragraph.add_run(report['title'].upper()), 20, True)
    subtitle = {
        'dbms': 'DBMS PROJECT REPORT',
        'frontend': 'FRONTEND PROJECT REPORT',
    }.get(report.get('submode'), 'PROJECT REPORT')
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_run_font(paragraph.add_run(subtitle), 16, True)
    doc.add_paragraph('')

    team_members = [m for m in (student.get('team_members') or []) if _format_team_member(m)]
    if team_members:
        heading_p = doc.add_paragraph()
        heading_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_run_font(heading_p.add_run('Submitted by'), 12, True)
        for member in team_members:
            member_p = doc.add_paragraph()
            member_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            _set_run_font(member_p.add_run(_format_team_member(member)), 12)
        details = [
            ('Submitted to', student.get('submitted_to')),
            ('Course', student.get('course')),
            ('Department', student.get('department')),
            ('Institution', student.get('institution')),
            ('Academic Session', student.get('academic_session')),
        ]
    else:
        details = [
            ('Submitted by', student.get('name')),
            ('Roll Number', student.get('roll_number')),
            ('Class / Section', student.get('class_section')),
            ('Submitted to', student.get('submitted_to')),
            ('Course', student.get('course')),
            ('Department', student.get('department')),
            ('Institution', student.get('institution')),
            ('Academic Session', student.get('academic_session')),
        ]
    for label, value in details:
        if not value:
            continue
        paragraph = doc.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_run_font(paragraph.add_run(f'{label}: '), 12, True)
        _set_run_font(paragraph.add_run(value), 12)
    doc.add_page_break()


def _add_toc(doc):
    _heading(doc, 'Table of Contents', 1)
    paragraph = doc.add_paragraph()
    run = paragraph.add_run()
    _set_run_font(run, 12)
    begin = OxmlElement('w:fldChar')
    begin.set(qn('w:fldCharType'), 'begin')
    instruction = OxmlElement('w:instrText')
    instruction.set(qn('xml:space'), 'preserve')
    instruction.text = ' TOC \\o "1-2" \\h \\z \\u '
    separate = OxmlElement('w:fldChar')
    separate.set(qn('w:fldCharType'), 'separate')
    text = OxmlElement('w:t')
    text.text = 'Open in Word and update this field if the table of contents is not populated.'
    end = OxmlElement('w:fldChar')
    end.set(qn('w:fldCharType'), 'end')
    for element in (begin, instruction, separate, text, end):
        run._r.append(element)
    doc.add_page_break()


def _add_frontend(doc, report, images, counters):
    context = report['context']
    project = context['project']
    frontend = context['frontend']
    sections = report['report_sections']
    used = set()
    caption_size = 12

    _heading(doc, 'Abstract', 1)
    _body(doc, sections['abstract'])
    doc.add_page_break()
    _add_toc(doc)

    _heading(doc, '1. Introduction', 1)
    _heading(doc, '1.1 Background', 2)
    _body(doc, sections['introduction_background'])
    _heading(doc, '1.2 Objectives', 2)
    _numbered_list(doc, project['objectives'])
    _heading(doc, '1.3 Significance', 2)
    _body(doc, sections['introduction_significance'])

    doc.add_page_break()
    _heading(doc, '2. Problem Definition and Requirements', 1)
    _heading(doc, '2.1 Problem Statement', 2)
    _body(doc, sections['problem_definition'])
    requirement_number = 1
    for title, items in (
        ('Software Requirements', project['software_requirements']),
        ('Hardware Requirements', project['hardware_requirements']),
        ('Data Sets', project['datasets']),
    ):
        if items or title == 'Software Requirements':
            requirement_number += 1
            _heading(doc, f'2.{requirement_number} {title}', 2)
            _bullet_list(doc, items)

    doc.add_page_break()
    _heading(doc, '3. Proposed Design / Methodology', 1)
    _heading(doc, '3.1 Design and Methodology', 2)
    _body(doc, sections['design_methodology'])
    design_number = 1

    def design_heading(title):
        nonlocal design_number
        design_number += 1
        _heading(doc, f'3.{design_number} {title}', 2)

    for title, value in (
        ('Implementation Methodology', project['methodology']),
        ('System Architecture', project['architecture']),
    ):
        if value:
            design_heading(title)
            _body(doc, value)
    for title, items, headers, rows_fn, caption in (
        ('Technology Stack', frontend['stack'], ['Technology', 'Version', 'Purpose'],
         lambda rows: [[i['name'], i['version'], i['purpose']] for i in rows], 'Frontend Technology Stack'),
        ('File Structure', project['file_structure'], ['Path', 'Purpose'],
         lambda rows: [[i['path'], i['purpose']] for i in rows], 'Project File Structure'),
        ('Pages and Routes', frontend['pages'], ['Page', 'Route', 'Purpose'],
         lambda rows: [[i['name'], i['route'], i['purpose']] for i in rows], 'Application Pages and Routes'),
        ('Components / Modules', frontend['components'], ['Component', 'Source', 'Purpose'],
         lambda rows: [[i['name'], i['source_path'], i['purpose']] for i in rows], 'Major Frontend Components'),
    ):
        if items:
            design_heading(title)
            _table(doc, headers, rows_fn(items), caption, caption_size, counters)
    if frontend['state_management']:
        design_heading('State Management')
        _body(doc, frontend['state_management'])
    if frontend['api_integrations']:
        design_heading('API Integrations')
        _table(
            doc, ['Integration', 'Endpoint', 'Purpose'],
            [[item['name'], item['endpoint'], item['purpose']] for item in frontend['api_integrations']],
            'Frontend API Integrations', caption_size, counters,
        )
    for title, field in (
        ('Responsive Design', 'responsive_design'),
        ('Accessibility', 'accessibility'),
        ('Testing', 'testing'),
        ('Deployment', 'deployment'),
    ):
        if frontend[field]:
            design_heading(title)
            _body(doc, frontend[field])
    _add_unmatched_images(doc, images, used, {'design', 'architecture', 'methodology'}, caption_size, counters)

    doc.add_page_break()
    _heading(doc, '4. Results', 1)
    _body(doc, sections['results_summary'])
    for index, result in enumerate(project['results'], 1):
        if index > 1:
            doc.add_page_break()
        _heading(doc, f"4.{index} {result['title'] or 'Result'}", 2)
        _body(doc, result['description'])
        if result['evidence']:
            _bullet_list(doc, result['evidence'])
        _add_screenshot_or_note(
            doc, images, used, result['screenshot_filename'], result['title'], caption_size, counters,
        )
    _add_unmatched_images(doc, images, used, {'results', 'result', ''}, caption_size, counters)

    if project['references']:
        doc.add_page_break()
        _heading(doc, 'References', 1)
        _numbered_list(doc, project['references'])


def _entity_rows(entities):
    rows = []
    for entity in entities:
        if not entity['attributes']:
            rows.append([entity['name'], '', '', '', entity['description']])
            continue
        for attribute in entity['attributes']:
            rows.append([
                entity['name'], attribute['name'], attribute['data_type'],
                ' | '.join(part for part in (attribute['key'], attribute['constraints']) if part),
                attribute['description'],
            ])
    return rows


def _add_dbms(doc, report, images, counters):
    context = report['context']
    project = context['project']
    dbms = context['dbms']
    sections = report['report_sections']
    used = set()
    caption_size = 10

    _add_toc(doc)
    _heading(doc, '1. Introduction', 1)
    _body(doc, sections['introduction'])
    if project['objectives']:
        _heading(doc, '1.1 Objectives', 2)
        _numbered_list(doc, project['objectives'])

    doc.add_page_break()
    _heading(doc, '2. E-R Diagram', 1)
    _body(doc, sections['erd_description'])
    if any(image['section'].lower() in ERD_SECTIONS for image in images.values()):
        _add_unmatched_images(doc, images, used, ERD_SECTIONS, caption_size, counters)
    else:
        # API exports rebuild the canonical report first; submitted preview bytes
        # are never authoritative. Direct callers can omit previews altogether.
        diagrams = report.get('erd_diagrams') or build_erd_figures(dbms)
        for figure in diagrams:
            _add_image(doc, {
                'bytes': base64.b64decode(figure['data_url'].split(',', 1)[1], validate=True),
                'width': figure['width'], 'height': figure['height'],
            }, figure['caption'], caption_size, counters)
    _heading(doc, '2.1 Entities and Attributes', 2)
    _table(
        doc, ['Entity', 'Attribute', 'Data Type', 'Key / Constraints', 'Description'],
        _entity_rows(dbms['entities']), 'Entities and Attributes', caption_size, counters,
    )
    _heading(doc, '2.2 Relationships and Cardinality', 2)
    _table(
        doc, ['ID', 'From Entity', 'To Entity', 'Cardinality', 'Description'],
        [[f'R{index}', item['from_entity'], item['to_entity'], item['cardinality'], item['description']]
         for index, item in enumerate(dbms['relationships'], 1)],
        'Entity Relationships', caption_size, counters,
    )

    doc.add_page_break()
    _heading(doc, '3. Database Schema', 1)
    _body(doc, sections['schema_description'])
    schema_number = 0
    if dbms['database_engine']:
        schema_number += 1
        _heading(doc, f'3.{schema_number} Database Platform', 2)
        platform = dbms['database_engine']
        if dbms['database_version']:
            platform += f" {dbms['database_version']}"
        _body(doc, platform)
    if dbms['normalization']:
        schema_number += 1
        _heading(doc, f'3.{schema_number} Normalization', 2)
        _body(doc, dbms['normalization'])
    for table in dbms['tables']:
        schema_number += 1
        _heading(doc, f"3.{schema_number} {table['name']} Table", 2)
        _body(doc, table['purpose'])
        _table(
            doc, ['Column', 'Data Type', 'Constraints', 'References', 'Description'],
            [[column['name'], column['data_type'], column['constraints'],
              column['references'], column['description']] for column in table['columns']],
            f"Schema of {table['name']}", caption_size, counters,
        )
    schema_number += 1
    _heading(doc, f'3.{schema_number} Database Definition SQL', 2)
    _code(doc, dbms['schema_sql'])

    doc.add_page_break()
    _heading(doc, '4. Use Cases (Problem Statements)', 1)
    _body(doc, sections['use_cases_introduction'])
    for index, use_case in enumerate(dbms['use_cases'], 1):
        if index > 1:
            doc.add_page_break()
        _heading(doc, f"4.{index} {use_case['title']}", 2)
        _body(doc, use_case['problem_statement'])
        if use_case['concepts_covered']:
            paragraph = doc.add_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            paragraph.paragraph_format.line_spacing = 1.5
            paragraph.paragraph_format.space_after = Pt(6)
            _set_run_font(paragraph.add_run('Concepts Covered: '), 12, True)
            _set_run_font(paragraph.add_run(', '.join(use_case['concepts_covered'])), 12)
        _heading(doc, 'a. SQL Query', 3)
        _code(doc, use_case['sql'])
        _heading(doc, 'b. Screenshot / Output', 3)
        _body(doc, use_case['output_description'])
        _add_screenshot_or_note(
            doc, images, used, use_case['screenshot_filename'], use_case['title'], caption_size, counters,
        )
    _add_unmatched_images(doc, images, used, {'use_case', 'use case', 'results', ''}, caption_size, counters)


def build_project_document(report, raw_images=None):
    images = _canonicalize_images(report, _decode_images(raw_images))
    doc = Document()
    _configure_document(doc)
    _add_title_page(doc, report)
    counters = {'table': 0, 'figure': 0}
    if report['submode'] == 'frontend':
        _add_frontend(doc, report, images, counters)
    elif report['submode'] == 'dbms':
        _add_dbms(doc, report, images, counters)
    else:
        raise ProjectContextError(f"Unsupported report sub-mode: {report['submode']}.")

    buffer = io.BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return buffer
