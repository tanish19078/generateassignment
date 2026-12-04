"""Deterministic topology, IP settings and expected-output figures using Pillow."""
import base64
import hashlib
import io
import ipaddress
import json
import textwrap
from functools import lru_cache
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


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
    im = Image.new('RGB', (1300, height), 'white')
    draw = ImageDraw.Draw(im)
    draw.rectangle((0, 0, 1300, 76), fill='#123e56')
    draw.text((30, 20), title, font=font(28, True), fill='white')
    name = ' | '.join(x for x in (exp['profile']['name'], exp['profile']['roll'], exp['profile']['section']) if x)
    name = name or 'Computer Networks Practical'
    name_font = font(20)
    while draw.textlength(name, font=name_font) > 1230:
        name = name[:-2].rstrip('…') + '…'
    draw.text((30, 94), name, font=name_font, fill='#374151')
    if expected:
        draw.text((30, height - 36), 'Expected output — run the verification commands to confirm.', font=font(18), fill='#5a3a00')
    return im, draw


def _icon(draw, x, y, kind, label, compact=False):
    fill, edge = '#88bfce', '#245c72'
    if kind == 'pc':
        draw.rounded_rectangle((x - 27, y - 23, x + 27, y + 13), radius=3, fill=fill, outline=edge, width=2)
        draw.rectangle((x - 20, y - 17, x + 20, y + 7), fill='#e5f7fa', outline=edge)
        draw.line((x, y + 13, x, y + 25), fill=edge, width=4)
        draw.polygon([(x - 33, y + 32), (x + 33, y + 32), (x + 22, y + 22), (x - 22, y + 22)], fill=fill, outline=edge)
    elif kind == 'router':
        draw.ellipse((x - 38, y - 22, x + 38, y + 22), fill=fill, outline=edge, width=2)
        for sign in (-1, 1):
            draw.line((x, y, x + sign * 22, y - sign * 10), fill='white', width=3)
            draw.line((x + sign * 22, y - sign * 10, x + sign * 12, y - sign * 10), fill='white', width=3)
    else:
        draw.polygon([(x - 39, y - 16), (x + 30, y - 16), (x + 40, y + 14), (x - 30, y + 14)], fill=fill, outline=edge)
        for dx in (-24, -10, 4, 18):
            draw.rectangle((x + dx, y - 6, x + dx + 8, y + 3), fill=edge)
    textfont = font(16 if compact else 18)
    for i, line in enumerate(label.split('\n')):
        bbox = draw.textbbox((x, y + 39 + i * 23), line, font=textfont, anchor='mt')
        draw.rectangle((bbox[0] - 2, bbox[1], bbox[2] + 2, bbox[3]), fill='white')
        draw.text((x, y + 39 + i * 23), line, font=textfont, fill='#202b35', anchor='mt')


def topology(exp):
    im, draw = canvas(exp, 'Network Topology', 850)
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
        draw.line(points, fill='#3c4855', width=3)
        if by_id[link['a']]['kind'] == 'router' and by_id[link['b']]['kind'] == 'router':
            pa = by_id[link['a']]['ports'][link['aport']]
            label = str(ipaddress.ip_interface(f"{pa['ip']}/{pa['prefix']}").network)
            draw.text(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 - 32), label, font=net_font, fill='#253c49', anchor='mt')
    for dev in devices:
        parts = [dev['id'], dev['model']]
        is_compact = exp['template_id'] == 'switches' and dev['kind'] == 'pc'
        if dev['ports']:
            port = next(iter(dev['ports'].values()))
            parts.append(port['ip'] if is_compact else f"{port['ip']}/{port['prefix']}")
        _icon(draw, *xy[dev['id']], dev['kind'], '\n'.join(parts), compact=is_compact)
    draw.text((30, 814), 'Ports and cable types are listed in the connection table.', font=net_font, fill='#4b5563')
    return im


def ip_panel(exp, figure):
    dev = next(d for d in exp['topology']['devices'] if d['id'] == figure['device'])
    port, value = next(iter(dev['ports'].items()))
    im, draw = canvas(exp, f"{dev['id']} — IP Configuration", 580)
    draw.text((55, 156), f'Interface: {port}     Addressing: Static', font=font(24, True), fill='#123e56')
    body_font = font(24)
    rows = (('IPv4 Address', value['ip']), ('Subnet Mask', value['mask']),
            ('Default Gateway', value['gateway'] or 'Not required'), ('DNS Server', 'Not required for this experiment'))
    for i, (label, val) in enumerate(rows):
        y = 228 + i * 70
        draw.text((55, y), label, font=body_font, fill='#202b35')
        draw.rounded_rectangle((420, y - 12, 1230, y + 43), radius=5, outline='#bcc9d1', width=2)
        draw.text((440, y), val, font=body_font, fill='#202b35')
    return im


def text_panel(exp, title, lines):
    wrapped = [w for line in lines for w in (textwrap.wrap(line, width=90, replace_whitespace=False) or [''])]
    im, draw = canvas(exp, title, max(550, 210 + len(wrapped) * 33), expected=True)
    draw.rounded_rectangle((25, 142, 1275, im.height - 65), radius=5, fill='#121b25')
    mono_font = font(22, mono=True)
    for i, line in enumerate(wrapped):
        draw.text((48, 162 + i * 33), line, font=mono_font, fill='#e6f2f4')
    return im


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
    im = _render_image(exp, figure)
    buf = io.BytesIO()
    try:
        with im.quantize(colors=64, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE) as pal:
            pal.save(buf, format='PNG', compress_level=1)
        return buf.getvalue()
    finally:
        im.close()
        buf.close()


def render_figure(exp, figure):
    fig = {k: v for k, v in figure.items() if k != 'data_url'} if 'data_url' in figure else figure
    payload = json.dumps(
        (exp['template_id'], exp['profile'], exp['topology'], exp['verification'], fig),
        sort_keys=True, separators=(',', ':'),
    )
    return _render_cached(hashlib.blake2b(payload.encode('utf-8'), digest_size=16).digest(), payload)


def with_previews(exp):
    for figure in exp['figures']:
        figure['data_url'] = 'data:image/png;base64,' + base64.b64encode(render_figure(exp, figure)).decode('ascii')
    return exp
