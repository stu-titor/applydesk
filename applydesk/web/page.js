// Runs inside an application page. Reads fields and locates them; it never submits anything.
// Kept free of any Python-side dependency so it can later be reused in a browser extension.
(() => {
  if (window.__applydesk) return;
  const clean = s => (s || '').replace(/\s+/g, ' ').replace(/\s*[*✱]+\s*$/, '').trim();
  const text = e => e ? clean(e.innerText || e.textContent) : '';
  const labelText = l => {  // a label may wrap its control: leave the control's own text out
    if (!l.querySelector('select,textarea,button')) return text(l);
    const c = l.cloneNode(true); c.querySelectorAll('select,textarea,button').forEach(x => x.remove()); return clean(c.textContent);
  };
  const shown = e => {
    if (!e || !e.isConnected) return false;
    if (e.checkVisibility && !e.checkVisibility({ opacityProperty: true, visibilityProperty: true })) return false;
    const r = e.getBoundingClientRect();
    return r.width > 2 && r.height > 2 && r.right + scrollX > 0 && r.bottom + scrollY > 0;
  };
  const byIds = (s) => clean((s || '').split(/\s+/).map(i => text(document.getElementById(i))).join(' '));
  const WRAP = 'fieldset,[role=group],[role=radiogroup],.application-question,.field-wrapper,.field,[class*="fieldEntry"],[class*="form-field"],[class*="formField"],[data-automation-id^="formField"],.form-group,li';
  const GENERIC = /^(attach|upload( a)? file|choose file|browse|select\.*|search|type here\.*|yes|no|click here|enter manually)$/i;

  // Containers that belong to this question alone, innermost first. Stops before one that holds another question.
  function zones(els) {
    const out = [], mine = x => els.some(e => e === x || e.contains(x) || e.parentElement.contains(x));
    for (let w = els[0].parentElement && els[0].parentElement.closest(WRAP); w; w = w.parentElement && w.parentElement.closest(WRAP)) {
      if ([...w.querySelectorAll('input:not([type=hidden]),select,textarea')].some(x => !mine(x) && shown(x))) break;
      if (els.every(e => w.contains(e))) out.push(w);
    }
    return out;
  }
  const LABELS = 'legend,label,.application-label,[class*="label" i],[class*="question-title" i],h3,h4,p';
  // The text that comes before the control inside its own container: covers forms with unlinked labels.
  function heading(el, stop) {
    for (const w of zones(stop || [el])) {
      const lab = [...w.querySelectorAll(LABELS)].find(x => !x.contains(el) && !(stop || []).some(s => x.contains(s) || s.contains(x)) && text(x) && !GENERIC.test(text(x)) && (x.compareDocumentPosition(el) & 4));
      if (lab) return text(lab);
    }
    return '';
  }
  function label(el) {
    const c = [byIds(el.getAttribute('aria-labelledby')), el.labels && [...el.labels].map(labelText).join(' '), el.getAttribute('aria-label')].map(clean).filter(x => x && !GENERIC.test(x));
    return clean((c[0] || heading(el) || el.placeholder || '').split('✱')[0]);
  }
  const boxLabel = box => byIds(box.getAttribute('aria-labelledby')) || text(box.querySelector('legend')) || clean(box.getAttribute('aria-label'));
  function groupLabel(els) {
    const box = els[0].closest('fieldset,[role=radiogroup],[role=group]');
    if (box && els.every(e => box.contains(e))) {
      const l = boxLabel(box);
      if (l) return l;
    }
    const opts = els.map(e => e.labels && e.labels[0]).filter(Boolean);
    let w = els[0].parentElement;
    while (w && !(els.every(e => w.contains(e)) && w.matches(WRAP))) w = w.parentElement;
    if (!w) return '';
    const l = [...w.querySelectorAll('legend,label,.application-label,[class*="label" i],h3,h4,p,span')]
      .find(x => text(x) && !els.some(e => x.contains(e)) && !opts.some(o => o === x || o.contains(x)) && (x.compareDocumentPosition(els[0]) & 4));
    return text(l);
  }
  const optText = e => e.labels && e.labels[0] ? text(e.labels[0]) : clean(e.getAttribute('aria-label') || e.value);
  const starred = x => /[*✱]\s*$/.test((x.innerText || '').trim()) || x.querySelector('.required') || /_required/.test(x.className);
  const wrapOf = els => { let w = els[0].closest(WRAP); while (w && !els.every(e => w.contains(e))) w = w.parentElement && w.parentElement.closest(WRAP); return w; };
  const required = els => els.some(e => e.required || e.getAttribute('aria-required') === 'true') ||
    [...new Set([wrapOf(els), ...zones(els)])].filter(Boolean).some(w => [...w.querySelectorAll('label,legend,.application-label,[class*="label" i],[class*="question-title" i]')].slice(0, 2).some(starred));
  const skip = e => e.disabled || e.readOnly && !isCombo(e) || /captcha/i.test((e.id || '') + (e.name || '')) || e.type === 'search' || e.closest('[aria-hidden=true],.iti__dropdown-content,[class*="cookie" i],[id*="cookie" i],header,nav,footer');
  const isCombo = e => e.getAttribute('role') === 'combobox' || e.getAttribute('aria-autocomplete') === 'list';
  const comboShell = e => e.closest('[class*="select__control"],[class*="-control"]') || e.parentElement;
  function comboValue(e) {
    const s = comboShell(e);
    const v = s && [...s.querySelectorAll('[class*="single-value" i],[class*="singleValue"],[class*="multi-value__label" i]')].map(text);
    return v && v.length ? (v.length > 1 ? v : v[0]) : clean(e.value);
  }

  let refs = new Map();
  function scan() {
    refs = new Map();
    const out = [], seen = new Set(), used = {};
    const add = (f, el, get) => {
      let k = f.key || 'q:' + f.label; used[k] = (used[k] || 0) + 1;
      if (used[k] > 1) k += '#' + used[k];
      f.key = k; refs.set(k, { el, get }); f.current = get(); out.push(f);
    };
    const hints = e => [e.id, e.name, e.getAttribute('autocomplete')].filter(Boolean);
    for (const e of document.querySelectorAll('input,textarea,select,button')) {
      if (seen.has(e)) continue;
      const type = e.tagName === 'SELECT' ? 'select' : e.tagName === 'TEXTAREA' ? 'textarea' : (e.type || 'text');
      if (e.tagName === 'BUTTON') {  // Yes/No button pairs
        const sib = [...e.parentElement.children].filter(x => x.tagName === 'BUTTON');
        if (sib.length < 2 || sib[0] !== e || !sib.every(x => /^(yes|no)$/i.test(text(x))) || !shown(e)) continue;
        sib.forEach(x => seen.add(x));
        const on = () => sib.find(x => x.getAttribute('aria-pressed') === 'true' || x.getAttribute('aria-checked') === 'true' || /active|selected|_checked/i.test(x.className));
        const l = heading(e, sib), hid = e.parentElement.querySelector('input');
        if (hid) seen.add(hid);
        add({ key: hid && hid.name ? 'n:' + hid.name : '', label: l, type: 'buttons', required: required(sib), options: sib.map(text), hints: [] }, sib, () => text(on()));
        continue;
      }
      if (['hidden', 'submit', 'button', 'reset', 'image', 'password'].includes(type) || skip(e)) continue;
      if (type === 'radio' || type === 'checkbox') {
        const same = e.name ? [...(e.form || document).querySelectorAll(`input[type=${type}]`)].filter(x => x.name === e.name) : [];
        const box = e.closest('fieldset,[role=group],[role=radiogroup]');
        const els = same.length > 1 ? same : (box && box.querySelectorAll(`input[type=${type}]`).length > 1 && (type === 'radio' || boxLabel(box))) ? [...box.querySelectorAll(`input[type=${type}]`)].filter(x => !seen.has(x)) : [e];
        els.forEach(x => seen.add(x));
        const vis = els.filter(x => shown(x) || shown(x.labels && x.labels[0]));
        if (!vis.length) continue;
        const solo = els.length === 1;
        const l = solo ? (optText(e) || heading(e)) : groupLabel(els);
        const on = () => els.filter(x => x.checked).map(optText);
        add({ key: e.name && same.length > 1 ? 'n:' + e.name : e.id ? 'i:' + e.id : '', label: l, type: type === 'radio' ? 'radio' : solo ? 'checkbox' : 'checkboxes', required: required(els),
              options: solo ? [] : els.map(optText), hints: solo ? hints(e) : [e.name].filter(Boolean) }, els, () => solo ? (e.checked ? 'Yes' : '') : type === 'radio' ? (on()[0] || '') : on());
        continue;
      }
      if (type === 'file') {
        if (!shown(e) && !(e.closest(WRAP) && shown(e.closest(WRAP))) && !(e.labels && e.labels[0] && shown(e.labels[0]))) continue;
        const l = label(e) || clean((e.id || e.name).replace(/[_-]+/g, ' ').replace(/^./, c => c.toUpperCase()));
        if (/autofill/i.test(e.parentElement.className) || (!l && !e.id && !e.name)) continue;
        add({ key: e.id ? 'i:' + e.id : 'n:' + e.name, label: l, type: 'file', required: required([e]), options: [], hints: hints(e) }, e, () => e.files.length ? e.files[0].name : '');
        continue;
      }
      // Scripted dropdowns make their own input transparent once answered, so judge those by their frame.
      if (!shown(type !== 'select' && isCombo(e) ? comboShell(e) : e)) continue;  // decoy fields are hidden: never fill what a person cannot see
      const l = label(e);
      if (!l) continue;
      const combo = type !== 'select' && isCombo(e);
      add({ key: e.id && !/^(react-select|:r|radix|headless)/.test(e.id) ? 'i:' + e.id : e.name ? 'n:' + e.name : '', label: l, type: combo ? 'combobox' : ['textarea', 'select', 'date', 'number'].includes(type) ? type : 'text', required: required([e]),
            options: type === 'select' ? [...e.options].filter(o => o.value && !o.disabled).map(o => clean(o.text)) : [], hints: hints(e) }, e,
          () => type === 'select' ? (e.value ? clean(e.options[e.selectedIndex].text) : '') : combo ? comboValue(e) : e.value);
    }
    return out;
  }
  // Pages often rebuild their controls: look a field up again when the one we knew has been replaced.
  const ref = k => { let r = refs.get(k); if (!r || ![].concat(r.el).every(x => x.isConnected)) { scan(); r = refs.get(k); } return r; };
  const el = (k, i) => { const r = ref(k); return r && (Array.isArray(r.el) ? r.el[i || 0] : r.el); };
  const current = k => { const r = ref(k); return r ? r.get() : ''; };
  // Options of whichever list the combobox currently has open
  const openOptions = k => {
    const e = el(k), id = e && (e.getAttribute('aria-controls') || e.getAttribute('aria-owns'));
    const box = id && document.getElementById(id) || (e && e.closest('[class*="select" i],[class*="container" i]')) || document;
    let o = [...box.querySelectorAll('[role=option]')];
    if (!o.length) o = [...document.querySelectorAll('[role=listbox] [role=option]')];
    return o.filter(shown);
  };
  function job() {
    let ld = null;
    for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
      try { const d = JSON.parse(s.textContent); ld = [].concat(d['@graph'] || d).find(x => x && x['@type'] === 'JobPosting') || ld; } catch {}
    }
    const a = ld && [].concat(ld.jobLocation || [])[0], ad = a && a.address || {};
    const place = typeof ad === 'string' ? ad : [ad.addressLocality, ad.addressRegion, ad.addressCountry && (ad.addressCountry.name || ad.addressCountry)].filter(Boolean).join(', ');
    const many = ld && [].concat(ld.jobLocation || []).length > 1;
    const og = document.querySelector('meta[property="og:title"]');
    return { company: clean(ld && ld.hiringOrganization && (ld.hiringOrganization.name || ld.hiringOrganization)), title: clean(ld && ld.title) || text(document.querySelector('h1')) || clean(og && og.content) || clean(document.title),
             location: many ? '' : clean(place || text(document.querySelector('.job__location,.location,.posting-categories .location'))) };
  }
  const errors = () => [...document.querySelectorAll('[role=alert],[class*="error" i],[aria-invalid=true]')].filter(shown).map(e => text(e) || label(e)).filter(Boolean).slice(0, 5);
  const captcha = () => [...document.querySelectorAll('iframe[src*="captcha"],iframe[title*="challenge" i]')].some(f => { const r = f.getBoundingClientRect(); return shown(f) && r.width > 250 && r.height > 250; });
  function submitButton() {
    const b = [...document.querySelectorAll('button,input[type=submit]')].filter(x => shown(x) && !x.disabled);
    const name = x => clean(x.innerText || x.value);
    return b.find(x => /^submit( your| my)?( application| app)?$/i.test(name(x))) || b.find(x => /^(send|complete) application$/i.test(name(x))) || null;
  }
  const nextButton = () => [...document.querySelectorAll('button,input[type=submit],a[role=button]')].some(x => shown(x) && /^(next|continue|save (and|&) continue)$/i.test(clean(x.innerText || x.value)));
  const suggestions = k => { const e = el(k), w = e && (e.closest(WRAP) || e.parentElement); return w ? [...w.querySelectorAll('.dropdown-location,[role=option]')].filter(shown) : []; };
  // Browsers do not draw hidden tabs, and driver-level clicks wait for a drawn frame. Sending the
  // events directly keeps several tabs filling at once.
  function press(e) {
    if (!e || !e.isConnected) return false;
    const o = { bubbles: true, cancelable: true, view: window, button: 0 };
    e.dispatchEvent(new PointerEvent('pointerdown', o));
    e.dispatchEvent(new MouseEvent('mousedown', o));
    if (e.focus) e.focus({ preventScroll: true });
    e.dispatchEvent(new PointerEvent('pointerup', o));
    e.dispatchEvent(new MouseEvent('mouseup', o));
    e.click();
    return true;
  }
  const pick = (list, v) => press(list.find(o => text(o) === v));
  window.__applydesk = { current, press: (k, i) => press(el(k, i)), pickOption: (k, v) => pick(openOptions(k), v), pickSuggestion: (k, v) => pick(suggestions(k), v), suggestions, scan, el, openOptions, job, errors, captcha, submitButton, nextButton, comboValue, text, clean };
})();
