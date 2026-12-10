"""Deterministic topology, IP settings and expected-output figures using FastCanvas."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import ipaddress
import json
import textwrap
from functools import lru_cache
from pathlib import Path
from PIL import ImageFont

from fast_canvas import FastCanvas, Palette, get_atlas

_CN_PALETTE = Palette()
_C_WHITE = _CN_PALETTE.add_color('white', '#ffffff')
_C_HEADER = _CN_PALETTE.add_color('header', '#123e56')
_C_PANEL_BG = _CN_PALETTE.add_color('panel_bg', '#121b25')
_C_ICON_FILL = _CN_PALETTE.add_color('icon_fill', '#88bfce')
_C_ICON_EDGE = _CN_PALETTE.add_color('icon_edge', '#245c72')
_C_SCREEN_FILL = _CN_PALETTE.add_color('screen_fill', '#e5f7fa')
_C_LINK_LINE = _CN_PALETTE.add_color('link_line', '#3c4855')
_C_INPUT_BORDER = _CN_PALETTE.add_color('input_border', '#bcc9d1')

_CN_PALETTE.add_ramp('white_on_header', '#123e56', '#ffffff', 16)
_CN_PALETTE.add_ramp('sub_on_white', '#ffffff', '#374151', 16)
_CN_PALETTE.add_ramp('expected_on_white', '#ffffff', '#5a3a00', 16)
_CN_PALETTE.add_ramp('ink_on_white', '#ffffff', '#202b35', 16)
_CN_PALETTE.add_ramp('net_on_white', '#ffffff', '#253c49', 16)
_CN_PALETTE.add_ramp('muted_on_white', '#ffffff', '#4b5563', 16)
_CN_PALETTE.add_ramp('header_on_white', '#ffffff', '#123e56', 16)
_CN_PALETTE.add_ramp('cli_on_panel', '#121b25', '#e6f2f4', 16)


@lru_cache(maxsize=32)
def font(size=22, bold=False, mono=False):
    family = 'DejaVuSansMono' if mono else 'DejaVuSans'
    name = family + ('-Bold' if bold else '') + '.ttf'
    win_name = ('consolab.ttf' if bold else 'consola.ttf') if mono else ('arialbd.ttf' if bold else 'arial.ttf')
    lib_name = 'LiberationMono-Regular.ttf' if mono else ('LiberationSans-Bold.ttf' if bold else 'LiberationSans-Regular.ttf')
    for path in (
        Path('/usr/share/fonts/truetype/dejavu') / name,
        Path('/usr/share/fonts/truetype/liberation2') / lib_name,
        Path('C:/Windows/Fonts') / win_name,
    ):
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def canvas(exp, title, height=720, expected=False):
    cv = FastCanvas(1300, height, _CN_PALETTE, _C_WHITE)
    cv.draw.rectangle((0, 0, 1300, 76), fill=_C_HEADER)
    cv.text(font(28, True), 'white_on_header', 30, 20, title)
    name = ' | '.join(x for x in (exp['profile']['name'], exp['profile']['roll'], exp['profile']['section']) if x)
    name = name or 'Computer Networks Practical'
    name_font = font(20)
    while cv.text_width(name_font, 'sub_on_white', name) > 1230:
        name = name[:-2].rstrip('…') + '…'
    cv.text(name_font, 'sub_on_white', 30, 94, name)
    if expected:
        cv.text(font(18), 'expected_on_white', 30, height - 36, 'Expected output — run the verification commands to confirm.')
    return cv


def _icon(cv, x, y, kind, label, compact=False):
    draw = cv.draw
    if kind == 'pc':
        draw.rounded_rectangle((x - 27, y - 23, x + 27, y + 13), radius=3, fill=_C_ICON_FILL, outline=_C_ICON_EDGE, width=2)
        draw.rectangle((x - 20, y - 17, x + 20, y + 7), fill=_C_SCREEN_FILL, outline=_C_ICON_EDGE)
        draw.line((x, y + 13, x, y + 25), fill=_C_ICON_EDGE, width=4)
        draw.polygon([(x - 33, y + 32), (x + 33, y + 32), (x + 22, y + 22), (x - 22, y + 22)], fill=_C_ICON_FILL, outline=_C_ICON_EDGE)
    elif kind == 'router':
        draw.ellipse((x - 38, y - 22, x + 38, y + 22), fill=_C_ICON_FILL, outline=_C_ICON_EDGE, width=2)
        for sign in (-1, 1):
            draw.line((x, y, x + sign * 22, y - sign * 10), fill=_C_WHITE, width=3)
            draw.line((x + sign * 22, y - sign * 10, x + sign * 12, y - sign * 10), fill=_C_WHITE, width=3)
    else:
        draw.polygon([(x - 39, y - 16), (x + 30, y - 16), (x + 40, y + 14), (x - 30, y + 14)], fill=_C_ICON_FILL, outline=_C_ICON_EDGE)
        for dx in (-24, -10, 4, 18):
            draw.rectangle((x + dx, y - 6, x + dx + 8, y + 3), fill=_C_ICON_EDGE)
    textfont = font(16 if compact else 18)
    atlas = get_atlas(textfont, _CN_PALETTE, 'ink_on_white')
    for i, line in enumerate(label.split('\n')):
        ly = y + 39 + i * 23
        tw = atlas.text_width(line)
        lx = int(round(x - tw / 2.0))
        draw.rectangle((lx - 3, ly, lx + tw + 3, ly + atlas.line_height + 2), fill=_C_WHITE)
        atlas.draw_text(cv.buf, cv.width, cv.height, x, ly, line, anchor='mt')


def topology(exp):
    cv = canvas(exp, 'Network Topology', 850)
    draw = cv.draw
    devices = exp['topology']['devices']
    by_id = {d['id']: d for d in devices}
    # Leave room above and below every device for addresses and port labels.
    xy = {d['id']: (110 + int(d['x'] * 112), 185 + int(d['y'] * 94)) for d in devices}
    net_font = font(18)
    for link in exp['topology']['links']:
        a, b = xy[link['a']], xy[link['b']]
        # The redundant SW1/SW3 edge must not disappear behind SW2.
        redundant = {link['a'], link['b']} == {'SW1', 'SW3'} and exp['template_id'] == 'switches'
        points = [a, (a[0], a[1] - 65), (b[0], b[1] - 65), b] if redundant else [a, b]
        draw.line(points, fill=_C_LINK_LINE, width=3)
        if by_id[link['a']]['kind'] == 'router' and by_id[link['b']]['kind'] == 'router':
            pa = by_id[link['a']]['ports'][link['aport']]
            label = str(ipaddress.ip_interface(f"{pa['ip']}/{pa['prefix']}").network)
            cv.text(net_font, 'net_on_white', (a[0] + b[0]) / 2, (a[1] + b[1]) / 2 - 32, label, anchor='mt')
    for dev in devices:
        parts = [dev['id'], dev['model']]
        is_compact = exp['template_id'] == 'switches' and dev['kind'] == 'pc'
        if dev['ports']:
            port = next(iter(dev['ports'].values()))
            parts.append(port['ip'] if is_compact else f"{port['ip']}/{port['prefix']}")
        _icon(cv, *xy[dev['id']], dev['kind'], '\n'.join(parts), compact=is_compact)
    cv.text(net_font, 'muted_on_white', 30, 814, 'Ports and cable types are listed in the connection table.')
    return cv


def ip_panel(exp, figure):
    dev = next(d for d in exp['topology']['devices'] if d['id'] == figure['device'])
    port, value = next(iter(dev['ports'].items()))
    cv = canvas(exp, f"{dev['id']} — IP Configuration", 580)
    cv.text(font(24, True), 'header_on_white', 55, 156, f'Interface: {port}     Addressing: Static')
    body_font = font(24)
    rows = (('IPv4 Address', value['ip']), ('Subnet Mask', value['mask']),
            ('Default Gateway', value['gateway'] or 'Not required'), ('DNS Server', 'Not required for this experiment'))
    for i, (label, val) in enumerate(rows):
        y = 228 + i * 70
        cv.text(body_font, 'ink_on_white', 55, y, label)
        cv.draw.rounded_rectangle((420, y - 12, 1230, y + 43), radius=5, outline=_C_INPUT_BORDER, width=2)
        cv.text(body_font, 'ink_on_white', 440, y, val)
    return cv


def text_panel(exp, title, lines):
    wrapped = [w for line in lines for w in (textwrap.wrap(line, width=90, replace_whitespace=False) or [''])]
    cv = canvas(exp, title, max(550, 210 + len(wrapped) * 33), expected=True)
    cv.draw.rounded_rectangle((25, 142, 1275, cv.height - 65), radius=5, fill=_C_PANEL_BG)
    mono_font = font(22, mono=True)
    atlas = get_atlas(mono_font, _CN_PALETTE, 'cli_on_panel')
    buf, w, h = cv.buf, cv.width, cv.height
    for i, line in enumerate(wrapped):
        atlas.draw_text(buf, w, h, 48, 162 + i * 33, line, anchor='lt')
    return cv


def _render_image(exp, figure):
    kind = figure['kind']
    if kind == 'topology':
        return topology(exp)
    if kind == 'ip':
        return ip_panel(exp, figure)
    if kind == 'connectivity':
        return text_panel(exp, 'Expected Connectivity Output', [
            f"{figure['device']}> ping {figure['destination']}", '',
            'Expected: ICMP echo requests receive replies from the destination.',
            'An initial timeout may occur while ARP resolves; repeat the test.',
            'Measure packet loss and latency in the actual Packet Tracer run.',
        ])
    if kind == 'verification':
        key = exp['template_id']
        lines = list(exp['verification']) + ['']
        if key in ('rip', 'ospf', 'static'):
            _, r2, r3 = [dev for dev in exp['topology']['devices'] if dev['kind'] == 'router']
            net = ipaddress.ip_interface(f"{r3['ports']['g0/0']['ip']}/24").network
            indicator = {'rip': 'R', 'ospf': 'O', 'static': 'S'}[key]
            lines.append(f"Expected on R1: {indicator} route to {net} via {r2['ports']['g0/1']['ip']}.")
            if key == 'ospf':
                lines.append('Expected neighbors: R1 has 1, R2 has 2, R3 has 1.')
            elif key == 'rip':
                lines.append('Expected R1 metric to LAN 3: 2 hops.')
        else:
            lines.extend(['Expected: VLAN 1 management interfaces are up/up.', 'Expected: one redundant switch path is blocked by STP.'])
        return text_panel(exp, figure['caption'], lines)
    if kind == 'subnets':
        return text_panel(exp, 'FLSM and VLSM Allocation', [
            'VLSM host demand -> prefix -> usable capacity', '100 hosts -> /25 -> 126 usable',
            '50 hosts  -> /26 -> 62 usable', '20 hosts  -> /27 -> 30 usable', '10 hosts  -> /28 -> 14 usable',
            '', 'Full FLSM/VLSM address ranges are in the calculation tables.',
        ])
    raise ValueError('Unknown CN figure kind.')


@lru_cache(maxsize=128)
def _render_cached(_digest, payload):
    template_id, profile, topology_data, verification, figure = json.loads(payload)
    exp = {'template_id': template_id, 'profile': profile, 'topology': topology_data, 'verification': verification}
    cv = _render_image(exp, figure)
    try:
        return cv.to_png(compress_level=1)
    finally:
        cv.im.close()


def render_figure(exp, figure):
    fig = {k: v for k, v in figure.items() if k != 'data_url'} if 'data_url' in figure else figure
    payload = json.dumps(
        (exp['template_id'], exp['profile'], exp['topology'], exp['verification'], fig),
        sort_keys=True, separators=(',', ':'),
    )
    return _render_cached(hashlib.blake2b(payload.encode('utf-8'), digest_size=16).digest(), payload)


def with_previews(exp):
    figures = exp['figures']
    if len(figures) > 1:
        with ThreadPoolExecutor(max_workers=min(8, len(figures))) as pool:
            pngs = list(pool.map(lambda fig: render_figure(exp, fig), figures))
    else:
        pngs = [render_figure(exp, fig) for fig in figures]
    for figure, png in zip(figures, pngs):
        figure['data_url'] = 'data:image/png;base64,' + base64.b64encode(png).decode('ascii')
    return exp
