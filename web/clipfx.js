'use strict';

/* Clip FX: keyframes at the playhead, shape masks, blend modes, blur and cinematic bars for the
   selected timeline clip, shown as sections of the Effect Controls inspector.

   Every change is one revision-checked edit() batch (app.js), so locked tracks, undo and the
   history shared with the chat agent work as for any manual edit. Only existing engine operations
   are used (animate_clip, add_filter, update_filter, remove_filter, move_filter) with MLT
   services that ship in the installed engine (melt -query): mask_start with frei0r.alphaspot,
   mask_apply, avfilter.gblur, qtblend_mode and brightness. Project values are untrusted: they are
   parsed defensively and all text is rendered with textContent. */
(() => {
  if (window.filmClipFxInstalled) return;
  window.filmClipFxInstalled = true;

  /* ---------------- Model: pure functions, no DOM or engine access ---------------- */

  // animate_clip compiles each channel into one filter marked with these engine ownership
  // properties (the markers app.js reads in restoreEffectControls).
  const OWNER = {transform: 'shotcut:mcpTransform', opacity: 'shotcut:mcpOpacity', volume: 'shotcut:mcpVolume'};
  // animate_clip reuses the single filter that carries a channel's ownership property. Adding it
  // ourselves in the same batch lets the channel carry a timing stamp from its first write.
  const PLACEHOLDER = {
    transform: {service: 'affine', shotcut_filter: 'affineSizePosition'},
    opacity: {service: 'brightness'},
    volume: {service: 'volume', shotcut_filter: 'audioGain'}
  };
  const CHANNELS = ['transform', 'opacity', 'volume'];
  const LABEL = {transform: 'Motion', opacity: 'Opacity', volume: 'Volume'};
  const DEFAULT = {transform: {cx: 0.5, cy: 0.5, s: 1, rot: 0}, opacity: {o: 1}, volume: {db: 0}};
  // Values are rounded to these steps before sending, so the engine's 6-significant-digit
  // property formatting stores them exactly and the timing stamp can be re-checked on read.
  const STEP = {transform: {cx: 1e-4, cy: 1e-4, s: 2e-4, rot: 0.01}, opacity: {o: 1e-4}, volume: {db: 1e-3}};
  const DECIMALS = {cx: 4, cy: 4, s: 4, rot: 2, o: 4, db: 3};
  const FIELD = {cx: 'center_x', cy: 'center_y', s: 'scale', rot: 'rotation_degrees', o: 'opacity', db: 'volume_db'};
  // Engine limits (animate_clip schema), with the inspector's units for messages.
  const LIMIT = {
    cx: {min: -10, max: 10, name: 'Position X', unit: '%', scale: 100},
    cy: {min: -10, max: 10, name: 'Position Y', unit: '%', scale: 100},
    s: {min: 0.01, max: 20, name: 'Scale', unit: '%', scale: 100},
    rot: {min: -3600, max: 3600, name: 'Rotation', unit: '°', scale: 1},
    o: {min: 0, max: 1, name: 'Opacity', unit: '%', scale: 100},
    db: {min: -70, max: 24, name: 'Volume', unit: ' dB', scale: 1}
  };
  const MAX_KEYS = 64;
  const SEPARATOR = {'=': 'linear', '|=': 'discrete', '~=': 'smooth'};
  const CODE = {linear: 'l', discrete: 'h', smooth: 's'};
  const STAMP = 'film:clipfx-keys', KIND = 'film:clipfx', GROUP = 'film:clipfx-group', ROLE = 'film:clipfx-role';
  const MODE = 'film:clipfx-mode', ASPECT = 'film:clipfx-aspect';
  const CHAINS = {
    'mask:cutout': [['start', 'mask_start']],
    'mask:blur': [['start', 'mask_start'], ['effect', 'avfilter.gblur'], ['apply', 'mask_apply']],
    bars: [['start', 'mask_start'], ['effect', 'brightness'], ['apply', 'mask_apply']],
    blend: [['effect', 'qtblend_mode']],
    blur: [['effect', 'avfilter.gblur']]
  };
  // frei0r.alphaspot parameters, as Shotcut's "Mask: Simple Shape" (maskSimpleShape) writes them:
  // filter.0 shape = index/3 (0 rectangle, 1/3 ellipse), filter.1/2 centre, filter.3/4 half
  // width/height, filter.5 tilt (0.5 = none), filter.6 transition width (softness), filter.7/8
  // alpha outside/inside the shape, filter.9 operation = index/4 (0 overwrite, 0.5 minimum).
  const SHAPE = {rectangle: 0, ellipse: 1 / 3};
  const OVERWRITE = 0, MINIMUM = 0.5;
  // qtblend_mode.mode takes QPainter::CompositionMode values:
  // https://doc.qt.io/qt-6/qpainter.html#CompositionMode-enum
  const BLEND = [['Normal', 0], ['Multiply', 13], ['Screen', 14], ['Overlay', 15], ['Darken', 16],
    ['Lighten', 17], ['Color dodge', 18], ['Color burn', 19], ['Hard light', 20], ['Soft light', 21],
    ['Difference', 22], ['Exclusion', 23], ['Add (Plus)', 12]];
  const ASPECTS = [['2.39 : 1', 2.39], ['2.00 : 1', 2], ['1.85 : 1', 1.85]];

  const NUMBER = '[-+]?(?:\\d+(?:\\.\\d*)?|\\.\\d+)(?:[eE][-+]?\\d+)?';
  const NUMBER_ONLY = new RegExp('^' + NUMBER + '$');
  const RECT = new RegExp('^(' + NUMBER + ')%/(' + NUMBER + ')%:(' + NUMBER + ')%x(' + NUMBER + ')%$');
  const KEY = /^(\d+)(\|=|~=|=)(.*)$/;

  const fmt = value => String(Number(Number(value).toFixed(6)));
  const props = filter => filter?.properties || {};
  const byIndex = (a, b) => a.filter_index - b.filter_index;
  const sortedUnique = values => [...new Set(values)].sort((a, b) => a - b);

  function parseNumber(text) {
    const value = String(text).trim();
    return NUMBER_ONLY.test(value) && Number.isFinite(Number(value)) ? Number(value) : null;
  }
  function parseRect(text) {
    const match = RECT.exec(String(text).trim());
    if (!match) return null;
    const [left, top, width, height] = match.slice(1).map(Number);
    if (![left, top, width, height].every(Number.isFinite)) return null;
    if (Math.abs(width - height) > 1e-6 * Math.max(1, Math.abs(width))) return null; // non-uniform scale
    return {left, top, size: width};
  }
  // MLT animation strings as the engine writes them: "0=v;24=v" with "=" linear, "|=" hold and
  // "~=" smooth, or a single static value. Time codes, negative frames and other easings are not
  // read, so such channels are reported as unreadable instead of being guessed.
  function parseAnimation(text, parseValue) {
    if (typeof text !== 'string') return null;
    const parts = text.split(';').map(part => part.trim()).filter(Boolean);
    if (!parts.length) return null;
    if (parts.length === 1 && !KEY.test(parts[0])) {
      const value = parseValue(parts[0]);
      return value === null ? null : [{frame: 0, type: 'linear', value}];
    }
    const points = [];
    for (const part of parts) {
      const match = KEY.exec(part);
      if (!match) return null;
      const frame = Number(match[1]), value = parseValue(match[3]);
      if (!Number.isSafeInteger(frame) || value === null) return null;
      if (points.length && frame <= points[points.length - 1].frame) return null;
      points.push({frame, type: SEPARATOR[match[2]], value});
    }
    return points;
  }
  function transformPoints(rectText, rotationText) {
    const rect = parseAnimation(rectText, parseRect);
    if (!rect) return null;
    const rotation = rotationText === undefined || String(rotationText).trim() === ''
      ? [{frame: 0, type: 'linear', value: 0}] : parseAnimation(rotationText, parseNumber);
    if (!rotation) return null;
    let pairs;
    if (rect.length === rotation.length && rect.every((p, i) => p.frame === rotation[i].frame && p.type === rotation[i].type)) pairs = rect.map((p, i) => [p, rotation[i].value]);
    else if (rotation.length === 1) pairs = rect.map(p => [p, rotation[0].value]);
    else if (rect.length === 1) pairs = rotation.map(r => [{...rect[0], frame: r.frame, type: r.type}, r.value]);
    else return null;
    return pairs.map(([p, rot]) => ({frame: p.frame, type: p.type, value: {
      cx: p.value.left / 100 + p.value.size / 200, cy: p.value.top / 100 + p.value.size / 200, s: p.value.size / 100, rot}}));
  }
  function inRange(channel, value) {
    return Object.keys(STEP[channel]).every(key => Number.isFinite(value[key]) && value[key] >= LIMIT[key].min && value[key] <= LIMIT[key].max);
  }
  function checkRange(channel, value) {
    for (const key of Object.keys(STEP[channel])) {
      const limit = LIMIT[key], v = value[key];
      if (!Number.isFinite(v)) throw new Error(limit.name + ' needs a number.');
      if (v < limit.min || v > limit.max) throw new Error(`${limit.name} must be between ${limit.min * limit.scale}${limit.unit} and ${limit.max * limit.scale}${limit.unit}.`);
    }
  }
  function quantize(channel, value) {
    const out = {};
    for (const [key, step] of Object.entries(STEP[channel])) out[key] = Number((Math.round(value[key] / step) * step).toFixed(DECIMALS[key]));
    return out;
  }
  // Interpolated values (a smooth spline can overshoot) are kept inside the engine limits.
  function clamp(channel, value) {
    const out = {};
    for (const key of Object.keys(STEP[channel])) {
      if (!Number.isFinite(value?.[key])) throw new Error(LIMIT[key].name + ' could not be computed.');
      out[key] = Math.min(LIMIT[key].max, Math.max(LIMIT[key].min, value[key]));
    }
    return out;
  }
  function fnv(text) {
    let hash = 0x811c9dc5;
    for (let i = 0; i < text.length; i++) { hash ^= text.charCodeAt(i); hash = Math.imul(hash, 0x01000193) >>> 0; }
    return hash.toString(16).padStart(8, '0');
  }
  // A digest of a channel's keyframes on the value grid above. It detects later rewrites of the
  // same channel by other writers (the chat agent, Apply controls or Shotcut).
  function signature(channel, points) {
    const steps = STEP[channel];
    return fnv(channel + ':' + points.map(p => p.frame + CODE[p.type] + Object.keys(steps).map(key => Math.round(p.value[key] / steps[key])).join(',')).join(';'));
  }
  function stampText(item, channel, points) { return '1;in=' + item.in_frame + ';sig=' + signature(channel, points); }
  function parseStamp(text) {
    const match = /^1;in=(\d+);sig=([0-9a-f]{8})$/.exec(String(text || ''));
    return match ? {in: Number(match[1]), sig: match[2]} : null;
  }
  function ownedFilters(item, channel) { return (item.filters || []).filter(f => props(f)[OWNER[channel]] === '1'); }

  // Reads one animate_clip channel from the snapshot. The snapshot exposes filter properties but
  // not the filter in/out attributes that MLT keyframe times are relative to, and trims or splits
  // do not rebase them. So a multi-point animation is trusted only when Clip FX stamped it for
  // the clip's current source in-point and its keyframes are unchanged since. A single value is
  // time-independent and always readable.
  function readChannel(item, channel) {
    const base = {channel, filter: null, points: null, verified: false, animated: false, reason: ''};
    const list = ownedFilters(item, channel);
    if (!list.length) return {...base, points: [{frame: 0, type: 'linear', value: {...DEFAULT[channel]}}], verified: true};
    if (list.length > 1) return {...base, filter: list[0], multiple: true, reason: 'the clip has more than one FilmEditor animation filter for it'};
    const filter = list[0], p = props(filter);
    const found = {...base, filter, animated: true};
    if (filter.enabled === false) return {...found, reason: 'its animation filter is disabled'};
    let points;
    if (channel === 'transform') points = transformPoints(p['transition.rect'], p['transition.fix_rotate_x']);
    else if (channel === 'opacity') {
      if (p.level !== undefined && parseNumber(p.level) !== 1) return {...found, reason: 'its brightness level was changed outside FilmEditor'};
      points = parseAnimation(p.alpha, text => { const v = parseNumber(text); return v === null ? null : {o: v}; });
    } else points = parseAnimation(p.level, text => { const v = parseNumber(text); return v === null ? null : {db: v}; });
    if (!points) return {...found, reason: 'its keyframes use a format Clip FX does not read'};
    if (!points.every(point => inRange(channel, point.value))) return {...found, reason: 'its values are outside the range Clip FX can write'};
    if (points.length === 1) return {...found, points: [{...points[0], frame: 0}], verified: true};
    const stamp = parseStamp(p[STAMP]);
    if (!stamp) return {...found, points, reason: 'they were set outside Clip FX, so their timing in this clip cannot be confirmed'};
    if (stamp.in !== item.in_frame) return {...found, points, reason: 'the clip start was trimmed, slipped or split after they were set'};
    if (stamp.sig !== signature(channel, points)) return {...found, points, reason: 'they were changed outside Clip FX after they were set'};
    return {...found, points, verified: true};
  }
  function readChannels(item) { return Object.fromEntries(CHANNELS.map(channel => [channel, readChannel(item, channel)])); }

  function catmullRom(p0, p1, p2, p3, t) {
    const t2 = t * t;
    return (-0.5 * p0 + 1.5 * p1 - 1.5 * p2 + 0.5 * p3) * t * t2 + (p0 - 2.5 * p1 + 2 * p2 - 0.5 * p3) * t2 + (-0.5 * p0 + 0.5 * p2) * t + p1;
  }
  function segmentAt(points, frame) {
    if (frame <= points[0].frame || frame >= points[points.length - 1].frame) return -1;
    let i = 0;
    while (points[i + 1].frame <= frame) i++;
    return points[i].frame === frame ? -1 : i;
  }
  // MLT interpolation: hold before the first and after the last keyframe; each segment uses the
  // type of the keyframe that starts it ("~=" is MLT's uniform Catmull-Rom, so it is approximate).
  function evaluate(points, frame) {
    const first = points[0], last = points[points.length - 1];
    if (frame <= first.frame) return {...first.value};
    if (frame >= last.frame) return {...last.value};
    const exact = points.find(point => point.frame === frame);
    if (exact) return {...exact.value};
    const i = segmentAt(points, frame), a = points[i], b = points[i + 1];
    if (a.type === 'discrete') return {...a.value};
    const t = (frame - a.frame) / (b.frame - a.frame), out = {};
    for (const key of Object.keys(a.value)) {
      out[key] = a.type === 'linear' ? a.value[key] + (b.value[key] - a.value[key]) * t
        : catmullRom((points[i - 1] || a).value[key], a.value[key], b.value[key], (points[i + 2] || b).value[key], t);
    }
    return out;
  }
  function approximateAt(points, frame) { const i = segmentAt(points, frame); return i >= 0 && points[i].type === 'smooth'; }
  // Points inside the current clip length, starting at frame 0 (MLT holds the first value before
  // it). Keyframes past a shortened end are replaced by the curve's value on the last frame.
  function fitToClip(points, duration) {
    const kept = points.filter(point => point.frame < duration).map(point => ({...point, value: {...point.value}}));
    if (!kept.length) return [{frame: 0, type: points[0].type, value: evaluate(points, 0)}];
    if (kept[0].frame !== 0) kept.unshift({frame: 0, type: kept[0].type, value: {...kept[0].value}});
    if (kept.length < points.length && kept[kept.length - 1].frame !== duration - 1) kept.push({frame: duration - 1, type: kept[kept.length - 1].type, value: evaluate(points, duration - 1)});
    return kept;
  }
  function commonType(channels, readings) {
    const types = new Set();
    for (const channel of channels) {
      const reading = readings[channel];
      if (reading.verified && reading.points.length > 1) for (const point of reading.points.slice(0, -1)) types.add(point.type);
    }
    return types.size === 1 ? [...types][0] : null;
  }

  function sharedProducer(item, context) {
    if (!item.producer_id) return false;
    let count = 0;
    for (const track of context?.tracks || []) for (const other of track.items || []) if (other.producer_id === item.producer_id) count++;
    return count > 1;
  }
  function addOp(item, service, properties, shotcutFilter) {
    const op = {op: 'add_filter', target: 'clip', item_ref: item.item_ref, service, properties};
    if (shotcutFilter) op.shotcut_filter = shotcutFilter;
    return op;
  }
  function groups(item, kind) {
    const byGroup = new Map();
    for (const filter of item.filters || []) {
      if (props(filter)[KIND] !== kind) continue;
      const id = String(props(filter)[GROUP] || '');
      if (!byGroup.has(id)) byGroup.set(id, []);
      byGroup.get(id).push(filter);
    }
    return [...byGroup.values()].map(filters => {
      filters.sort(byIndex);
      const mode = kind === 'mask' ? (['cutout', 'blur'].includes(props(filters[0])[MODE]) ? props(filters[0])[MODE] : null) : undefined;
      const chain = CHAINS[kind === 'mask' ? 'mask:' + mode : kind];
      const valid = !!chain && filters.length === chain.length && chain.every(([role, service], i) => props(filters[i])[ROLE] === role && filters[i].service === service);
      return {filters, mode, valid, enabled: filters.every(filter => filter.enabled !== false)};
    });
  }
  function soleGroup(item, kind) { const list = groups(item, kind); return list.length === 1 && list[0].valid ? list[0] : null; }
  function removeOps(item, kind) { return (item.filters || []).filter(f => props(f)[KIND] === kind).map(f => ({op: 'remove_filter', filter_id: f.filter_id})); }

  // Effects that move with the picture (masks, blur) belong before the engine's Motion filter, and
  // the bars after everything so they stay fixed to the frame. Only filters whose ids are known
  // before the batch can be moved, and only past filters that do not change geometry.
  function transformMove(item) {
    const filters = [...(item.filters || [])].sort(byIndex);
    const owned = filters.filter(f => props(f)[OWNER.transform] === '1');
    if (owned.length !== 1) return {ops: []};
    const commutes = f => { const p = props(f); return p[OWNER.opacity] === '1' || p[OWNER.volume] === '1' || p['film:brightness'] === '1' || p['film:saturation'] === '1' || ['mask', 'blur', 'blend', 'bars'].includes(p[KIND]); };
    const after = filters.filter(f => f.filter_index > owned[0].filter_index);
    if (!after.every(commutes)) return {ops: [], blocked: true};
    return {ops: [{op: 'move_filter', filter_id: owned[0].filter_id}]};
  }
  function barsAreLast(item) {
    const bars = soleGroup(item, 'bars');
    if (!bars) return true;
    const filters = [...(item.filters || [])].sort(byIndex);
    return filters.slice(-bars.filters.length).every((f, i) => f.filter_id === bars.filters[i].filter_id);
  }
  function barsLastOps(item) {
    const bars = soleGroup(item, 'bars');
    return bars ? bars.filters.map(f => ({op: 'move_filter', filter_id: f.filter_id})) : [];
  }
  function orderOps(item, context, clipSpace) {
    if (sharedProducer(item, context)) return {ops: [], skipped: true};
    const moved = clipSpace ? transformMove(item) : {ops: []};
    return {ops: [...moved.ops, ...barsLastOps(item)], blocked: moved.blocked};
  }

  // One animate_clip call: every planned channel at every frame with one interpolation. Each
  // channel's timing stamp is written first, on its existing filter or on a placeholder filter
  // that animate_clip then adopts and fills.
  function animationOps(item, context, channels, frames, valueAt, interpolation) {
    if (!(interpolation in CODE)) throw new Error('Choose Linear, Hold or Smooth easing.');
    if (!frames.length || frames[0] !== 0) throw new Error('The first keyframe must be at clip frame 0.');
    if (frames.length > MAX_KEYS) throw new Error(`A clip holds at most ${MAX_KEYS} keyframes; delete some first.`);
    if (frames[frames.length - 1] >= item.duration_frames) throw new Error('Keyframes must be inside the clip.');
    const keyframes = frames.map(frame => ({frame}));
    const stamps = [];
    let added = false;
    for (const channel of channels) {
      const points = frames.map(frame => ({frame, type: interpolation, value: quantize(channel, clamp(channel, valueAt(channel, frame)))}));
      points.forEach((point, i) => { for (const [key, v] of Object.entries(point.value)) keyframes[i][FIELD[key]] = v; });
      const existing = ownedFilters(item, channel), stamp = stampText(item, channel, points);
      if (existing.length > 1) throw new Error(`${LABEL[channel]} has more than one FilmEditor animation filter; remove the extra one under Applied effects first.`);
      if (existing.length) stamps.push({op: 'update_filter', filter_id: existing[0].filter_id, properties: {[STAMP]: stamp}});
      else {
        added = true;
        stamps.push(addOp(item, PLACEHOLDER[channel].service, {[OWNER[channel]]: '1', [STAMP]: stamp}, PLACEHOLDER[channel].shotcut_filter));
      }
    }
    const ops = [...stamps, {op: 'animate_clip', item_ref: item.item_ref, keyframes, interpolation}];
    if (added && !sharedProducer(item, context)) ops.push(...barsLastOps(item));
    return ops;
  }
  function keyframeOps(item, context, readings, channels, frame, values, interpolation) {
    if (item.type !== 'clip') throw new Error('Keyframes apply to regular clips.');
    if (!channels.length) throw new Error('Tick Motion, Opacity or Volume to keyframe.');
    if (!Number.isSafeInteger(frame) || frame < 0 || frame >= item.duration_frames) throw new Error('Move the playhead inside the selected clip.');
    const blocked = channels.filter(channel => !readings[channel].verified);
    if (blocked.length) throw new Error(blocked.map(c => LABEL[c]).join(' and ') + ' keyframes cannot be read reliably, so they were not changed. Untick them or replace them with a whole-clip ramp.');
    const curves = {};
    for (const channel of channels) { checkRange(channel, values[channel]); curves[channel] = fitToClip(readings[channel].points, item.duration_frames); }
    const frames = sortedUnique([frame, ...channels.flatMap(channel => curves[channel].map(point => point.frame))]);
    return animationOps(item, context, channels, frames, (channel, f) => f === frame ? values[channel] : evaluate(curves[channel], f), interpolation);
  }
  function deleteKeyframeOps(item, context, readings, frame, fallback) {
    if (frame === 0) throw new Error('Clip frame 0 always holds a keyframe; key new values there instead.');
    const channels = CHANNELS.filter(c => readings[c].verified && readings[c].filter && readings[c].points.some(point => point.frame === frame));
    if (!channels.length) throw new Error('There is no readable keyframe at that frame.');
    const curves = {};
    for (const channel of channels) curves[channel] = fitToClip(readings[channel].points.filter(point => point.frame !== frame), item.duration_frames);
    const frames = sortedUnique(channels.flatMap(channel => curves[channel].map(point => point.frame)));
    const interpolation = commonType(channels, readings) || fallback;
    return {channels, interpolation, ops: animationOps(item, context, channels, frames, (channel, f) => evaluate(curves[channel], f), interpolation)};
  }
  function rampOps(item, context, readings, channels, start, end, interpolation) {
    if (item.type !== 'clip') throw new Error('Ramps apply to regular clips.');
    if (!channels.length) throw new Error('Tick Motion, Opacity or Volume to ramp.');
    const multiple = channels.filter(channel => readings[channel].multiple);
    if (multiple.length) throw new Error(multiple.map(c => LABEL[c]).join(' and ') + ' has more than one FilmEditor animation filter; remove the extra one under Applied effects first.');
    if (!channels.every(channel => start?.[channel] && end?.[channel])) throw new Error('Set the ramp start and end first.');
    for (const channel of channels) { checkRange(channel, start[channel]); checkRange(channel, end[channel]); }
    const last = item.duration_frames - 1;
    return animationOps(item, context, channels, last > 0 ? [0, last] : [0], (channel, f) => f === 0 ? start[channel] : end[channel], interpolation);
  }

  function alphaspot({shape, x, y, halfWidth, halfHeight, softness, inside, outside, operation}) {
    return {
      filter: 'frei0r.alphaspot', 'filter.0': fmt(shape), 'filter.1': fmt(x), 'filter.2': fmt(y),
      'filter.3': fmt(halfWidth), 'filter.4': fmt(halfHeight), 'filter.5': '0.5', 'filter.6': fmt(softness),
      'filter.7': fmt(outside), 'filter.8': fmt(inside), 'filter.9': fmt(operation),
      // Shotcut's Simple Shape editor reads this rectangle (percent of the frame).
      'shotcut:rect': `${fmt((x - halfWidth) * 100)}%/${fmt((y - halfHeight) * 100)}%:${fmt(halfWidth * 200)}%x${fmt(halfHeight * 200)}%`
    };
  }
  function checkNumber(value, min, max, label) {
    if (!Number.isFinite(value) || value < min || value > max) throw new Error(`${label} must be between ${min} and ${max}.`);
    return value;
  }
  function maskOps(item, context, mask, groupId) {
    if (!['cutout', 'blur'].includes(mask.mode)) throw new Error('Choose Cutout or Masked blur.');
    if (!(mask.shape in SHAPE)) throw new Error('Choose a rectangle or an ellipse.');
    checkNumber(mask.x, 0, 100, 'Center X'); checkNumber(mask.y, 0, 100, 'Center Y');
    checkNumber(mask.width, 0.1, 200, 'Width'); checkNumber(mask.height, 0.1, 200, 'Height');
    checkNumber(mask.feather, 0, 100, 'Feather');
    if (mask.mode === 'blur') checkNumber(mask.sigma, 0.1, 100, 'Blur amount');
    // Minimum keeps existing transparency and fades: a mask never makes a pixel more opaque.
    const spot = {...alphaspot({shape: SHAPE[mask.shape], x: mask.x / 100, y: mask.y / 100, halfWidth: mask.width / 200, halfHeight: mask.height / 200,
      softness: mask.feather / 100, inside: mask.invert ? 0 : 1, outside: mask.invert ? 1 : 0, operation: MINIMUM}), [MODE]: mask.mode};
    const current = soleGroup(item, 'mask');
    if (current && current.mode === mask.mode) {
      const ops = [{op: 'update_filter', filter_id: current.filters[0].filter_id, enabled: true, properties: spot}];
      if (mask.mode === 'blur') ops.push({op: 'update_filter', filter_id: current.filters[1].filter_id, enabled: true, properties: {'av.sigma': fmt(mask.sigma)}},
        {op: 'update_filter', filter_id: current.filters[2].filter_id, enabled: true});
      return {ops};
    }
    const own = role => ({[KIND]: 'mask', [GROUP]: groupId, [ROLE]: role});
    const ops = [...removeOps(item, 'mask'), addOp(item, 'mask_start', {...spot, ...own('start')}, 'maskSimpleShape')];
    // av.planes 7 blurs colour only, so the mask edge keeps the feather set above.
    if (mask.mode === 'blur') ops.push(addOp(item, 'avfilter.gblur', {'av.sigma': fmt(mask.sigma), 'av.planes': '7', ...own('effect')}, 'blur_gaussian_av'),
      addOp(item, 'mask_apply', {transition: 'qtblend', 'transition.threads': '0', ...own('apply')}));
    const order = orderOps(item, context, true);
    return {ops: [...ops, ...order.ops], blocked: order.blocked, skipped: order.skipped};
  }
  function blendOps(item, context, mode, groupId) {
    if (!Number.isInteger(mode) || mode < 0 || mode > 23) throw new Error('Choose a blend mode.');
    const current = soleGroup(item, 'blend');
    if (current) return {ops: [{op: 'update_filter', filter_id: current.filters[0].filter_id, enabled: true, properties: {mode: String(mode)}}]};
    const order = orderOps(item, context, false);
    return {ops: [...removeOps(item, 'blend'), addOp(item, 'qtblend_mode', {mode: String(mode), [KIND]: 'blend', [GROUP]: groupId, [ROLE]: 'effect'}, 'qtBlendMode'), ...order.ops], skipped: order.skipped};
  }
  function blurOps(item, context, sigma, groupId) {
    checkNumber(sigma, 0.1, 100, 'Blur amount');
    const current = soleGroup(item, 'blur');
    if (current) return {ops: [{op: 'update_filter', filter_id: current.filters[0].filter_id, enabled: true, properties: {'av.sigma': fmt(sigma)}}]};
    const order = orderOps(item, context, true);
    return {ops: [...removeOps(item, 'blur'), addOp(item, 'avfilter.gblur', {'av.sigma': fmt(sigma), [KIND]: 'blur', [GROUP]: groupId, [ROLE]: 'effect'}, 'blur_gaussian_av'), ...order.ops],
      blocked: order.blocked, skipped: order.skipped};
  }
  function displayAspect(profile) {
    const width = Number(profile?.width), height = Number(profile?.height);
    if (!(width > 0 && height > 0)) throw new Error('The sequence size is unknown.');
    const dn = Number(profile.display_aspect_num), dd = Number(profile.display_aspect_den);
    const sn = Number(profile.sample_aspect_num), sd = Number(profile.sample_aspect_den);
    return {width, height, ratio: dn > 0 && dd > 0 ? dn / dd : sn > 0 && sd > 0 ? width * sn / sd / height : width / height};
  }
  // The picture area as an alphaspot rectangle with whole bars of `bar` pixel rows (or columns)
  // on both sides. alphaspot places pixel i at coordinate i, so the centre is (n - 1) / 2 and each
  // edge falls half a pixel between the last picture row and the first bar row. The rectangle
  // extends past the other two edges so they never show a bar.
  function barsGeometry(profile, aspect) {
    const {width, height, ratio} = displayAspect(profile);
    if (Math.abs(ratio - aspect) / aspect < 0.005) throw new Error(`The sequence is already about ${aspect}:1, so there is nothing to letterbox.`);
    if (ratio < aspect) {
      const bar = Math.round((height - height * ratio / aspect) / 2);
      if (bar < 1) throw new Error('The bars would be less than one pixel tall on this sequence.');
      return {orientation: 'letterbox', bar, width, height, x: 0.5, y: (height - 1) / (2 * height), halfWidth: 0.55, halfHeight: (height - 2 * bar) / (2 * height)};
    }
    const bar = Math.round((width - width * aspect / ratio) / 2);
    if (bar < 1) throw new Error('The bars would be less than one pixel wide on this sequence.');
    return {orientation: 'pillarbox', bar, width, height, x: (width - 1) / (2 * width), y: 0.5, halfWidth: (width - 2 * bar) / (2 * width), halfHeight: 0.55};
  }
  function barsOps(item, context, aspect, groupId) {
    if (!ASPECTS.some(([, value]) => value === aspect)) throw new Error('Choose an aspect preset.');
    const geometry = barsGeometry(context?.profile, aspect);
    // Overwrite: the bar area becomes fully opaque, then brightness 0 paints it black and
    // mask_apply composites it over the untouched picture, so the bars cover lower tracks too.
    const spot = {...alphaspot({shape: SHAPE.rectangle, x: geometry.x, y: geometry.y, halfWidth: geometry.halfWidth, halfHeight: geometry.halfHeight,
      softness: 0, inside: 0, outside: 1, operation: OVERWRITE}), [ASPECT]: String(aspect)};
    const current = soleGroup(item, 'bars');
    if (current) {
      const [start, effect, apply] = current.filters;
      const ops = [{op: 'update_filter', filter_id: start.filter_id, enabled: true, properties: spot},
        {op: 'update_filter', filter_id: effect.filter_id, enabled: true, properties: {level: '0'}},
        {op: 'update_filter', filter_id: apply.filter_id, enabled: true}];
      if (!barsAreLast(item) && !sharedProducer(item, context)) ops.push(...barsLastOps(item));
      return {ops, geometry};
    }
    const own = role => ({[KIND]: 'bars', [GROUP]: groupId, [ROLE]: role});
    return {geometry, ops: [...removeOps(item, 'bars'),
      addOp(item, 'mask_start', {...spot, ...own('start')}, 'maskSimpleShape'),
      addOp(item, 'brightness', {level: '0', ...own('effect')}),
      addOp(item, 'mask_apply', {transition: 'qtblend', 'transition.threads': '0', ...own('apply')})]};
  }
  function staticValue(text, fallback) {
    const points = parseAnimation(text === undefined ? '' : String(text), parseNumber);
    return points ? {value: points[0].value, animated: points.length > 1} : {value: fallback, animated: false};
  }
  function readMask(group) {
    const p = props(group.filters[0]), read = key => staticValue(p[key], NaN);
    const shape = read('filter.0'), x = read('filter.1'), y = read('filter.2'), w = read('filter.3'), h = read('filter.4');
    const feather = read('filter.6'), outside = read('filter.7'), inside = read('filter.8');
    const index = Math.round(shape.value * 3);
    const all = [shape, x, y, w, h, feather, outside, inside];
    const mask = {mode: group.mode, shape: index === 1 ? 'ellipse' : index === 0 ? 'rectangle' : null, x: x.value * 100, y: y.value * 100,
      width: w.value * 200, height: h.value * 200, feather: feather.value * 100, invert: outside.value > inside.value,
      animated: all.some(v => v.animated), complete: all.every(v => Number.isFinite(v.value))};
    if (group.mode === 'blur') mask.sigma = staticValue(props(group.filters[1])['av.sigma'], NaN).value;
    return mask;
  }

  const model = Object.freeze({
    CHANNELS, LABEL, BLEND, ASPECTS, MAX_KEYS, parseAnimation, parseRect, transformPoints, readChannel, readChannels,
    evaluate, approximateAt, fitToClip, signature, stampText, parseStamp, quantize, commonType, groups, soleGroup,
    sharedProducer, keyframeOps, deleteKeyframeOps, rampOps, maskOps, blendOps, blurOps, barsOps, barsGeometry,
    barsAreLast, removeOps, readMask, staticValue
  });
  window.filmClipFxModel = model;

  /* ---------------- Inspector UI ---------------- */

  if (typeof document === 'undefined' || typeof el !== 'function' || typeof edit !== 'function' || typeof clip !== 'function') return;
  const host = document.getElementById('clip-controls');
  if (!host) return;

  let busy = false, current = null, readings = null, shownKey = '', identity = '', ramp = {start: null, end: null};
  const buttons = [];
  const services = new Map();

  function selected() { try { const value = clip(); return value?.item && value?.track ? value : null; } catch { return null; } }
  function context() { return {tracks: timeline?.tracks || [], profile: timeline?.profile || {}}; }
  function regular() { return current?.item.type === 'clip'; }
  function video() { return regular() && current.track.kind === 'video'; }
  function editable() { return regular() && !trackLocked(current.track); }
  function inside() { const rel = playhead - (current?.item.start_frame ?? 0); return !!current && rel >= 0 && rel < current.item.duration_frames; }
  function groupId(kind) { return kind + '-' + Array.from(crypto.getRandomValues(new Uint8Array(5)), b => b.toString(16).padStart(2, '0')).join(''); }

  function action(label, run, canRun, cls = '') {
    const node = el('button', label, cls);
    node.type = 'button';
    node.addEventListener('click', async event => {
      event.preventDefault();
      if (busy || node.disabled) return;
      busy = true; syncButtons();
      try { await run(); }
      catch (error) { say(node, errorText(error), true); }
      finally { busy = false; syncButtons(); }
    });
    node.canRun = canRun;
    buttons.push(node);
    return node;
  }
  function syncButtons() {
    for (let i = buttons.length - 1; i >= 0; i--) {
      if (!buttons[i].isConnected) { buttons.splice(i, 1); continue; }
      buttons[i].disabled = busy || !buttons[i].canRun();
    }
  }
  function say(node, text, error = false) {
    const line = node.closest('details')?.querySelector('.film-clipfx-message');
    if (line) { line.textContent = text; line.classList.toggle('error', error); }
    notice(text, error);
  }
  function row(...nodes) { const wrap = el('div', undefined, 'film-clipfx-actions'); wrap.append(...nodes); return wrap; }
  function numberField(label, id, min, max, step, value) {
    const input = el('input'); input.type = 'number'; input.id = id;
    input.min = String(min); input.max = String(max); input.step = String(step); input.value = String(value);
    const wrap = el('label'); wrap.append(el('span', label), input);
    return {wrap, input};
  }
  function selectField(label, id, items) {
    const select = el('select'); select.id = id;
    for (const [text, value] of items) { const option = el('option', text); option.value = String(value); select.append(option); }
    const wrap = el('label'); wrap.append(el('span', label), select);
    return {wrap, select};
  }
  function checkField(label, id) {
    const input = el('input'); input.type = 'checkbox'; input.id = id;
    const wrap = el('label', undefined, 'film-clipfx-check'); wrap.append(input, el('span', label));
    return {wrap, input};
  }
  function block(title) {
    const node = el('section', undefined, 'film-clipfx-block');
    const heading = el('h3', title), state = el('span', 'Off', 'film-clipfx-state');
    heading.append(state); node.append(heading);
    return {node, state};
  }
  function setState(state, text, on) { state.textContent = text; state.classList.toggle('on', on); }

  // Keyframes
  const keys = el('details', undefined, 'film-clipfx'); keys.id = 'film-clipfx-keyframes'; keys.open = true;
  keys.append(el('summary', 'Keyframes'));
  const playheadLine = el('p', '', 'film-clipfx-status');
  const channelRow = el('div', undefined, 'film-clipfx-channels');
  const checks = {};
  for (const channel of CHANNELS) { const field = checkField(LABEL[channel], 'film-clipfx-key-' + channel); checks[channel] = field.input; channelRow.append(field.wrap); }
  const easing = selectField('Easing', 'film-clipfx-easing', [['Linear', 'linear'], ['Hold', 'discrete'], ['Smooth', 'smooth']]);
  const smoothNote = el('p', 'Smooth is a spline: values between keyframes are approximate and can overshoot.', 'film-clipfx-note warn');
  const keyButton = action('◆ Keyframe at playhead', keyframeAtPlayhead, () => editable() && inside(), 'primary film-clipfx-wide');
  keyButton.title = 'Add or replace a keyframe at the playhead with the Motion & audio values for the ticked channels';
  const loadButton = action('Load values at playhead', () => loadValues(false), () => regular() && inside(), 'film-clipfx-wide');
  loadButton.title = 'Show the animated values at the playhead in Motion & audio';
  const keyList = el('div', undefined, 'film-clipfx-keys'); keyList.setAttribute('role', 'list'); keyList.setAttribute('aria-label', 'Keyframes of the selected clip');
  const keyNotes = el('div');
  const rampBlock = block('Whole-clip ramp');
  setState(rampBlock.state, '', false);
  const rampSummary = el('p', '', 'film-clipfx-note film-clipfx-ramp');
  rampBlock.node.append(el('p', 'Replaces the ticked channels with one ramp from the start values (first frame) to the end values (last frame), taken from Motion & audio.', 'film-clipfx-note'),
    row(action('Set start', () => capture('start'), regular), action('Set end', () => capture('end'), regular), action('Apply', applyRamp, () => editable() && !!ramp.start && !!ramp.end)), rampSummary);
  const keyMessage = el('p', '', 'film-clipfx-message'); keyMessage.setAttribute('role', 'status');
  keys.append(playheadLine, channelRow, easing.wrap, smoothNote, keyButton, loadButton, keyList, keyNotes, rampBlock.node, keyMessage);

  // Clip FX
  const fx = el('details', undefined, 'film-clipfx'); fx.id = 'film-clipfx-effects'; fx.open = true;
  fx.append(el('summary', 'Clip FX'));
  const fxNote = el('p', '', 'film-clipfx-note');
  const maskBlock = block('Shape mask');
  const maskMode = selectField('Mode', 'film-clipfx-mask-mode', [['Cutout', 'cutout'], ['Masked blur', 'blur']]);
  const maskShape = selectField('Shape', 'film-clipfx-mask-shape', [['Rectangle', 'rectangle'], ['Ellipse', 'ellipse']]);
  const maskX = numberField('Center X %', 'film-clipfx-mask-x', 0, 100, 1, 50);
  const maskY = numberField('Center Y %', 'film-clipfx-mask-y', 0, 100, 1, 50);
  const maskW = numberField('Width %', 'film-clipfx-mask-width', 0.1, 200, 1, 50);
  const maskH = numberField('Height %', 'film-clipfx-mask-height', 0.1, 200, 1, 50);
  const maskFeather = numberField('Feather %', 'film-clipfx-mask-feather', 0, 100, 1, 20);
  const maskSigma = numberField('Blur amount', 'film-clipfx-mask-sigma', 0.1, 100, 0.5, 8);
  const maskInvert = checkField('Invert (affect outside)', 'film-clipfx-mask-invert');
  const maskNote = el('p', '', 'film-clipfx-note');
  maskBlock.node.append(maskMode.wrap, maskShape.wrap, maskX.wrap, maskY.wrap, maskW.wrap, maskH.wrap, maskFeather.wrap, maskSigma.wrap, maskInvert.wrap, maskNote,
    row(action('Apply mask', applyMask, () => editable() && video()), action('Remove', () => removeKind('mask', 'Shape mask'), () => editable() && has('mask'))));
  const blendBlock = block('Blend mode');
  const blendMode = selectField('Mode', 'film-clipfx-blend', BLEND);
  const blendNote = el('p', '', 'film-clipfx-note');
  blendBlock.node.append(blendMode.wrap, blendNote,
    row(action('Apply blend', applyBlend, () => editable() && video()), action('Remove', () => removeKind('blend', 'Blend mode'), () => editable() && has('blend'))));
  const blurBlock = block('Blur');
  const blurSigma = numberField('Amount', 'film-clipfx-blur', 0.1, 100, 0.5, 4);
  blurBlock.node.append(blurSigma.wrap, el('p', 'Gaussian blur over the whole clip (static).', 'film-clipfx-note'),
    row(action('Apply blur', applyBlur, () => editable() && video()), action('Remove', () => removeKind('blur', 'Blur'), () => editable() && has('blur'))));
  const barsBlock = block('Cinematic bars');
  const barsAspect = selectField('Aspect', 'film-clipfx-bars', ASPECTS);
  const barsNote = el('p', '', 'film-clipfx-note');
  barsBlock.node.append(barsAspect.wrap, barsNote,
    row(action('Apply bars', applyBars, () => editable() && video()), action('Remove', () => removeKind('bars', 'Cinematic bars'), () => editable() && has('bars'))));
  const fxBlocks = el('div');
  fxBlocks.append(maskBlock.node, blendBlock.node, blurBlock.node, barsBlock.node);
  const fxMessage = el('p', '', 'film-clipfx-message'); fxMessage.setAttribute('role', 'status');
  fx.append(fxNote, fxBlocks, fxMessage);

  const motion = $('apply-effects')?.closest('details');
  if (motion?.parentNode === host) motion.after(keys); else host.append(keys);
  const applied = $('effect-list')?.closest('details');
  if (applied?.parentNode === host) host.insertBefore(fx, applied); else host.append(fx);

  function has(kind) { return !!current && (current.item.filters || []).some(f => props(f)[KIND] === kind); }
  function checkedChannels() { return CHANNELS.filter(channel => checks[channel].checked && !checks[channel].disabled); }
  function readControls(channels) {
    const read = (id, name) => {
      const node = $(id), value = Number(node?.value);
      if (!node || node.value.trim() === '' || !Number.isFinite(value)) throw new Error(name + ' needs a number.');
      return value;
    };
    const values = {};
    if (channels.includes('transform')) values.transform = {cx: read('effect-x', 'Position X') / 100, cy: read('effect-y', 'Position Y') / 100, s: read('effect-scale', 'Scale') / 100, rot: read('effect-rotation', 'Rotation')};
    if (channels.includes('opacity')) values.opacity = {o: read('effect-opacity', 'Opacity') / 100};
    if (channels.includes('volume')) values.volume = {db: read('effect-volume', 'Volume')};
    return values;
  }
  // Setting .value does not fire input events, so app.js "Apply controls" does not treat these as edits.
  function writeControls(channel, value) {
    const set = (id, v) => { const node = $(id); if (node) node.value = String(Number(v.toFixed(2))); };
    if (channel === 'transform') { set('effect-x', value.cx * 100); set('effect-y', value.cy * 100); set('effect-scale', value.s * 100); set('effect-rotation', value.rot); }
    else if (channel === 'opacity') set('effect-opacity', value.o * 100);
    else set('effect-volume', value.db);
  }
  function describe(values) {
    const parts = [];
    if (values.transform) parts.push(`X ${+(values.transform.cx * 100).toFixed(1)}% · Y ${+(values.transform.cy * 100).toFixed(1)}% · ${+(values.transform.s * 100).toFixed(1)}% · ${+values.transform.rot.toFixed(1)}°`);
    if (values.opacity) parts.push(`opacity ${+(values.opacity.o * 100).toFixed(1)}%`);
    if (values.volume) parts.push(`${+values.volume.db.toFixed(1)} dB`);
    return parts.join(' · ');
  }

  // Filter edits keep the item order, so the clip is reselected by track and index afterwards.
  async function commit(ops) {
    const trackId = current.track.track_id, index = current.item.item_index;
    const next = await edit(ops);
    const track = next?.tracks?.find(t => t.track_id === trackId);
    const item = track?.items?.find(i => i.item_index === index && i.type === 'clip');
    if (item) { selectedClip = item.item_ref; selectedTrack = trackId; drawTimeline(); }
    return item;
  }
  function requireEditable() {
    current = selected();
    if (!current) throw new Error('Select a clip on the timeline.');
    readings = regular() ? readChannels(current.item) : null;
    if (!regular()) throw new Error('Clip FX apply to regular clips.');
    if (trackLocked(current.track)) throw new Error('Unlock ' + current.track.name + ' before changing this clip.');
    return current;
  }
  async function requireServices(names) {
    for (const name of names) {
      if (!services.has(name)) {
        const described = await call('describe_mlt_service', {kind: 'filter', name});
        services.set(name, !!described?.available);
      }
      if (!services.get(name)) throw new Error(name + ' is not available in the installed MLT engine.');
    }
  }

  async function keyframeAtPlayhead() {
    const {item} = requireEditable();
    const frame = playhead - item.start_frame, channels = checkedChannels();
    const ops = keyframeOps(item, context(), readings, channels, frame, readControls(channels), easing.select.value);
    const done = await commit(ops);
    if (done) await loadValues(true);
    say(keyButton, `Keyframe saved at clip frame ${frame} · ${channels.map(c => LABEL[c]).join(', ')} · ${easing.select.selectedOptions[0].textContent}.`);
  }
  async function deleteKeyframe(frame) {
    const {item} = requireEditable();
    const plan = deleteKeyframeOps(item, context(), readings, frame, easing.select.value);
    const done = await commit(plan.ops);
    if (done && inside()) await loadValues(true);
    say(keyList, `Keyframe at clip frame ${frame} deleted (${plan.channels.map(c => LABEL[c]).join(', ')}).`);
  }
  async function loadValues(quiet) {
    current = selected();
    if (!current || !regular()) throw new Error('Select a clip on the timeline.');
    readings = readChannels(current.item);
    const frame = playhead - current.item.start_frame;
    if (frame < 0 || frame >= current.item.duration_frames) throw new Error('Move the playhead into the selected clip first.');
    const loaded = [], skipped = [], approximate = [];
    for (const channel of CHANNELS) {
      if (checks[channel].disabled) continue;
      const reading = readings[channel];
      if (!reading.verified) { skipped.push(LABEL[channel]); continue; }
      writeControls(channel, evaluate(reading.points, frame));
      loaded.push(LABEL[channel]);
      if (approximateAt(reading.points, frame)) approximate.push(LABEL[channel]);
    }
    if (quiet) return;
    let text = loaded.length ? `Motion & audio now show clip frame ${frame} (${loaded.join(', ')}).` : 'No readable animation to load.';
    if (approximate.length) text += ` ${approximate.join(', ')}: approximate (smooth).`;
    if (skipped.length) text += ` ${skipped.join(', ')} not loaded (cannot be read reliably).`;
    say(loadButton, text);
  }
  function capture(which) {
    current = selected();
    if (!current) throw new Error('Select a clip on the timeline.');
    const channels = CHANNELS.filter(channel => !checks[channel].disabled);
    const values = readControls(channels);
    for (const channel of channels) checkRange(channel, values[channel]);
    ramp[which] = values;
    paintRamp();
    say(rampSummary, `Ramp ${which} set from Motion & audio.`);
  }
  async function applyRamp() {
    const {item} = requireEditable();
    const channels = checkedChannels();
    const ops = rampOps(item, context(), readings, channels, ramp.start, ramp.end, easing.select.value);
    const done = await commit(ops);
    if (done && inside()) await loadValues(true);
    say(rampSummary, `Whole-clip ramp applied to ${channels.map(c => LABEL[c]).join(', ')}.`);
  }
  async function applyMask() {
    requireEditable();
    const mode = maskMode.select.value;
    await requireServices(mode === 'blur' ? ['mask_start', 'frei0r.alphaspot', 'avfilter.gblur', 'mask_apply'] : ['mask_start', 'frei0r.alphaspot']);
    const {item} = requireEditable();
    const plan = maskOps(item, context(), {mode, shape: maskShape.select.value, x: Number(maskX.input.value), y: Number(maskY.input.value),
      width: Number(maskW.input.value), height: Number(maskH.input.value), feather: Number(maskFeather.input.value),
      invert: maskInvert.input.checked, sigma: Number(maskSigma.input.value)}, groupId('mask'));
    await commit(plan.ops);
    say(maskBlock.node, (mode === 'blur' ? 'Masked blur saved.' : 'Cutout mask saved.') + orderNote(plan) + ' Render a frame to review.');
  }
  async function applyBlend() {
    requireEditable();
    await requireServices(['qtblend_mode']);
    const {item} = requireEditable();
    const plan = blendOps(item, context(), Number(blendMode.select.value), groupId('blend'));
    await commit(plan.ops);
    say(blendBlock.node, 'Blend mode saved: ' + blendMode.select.selectedOptions[0].textContent + '.' + orderNote(plan));
  }
  async function applyBlur() {
    requireEditable();
    await requireServices(['avfilter.gblur']);
    const {item} = requireEditable();
    const plan = blurOps(item, context(), Number(blurSigma.input.value), groupId('blur'));
    await commit(plan.ops);
    say(blurBlock.node, 'Blur saved.' + orderNote(plan));
  }
  async function applyBars() {
    requireEditable();
    await requireServices(['mask_start', 'frei0r.alphaspot', 'brightness', 'mask_apply']);
    const {item} = requireEditable();
    const plan = barsOps(item, context(), Number(barsAspect.select.value), groupId('bars'));
    await commit(plan.ops);
    say(barsBlock.node, `${barsAspect.select.selectedOptions[0].textContent} bars saved (${plan.geometry.bar} px ${plan.geometry.orientation === 'letterbox' ? 'top and bottom' : 'left and right'}).`);
  }
  async function removeKind(kind, label) {
    const {item} = requireEditable();
    const ops = removeOps(item, kind);
    if (!ops.length) throw new Error(label + ' is not applied to this clip.');
    await commit(ops);
    say(fxMessage, label + ' removed.');
  }
  function orderNote(plan) {
    if (plan.skipped) return ' This clip shares its source service with another clip, so effect order was left as is.';
    if (plan.blocked) return ' Motion stays before another effect on this clip, so this effect is applied after Motion (fixed in the frame).';
    return '';
  }

  function refresh() {
    const next = selected();
    const key = next ? next.item.item_ref + '|' + (timeline?.revision || '') : '';
    if (key === shownKey) { paintPlayhead(); return; }
    shownKey = key; current = next;
    if (!next) { readings = null; syncButtons(); return; }
    // Same clip across revisions: keep the ticked channels, easing and ramp captures.
    const id = next.track.track_id + ':' + next.item.item_index + ':' + (next.item.producer_id || '');
    const sameClip = id === identity;
    if (!sameClip) {
      identity = id; ramp = {start: null, end: null};
      for (const line of [keyMessage, fxMessage]) { line.textContent = ''; line.classList.remove('error'); }
    }
    render(sameClip);
  }
  function render(sameClip) {
    readings = regular() ? readChannels(current.item) : null;
    const isVideo = current.track.kind === 'video';
    checks.transform.disabled = checks.opacity.disabled = !isVideo || !regular();
    checks.volume.disabled = !regular();
    if (!sameClip) {
      const animated = readings ? CHANNELS.filter(c => !checks[c].disabled && readings[c].verified && readings[c].filter && readings[c].points.length > 1) : [];
      for (const channel of CHANNELS) checks[channel].checked = !checks[channel].disabled && (animated.length ? animated.includes(channel) : channel === (isVideo ? 'transform' : 'volume'));
      easing.select.value = (readings && commonType(CHANNELS, readings)) || 'linear';
    }
    for (const channel of CHANNELS) if (checks[channel].disabled) checks[channel].checked = false;
    paintKeys(); paintRamp(); paintEffects(sameClip); paintPlayhead(); syncButtons();
  }
  function paintPlayhead() {
    if (!current || current.item.item_ref !== selectedClip) return;
    const item = current.item, frame = playhead - item.start_frame;
    const text = !regular() ? 'Keyframes apply to regular clips.' : inside() ? `Playhead at clip frame ${frame} of ${item.duration_frames}.` : 'Move the playhead into this clip to keyframe it.';
    if (playheadLine.textContent !== text) playheadLine.textContent = text;
    for (const node of keyList.children) node.classList?.toggle('current', node.dataset.frame === String(frame));
    keyButton.disabled = busy || !keyButton.canRun();
    loadButton.disabled = busy || !loadButton.canRun();
  }
  function paintKeys() {
    keyList.replaceChildren(); keyNotes.replaceChildren();
    if (!readings) return;
    const item = current.item, rows = new Map();
    let beyond = 0;
    for (const channel of CHANNELS) {
      const reading = readings[channel];
      if (checks[channel].disabled && !reading.animated) continue;
      if (!reading.verified) {
        keyNotes.append(el('p', `${LABEL[channel]} keyframes are left as they are: ${reading.reason}. To change them, replace them with a whole-clip ramp.`, 'film-clipfx-note warn'));
        continue;
      }
      if (!reading.filter) continue;
      for (const point of reading.points) {
        if (point.frame >= item.duration_frames) { beyond++; continue; }
        if (!rows.has(point.frame)) rows.set(point.frame, []);
        rows.get(point.frame).push(channel);
      }
    }
    for (const frame of [...rows.keys()].sort((a, b) => a - b)) {
      const node = el('div', undefined, 'film-clipfx-key'); node.dataset.frame = String(frame); node.setAttribute('role', 'listitem');
      const label = el('span', `◆ ${tc(item.start_frame + frame)} · ${rows.get(frame).map(c => LABEL[c]).join(', ')}`);
      label.title = `Clip frame ${frame}`;
      const go = el('button', 'Go'); go.type = 'button'; go.title = 'Move the playhead to this keyframe';
      go.addEventListener('click', () => seekTimeline(item.start_frame + frame, true));
      node.append(label, go);
      if (frame > 0) { const remove = action('×', () => deleteKeyframe(frame), editable); remove.title = 'Delete this keyframe'; remove.setAttribute('aria-label', 'Delete keyframe at clip frame ' + frame); node.append(remove); }
      else node.append(el('span'));
      keyList.append(node);
    }
    if (!rows.size) keyList.append(el('p', 'No keyframes yet. Set Motion & audio, then press ◆ Keyframe at playhead.', 'film-clipfx-note'));
    if (beyond) keyNotes.append(el('p', `${beyond} keyframe value(s) lie past the clip end; the next keyframe change replaces them with the value at the last frame.`, 'film-clipfx-note'));
    smoothNote.hidden = easing.select.value !== 'smooth';
  }
  function paintRamp() {
    rampSummary.textContent = [ramp.start ? 'Start: ' + describe(ramp.start) : 'Start: not set', ramp.end ? 'End: ' + describe(ramp.end) : 'End: not set'].join('\n');
  }
  function paintEffects(sameClip) {
    const item = current.item, ctx = context();
    if (!sameClip) {
      maskMode.select.value = 'cutout'; maskShape.select.value = 'rectangle';
      for (const [field, value] of [[maskX, 50], [maskY, 50], [maskW, 50], [maskH, 50], [maskFeather, 20], [maskSigma, 8], [blurSigma, 4]]) field.input.value = String(value);
      maskInvert.input.checked = false; blendMode.select.value = '0'; barsAspect.select.value = '2.39';
    }
    fxBlocks.hidden = !video();
    fxNote.textContent = !regular() ? 'Clip FX apply to regular clips.' : !video() ? 'Clip FX apply to clips on video tracks.' : trackLocked(current.track) ? 'Unlock ' + current.track.name + ' to change Clip FX.' : '';
    fxNote.classList.toggle('warn', false);
    if (!video()) return;
    if (sharedProducer(item, ctx)) { fxNote.textContent = 'This clip shares its source service with another timeline clip, so changing or removing its effects also changes that clip.'; fxNote.classList.add('warn'); }

    const masks = groups(item, 'mask'), mask = soleGroup(item, 'mask');
    if (mask) {
      const value = readMask(mask);
      setState(maskBlock.state, (mask.mode === 'blur' ? 'Masked blur' : 'Cutout') + (mask.enabled ? '' : ' · disabled'), mask.enabled);
      maskMode.select.value = mask.mode;
      if (value.shape) maskShape.select.value = value.shape;
      if (value.complete) {
        maskX.input.value = String(+value.x.toFixed(2)); maskY.input.value = String(+value.y.toFixed(2));
        maskW.input.value = String(+value.width.toFixed(2)); maskH.input.value = String(+value.height.toFixed(2));
        maskFeather.input.value = String(+value.feather.toFixed(2)); maskInvert.input.checked = value.invert;
      }
      if (Number.isFinite(value.sigma)) maskSigma.input.value = String(+value.sigma.toFixed(2));
      maskNote.dataset.extra = !value.shape ? 'Its shape was set outside Clip FX; applying replaces it. ' : value.animated ? 'Some values are animated outside Clip FX; the first keyframe is shown and applying makes them static. ' : '';
    } else {
      setState(maskBlock.state, masks.length ? 'Needs repair' : 'Off', false);
      maskNote.dataset.extra = masks.length ? 'Part of this mask was removed or reordered; Apply rebuilds it. ' : '';
    }
    paintMaskMode();

    const blends = groups(item, 'blend'), blend = soleGroup(item, 'blend');
    for (const option of [...blendMode.select.options]) if (option.dataset.extra) option.remove();
    if (blend) {
      const mode = parseNumber(props(blend.filters[0]).mode);
      if (Number.isInteger(mode) && !BLEND.some(([, v]) => v === mode)) { const option = el('option', 'Other (' + mode + ')'); option.value = String(mode); option.dataset.extra = '1'; blendMode.select.append(option); }
      if (Number.isInteger(mode)) blendMode.select.value = String(mode);
      setState(blendBlock.state, (blendMode.select.selectedOptions[0]?.textContent || 'On') + (blend.enabled ? '' : ' · disabled'), blend.enabled);
    } else setState(blendBlock.state, blends.length ? 'Needs repair' : 'Off', false);
    const videoTracks = (timeline?.tracks || []).filter(t => t.kind === 'video').sort((a, b) => a.xml_index - b.xml_index);
    const bottom = videoTracks[0]?.track_id === current.track.track_id;
    const foreign = (item.filters || []).some(f => f.service === 'qtblend_mode' && !props(f)[KIND]);
    blendNote.textContent = 'Changes how this clip mixes with the video tracks below it (qtblend compositing, FilmEditor’s default for upper tracks).'
      + (bottom ? ' This clip is on the bottom video track, so there is nothing below it to blend with.' : '')
      + (foreign ? ' Another blend mode filter on this clip, set outside Clip FX, may override this one.' : '');

    const blurs = groups(item, 'blur'), blur = soleGroup(item, 'blur');
    if (blur) {
      const sigma = staticValue(props(blur.filters[0])['av.sigma'], NaN).value;
      if (Number.isFinite(sigma)) blurSigma.input.value = String(+sigma.toFixed(2));
      setState(blurBlock.state, 'On' + (blur.enabled ? '' : ' · disabled'), blur.enabled);
    } else setState(blurBlock.state, blurs.length ? 'Needs repair' : 'Off', false);

    const allBars = groups(item, 'bars'), bars = soleGroup(item, 'bars');
    if (bars) {
      const aspect = parseNumber(props(bars.filters[0])[ASPECT]);
      if (ASPECTS.some(([, v]) => v === aspect)) barsAspect.select.value = String(aspect);
      setState(barsBlock.state, (barsAspect.select.selectedOptions[0]?.textContent || 'On') + (bars.enabled ? '' : ' · disabled'), bars.enabled);
    } else setState(barsBlock.state, allBars.length ? 'Needs repair' : 'Off', false);
    paintBarsNote();
  }
  function paintMaskMode() {
    const blur = maskMode.select.value === 'blur';
    maskSigma.wrap.hidden = !blur;
    maskNote.textContent = (maskNote.dataset.extra || '') + (blur
      ? 'Blurs inside the shape, or outside it when inverted. Feather softens the edge inward, as a share of the shape size.'
      : 'Keeps the shape and makes the rest transparent (inverted: cuts a hole). It only shows over a clip on a lower video track; with nothing below, the cut area is black.');
  }
  function paintBarsNote() {
    if (!current) return;
    let text;
    try {
      const geometry = barsGeometry(timeline?.profile, Number(barsAspect.select.value));
      text = `Black bars ${geometry.bar} px ${geometry.orientation === 'letterbox' ? 'top and bottom' : 'left and right'} on this ${geometry.width} × ${geometry.height} sequence. They cover lower tracks too.`;
    } catch (error) { text = errorText(error); }
    if (soleGroup(current.item, 'bars') && !barsAreLast(current.item)) text += ' Another effect now follows the bars; Apply bars again to keep them fixed to the frame.';
    barsNote.textContent = text;
  }

  for (const [id, channel] of [['effect-x', 'transform'], ['effect-y', 'transform'], ['effect-scale', 'transform'], ['effect-rotation', 'transform'], ['effect-opacity', 'opacity'], ['effect-volume', 'volume']]) {
    $(id)?.addEventListener('input', () => { if (!checks[channel].disabled) checks[channel].checked = true; });
  }
  easing.select.addEventListener('change', () => { smoothNote.hidden = easing.select.value !== 'smooth'; });
  maskMode.select.addEventListener('change', paintMaskMode);
  barsAspect.select.addEventListener('change', paintBarsNote);

  // Follow selection and revision changes through the inspector, and the playhead through the transport.
  if (typeof drawInspector === 'function') {
    const draw = drawInspector;
    drawInspector = function (...args) {
      const result = draw.apply(this, args);
      try { refresh(); } catch (error) { keyMessage.textContent = errorText(error); }
      return result;
    };
  }
  if (typeof updateTransport === 'function') {
    const transport = updateTransport;
    updateTransport = function (...args) {
      const result = transport.apply(this, args);
      try { paintPlayhead(); } catch {}
      return result;
    };
  }
  refresh();
})();
