'use strict';
// All page content is set as text, never as HTML: labels come from other people's websites.
const $ = s => document.querySelector(s);
const h = (tag, props = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) k.startsWith('on') ? e.addEventListener(k.slice(2), v) : k in e && k !== 'list' ? e[k] = v : e.setAttribute(k, v);
  e.append(...kids.flat().filter(x => x !== null && x !== undefined && x !== false)); return e;
};
async function api(path, method = 'GET', body) {
  const opt = { method, headers: { 'X-Applydesk': '1' } };
  if (body instanceof FormData) opt.body = body; else if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers['Content-Type'] = 'application/json'; }
  let r; try { r = await fetch(path, opt); } catch { throw Error('Applydesk is not running. Start it again from the terminal.'); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw Error(typeof d.detail === 'string' ? d.detail : 'That did not work. Try again.');
  return d;
}
let toastT; const toast = m => { const t = $('#toast'); t.textContent = m; t.hidden = false; clearTimeout(toastT); toastT = setTimeout(() => t.hidden = true, 6000); };
const run = async (fn, btn) => { if (btn) btn.disabled = true; try { return await fn(); } catch (e) { toast(e.message); } finally { if (btn) btn.disabled = false; poll(true); } };

let S = { v: 0, apps: [] }, shownApp = '', sel = null, intents = [], drafts = {}, busy = false;
const WORD = { queued: 'Waiting', filling: 'Filling…', review: 'Ready for review', attention: 'Needs attention', submitting: 'Submitting…', submitted: 'Submitted', closed: 'Tab closed', error: 'Could not fill' };
function status(a) {
  if (a.status === 'review') return a.blockers ? [`${a.blockers} to review`, 'check'] : ['Ready to submit', 'ok'];
  return [WORD[a.status], a.status === 'submitted' ? 'ok' : ['attention', 'error'].includes(a.status) ? 'need' : ''];
}
async function poll(force) {
  if (busy) return; busy = true;
  try { const d = await api('/api/state?v=' + (force ? 0 : S.v)); if (d.apps) { S = d; render(); } } catch (e) { if (force) toast(e.message); } finally { busy = false; }
}
function render() {
  if (!S.apps.some(a => a.id === sel)) sel = S.apps[0] ? S.apps[0].id : null;
  $('#list').replaceChildren(...S.apps.map(a => { const [w, c] = status(a);
    const b = h('button', { onclick: () => { sel = a.id; render(); } }, h('b', {}, a.title || 'New application'), h('span', {}, a.company || new URL(a.url).hostname), h('em', { className: c }, w));
    if (a.id === sel) b.setAttribute('aria-current', 'true'); return h('li', {}, b); }));
  const r = S.accuracy && S.accuracy.ready;
  $('#stats').textContent = r ? `${r.kept} of ${r.n} confident answers went out unchanged.` : '';
  detail();
}
const show = v => Array.isArray(v) ? v.join(', ') : v;
const base = p => String(p).split(/[\\/]/).pop();

function control(a, f) {  // returns [element, read()]
  const id = a.id + '|' + f.key, d = id in drafts ? drafts[id] : f.value, keep = v => { if (JSON.stringify(v) === JSON.stringify(f.value)) delete drafts[id]; else drafts[id] = v; };
  if (f.type === 'file') { const i = h('input', { type: 'file', accept: '.pdf,.doc,.docx,.txt,.rtf', 'aria-label': f.label });
    return [h('div', {}, f.value ? h('div', { className: 'dim' }, base(f.value)) : null, i), async () => { if (!i.files[0]) throw Error('Choose a file first.'); const fd = new FormData(); fd.append('file', i.files[0]); return (await api('/api/upload', 'POST', fd)).path; }]; }
  if (f.type === 'checkbox') { const c = h('input', { type: 'checkbox', checked: d === 'Yes', onchange: () => keep(c.checked ? 'Yes' : '') }); return [h('label', { className: 'dim' }, c, ' Tick this box'), () => c.checked ? 'Yes' : '']; }
  if (f.type === 'checkboxes') { const on = new Set([].concat(d || []));
    return [h('div', { className: 'opts' }, f.options.map(o => { const c = h('input', { type: 'checkbox', checked: on.has(o), onchange: () => { c.checked ? on.add(o) : on.delete(o); keep([...on]); } }); return h('label', {}, c, o); })), () => f.options.filter(o => on.has(o))]; }
  if (f.search) { const dl = h('datalist', { id: 'dl-' + id }, f.options.slice(0, 300).map(o => h('option', { value: o }))), i = h('input', { type: 'text', placeholder: 'Type to search', 'aria-label': f.label }); i.setAttribute('list', dl.id); i.value = show(d) || ''; i.oninput = () => keep(i.value); return [h('div', {}, i, dl), () => i.value]; }
  if (f.options.length) { const s = h('select', { 'aria-label': f.label, onchange: () => keep(s.value) }, h('option', { value: '' }, 'Choose…'), f.options.map(o => h('option', { value: o }, o))); s.value = show(d) || ''; return [s, () => s.value]; }
  const i = f.type === 'textarea' ? h('textarea', { rows: 4 }) : h('input', { type: f.type === 'date' ? 'date' : 'text' });
  i.setAttribute('aria-label', f.label); i.value = show(d) || ''; i.oninput = () => keep(i.value); return [i, () => i.value];
}
function card(a, f, live) {
  const [el, read] = control(a, f), consent = f.intent === 'consent';
  const remember = h('select', { 'aria-label': 'Where to reuse this answer' }, [['auto', 'Remember where it fits'], ['everywhere', 'Remember for all companies'], ['company', 'Remember for ' + (a.company || 'this company') + ' only'], ['no', 'Do not remember']].map(([v, t]) => h('option', { value: v }, t)));
  const save = h('button', { onclick: () => run(async () => { const value = await read(); await api(`/api/apps/${a.id}/field`, 'PUT', { key: f.key, value, remember: consent ? 'no' : remember.value }); delete drafts[a.id + '|' + f.key]; }, save) }, 'Save');
  const ok = f.value && f.value.length && !f.confirmed && h('button', { onclick: () => a.id + '|' + f.key in drafts ? save.click() : run(() => api(`/api/apps/${a.id}/fields/confirm`, 'POST', { keys: [f.key] }), ok) }, 'Looks right');
  const mean = h('select', { 'aria-label': 'What this question asks for', onchange: () => run(() => api(`/api/apps/${a.id}/fields/meaning`, 'POST', { key: f.key, intent: mean.value }), mean) }, intents.map(i => h('option', { value: i.id }, i.title))); mean.value = f.intent;
  return h('div', { className: 'f ' + (f.required && !(f.value && f.value.length) ? 'needs' : '') },
    h('div', { className: 'q' }, f.label, f.required ? '' : h('span', { className: 'dim' }, ' (optional)')),
    h('div', { className: f.error ? 'err' : 'why' }, f.reason || (f.source ? 'From ' + f.source : '')),
    live ? h('div', { className: 'row' }, el, save, ok) : h('div', {}, f.type === 'file' ? base(f.value) : show(f.value) || 'Left blank'),
    live && h('div', { className: 'foot' }, !consent && f.type !== 'file' && remember, h('span', { className: 'dim' }, 'Understood as'), mean));
}
function detail() {
  const box = $('#detail'), a = S.apps.find(x => x.id === sel);
  const act = document.activeElement; if (box.contains(act) && /INPUT|TEXTAREA|SELECT/.test(act.tagName) && box.dataset.id == sel && a && box.dataset.st === a.status) return void (box.dataset.stale = '1');
  const now = JSON.stringify([a, intents.length]); if (now === shownApp) return; shownApp = now;  // other applications changing must not disturb this one
  const open = box.dataset.id == sel && a && box.dataset.st === a.status ? [...box.querySelectorAll('details')].filter(d => d.open).map(d => d.dataset.k) : [];
  const top = box.dataset.id == sel ? box.scrollTop : 0; box.dataset.id = sel; box.dataset.st = a ? a.status : ''; delete box.dataset.stale;
  if (!a) return box.replaceChildren(h('h1', {}, 'No applications yet'), h('p', {}, 'Fill in your profile first, then paste links to job application forms on the left. Each one opens in its own browser tab. Nothing is submitted until you press Submit.'), h('button', { className: 'primary', onclick: () => tab('profile') }, 'Set up profile'));
  const go = (name, act, cls) => { const b = h('button', { className: cls || '', onclick: () => run(() => api(`/api/apps/${a.id}/${act}`, 'POST'), b) }, name); return b; };
  const live = a.open && ['review', 'attention'].includes(a.status), stuck = a.open && a.status === 'error', has = f => f.value && f.value.length;
  const need = a.fields.filter(f => f.required && !has(f)), chk = a.fields.filter(f => has(f) && !f.confirmed), rest = a.fields.filter(f => !need.includes(f) && !chk.includes(f)), done = rest.filter(has), blank = rest.filter(f => !has(f));
  const unsaved = () => { const k = Object.keys(drafts).filter(x => x.startsWith(a.id + '|')); if (k.length) toast('You have an edited answer that is not saved. Save it first.'); return k.length; };
  const sub = h('button', { className: 'primary', onclick: () => unsaved() || run(() => api(`/api/apps/${a.id}/submit`, 'POST'), sub) }, 'Submit application'); if (a.blockers) { sub.disabled = true; }
  const del = h('button', { onclick: () => { if (confirm('Remove this application from your list? Its browser tab will close.')) run(() => api('/api/apps/' + a.id, 'DELETE'), del); } }, 'Remove');
  const all = chk.length > 1 && h('button', { onclick: () => unsaved() || run(() => api(`/api/apps/${a.id}/fields/confirm`, 'POST', { keys: chk.map(f => f.key) }), all) }, `All ${chk.length} look right`);
  box.replaceChildren(h('h1', {}, a.title || 'New application'), h('p', { className: 'dim' }, [a.company, a.location, status(a)[0]].filter(Boolean).join(' · ')),
    h('div', { className: 'bar' }, live && sub, live && a.blockers ? h('span', { className: 'dim' }, `${a.blockers} answer${a.blockers > 1 ? 's' : ''} left to review`) : null, (live || stuck) && go('Show browser tab', 'show'), (live || stuck) && go('Read page again', 'reread'),
      ['closed', 'error'].includes(a.status) && go('Open and fill again', 'retry', 'primary'), a.status === 'attention' && go('Mark as submitted', 'submitted'), !['submitting', 'filling'].includes(a.status) && del),
    a.note ? h('p', { className: 'note' }, a.note) : '',
    need.length ? h('h2', {}, 'Needs your answer') : '', ...need.map(f => card(a, f, live)),
    chk.length ? h('h2', {}, 'Please check') : '', live && all || '', ...chk.map(f => card(a, f, live)),
    done.length ? h('details', { 'data-k': 'done', open: open.includes('done') || !need.length && !chk.length }, h('summary', {}, `Filled in (${done.length})`), done.map(f => card(a, f, live))) : '',
    blank.length ? h('details', { 'data-k': 'blank', open: open.includes('blank') }, h('summary', {}, `Optional, left blank (${blank.length})`), blank.map(f => card(a, f, live))) : '');
  box.scrollTop = top;
}
$('#detail').addEventListener('focusout', () => setTimeout(() => { if ($('#detail').dataset.stale) detail(); }, 200));
$('#add').onsubmit = e => { e.preventDefault(); const t = $('#urls'); const urls = t.value.split(/\s+/).filter(Boolean); if (!urls.length) return;
  run(async () => { const d = await api('/api/apps', 'POST', { urls }); $('#add-msg').textContent = d.problems.map(p => `${p.url}: ${p.error}`).join('\n'); t.value = ''; }, e.submitter); };

// ---- profile ----
const YN = [['', 'Not set'], ['true', 'Yes'], ['false', 'No']];
const GROUPS = [
  ['Contact', [['first_name', 'First name'], ['last_name', 'Last name'], ['preferred_name', 'Preferred name'], ['email', 'Email'], ['phone', 'Phone, with country code'], ['address', 'Street address'], ['city', 'City'], ['state', 'State or province'], ['zip', 'Postal code'], ['country', 'Country'], ['linkedin', 'LinkedIn URL'], ['github', 'GitHub URL'], ['website', 'Website or portfolio'], ['twitter', 'X or Twitter URL'], ['pronunciation', 'How your name is pronounced']]],
  ['Citizenship and background', [['us_citizen', 'U.S. citizen', YN], ['us_permanent_resident', 'U.S. permanent resident (green card)', YN], ['citizenships', 'All countries of citizenship, separated by commas'], ['clearance', 'Security clearance (enter None if you have none)'], ['noncompete', 'Bound by a non-compete', YN], ['convicted', 'Ever convicted of a crime', YN], ['driver_license', "Valid driver's license", YN]]],
  ['Preferences', [['salary', 'Salary expectation'], ['start_date', 'Earliest start date'], ['relocate', 'Willing to relocate', YN], ['onsite', 'Willing to work on site', YN], ['travel', 'Willing to travel', YN], ['over_18', 'At least 18 years old', YN], ['hear_about', 'How you usually hear about jobs'], ['total_years', 'Total years of experience', 'num'], ['employment_type', 'Employment type, such as Full-time'], ['current_salary', 'Current salary (optional)'], ['contact_employer', 'May contact your current employer', YN], ['time_zone', 'Time zone']]]];
const LISTS = [
  ['work_rights', 'Work authorization', 'Add country', [['country', 'Country'], ['authorized', 'Authorized to work there', YN], ['sponsorship_now', 'Needs sponsorship now', YN], ['sponsorship_future', 'Will need it in the future', YN]]],
  ['jobs', 'Jobs, latest first', 'Add job', [['company', 'Company'], ['title', 'Title'], ['start', 'Start'], ['end', 'End (blank if current)']]],
  ['education', 'Education, latest first', 'Add school', [['school', 'School'], ['degree', 'Degree'], ['major', 'Field of study'], ['gpa', 'GPA'], ['grad_date', 'Graduation date']]],
  ['skills', 'Skills with years', 'Add skill', [['name', 'Skill'], ['years', 'Years', 'num']]],
  ['languages', 'Languages', 'Add language', [['name', 'Language'], ['level', 'Level', ['', 'Basic', 'Conversational', 'Fluent', 'Native'].map(x => [x, x || 'Not set'])]]]];
const DEMO = [['gender', 'Gender'], ['pronouns', 'Pronouns'], ['race', 'Race or ethnicity'], ['hispanic', 'Hispanic or Latino'], ['veteran', 'Veteran status'], ['disability', 'Disability status'], ['orientation', 'Sexual orientation'], ['transgender', 'Transgender']];
let P = null, savedP = '';
const dirty = () => P && JSON.stringify(P) !== savedP;
addEventListener('beforeunload', e => { if (dirty()) e.preventDefault(); });
function inp(o, [k, name, kind]) {
  let e;
  if (Array.isArray(kind)) { e = h('select', {}, kind.map(([v, t]) => h('option', { value: v }, t))); e.value = o[k] === null || o[k] === undefined ? '' : String(o[k]); e.onchange = () => { o[k] = kind === YN ? (e.value === '' ? null : e.value === 'true') : e.value; }; }
  else { e = h('input', { type: kind === 'num' ? 'number' : 'text', value: o[k] ?? '' }); if (kind === 'num') { e.min = 0; e.step = 'any'; } e.oninput = () => { o[k] = kind === 'num' ? (e.value === '' ? null : +e.value) : e.value; }; }
  return h('label', {}, name, e);
}
function filePick(k, name) {
  const i = h('input', { type: 'file', accept: '.pdf,.doc,.docx,.txt,.rtf', onchange: () => run(async () => { const fd = new FormData(); fd.append('file', i.files[0]); const d = await api('/api/upload', 'POST', fd); P[k] = d.path;
    const added = k === 'resume_path' ? Object.entries(d.found).filter(([x, v]) => !P[x] && (P[x] = v)).length : 0; drawProfile(); toast(added ? `Read ${added} contact details from your resume. Check them, then save.` : 'File added. Save your profile to keep it.'); }) });
  return h('label', {}, name, P[k] ? h('span', { className: 'dim' }, base(P[k])) : null, i);
}
function drawProfile() {
  const sec = ([t, fs]) => [h('h2', {}, t), h('div', { className: 'grid' }, fs.map(f => inp(P, f)))];
  const list = ([k, t, add, fs]) => [h('h2', {}, t), k === 'jobs' ? h('label', { className: 'dim' }, (() => { const c = h('input', { type: 'checkbox', checked: P.job_history_complete, onchange: () => P.job_history_complete = c.checked }); return c; })(), ' This list is complete (lets Applydesk answer “Have you worked here before?”)') : null,
    P[k].map((o, i) => h('div', { className: 'item' }, h('div', { className: 'grid' }, fs.map(f => inp(o, f))), h('button', { type: 'button', className: 'link', onclick: () => { P[k].splice(i, 1); drawProfile(); } }, 'Remove'))),
    h('button', { type: 'button', onclick: () => { P[k].push(Object.fromEntries(fs.map(f => [f[0], f[2] === YN ? null : f[2] === 'num' ? 0 : '']))); drawProfile(); } }, add)];
  const save = h('button', { className: 'primary', onclick: () => run(async () => { P = await api('/api/profile', 'PUT', P); savedP = JSON.stringify(P); drawProfile(); toast('Profile saved. It is used the next time a form is filled.'); }, save) }, 'Save profile');
  $('#profile').replaceChildren(h('h1', {}, 'Profile'), h('p', { className: 'dim' }, 'Stored only on this computer. Anything left empty is never guessed: you will be asked instead.'),
    h('h2', {}, 'Documents'), h('div', { className: 'grid' }, filePick('resume_path', 'Resume'), filePick('cover_letter_path', 'Default cover letter')),
    ...GROUPS.map(sec).flat(), ...LISTS.map(list).flat().filter(Boolean).flat(),
    h('h2', {}, 'Voluntary self-identification'), h('p', { className: 'dim' }, 'Optional. Used only when a form asks. To decline everywhere, enter “I prefer not to answer”.'), h('div', { className: 'grid' }, DEMO.map(f => inp(P.demographics, f))),
    h('div', { className: 'save' }, save));
}
async function drawMemory() {
  const d = await api('/api/memory'), box = $('#memory'), name = Object.fromEntries(intents.map(i => [i.id, i.title]));
  box.replaceChildren(h('h1', {}, 'Saved answers'), h('p', { className: 'dim' }, 'Answers you gave during review. The same question is filled in for you next time; a similar one is suggested for you to check.'),
    ...(d.answers.length ? d.answers.map(m => h('div', { className: 'item' }, h('div', { className: 'q' }, h('b', {}, m.question)), h('div', {}, show(m.answer)), h('div', { className: 'dim' }, m.company ? `Only for ${m.company} ` : 'All companies ', h('button', { className: 'link', onclick: () => run(async () => { await api('/api/memory/' + m.id, 'DELETE'); await drawMemory(); }) }, 'Forget')))) : [h('p', {}, 'Nothing saved yet.')]),
    d.lessons.length ? h('h2', {}, 'Questions you explained') : '', ...d.lessons.map(l => h('p', {}, l.q, h('span', { className: 'dim' }, ' → ' + name[l.i]))));
}
function tab(t) {
  for (const b of document.querySelectorAll('nav button')) b.dataset.tab === t ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current');
  for (const s of ['apps', 'profile', 'memory']) $('#' + s).hidden = s !== t;
  if (t === 'profile' && !dirty()) run(async () => { P = await api('/api/profile'); savedP = JSON.stringify(P); drawProfile(); });
  if (t === 'memory') run(drawMemory);
}
document.querySelectorAll('nav button').forEach(b => b.onclick = () => tab(b.dataset.tab));
api('/api/intents').then(d => { intents = d; poll(true); }).catch(e => toast(e.message));
setInterval(poll, 1200);
