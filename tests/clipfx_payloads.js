// Builds Clip FX op payloads with the real web/clipfx.js model for one harness step.
// Usage (from tests/real_clipfx_acceptance.py): node clipfx_payloads.js <scenario> <snapshot.json> '<args json>'
globalThis.window = globalThis;
require(require('path').join(__dirname, '..', 'web', 'clipfx.js'));
const fs = require('fs');
const m = window.filmClipFxModel;
const [, , scenario, snapshotPath, raw] = process.argv;
const snap = JSON.parse(fs.readFileSync(snapshotPath, 'utf8'));
const args = raw ? JSON.parse(raw) : {};
const ctx = {tracks: snap.tracks, profile: snap.profile};
const track = snap.tracks.find(t => t.name === args.track);
const item = track.items.filter(i => i.type === 'clip')[args.index || 0];
const readings = m.readChannels(item);

function summary() {
  const round = v => Object.fromEntries(Object.entries(v).map(([k, x]) => [k, +x.toFixed(4)]));
  const channels = Object.fromEntries(m.CHANNELS.map(c => {
    const r = readings[c];
    return [c, {verified: r.verified, animated: r.animated, filter: r.filter?.filter_id || null, reason: r.reason || null,
      points: r.points ? r.points.map(p => [p.frame, p.type, round(p.value)]) : null}];
  }));
  const groups = Object.fromEntries(['mask', 'blend', 'blur', 'bars'].map(kind => [kind, m.groups(item, kind).map(g => ({valid: g.valid, mode: g.mode,
    filters: g.filters.map(f => [f.filter_index, f.service, f.properties['film:clipfx-role']])}))]));
  const mask = m.soleGroup(item, 'mask');
  return {item_ref: item.item_ref, in_frame: item.in_frame, duration: item.duration_frames, channels, groups,
    barsAreLast: m.barsAreLast(item), mask: mask ? m.readMask(mask) : null,
    filterOrder: [...item.filters].sort((a, b) => a.filter_index - b.filter_index).map(f => f.service + (f.properties['film:clipfx'] ? ':' + f.properties['film:clipfx'] : '') +
      (f.properties['shotcut:mcpTransform'] === '1' ? ':transform' : f.properties['shotcut:mcpOpacity'] === '1' ? ':opacity' : f.properties['shotcut:mcpVolume'] === '1' ? ':volume' : ''))};
}

let result;
try {
  switch (scenario) {
    case 'read': result = summary(); break;
    case 'key': result = {ops: m.keyframeOps(item, ctx, readings, args.channels, args.frame, args.values, args.interpolation)}; break;
    case 'delete': result = m.deleteKeyframeOps(item, ctx, readings, args.frame, args.interpolation || 'linear'); break;
    case 'ramp': result = {ops: m.rampOps(item, ctx, readings, args.channels, args.start, args.end, args.interpolation)}; break;
    case 'mask': result = m.maskOps(item, ctx, args.mask, args.group); break;
    case 'blend': result = m.blendOps(item, ctx, args.mode, args.group); break;
    case 'blur': result = m.blurOps(item, ctx, args.sigma, args.group); break;
    case 'bars': result = m.barsOps(item, ctx, args.aspect, args.group); break;
    case 'remove': result = {ops: m.removeOps(item, args.kind)}; break;
    default: throw new Error('unknown scenario ' + scenario);
  }
} catch (error) { result = {error: error.message}; }
process.stdout.write(JSON.stringify(result));
