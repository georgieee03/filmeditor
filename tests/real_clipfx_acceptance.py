"""Clip FX acceptance: validate web/clipfx.js op payloads against the installed engine.

Run manually: "$FILM_PYTHON" -B tests/real_clipfx_acceptance.py
Uses a fresh temporary workspace only (never ~/Movies/FilmEditor). Synthetic-media evidence,
not native-app or rendered-look acceptance.

Synthetic lavfi media, a throwaway project, the real stdio engine (schema validation, MLT load
validation in plan_project_edit and edit_project) and film.editor.Editor.check_locks.
"""
import json
import os
import shutil
import tempfile
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
from film.rpc import JsonlProcess  # noqa: E402
from film.editor import Editor  # noqa: E402
from film.core import unpack  # noqa: E402

HERE = Path(__file__).resolve().parent
WS = Path(tempfile.mkdtemp(prefix='clipfx-acceptance-')).resolve()
assert 'Movies' not in str(WS)
MEDIA, EDITS = WS / 'media', WS / 'edits'
if EDITS.exists():
    shutil.rmtree(EDITS)
for directory in (MEDIA, EDITS):
    directory.mkdir(parents=True, exist_ok=True)
MACOS = '/Applications/Shotcut.app/Contents/MacOS'
FFMPEG, FFPROBE = MACOS + '/ffmpeg', MACOS + '/ffprobe'
PY = sys.executable
EXAMPLES = {}
FAILURES = []


def make(name, source):
    out = MEDIA / name
    if not out.exists():
        subprocess.run([FFMPEG, '-v', 'error', '-f', 'lavfi', '-i', f'{source}=size=320x180:rate=30:duration=4',
                        '-f', 'lavfi', '-i', 'sine=frequency=440:duration=4', '-shortest',
                        '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(out)], check=True)
    return out


A, B = make('a.mp4', 'testsrc2'), make('b.mp4', 'smptebars')
env = {k: v for k, v in os.environ.items() if not k.startswith(('FILM_', 'SHOTCUT_'))}
env.update(PATH=MACOS + ':/usr/bin:/bin', SHOTCUT_MCP_ALLOWED_ROOTS=str(WS), SHOTCUT_MCP_REQUIRE_ABSOLUTE_PATHS='1',
           SHOTCUT_MCP_MAX_WORKERS='1', SHOTCUT_MCP_ALLOW_NETWORK_RESOURCES='0',
           SHOTCUT_MCP_ALLOW_UNSAFE_CONSUMER_PROPERTIES='0', SHOTCUT_FFMPEG_PATH=FFMPEG, SHOTCUT_FFPROBE_PATH=FFPROBE)
engine = JsonlProcess([PY, '-B', str(SRC / '.deps/shotcut-mcp/scripts/shotcut_mcp_server.py')], cwd=str(WS), env=env)
engine.request('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'clipfx-harness', 'version': '0'}})
engine.notify('notifications/initialized')


def tool(name, args, timeout=300):
    return unpack(engine.request('tools/call', {'name': name, 'arguments': args}, timeout=timeout))


P = EDITS / 'clipfx-test.mlt'
tool('create_project', {'project_path': str(P), 'width': 640, 'height': 360, 'fps_num': 30, 'fps_den': 1,
                        'tracks': [{'kind': 'video', 'name': 'V2'}, {'kind': 'audio', 'name': 'A1'}],
                        'clips': [{'track': 'V1', 'path': str(A)}, {'track': 'V2', 'path': str(B), 'position_frame': 15}]})


def snapshot():
    return tool('inspect_project', {'path': str(P)})


def node(scenario, snap, args):
    path = WS / 'snap.json'
    path.write_text(json.dumps(snap))
    out = subprocess.run(['node', str(HERE / 'clipfx_payloads.js'), scenario, str(path), json.dumps(args)],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def check(label, condition, detail=''):
    print(('  PASS ' if condition else '  FAIL ') + label + (f' — {detail}' if detail and not condition else ''))
    if not condition:
        FAILURES.append(label)


def xml_filters(snap, track, index=0):
    item = [i for i in next(t for t in snap['tracks'] if t['name'] == track)['items'] if i['type'] == 'clip'][index]
    root = ET.parse(P).getroot()
    producer = next(e for e in root if e.get('id') == item['producer_id'])
    rows = []
    for f in producer.findall('filter'):
        p = {q.get('name'): q.text or '' for q in f.findall('property')}
        rows.append({'id': f.get('id'), 'in': f.get('in'), 'out': f.get('out'), 'service': p.get('mlt_service'),
                     'kind': p.get('film:clipfx') or ('transform' if p.get('shotcut:mcpTransform') == '1' else 'opacity' if p.get('shotcut:mcpOpacity') == '1'
                                                     else 'volume' if p.get('shotcut:mcpVolume') == '1' else ''),
                     'stamp': p.get('film:clipfx-keys'), 'rect': p.get('transition.rect'), 'alpha': p.get('alpha'), 'level': p.get('level')})
    return item, rows


def step(label, scenario, args, expect_error=None):
    print(f'== {label}')
    snap = snapshot()
    built = node(scenario, snap, args)
    if expect_error:
        check(f'model refuses: {expect_error}', expect_error in built.get('error', ''), built.get('error') or json.dumps(built)[:300])
        return None, None
    if 'error' in built:
        check('model built ops', False, built['error'])
        return None, None
    ops = built['ops']
    EXAMPLES.setdefault(scenario + (':' + args.get('mask', {}).get('mode', '') if scenario == 'mask' else ''), ops)
    print('  ops:', ', '.join(op['op'] + ('(' + op.get('service', op.get('filter_id', '')) + ')' if op['op'] != 'animate_clip' else '') for op in ops))
    try:
        Editor.check_locks(snap, ops)
        check('Editor.check_locks accepts', True)
    except ValueError as exc:
        check('Editor.check_locks accepts', False, str(exc))
        return built, None
    plan = tool('plan_project_edit', {'project_path': str(P), 'expected_revision': snap['revision'], 'operations': ops})
    check('plan_project_edit: schemas + MLT validation', plan['validation']['valid'] and plan['changed'], json.dumps(plan['validation'])[:400])
    result = tool('edit_project', {'project_path': str(P), 'expected_revision': snap['revision'], 'operations': ops})
    check('edit_project committed', result.get('edited') is True)
    after = snapshot()
    return built, node('read', after, {'track': args['track'], 'index': args.get('index', 0)})


def raw_edit(label, ops):
    print(f'== {label} (direct engine edit, not Clip FX)')
    snap = snapshot()
    result = tool('edit_project', {'project_path': str(P), 'expected_revision': snap['revision'], 'operations': ops})
    check('edit_project committed', result.get('edited') is True)


def ref(track, index=0):
    snap = snapshot()
    return [i for i in next(t for t in snap['tracks'] if t['name'] == track)['items'] if i['type'] == 'clip'][index]['item_ref']


V = lambda cx, cy, s, rot: {'cx': cx, 'cy': cy, 's': s, 'rot': rot}

# 1. Keyframes: first Motion key creates a stamped placeholder that animate_clip adopts.
_, r = step('Keyframe Motion at clip frame 30 (V2)', 'key', {'track': 'V2', 'channels': ['transform'], 'frame': 30,
            'values': {'transform': V(0.4, 0.5, 1.3, 0)}, 'interpolation': 'linear'})
t = r['channels']['transform']
check('transform verified with points 0,30', t['verified'] and [p[0] for p in t['points']] == [0, 30], json.dumps(t))
check('frame 0 keeps the untouched default, frame 30 the new value', t['points'][0][2] == {'cx': 0.5, 'cy': 0.5, 's': 1, 'rot': 0} and t['points'][1][2] == {'cx': 0.4, 'cy': 0.5, 's': 1.3, 'rot': 0}, json.dumps(t['points']))
item, rows = xml_filters(snapshot(), 'V2')
owned = [x for x in rows if x['kind'] == 'transform']
check('exactly one owned transform filter, in/out = clip in/out', len(owned) == 1 and owned[0]['in'] == str(item['in_frame']) and owned[0]['out'] == str(item['out_frame']), json.dumps(rows))
print('  transition.rect =', owned[0]['rect'], '| stamp =', owned[0]['stamp'])

# 2. Two channels at a new frame: existing channel re-stamped, new channel placeholder.
_, r = step('Keyframe Motion + Opacity at clip frame 60 (V2)', 'key', {'track': 'V2', 'channels': ['transform', 'opacity'], 'frame': 60,
            'values': {'transform': V(0.6, 0.45, 1.1, 15), 'opacity': {'o': 0.5}}, 'interpolation': 'linear'})
check('both channels verified at 0,30,60', all(r['channels'][c]['verified'] and [p[0] for p in r['channels'][c]['points']] == [0, 30, 60] for c in ('transform', 'opacity')), json.dumps(r['channels']))
check('opacity holds 1 until the new key (evaluated linear)', [p[2]['o'] for p in r['channels']['opacity']['points']] == [1, 1, 0.5], json.dumps(r['channels']['opacity']))

# 3. Delete a key that both channels carry.
built, r = step('Delete keyframe at clip frame 30 (V2)', 'delete', {'track': 'V2', 'frame': 30})
check('both channels left with 0,60 and still verified', all(r['channels'][c]['verified'] and [p[0] for p in r['channels'][c]['points']] == [0, 60] for c in ('transform', 'opacity')), json.dumps(r['channels']))

# 4. Smooth easing.
_, r = step('Keyframe Motion at clip frame 90, Smooth (V2)', 'key', {'track': 'V2', 'channels': ['transform'], 'frame': 90,
            'values': {'transform': V(0.5, 0.5, 1.5, -10)}, 'interpolation': 'smooth'})
item, rows = xml_filters(snapshot(), 'V2')
rect = next(x for x in rows if x['kind'] == 'transform')['rect']
check('engine wrote "~=" separators and the channel reads back verified', '~=' in rect and r['channels']['transform']['verified'], rect)
check('frames 0,60,90 all smooth', [(p[0], p[1]) for p in r['channels']['transform']['points']] == [(0, 'smooth'), (60, 'smooth'), (90, 'smooth')], json.dumps(r['channels']['transform']['points']))

# 5. Whole-clip ramp on a new channel.
_, r = step('Whole-clip Volume ramp −20 → 0 dB, Hold (V2)', 'ramp', {'track': 'V2', 'channels': ['volume'], 'start': {'volume': {'db': -20}},
            'end': {'volume': {'db': 0}}, 'interpolation': 'discrete'})
check('volume verified with points 0 and last frame', r['channels']['volume']['verified'] and [p[0] for p in r['channels']['volume']['points']] == [0, r['duration'] - 1], json.dumps(r['channels']['volume']))

# 6-8. Shape mask: cutout add (transform moved after it), update in place, switch to masked blur.
mask = {'mode': 'cutout', 'shape': 'ellipse', 'x': 40, 'y': 50, 'width': 30, 'height': 40, 'feather': 10, 'invert': False, 'sigma': 8}
_, r = step('Shape mask: cutout ellipse (V2)', 'mask', {'track': 'V2', 'mask': mask, 'group': 'mask-test01'})
check('one valid cutout group', r['groups']['mask'] == [{'valid': True, 'mode': 'cutout', 'filters': [[r['groups']['mask'][0]['filters'][0][0], 'mask_start', 'start']]}], json.dumps(r['groups']['mask']))
check('mask sits before Motion (transform moved last)', r['filterOrder'].index('mask_start:mask') < r['filterOrder'].index('affine:transform'), json.dumps(r['filterOrder']))
check('mask reads back', r['mask']['shape'] == 'ellipse' and round(r['mask']['x']) == 40 and round(r['mask']['height']) == 40 and not r['mask']['invert'], json.dumps(r['mask']))
_, r = step('Shape mask: update in place (center 45, invert)', 'mask', {'track': 'V2', 'mask': {**mask, 'x': 45, 'invert': True}, 'group': 'mask-test02'})
check('same group updated, invert read back', len(r['groups']['mask']) == 1 and r['mask']['invert'] and round(r['mask']['x']) == 45, json.dumps(r['mask']))
_, r = step('Shape mask: switch to masked blur (sigma 6)', 'mask', {'track': 'V2', 'mask': {**mask, 'mode': 'blur', 'sigma': 6}, 'group': 'mask-test03'})
g = r['groups']['mask']
check('one valid start→gblur→apply chain', len(g) == 1 and g[0]['valid'] and [f[1] for f in g[0]['filters']] == ['mask_start', 'avfilter.gblur', 'mask_apply'], json.dumps(g))
check('chain before Motion', r['filterOrder'].index('mask_apply:mask') < r['filterOrder'].index('affine:transform'), json.dumps(r['filterOrder']))

# 9. Blend mode (upper track).
_, r = step('Blend mode Screen (V2)', 'blend', {'track': 'V2', 'mode': 14, 'group': 'blend-test01'})
check('one valid blend filter', len(r['groups']['blend']) == 1 and r['groups']['blend'][0]['valid'], json.dumps(r['groups']['blend']))
_, r = step('Blend mode update to Multiply (V2)', 'blend', {'track': 'V2', 'mode': 13, 'group': 'blend-test02'})
check('updated in place', len(r['groups']['blend']) == 1, json.dumps(r['groups']['blend']))

# 10-13. Blur and bars on V1, then a first Motion key on V1 must keep the bars last.
_, r = step('Blur sigma 3 (V1)', 'blur', {'track': 'V1', 'sigma': 3, 'group': 'blur-test01'})
check('one valid blur filter', len(r['groups']['blur']) == 1 and r['groups']['blur'][0]['valid'], json.dumps(r['groups']['blur']))
_, r = step('Cinematic bars 2.39:1 (V1)', 'bars', {'track': 'V1', 'aspect': 2.39, 'group': 'bars-test01'})
check('valid bars chain, last', len(r['groups']['bars']) == 1 and r['groups']['bars'][0]['valid'] and r['barsAreLast'], json.dumps(r))
_, r = step('Keyframe Motion at clip frame 20 on V1 (bars must stay last)', 'key', {'track': 'V1', 'channels': ['transform'], 'frame': 20,
            'values': {'transform': V(0.5, 0.5, 1.2, 0)}, 'interpolation': 'linear'})
check('bars after the new Motion filter', r['barsAreLast'] and r['filterOrder'].index('affine:transform') < r['filterOrder'].index('mask_start:bars'), json.dumps(r['filterOrder']))
_, r = step('Cinematic bars update to 1.85:1 (V1)', 'bars', {'track': 'V1', 'aspect': 1.85, 'group': 'bars-test02'})
check('bars updated in place and still last', len(r['groups']['bars']) == 1 and r['barsAreLast'], json.dumps(r['groups']['bars']))

# 14. Locked track: the server-side lock check refuses Clip FX ops.
raw_edit('Lock V2', [{'op': 'update_track', 'track': 'V2', 'locked': True}])
snap = snapshot()
ops = node('blur', snap, {'track': 'V2', 'sigma': 2, 'group': 'blur-locked'})['ops']
try:
    Editor.check_locks(snap, ops)
    check('locked track refused by Editor.check_locks', False, 'no error')
except ValueError as exc:
    check('locked track refused by Editor.check_locks', 'Unlock' in str(exc), str(exc))
ops = node('key', snap, {'track': 'V2', 'channels': ['opacity'], 'frame': 10, 'values': {'opacity': {'o': 0.2}}, 'interpolation': 'linear'})['ops']
try:
    Editor.check_locks(snap, ops)
    check('locked track refuses keyframe ops (update_filter + animate_clip)', False, 'no error')
except ValueError as exc:
    check('locked track refuses keyframe ops (update_filter + animate_clip)', 'Unlock' in str(exc), str(exc))
raw_edit('Unlock V2', [{'op': 'update_track', 'track': 'V2', 'locked': False}])

# 15. Trimming the start invalidates multi-point timing; ramps still work as the fallback.
raw_edit('Trim V2 start by +5 frames', [{'op': 'trim_item', 'item_ref': ref('V2'), 'edge': 'start', 'delta': 5, 'ripple': False}])
r = node('read', snapshot(), {'track': 'V2'})
check('trimmed clip: multi-point channels reported unreadable', all(not r['channels'][c]['verified'] for c in ('transform', 'opacity', 'volume')), json.dumps({c: r['channels'][c]['reason'] for c in r['channels']}))
print('  reason:', r['channels']['transform']['reason'])
step('Keyframe refused on unreadable Motion', 'key', {'track': 'V2', 'channels': ['transform'], 'frame': 10, 'values': {'transform': V(0.5, 0.5, 1, 0)}, 'interpolation': 'linear'},
     expect_error='cannot be read reliably')
_, r = step('Fallback: whole-clip Motion ramp replaces it (V2)', 'ramp', {'track': 'V2', 'channels': ['transform'], 'start': {'transform': V(0.5, 0.5, 1, 0)},
            'end': {'transform': V(0.5, 0.5, 1.4, 5)}, 'interpolation': 'linear'})
check('Motion verified again after the ramp', r['channels']['transform']['verified'], json.dumps(r['channels']['transform']))

# 16. Split: the right part loses timing, the left part keeps it (keys past its end are refit).
raw_edit('Split V2 at offset 40', [{'op': 'split_item', 'item_ref': ref('V2'), 'offset_frame': 40}])
right = node('read', snapshot(), {'track': 'V2', 'index': 1})
left = node('read', snapshot(), {'track': 'V2', 'index': 0})
check('right part: Motion unreadable', not right['channels']['transform']['verified'], json.dumps(right['channels']['transform']))
check('left part: Motion still verified (start unchanged)', left['channels']['transform']['verified'], json.dumps(left['channels']['transform']))
_, r = step('Keyframe on the left part at clip frame 10 (refits keys past its end)', 'key', {'track': 'V2', 'index': 0, 'channels': ['transform'], 'frame': 10,
            'values': {'transform': V(0.5, 0.5, 1.2, 0)}, 'interpolation': 'linear'})
check('left part keys 0,10,last frame, verified', r['channels']['transform']['verified'] and [p[0] for p in r['channels']['transform']['points']] == [0, 10, r['duration'] - 1], json.dumps(r['channels']['transform']))

# 17-18. Other writers: a multi-point rewrite is detected; a constant (Apply controls) stays readable.
raw_edit('Agent-style animate_clip on V1 (2 points, no stamp update)', [{'op': 'animate_clip', 'item_ref': ref('V1'), 'interpolation': 'linear',
         'keyframes': [{'frame': 0, 'center_x': 0.5, 'center_y': 0.5, 'scale': 1, 'rotation_degrees': 0}, {'frame': 50, 'center_x': 0.3, 'center_y': 0.5, 'scale': 1.6, 'rotation_degrees': 0}]}])
r = node('read', snapshot(), {'track': 'V1'})
check('external multi-point rewrite reported unreadable', not r['channels']['transform']['verified'], json.dumps(r['channels']['transform']))
print('  reason:', r['channels']['transform']['reason'])
raw_edit('app.js-style Apply controls on V1 (single point)', [{'op': 'animate_clip', 'item_ref': ref('V1'), 'keyframes': [{'frame': 0, 'center_x': 0.5, 'center_y': 0.5, 'scale': 1.1, 'rotation_degrees': 0}]}])
r = node('read', snapshot(), {'track': 'V1'})
check('constant animation readable without a stamp', r['channels']['transform']['verified'] and len(r['channels']['transform']['points']) == 1, json.dumps(r['channels']['transform']))

# 19. Remove per effect.
for track, kind in [('V1', 'bars'), ('V1', 'blur'), ('V2', 'mask'), ('V2', 'blend')]:
    _, r = step(f'Remove {kind} ({track})', 'remove', {'track': track, 'kind': kind})
    check(f'no {kind} filters left', r['groups'][kind] == [], json.dumps(r['groups'][kind]))
r = node('read', snapshot(), {'track': 'V1'})
check('V1 keeps only engine-owned filters', all(':' in s and s.split(':')[1] in ('transform', 'opacity', 'volume') for s in r['filterOrder']), json.dumps(r['filterOrder']))

(WS / 'examples.json').write_text(json.dumps(EXAMPLES, indent=1))
engine.close()
print('\nRESULT:', 'all checks passed' if not FAILURES else f'{len(FAILURES)} failure(s): ' + '; '.join(FAILURES))
shutil.rmtree(WS, ignore_errors=True)
sys.exit(1 if FAILURES else 0)
