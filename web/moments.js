'use strict';

/* Key moments: sample frames from timeline clips, optionally ask fal.ai vision for the
   moments that fit an edit brief, then turn chosen moments into revision-checked edits.
   Model text is untrusted and rendered with textContent only. */
(() => {
  if (window.filmMomentsInstalled) return;
  window.filmMomentsInstalled = true;
  if (typeof api !== 'function' || typeof call !== 'function') return;

  const native = window.FilmDesktop?.falKey;
  let current = null, poll = null, settings = null;
  const picked = new Set();

  const button = (label, action, cls = '') => {
    const node = el('button', label, cls); node.type = 'button';
    node.addEventListener('click', async () => {
      if (node.disabled) return; node.disabled = true;
      try { await action(); } catch (e) { status(errorText(e), true); }
      finally { if (node.isConnected) node.disabled = false; }
    });
    return node;
  };
  const field = (label, control, cls = 'film-moments-field') => { const n = el('label', undefined, cls); n.append(el('span', label), control); return n; };
  const status = (text, error = false) => { message.textContent = text; message.classList.toggle('error', error); };
  const money = v => '$' + Number(v || 0).toFixed(v < 0.1 ? 4 : 2);
  const tc = s => { const m = Math.floor(s / 60), r = s - m * 60; return m + ':' + r.toFixed(1).padStart(4, '0'); };

  const dialog = el('dialog', undefined, 'film-moments-dialog'); dialog.id = 'film-moments-dialog';
  const head = el('div', undefined, 'film-moments-heading');
  const title = el('h2', 'Find key moments'); title.id = 'film-moments-title';
  dialog.setAttribute('aria-labelledby', title.id);
  const close = el('button', '×', 'film-moments-close'); close.type = 'button'; close.setAttribute('aria-label', 'Close key moments');
  close.onclick = () => dialog.close();
  const eyebrow = el('div'); eyebrow.append(el('span', 'FRAME ANALYSIS', 'eyebrow'), title);
  head.append(eyebrow, close);

  // Brief and scope
  const brief = el('textarea'); brief.id = 'film-moments-brief'; brief.rows = 3; brief.maxLength = 4000;
  brief.placeholder = 'Describe the edit, e.g. "30 s energetic travel reel: wide establishing shots, people laughing, the sunset reveal".';
  const scope = el('select'); scope.id = 'film-moments-scope';
  for (const [v, l] of [['all', 'Every video clip in the sequence (up to 8)'], ['selected', 'Selected timeline clip']]) { const o = el('option', l); o.value = v; scope.append(o); }
  const frames = el('input'); frames.type = 'number'; frames.min = 4; frames.max = 16; frames.value = 12; frames.id = 'film-moments-frames';
  const model = el('select'); model.id = 'film-moments-model';
  const setup = el('section', undefined, 'film-moments-section');
  setup.append(el('h3', 'What are you cutting?'), brief,
    el('div', undefined, 'film-moments-grid'));
  setup.lastChild.append(field('Clips', scope), field('Frames per clip', frames), field('Model', model));

  const privacy = el('p', '', 'film-moments-help');
  const actions = el('div', undefined, 'film-moments-actions');
  actions.append(
    button('Extract frames only (local, free)', () => start(false)),
    button('Analyze with fal.ai', () => start(true), 'primary'));
  setup.append(privacy, actions);

  // fal.ai settings (native transport only)
  const keySection = el('details', undefined, 'film-moments-section film-moments-key');
  const keyState = el('span', 'Checking…');
  const summary = el('summary'); summary.append('fal.ai key · ', keyState); keySection.append(summary);
  const keyInput = el('input'); keyInput.type = 'password'; keyInput.autocomplete = 'off'; keyInput.placeholder = 'Paste your fal.ai API key'; keyInput.id = 'film-moments-key';
  const limit = el('input'); limit.type = 'number'; limit.min = 0; limit.max = 100; limit.step = 0.25; limit.id = 'film-moments-limit';
  const spend = el('p', '', 'film-moments-help');
  const keyActions = el('div', undefined, 'film-moments-actions');
  keyActions.append(
    button('Save key', async () => { await saveSetting({action: 'set', key: keyInput.value}); keyInput.value = ''; status('Key saved to your login Keychain.'); }),
    button('Remove key', async () => { await saveSetting({action: 'clear'}); status('Key removed.'); }),
    button('Set daily limit', async () => { await saveSetting({action: 'limit', daily_limit_usd: Number(limit.value)}); status('Daily limit saved.'); }));
  keySection.append(
    el('p', 'Stored in your macOS login Keychain. FilmEditor never shows it again or gives it to the chat agent, but any program running as you (including a full-access agent) can read Keychain items created this way.', 'film-moments-help'),
    field('API key', keyInput), field('Daily spend limit (USD)', limit), spend, keyActions);
  if (!native) keySection.append(el('p', 'Key settings are available in the FilmEditor app only.', 'film-moments-help'));

  const message = el('p', '', 'film-moments-status'); message.setAttribute('role', 'status');
  const jobs = el('div', undefined, 'film-moments-jobs');
  const results = el('div', undefined, 'film-moments-results');
  const applyBar = el('div', undefined, 'film-moments-actions film-moments-apply');
  const chosenCount = el('span', 'No moments chosen', 'film-moments-help');
  applyBar.append(chosenCount,
    button('Add markers', () => apply('markers')),
    button('Trim clips to moment', () => apply('trim')),
    button('Build selects sequence', () => apply('selects')));
  dialog.append(head, setup, keySection, message, jobs, applyBar, results);

  async function saveSetting(body) {
    if (!native) throw new Error('Open FilmEditor to change fal.ai settings.');
    paintSettings(await native(body));
  }
  function paintSettings(value) {
    settings = value;
    keyState.textContent = value.configured ? 'configured' : 'not set';
    limit.value = value.daily_limit_usd;
    spend.textContent = `Today: ${money(value.spent_today_usd)} of ${money(value.daily_limit_usd)}` + (value.held_usd ? ` (+${money(value.held_usd)} held for running requests)` : '');
    privacy.textContent = value.privacy + ' Costs are billed by fal.ai to your account; each clip is one request.';
    const old = model.value; model.replaceChildren();
    for (const id of value.models || []) { const o = el('option', id); o.value = id; model.append(o); }
    model.value = old && value.models.includes(old) ? old : value.default_model;
  }
  async function loadSettings() {
    try { paintSettings(native ? await native({action: 'get'}) : await call('film_fal_status')); }
    catch (e) { keyState.textContent = 'unavailable'; }
  }

  function selectedRef() {
    try { return typeof clip === 'function' ? clip()?.item?.item_ref : null; } catch { return null; }
  }
  async function start(analyze) {
    const args = {frames_per_clip: Math.round(Number(frames.value) || 12)};
    if (scope.value === 'selected') {
      const ref = selectedRef(); if (!ref) throw new Error('Select a clip on the timeline first.');
      args.clip_refs = [ref];
    }
    if (analyze) {
      if (brief.value.trim().length < 3) throw new Error('Describe the edit you want first.');
      if (!settings?.configured) throw new Error('Add your fal.ai API key below first.');
      args.brief = brief.value.trim(); args.model = model.value;
    }
    const job = await call(analyze ? 'film_moments_analyze' : 'film_moments_extract', args);
    status(analyze ? 'Analyzing… frames are extracted locally, then each clip is sent to fal.ai.' : 'Extracting frames locally…');
    show(job);
  }

  let painting = 0;
  async function show(job) {
    clearTimeout(poll);
    const ticket = ++painting;
    if (current?.id !== job.id) picked.clear();
    current = job;
    await paintJob(job, ticket);
    listJobs().catch(() => {});
    if (ticket !== painting) return;   // A newer poll or selection owns the view.
    if (['queued', 'running'].includes(job.status)) poll = setTimeout(async () => {
      if (!dialog.open || ticket !== painting) return;
      try { await show(await call('film_moments_status', {job_id: job.id})); }
      catch (e) { status('Lost contact with the analysis job: ' + errorText(e) + ' Reopen it from the list.', true); }
    }, 2000);
    else { loadSettings(); if (job.status === 'completed') status(job.kind === 'analyze' ? `Done · ${money(job.cost_usd)} charged.` : 'Frames ready.'); else if (job.error) status(job.error, true); }
  }

  async function listJobs() {
    const value = await call('film_moments_status', {});
    jobs.replaceChildren();
    for (const job of value.jobs) {
      const row = el('div', undefined, 'film-moments-job' + (current?.id === job.id ? ' active' : ''));
      row.append(el('span', (job.kind === 'analyze' ? 'Analysis' : 'Frames') + ' · ' + job.status + (job.cost_usd ? ' · ' + money(job.cost_usd) : '')),
        el('span', job.brief || '—', 'film-moments-brief'));
      row.append(button('Open', async () => show(await call('film_moments_status', {job_id: job.id}))));
      if (['queued', 'running'].includes(job.status)) row.append(button('Cancel', async () => { await call('film_moments_cancel', {job_id: job.id}); listJobs(); }));
      jobs.append(row);
    }
  }

  async function image(path, alt) {
    const img = el('img'); img.alt = alt; img.loading = 'lazy';
    try { img.src = (await api('/api/media-url', {path})).url; } catch {}
    return img;
  }

  async function paintJob(job, ticket) {
    // Build off-screen and swap in once, so a slower, older paint can never mix into a newer one.
    const view = el('div');
    if (job.note) view.append(el('p', job.note, 'film-moments-help'));
    for (const s of job.skipped || []) view.append(el('p', `Skipped ${s.track || ''} clip at frame ${s.start_frame}: ${s.reason}`, 'film-moments-help'));
    for (const c of job.clips) {
      const card = el('section', undefined, 'film-moments-clip');
      card.append(el('h3', `${c.name} · ${c.track} · source ${tc(c.source_start)}–${tc(c.source_end)}` + (c.truncated ? ' (first 10 min)' : '')));
      if (c.error) card.append(el('p', c.error, 'film-moments-help error'));
      if (c.contact_sheet) card.append(await image(c.contact_sheet, 'Sampled frames from ' + c.name));
      else if (!c.frames) card.append(el('p', 'Waiting for frames…', 'film-moments-help'));
      for (const m of c.moments || []) {
        const row = el('label', undefined, 'film-moments-moment');
        const box = el('input'); box.type = 'checkbox'; box.checked = picked.has(m.id);
        box.onchange = () => { box.checked ? picked.add(m.id) : picked.delete(m.id); chosenCount.textContent = picked.size ? picked.size + ' chosen' : 'No moments chosen'; };
        const thumb = c.frames?.reduce((best, f) => Math.abs(f.seconds - m.start) < Math.abs(best.seconds - m.start) ? f : best, c.frames[0]);
        const text = el('span', undefined, 'film-moments-text');
        text.append(el('strong', `${m.label} · ${tc(m.start)}–${tc(m.end)} · ${Math.round(m.score * 100)}%`), el('span', m.reason));
        row.append(box);
        if (thumb) row.append(await image(thumb.path, m.label));
        row.append(text);
        const jump = el('button', 'Jump'); jump.type = 'button';
        jump.onclick = e => { e.preventDefault(); if (typeof seekTimeline === 'function' && typeof fps === 'function') seekTimeline(c.start_frame + Math.round(m.start * fps()) - c.in_frame, true); };
        row.append(jump); card.append(row);
      }
      if (c.moments && !c.moments.length) card.append(el('p', 'The model returned no usable moments for this clip.', 'film-moments-help'));
      view.append(card);
    }
    if (ticket !== painting) return;
    results.replaceChildren(...view.childNodes);
    applyBar.hidden = job.kind !== 'analyze' || job.status !== 'completed';
  }

  async function apply(action) {
    if (!current || !picked.size) throw new Error('Tick at least one moment.');
    if (action === 'selects' && !confirm('Create a new "Selects" sequence from the chosen moments? It becomes the active sequence; your current sequence is unchanged.')) return;
    const result = await call('film_moments_apply', {job_id: current.id, moment_ids: [...picked], action, expected_revision: revision()});
    if (typeof refresh === 'function') await refresh(true);
    try { if (typeof applyTimeline === 'function') applyTimeline(await api('/api/editor')); } catch {}
    status(action === 'markers' ? `Added ${result.operations} markers.` : action === 'trim' ? `Trimmed the chosen clips (${result.operations} edits). Later clips keep their positions, so gaps may open.` : `Built a selects sequence with ${result.clips} clips.`);
  }

  const open = el('button', '✦ Moments'); open.type = 'button'; open.id = 'moments-open';
  open.title = 'Find key moments in your timeline clips';
  open.onclick = async () => { dialog.showModal(); await loadSettings(); listJobs().catch(() => {}); applyBar.hidden = true; };
  document.querySelector('.workspaces')?.append(open);
  document.body.append(dialog);
  dialog.addEventListener('close', () => clearTimeout(poll));
})();
