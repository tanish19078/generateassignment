"""E-R figures drawn from validated facts, without a model, browser or executable."""

import base64
import json
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from fast_canvas import FastCanvas, Palette, make_ramp_sprite


ERD_SECTIONS = frozenset(('erd', 'e-r diagram'))
WIDTH = 1400
CARD_WIDTH = 450
X_LEFT = 48
X_RIGHT = WIDTH - 48 - CARD_WIDTH  # 902 -> 404px central routing corridor
ROW_GAP = 32
HEADER_TOP = 94
LEGEND_HEIGHT = 54
MAX_HEIGHT = 1400
MAX_ENTITIES_PER_FIGURE = 6
MAX_RELATIONSHIPS_PER_FIGURE = 8
MAX_SELF_LOOPS_PER_FIGURE = 4

INK = '#183047'
CARD_BORDER = '#1e3a5f'
EDGE = '#475e74'
MUTED = '#64748b'
SHADOW = '#e6edf3'
KEY_BG = '#f8fafc'
DIVIDER = '#dbe4ee'
PILL_BG = '#f1f6fa'
PILL_BORDER = '#94a3b8'

_ERD_PALETTE = Palette()
_C_WHITE = _ERD_PALETTE.add_color('white', '#ffffff')
_C_INK = _ERD_PALETTE.add_color('ink', INK)
_C_CARD_BORDER = _ERD_PALETTE.add_color('card_border', CARD_BORDER)
_C_EDGE = _ERD_PALETTE.add_color('edge', EDGE)
_C_MUTED = _ERD_PALETTE.add_color('muted', MUTED)
_C_SHADOW = _ERD_PALETTE.add_color('shadow', SHADOW)
_C_KEY_BG = _ERD_PALETTE.add_color('key_bg', KEY_BG)
_C_DIVIDER = _ERD_PALETTE.add_color('divider', DIVIDER)
_C_PILL_BG = _ERD_PALETTE.add_color('pill_bg', PILL_BG)
_C_PILL_BORDER = _ERD_PALETTE.add_color('pill_border', PILL_BORDER)
_C_PK_BG = _ERD_PALETTE.add_color('pk_bg', '#fef3c7')
_C_PK_BD = _ERD_PALETTE.add_color('pk_bd', '#d97706')
_C_FK_BG = _ERD_PALETTE.add_color('fk_bg', '#e0f2fe')
_C_FK_BD = _ERD_PALETTE.add_color('fk_bd', '#0284c7')
_C_PKFK_BG = _ERD_PALETTE.add_color('pkfk_bg', '#e0e7ff')
_C_PKFK_BD = _ERD_PALETTE.add_color('pkfk_bd', '#4f46e5')
_C_DEF_BG = _ERD_PALETTE.add_color('def_bg', '#e2e8f0')

_ERD_PALETTE.add_ramp('ink_on_white', '#ffffff', INK, steps=16)
_ERD_PALETTE.add_ramp('ink_on_key', KEY_BG, INK, steps=16)
_ERD_PALETTE.add_ramp('muted_on_white', '#ffffff', MUTED, steps=16)
_ERD_PALETTE.add_ramp('muted_on_key', KEY_BG, MUTED, steps=16)
_ERD_PALETTE.add_ramp('white_on_ink', INK, '#ffffff', steps=16)
_ERD_PALETTE.add_ramp('ink_on_pill', PILL_BG, INK, steps=16)
_ERD_PALETTE.add_ramp('edge_on_white', '#ffffff', EDGE, steps=16)
_ERD_PALETTE.add_ramp('pk_text', '#fef3c7', '#92400e', steps=12)
_ERD_PALETTE.add_ramp('fk_text', '#e0f2fe', '#075985', steps=12)
_ERD_PALETTE.add_ramp('pkfk_text', '#e0e7ff', '#3730a3', steps=12)
_ERD_PALETTE.add_ramp('def_text', '#e2e8f0', INK, steps=12)

_BADGE_STYLES = {
    'PK': (_C_PK_BG, _C_PK_BD, 'pk_text'),
    'FK': (_C_FK_BG, _C_FK_BD, 'fk_text'),
    'PK/FK': (_C_PKFK_BG, _C_PKFK_BD, 'pkfk_text'),
}

_DIAGRAM_LANGUAGES = frozenset(('mermaid', 'plantuml', 'puml', 'dot', 'graphviz', 'dbml'))
_DIAGRAM_MARKER_RE = re.compile(
    r'^\s*(?:erDiagram\b|(?:flowchart|graph)\s+(?:TD|TB|LR|RL|BT)\b|'
    r'@start(?:uml|erd)\b|(?:di)?graph\s+[^\n]*\{|Table\s+\S+\s*\{)', re.I | re.M)
_FENCE_RE = re.compile(r'```([\w-]*)[^\S\n]*\n(.*?)(?:```|\Z)', re.S)
_PLANTUML_RE = re.compile(r'@start(?:uml|erd)\b.*?(?:@end(?:uml|erd)\b|\Z)', re.S | re.I)
_CROWS_FOOT_RE = re.compile(r'[|o}{][-.]+[|o}{]')
_BLOCK_OPEN_RE = re.compile(r'^\s*(?:"[^"]+"|[\w.-]+)\s*\{')
_EDGE_LINE_RE = re.compile(r'[|o}{][-.]+[|o}{]|-->|---|\[[^\]]*\].*--')
_PK_RE = re.compile(r'\bPK\b|\bPRIMARY\s+KEY\b')
_FK_RE = re.compile(r'\bFK\b|\bFOREIGN\s+KEY\b')
_CARD_TOKEN = r'(?:\d+(?:\.\.(?:\d+|\*))?|[MN*]|one|many)'
_CARDINALITY_RE = re.compile(rf'^\s*({_CARD_TOKEN})\s*(?::|[- ]to[- ])\s*({_CARD_TOKEN})(?=\s|\(|$)', re.I)
_WORD_RE = re.compile(r'[A-Za-z0-9]+')
_GENERIC_REL_PHRASES = frozenset(('documented relationship', 'relationship', 'relates to', 'related to'))
_STOP_WORDS = frozenset(('a', 'an', 'the', 'each', 'every', 'one', 'many', 'can', 'may', 'must', 'is', 'are', 'to', 'of', 'in', 'on', 'for', 'with', 'by', 'from', 'their', 'its', 'that', 'which', 'through'))


def strip_diagram_source(text):
    """Remove recognized diagram blocks, preserving prose around them.

    This deliberately does not interpret diagram code. The validated entities
    and relationships, rather than arbitrary generated syntax, define the figure.
    """
    def fence(match):
        language, body = match.group(1).lower(), match.group(2)
        if language in _DIAGRAM_LANGUAGES or _DIAGRAM_MARKER_RE.search(body):
            return ''
        return match.group(0)

    cleaned = _FENCE_RE.sub(fence, str(text or ''))
    cleaned = _PLANTUML_RE.sub('', cleaned)
    lines = []
    in_diagram = False
    depth = 0
    for line in cleaned.splitlines():
        if _CROWS_FOOT_RE.search(line):
            in_diagram = True
            continue
        if _DIAGRAM_MARKER_RE.match(line):
            in_diagram = True
            depth = line.count('{') - line.count('}') if 'erDiagram' not in line else 0
            continue
        if in_diagram:
            if depth > 0:
                depth += line.count('{') - line.count('}')
                continue
            if not line.strip() or line.lstrip().startswith(('%%', '//', 'direction ', 'Ref:')):
                continue
            if _BLOCK_OPEN_RE.match(line):
                depth = line.count('{') - line.count('}')
                continue
            if _EDGE_LINE_RE.search(line):
                continue
            in_diagram = False
        lines.append(line)
    return '\n'.join(lines).strip()


def erd_prose(text, dbms):
    cleaned = strip_diagram_source(text)
    if cleaned or not str(text or '').strip():
        return cleaned
    return (
        f"The database model contains {len(dbms['entities'])} entities with their documented "
        f"attributes and keys. The E-R figures show the {len(dbms['relationships'])} supplied "
        'relationships and their cardinalities. Complete attribute details and relationship '
        'descriptions accompany the diagrams.'
    )


def plan_erd_figures(dbms):
    """Partition entities and relationships into unified Crow's-Foot figures.

    Small and typical schemas render as a single unified diagram. Larger schemas
    split into connected clusters so every entity and relationship R1..Rk appears
    with zero omissions.
    """
    all_entity_names = [entity['name'] for entity in dbms['entities']]
    order = {name: index for index, name in enumerate(all_entity_names)}
    relationships = [dict(item, id=f'R{index + 1}')
                     for index, item in enumerate(dbms['relationships'])]
    cross = [item for item in relationships if item['from_entity'] != item['to_entity']]
    loops = [item for item in relationships if item['from_entity'] == item['to_entity']]

    if (len(all_entity_names) <= MAX_ENTITIES_PER_FIGURE
            and len(relationships) <= MAX_RELATIONSHIPS_PER_FIGURE
            and len(loops) <= 2):
        return [{'kind': 'schema', 'entities': all_entity_names, 'relationships': relationships}]

    plans = []
    remaining = list(cross)
    placed_entities = set()

    while remaining:
        degree = Counter(name for item in remaining for name in (item['from_entity'], item['to_entity']))
        hub = max(degree, key=lambda name: (degree[name], -order[name]))
        cluster_entities = [hub]
        cluster_set = {hub}
        cluster_rels = []

        incident = [item for item in remaining if hub in (item['from_entity'], item['to_entity'])]
        for item in incident:
            if len(cluster_rels) >= MAX_RELATIONSHIPS_PER_FIGURE:
                break
            other = item['to_entity'] if item['from_entity'] == hub else item['from_entity']
            if other not in cluster_set and len(cluster_entities) >= MAX_ENTITIES_PER_FIGURE:
                continue
            if other not in cluster_set:
                cluster_entities.append(other)
                cluster_set.add(other)
            cluster_rels.append(item)

        picked_ids = {item['id'] for item in cluster_rels}
        for item in remaining:
            if len(cluster_rels) >= MAX_RELATIONSHIPS_PER_FIGURE:
                break
            if item['id'] not in picked_ids and item['from_entity'] in cluster_set and item['to_entity'] in cluster_set:
                cluster_rels.append(item)
                picked_ids.add(item['id'])

        plans.append({'kind': 'schema', 'entities': cluster_entities, 'relationships': cluster_rels})
        placed_entities.update(cluster_set)
        remaining = [item for item in remaining if item['id'] not in picked_ids]

    for start in range(0, len(loops), MAX_SELF_LOOPS_PER_FIGURE):
        subset = loops[start:start + MAX_SELF_LOOPS_PER_FIGURE]
        names = list(dict.fromkeys(item['from_entity'] for item in subset))
        plans.append({'kind': 'self', 'entities': names, 'relationships': subset})
        placed_entities.update(names)

    isolated = [name for name in all_entity_names if name not in placed_entities]
    for start in range(0, len(isolated), MAX_ENTITIES_PER_FIGURE):
        plans.append({'kind': 'entities', 'entities': isolated[start:start + MAX_ENTITIES_PER_FIGURE],
                      'relationships': []})
    return plans


@lru_cache(maxsize=32)
def _font(size, bold=False):
    names = [
        Path('/usr/share/fonts/truetype/dejavu') / ('DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf'),
        Path('/usr/share/fonts/truetype/liberation2') / ('LiberationSans-Bold.ttf' if bold else 'LiberationSans-Regular.ttf'),
        Path('C:/Windows/Fonts') / ('arialbd.ttf' if bold else 'arial.ttf'),
    ]
    for path in names:
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default(size=size)


@lru_cache(maxsize=2)
def _crows_foot_sprite(direction):
    """Pre-render a 4x supersampled 20x20 anti-aliased horizontal crow's-foot P-mode sprite."""
    s = 4
    w, h = 20, 20
    with Image.new('L', (w * s, h * s), 0) as hi:
        dr = ImageDraw.Draw(hi)
        cy = (h // 2) * s
        bx = 0 if direction == 1 else (w * s - 1)
        jx = 18 * s if direction == 1 else 2 * s
        for dy in (-8, 0, 8):
            dr.line(((jx, cy), (bx, cy + dy * s)), fill=255, width=2 * s)
        with hi.resize((w, h), Image.Resampling.LANCZOS) as lo:
            return make_ramp_sprite(lo, _ERD_PALETTE, 'edge_on_white')


@lru_cache(maxsize=1)
def _legend_strip():
    """Render the bottom legend strip once into a P-mode Image matching _ERD_PALETTE."""
    canvas = FastCanvas(WIDTH, LEGEND_HEIGHT, _ERD_PALETTE, _C_WHITE)
    canvas.draw.line((48, 0, WIDTH - 48, 0), fill=_C_DIVIDER, width=1)
    cy = LEGEND_HEIGHT // 2
    cx = 48
    lfont = _font(12)
    bfont = _font(10, True)

    for badge, label in (('PK', 'Primary Key'), ('FK', 'Foreign Key')):
        bg, bd, ramp = _BADGE_STYLES[badge]
        canvas.draw.rounded_rectangle((cx, cy - 9, cx + 28, cy + 9), radius=4, fill=bg, outline=bd, width=1)
        canvas.text(bfont, ramp, cx + 14, cy, badge, anchor='mm')
        cx += 36
        _, _, lw, _ = canvas.text(lfont, 'muted_on_white', cx, cy, label, anchor='lm')
        cx += lw + 26

    canvas.draw.line((cx, cy, cx + 22, cy), fill=_C_EDGE, width=2)
    canvas.draw.line((cx + 16, cy - 7, cx + 16, cy + 7), fill=_C_EDGE, width=2)
    cx += 28
    _, _, lw, _ = canvas.text(lfont, 'muted_on_white', cx, cy, 'One (1)', anchor='lm')
    cx += lw + 26

    canvas.draw.line((cx, cy, cx + 8, cy), fill=_C_EDGE, width=2)
    canvas.im.paste(_crows_foot_sprite(-1), (cx + 6, cy - 10))
    cx += 32
    canvas.text(lfont, 'muted_on_white', cx, cy, 'Many (N)', anchor='lm')

    note = 'R# labels match the Relationship Table; repeated names denote the same entity.'
    canvas.text(lfont, 'muted_on_white', WIDTH - 48, cy, note, anchor='rm')
    return canvas.im


def _key_label(attribute):
    text = f"{attribute.get('key', '')} {attribute.get('constraints', '')}".upper()
    keys = []
    if _PK_RE.search(text):
        keys.append('PK')
    if _FK_RE.search(text):
        keys.append('FK')
    if not keys and attribute.get('key'):
        return attribute['key']
    return '/'.join(keys)


def _key_rank(key):
    if key == 'PK':
        return 0
    if key == 'PK/FK':
        return 1
    if key == 'FK':
        return 2
    if key:
        return 3
    return 4


def _cardinalities(value):
    match = _CARDINALITY_RE.match(value)
    if not match:
        return '', ''
    return tuple({'one': '1', 'many': 'N'}.get(part.lower(), part.upper()) for part in match.groups())


def _short_relation_label(relationship):
    rid = relationship['id']
    desc = ' '.join(str(relationship.get('description') or '').split()).strip(' .,:;-')
    if not desc or desc.lower() in _GENERIC_REL_PHRASES:
        return rid
    entity_words = set()
    for field in ('from_entity', 'to_entity'):
        for w in _WORD_RE.findall(str(relationship.get(field) or '').lower()):
            entity_words.add(w)
            entity_words.add(w + 's')
            entity_words.add(w + 'es')
            if w.endswith('y') and len(w) > 2:
                entity_words.add(w[:-1] + 'ies')
            if w.endswith('s') and len(w) > 2:
                entity_words.add(w[:-1])
    words = []
    for raw in desc.split():
        cleaned = raw.strip('.,;:()[]{}"\'')
        low = cleaned.lower()
        if not cleaned or low in _STOP_WORDS or low in entity_words:
            continue
        words.append(cleaned)
        if len(words) == 2:
            break
    if not words:
        return rid
    phrase = words[0] if len(' '.join(words)) > 12 else ' '.join(words)
    if len(phrase) > 14:
        phrase = phrase[:13].rstrip() + '.'
    return f'{rid} · {phrase}'


def _sorted_attributes(entity):
    keyed = [(index, _key_label(attr), attr) for index, attr in enumerate(entity.get('attributes') or [])]
    keyed.sort(key=lambda item: (_key_rank(item[1]), item[0]))
    return keyed


def _card_height(entity, max_attrs):
    attrs = _sorted_attributes(entity)
    shown = attrs[:max_attrs]
    key_count = sum(1 for _, key, _ in shown if key)
    regular_count = len(shown) - key_count
    header_h = 48
    body_h = key_count * 28 + regular_count * 26
    if key_count and regular_count:
        body_h += 8
    if not shown:
        body_h = 28
    footer_h = 24 if len(attrs) > max_attrs else 10
    return max(112, header_h + body_h + footer_h + 6)


def _assign_columns(entity_names, relationships):
    """Assign up to 6 entities into balanced Left/Right columns maximizing cross-edges."""
    if len(entity_names) <= 1:
        return list(entity_names), []
    adj = defaultdict(Counter)
    for rel in relationships:
        a, b = rel['from_entity'], rel['to_entity']
        if a != b:
            adj[a][b] += 1
            adj[b][a] += 1

    max_per_col = (len(entity_names) + 1) // 2
    degree_order = sorted(entity_names, key=lambda n: (-sum(adj[n].values()), entity_names.index(n)))
    left, right = [], []

    for name in degree_order:
        left_links = sum(adj[name][other] for other in left)
        right_links = sum(adj[name][other] for other in right)
        can_left = len(left) < max_per_col
        can_right = len(right) < max_per_col
        if can_left and can_right:
            if left_links < right_links:
                choose_left = True
            elif right_links < left_links:
                choose_left = False
            else:
                choose_left = len(left) <= len(right)
        else:
            choose_left = can_left
        (left if choose_left else right).append(name)

    idx = {name: i for i, name in enumerate(entity_names)}
    left.sort(key=lambda n: idx[n])
    right.sort(key=lambda n: idx[n])
    return left, right


def _draw_card(canvas, entity, x, y, width, height, max_attrs):
    draw = canvas.draw
    draw.rounded_rectangle((x + 3, y + 4, x + width + 3, y + height + 4), radius=10, fill=_C_SHADOW)
    draw.rounded_rectangle((x, y, x + width, y + height), radius=10, fill=_C_WHITE, outline=_C_CARD_BORDER, width=2)
    header_h = 48
    draw.rounded_rectangle((x, y, x + width, y + header_h), radius=10, fill=_C_INK)
    draw.rectangle((x, y + header_h - 14, x + width, y + header_h), fill=_C_INK)

    name = entity['name']
    header_font = _font(18, True)
    fitted = canvas.fit_text(header_font, 'white_on_ink', name, width - 28)
    if fitted != name:
        small_hdr = _font(15, True)
        first = canvas.fit_text(small_hdr, 'white_on_ink', name, width - 28)
        cut = len(first.removesuffix('...'))
        canvas.text(small_hdr, 'white_on_ink', x + 14, y + 6, name[:cut])
        canvas.text(small_hdr, 'white_on_ink', x + 14, y + 25,
                    canvas.fit_text(small_hdr, 'white_on_ink', name[cut:], width - 28))
    else:
        canvas.text(header_font, 'white_on_ink', x + 14, y + 13, name)

    attrs = _sorted_attributes(entity)
    shown = attrs[:max_attrs]
    key_rows = [(k, a) for _, k, a in shown if k]
    reg_rows = [(k, a) for _, k, a in shown if not k]

    cursor_y = y + header_h
    if key_rows:
        draw.rectangle((x + 2, cursor_y, x + width - 2, cursor_y + len(key_rows) * 28 + 4), fill=_C_KEY_BG)

    attr_font = _font(14)
    attr_bold = _font(14, True)
    type_font = _font(13)
    badge_font = _font(10, True)

    def draw_attr_row(key, attr, row_y, row_h, on_key_bg):
        ink_ramp = 'ink_on_key' if on_key_bg else 'ink_on_white'
        muted_ramp = 'muted_on_key' if on_key_bg else 'muted_on_white'
        text_x = x + 14
        if key:
            bg, bd, ramp = _BADGE_STYLES.get(key, (_C_DEF_BG, _C_MUTED, 'def_text'))
            pill_w = 46 if '/' in key else 30
            pill_h = 18
            py = row_y + (row_h - pill_h) // 2
            draw.rounded_rectangle((text_x, py, text_x + pill_w, py + pill_h), radius=4, fill=bg, outline=bd, width=1)
            canvas.text(badge_font, ramp, text_x + pill_w / 2, py + pill_h / 2, key, anchor='mm')
            text_x += pill_w + 8

        dtype = str(attr.get('data_type') or '').strip()
        dtype_text = canvas.fit_text(type_font, muted_ramp, dtype, 125) if dtype else ''
        dtype_w = canvas.text_width(type_font, muted_ramp, dtype_text) if dtype_text else 0
        avail_name = (x + width - 14) - text_x - (dtype_w + 12 if dtype_text else 0)
        is_pk = 'PK' in key
        nfont = attr_bold if is_pk else attr_font
        aname = canvas.fit_text(nfont, ink_ramp, attr.get('name', ''), max(40, avail_name))
        cy = row_y + row_h // 2
        _, _, nw, _ = canvas.text(nfont, ink_ramp, text_x, cy, aname, anchor='lm')
        if is_pk and nw:
            draw.line((text_x, cy + 8, text_x + nw, cy + 8), fill=_C_INK, width=1)
        if dtype_text:
            canvas.text(type_font, muted_ramp, x + width - 14, cy, dtype_text, anchor='rm')

    cursor_y += 2
    for key, attr in key_rows:
        draw_attr_row(key, attr, cursor_y, 28, True)
        cursor_y += 28
    if key_rows and reg_rows:
        cursor_y += 4
        draw.line((x + 12, cursor_y, x + width - 12, cursor_y), fill=_C_DIVIDER, width=1)
        cursor_y += 4
    for key, attr in reg_rows:
        draw_attr_row(key, attr, cursor_y, 26, False)
        cursor_y += 26

    if not shown:
        canvas.text(_font(12), 'muted_on_white', x + 14, cursor_y + 12,
                    'Attributes documented in Entity Table', anchor='lm')
    elif len(attrs) > max_attrs:
        remaining = len(attrs) - max_attrs
        note = f'+ {remaining} more attribute{"s" if remaining != 1 else ""} (see Entity Table)'
        canvas.text(_font(11), 'muted_on_white', x + 14, y + height - 13, note, anchor='lm')


def _draw_endpoint_h(canvas, border_x, y, direction, cardinality):
    if not cardinality:
        return
    iy = int(round(y))
    if cardinality in ('M', 'N', '*'):
        sprite = _crows_foot_sprite(direction)
        px = int(border_x + 1) if direction == 1 else int(border_x - 21)
        canvas.im.paste(sprite, (px, iy - 10))
    elif cardinality == '1':
        tick_x = border_x + direction * 12
        canvas.draw.line((tick_x, iy - 9, tick_x, iy + 9), fill=_C_EDGE, width=2)

    label_x = border_x + direction * 30
    label_y = iy - 14
    lfont = _font(12, True)
    lw = canvas.text_width(lfont, 'ink_on_white', cardinality)
    half_w = lw / 2 + 4
    canvas.draw.rectangle((label_x - half_w, label_y - 8, label_x + half_w, label_y + 8), fill=_C_WHITE)
    canvas.text(lfont, 'ink_on_white', label_x, label_y, cardinality, anchor='mm')


def _draw_pill(canvas, x, y, text, clamp_corridor=True):
    pfont = _font(12, True)
    tw = canvas.text_width(pfont, 'ink_on_pill', text)
    pw = max(44, tw + 18)
    ph = 24
    if clamp_corridor:
        min_x = X_LEFT + CARD_WIDTH + 46 + pw / 2
        max_x = X_RIGHT - 46 - pw / 2
        if min_x <= max_x:
            x = max(min_x, min(max_x, x))
    canvas.draw.rounded_rectangle((x - pw / 2, y - ph / 2, x + pw / 2, y + ph / 2),
                                  radius=12, fill=_C_PILL_BG, outline=_C_PILL_BORDER, width=1)
    canvas.text(pfont, 'ink_on_pill', x, y, text, anchor='mm')


def _layout_schema(entities, plan):
    names = plan['entities']
    left_names, right_names = _assign_columns(names, plan['relationships'])
    for max_attrs in (6, 5, 4, 3):
        left_h = {n: _card_height(entities[n], max_attrs) for n in left_names}
        right_h = {n: _card_height(entities[n], max_attrs) for n in right_names}
        total_left = sum(left_h.values()) + max(0, len(left_names) - 1) * ROW_GAP
        total_right = sum(right_h.values()) + max(0, len(right_names) - 1) * ROW_GAP
        body_h = max(total_left, total_right, 160)
        height = HEADER_TOP + body_h + 36 + LEGEND_HEIGHT
        if height <= MAX_HEIGHT or max_attrs == 3:
            boxes = {}
            y = HEADER_TOP + (body_h - total_left) // 2
            for n in left_names:
                boxes[n] = (X_LEFT, y, CARD_WIDTH, left_h[n], 'L')
                y += left_h[n] + ROW_GAP
            y = HEADER_TOP + (body_h - total_right) // 2
            for n in right_names:
                boxes[n] = (X_RIGHT, y, CARD_WIDTH, right_h[n], 'R')
                y += right_h[n] + ROW_GAP
            return boxes, height, max_attrs
    return {}, 400, 3


def _stagger_pills(pills):
    placed = []
    for x, y, text in pills:
        cy = y
        for _ in range(10):
            if not any(abs(x - px) < 110 and abs(cy - py) < 28 for px, py, _ in placed):
                break
            cy += 28
        placed.append((x, cy, text))
    return placed


def _draw_schema_connectors(canvas, boxes, relationships):
    draw = canvas.draw
    ports_by_entity = defaultdict(list)
    for idx, rel in enumerate(relationships):
        a, b = rel['from_entity'], rel['to_entity']
        if a == b:
            ports_by_entity[a].append((idx, 'self_a'))
            ports_by_entity[a].append((idx, 'self_b'))
        else:
            ports_by_entity[a].append((idx, 'from'))
            ports_by_entity[b].append((idx, 'to'))

    port_y = {}
    for name, entries in ports_by_entity.items():
        x, y, w, h, side = boxes[name]

        def sort_key(entry):
            r_idx, role = entry
            rel = relationships[r_idx]
            if role in ('self_a', 'self_b'):
                return (y + h / 2, 0 if role == 'self_a' else 1, r_idx)
            other = rel['to_entity'] if role == 'from' else rel['from_entity']
            oy = boxes[other][1] + boxes[other][3] / 2
            return (oy, 0, r_idx)

        ordered = sorted(entries, key=sort_key)
        usable_top = y + 58
        usable_bot = y + h - 18
        count = len(ordered)
        for pos, entry in enumerate(ordered):
            port_y[(name, entry[0], entry[1])] = usable_top + (usable_bot - usable_top) * (pos + 1) / (count + 1)

    cross_indices = [i for i, r in enumerate(relationships)
                     if r['from_entity'] != r['to_entity'] and boxes[r['from_entity']][4] != boxes[r['to_entity']][4]]
    same_l = [i for i, r in enumerate(relationships)
              if r['from_entity'] != r['to_entity'] and boxes[r['from_entity']][4] == 'L' and boxes[r['to_entity']][4] == 'L']
    same_r = [i for i, r in enumerate(relationships)
              if r['from_entity'] != r['to_entity'] and boxes[r['from_entity']][4] == 'R' and boxes[r['to_entity']][4] == 'R']
    self_indices = [i for i, r in enumerate(relationships) if r['from_entity'] == r['to_entity']]

    pills = []

    for idx, rel in enumerate(relationships):
        a, b = rel['from_entity'], rel['to_entity']
        card_a, card_b = _cardinalities(rel['cardinality'])
        label = _short_relation_label(rel)

        if a == b:
            x, y, w, h, side = boxes[a]
            slot = self_indices.index(idx)
            ay = port_y[(a, idx, 'self_a')]
            by = port_y[(a, idx, 'self_b')]
            if side == 'L':
                bx, loop_x, direction = x + w, x + w + 80 + slot * 36, 1
            else:
                bx, loop_x, direction = x, x - 80 - slot * 36, -1
            draw.line([(bx, ay), (loop_x, ay), (loop_x, by), (bx, by)], fill=_C_EDGE, width=2)
            _draw_endpoint_h(canvas, bx, ay, direction, card_a)
            _draw_endpoint_h(canvas, bx, by, direction, card_b)
            pills.append((loop_x, (ay + by) / 2, label))
            continue

        ax_box, _, aw, _, side_a = boxes[a]
        bx_box, _, bw, _, side_b = boxes[b]
        ay = port_y[(a, idx, 'from')]
        by = port_y[(b, idx, 'to')]

        if side_a != side_b:
            slot = cross_indices.index(idx)
            span = len(cross_indices)
            mid_x = 700 if span == 1 else 585 + (230 * slot) / (span - 1)
            ax = (ax_box + aw) if side_a == 'L' else ax_box
            bx = (bx_box + bw) if side_b == 'L' else bx_box
            dir_a = 1 if side_a == 'L' else -1
            dir_b = 1 if side_b == 'L' else -1
            draw.line([(ax, ay), (mid_x, ay), (mid_x, by), (bx, by)], fill=_C_EDGE, width=2)
            _draw_endpoint_h(canvas, ax, ay, dir_a, card_a)
            _draw_endpoint_h(canvas, bx, by, dir_b, card_b)
            pills.append((mid_x, (ay + by) / 2, label))
        elif side_a == 'L':
            slot = same_l.index(idx)
            ax = ax_box + aw
            bx = bx_box + bw
            ch_x = ax + 56 + slot * 26
            draw.line([(ax, ay), (ch_x, ay), (ch_x, by), (bx, by)], fill=_C_EDGE, width=2)
            _draw_endpoint_h(canvas, ax, ay, 1, card_a)
            _draw_endpoint_h(canvas, bx, by, 1, card_b)
            pills.append((ch_x, (ay + by) / 2, label))
        else:
            slot = same_r.index(idx)
            ax = ax_box
            bx = bx_box
            ch_x = ax - 56 - slot * 26
            draw.line([(ax, ay), (ch_x, ay), (ch_x, by), (bx, by)], fill=_C_EDGE, width=2)
            _draw_endpoint_h(canvas, ax, ay, -1, card_a)
            _draw_endpoint_h(canvas, bx, by, -1, card_b)
            pills.append((ch_x, (ay + by) / 2, label))

    for px, py, text in _stagger_pills(pills):
        _draw_pill(canvas, px, py, text)


@lru_cache(maxsize=128)
def _render_erd_figure_cached(cache_key):
    entities, plan, number, count = json.loads(cache_key)
    title = 'E-R Diagram' if count == 1 else f'E-R Diagram {number} of {count}'

    if plan['kind'] == 'self':
        rows = len(plan['relationships'])
        card_h = 190
        step = card_h + 32
        height = min(HEADER_TOP + max(rows, 1) * step + 16 + LEGEND_HEIGHT, MAX_HEIGHT)
        canvas = FastCanvas(WIDTH, height, _ERD_PALETTE, _C_WHITE)
        canvas.text(_font(26, True), 'ink_on_white', 48, 18, title)
        canvas.text(_font(15), 'muted_on_white', 48, 52,
                    "Self-referencing entity relationships — Crow's-Foot notation")
        for index, rel in enumerate(plan['relationships']):
            y = HEADER_TOP + index * step
            _draw_card(canvas, entities[rel['from_entity']], X_LEFT, y, CARD_WIDTH, card_h, 4)
            ax = X_LEFT + CARD_WIDTH
            ay1, ay2 = y + 72, y + 146
            loop_x = ax + 340
            canvas.draw.line([(ax, ay1), (loop_x, ay1), (loop_x, ay2), (ax, ay2)], fill=_C_EDGE, width=2)
            c1, c2 = _cardinalities(rel['cardinality'])
            _draw_endpoint_h(canvas, ax, ay1, 1, c1)
            _draw_endpoint_h(canvas, ax, ay2, 1, c2)
            _draw_pill(canvas, (ax + loop_x) / 2, ay1, _short_relation_label(rel), clamp_corridor=False)
            canvas.text(_font(13), 'muted_on_white', ax + 70, (ay1 + ay2) / 2,
                        'Both ends refer to the same entity', anchor='lm')
        canvas.im.paste(_legend_strip(), (0, height - LEGEND_HEIGHT))
        try:
            return canvas.to_png(compress_level=2), WIDTH, height
        finally:
            canvas.im.close()

    boxes, height, max_attrs = _layout_schema(entities, plan)
    canvas = FastCanvas(WIDTH, height, _ERD_PALETTE, _C_WHITE)
    subtitle = ("Entity-Relationship Schema — Crow's-Foot Notation"
                if plan['relationships'] else 'Documented Entities & Attributes')
    canvas.text(_font(26, True), 'ink_on_white', 48, 18, title)
    canvas.text(_font(15), 'muted_on_white', 48, 52, subtitle)

    for name, (x, y, w, h, _) in boxes.items():
        _draw_card(canvas, entities[name], x, y, w, h, max_attrs)
    if plan['relationships']:
        _draw_schema_connectors(canvas, boxes, plan['relationships'])
    canvas.im.paste(_legend_strip(), (0, height - LEGEND_HEIGHT))
    try:
        return canvas.to_png(compress_level=2), WIDTH, height
    finally:
        canvas.im.close()


def render_erd_figure(dbms, plan, number, count, _entities=None):
    entities = _entities if _entities is not None else {entity['name']: entity for entity in dbms['entities']}
    needed = set(plan['entities']) | {rel[k] for rel in plan['relationships'] for k in ('from_entity', 'to_entity')}
    plan_entities = {name: entities[name] for name in needed if name in entities}
    return _render_erd_figure_cached(json.dumps((plan_entities, plan, number, count), sort_keys=True, separators=(',', ':')))


def build_erd_figures(dbms):
    plans = plan_erd_figures(dbms)
    entities = {entity['name']: entity for entity in dbms['entities']}
    total = len(plans)

    def _build_one(item):
        index, plan = item
        content, width, height = render_erd_figure(dbms, plan, index, total, _entities=entities)
        relation_ids = [rel['id'] for rel in plan['relationships']]
        detail = ', '.join(relation_ids) if relation_ids else 'entities without declared relationships'
        caption_prefix = 'E-R diagram' if total == 1 else f'E-R diagram {index} of {total}'
        return {
            'id': f'erd-{index}',
            'caption': f'{caption_prefix}: {detail}',
            'entity_names': plan['entities'],
            'relationship_ids': relation_ids,
            'width': width, 'height': height,
            'data_url': 'data:image/png;base64,' + base64.b64encode(content).decode('ascii'),
        }

    indexed = list(enumerate(plans, 1))
    if total > 1:
        with ThreadPoolExecutor(max_workers=min(8, total)) as executor:
            return list(executor.map(_build_one, indexed))
    return [_build_one(indexed[0])] if indexed else []
