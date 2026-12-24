/* The Live vs Preview report page. Draws window.REPORT, the model compare.py built: nothing is
   compared here, the page only filters and shows. */
(function () {
  'use strict';
  var R = window.REPORT, app = document.getElementById('app');
  var S = { b: 0, jk: '', step: 0, sev: { fail: true, review: true, fixed: true }, vendor: '', scen: '', q: '', diff: false, fired: true };
  var ROWS = [];
  var SEV = { fail: 'Fail', review: 'Review', fixed: 'Fixed', info: 'Not counted', same: 'Same' };
  var KIND = { 'tag-lost': 'Tags that stopped firing', 'tag-failed': 'Tags failing', 'call-lost': 'Calls no longer sent', value: 'Values', consent: 'Consent',
    variable: 'Variables', error: 'JavaScript errors', 'tag-new': 'New tags', 'call-new': 'New calls', 'tag-changed': 'Trigger or count changed', journey: 'Journey' };
  var TYPE = { html: 'Custom HTML', img: 'Custom Image', gaawe: 'GA4 Event', gaawc: 'GA4 Configuration', googtag: 'Google Tag', awct: 'Google Ads Conversion',
    sp: 'Google Ads Remarketing', gclidw: 'Conversion Linker', flc: 'Floodlight Counter', fls: 'Floodlight Sales', baut: 'Microsoft UET', ua: 'Universal Analytics',
    paused: 'Paused tag', awud: 'Google Ads User-provided Data', pntr: 'Pinterest', hjtc: 'Hotjar', crto: 'Criteo OneTag' };
  var JL = { 'opt-in': 'Opt-in', 'opt-out': 'Opt-out' };

  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function pill(sev, text) { return '<span class="pill ' + esc(sev) + '">' + esc(text || SEV[sev] || sev) + '</span>'; }
  function typeName(fn) { return !fn ? '' : TYPE[fn] || (/^cvt_/.test(fn) ? 'Template tag' : fn); }
  function brand() { return R.brands[S.b]; }
  function plural(n, w) { return n + ' ' + w + (n === 1 ? '' : 's'); }
  function match(text) { return !S.q || String(text).toLowerCase().indexOf(S.q.toLowerCase()) >= 0; }

  // ------------------------------------------------------------------ top

  function top(B) {
    var h = '';
    if (R.brands.length > 1) {
      h += '<div class="brands">' + R.brands.map(function (b, i) {
        var s = b.summary;
        return '<button class="tab" data-act="brand" data-i="' + i + '" aria-pressed="' + (i === S.b) + '">' + esc(b.site) +
          (s ? ' <span class="cnt fail">' + s.fail + '</span> <span class="cnt review">' + s.review + '</span>' : ' <span class="muted">not compared</span>') + '</button>';
      }).join('') + '</div>';
    }
    if (B.skipped) return h + '<div class="card"><h2>' + esc(B.site) + '</h2><p>' + esc(B.skipped) + '</p></div>';
    var s = B.summary, rows = s.rows;
    h += '<div class="tiles">' +
      tile('fail', s.fail, 'to fix', 'Tracking that works on Live and breaks in Preview') +
      tile('review', s.review, 'to review', 'Changed behaviour: confirm it is meant') +
      tile('fixed', s.fixed, 'fixed', 'Wrong on Live, right in Preview') +
      '<div class="tile same"><b>' + rows.same + '</b><span>tag and call checks unchanged, of ' + (rows.same + rows.fail + rows.review + rows.fixed) + '</span></div></div>';
    var L = B.checks.live, P = B.checks.preview;
    h += '<div class="card"><div class="two">' + check('Live', L) + check('Preview', P) + '</div>';
    if (B.container) {
      var t = B.container.tags;
      h += '<p style="margin:10px 0 0">Of Live\'s ' + t.live + ' tags, <b>' + (t.live - t.removed.length) + '</b> were paired with a Preview tag (' + t.renamed.length + ' under a new name), <b>' +
        t.removed.length + '</b> ' + (t.removed.length === 1 ? 'has' : 'have') + ' no counterpart, and Preview has <b>' + t.added.length + '</b> tags Live doesn\'t. <a href="#pairs">See the pairing</a>.</p>';
    }
    h += '</div>';
    if (!B.stream) h += '<div class="banner"><b>Limited detail.</b> At least one of these checks was recorded before the tool captured GTM\'s own debug data, so triggers, blocking triggers and variable values are missing and tags were paired by name only. Run both checks again to get them.</div>';
    if (L.noise_test || P.noise_test) h += '<div class="banner"><b>Noise test.</b> Both checks ran on the Live container: anything listed here is noise, not a difference.</div>';
    (B.notes || []).forEach(function (n) { h += '<div class="banner">' + esc(n) + '</div>'; });
    return h;
  }
  function tile(sev, n, label, tip) {
    return '<button class="tile ' + sev + '" data-act="sev" data-sev="' + sev + '" aria-pressed="' + !!S.sev[sev] + '" title="' + esc(tip) + '"><b>' + n + '</b><span>' + label + '</span></button>';
  }
  function check(name, c) {
    return '<div><h3 style="margin-top:0">' + name + '</h3><div>' + (c.container ? '<b>' + esc(c.container) + '</b> · version ' + esc(c.version || '?') + (c.env ? ' · ' + esc(c.env) : '') + ' · ' + c.tags + ' tags'
      : esc((c.containers || []).join(', '))) + '</div><div class="muted">' + esc((c.started || '').replace('T', ' ')) + (c.tag_assistant ? ' · Tag Assistant ' + esc(c.tag_assistant) : '') + '</div></div>';
  }

  // ------------------------------------------------------------------ findings

  function shown(f) {
    return S.sev[f.sev] && (!S.vendor || f.vendor === S.vendor) && (!S.scen || f.where[S.scen]) &&
      match([f.title, f.detail, f.why, f.vendor, (f.tags || []).join(' ')].join(' '));
  }
  function whereText(f) {
    return Object.keys(f.where).map(function (jk) { var st = f.where[jk]; return JL[jk] + ': ' + (st.length > 3 ? st.length + ' steps' : st.join(', ')); }).join(' · ');
  }
  function findings(B) {
    var vendors = {}; B.findings.forEach(function (f) { if (f.vendor) vendors[f.vendor] = 1; });
    B.journeys.forEach(function (j) { j.steps.forEach(function (s) { s.vendors.forEach(function (v) { vendors[v.vendor] = 1; }); }); });
    var h = '<div class="card" id="findings"><h2>What changed</h2><div class="bar">' +
      '<span class="seg">' + [['', 'Both journeys'], ['opt-in', 'Opt-in'], ['opt-out', 'Opt-out']].map(function (x) {
        return '<button data-act="scen" data-v="' + x[0] + '" aria-pressed="' + (S.scen === x[0]) + '">' + x[1] + '</button>'; }).join('') + '</span>' +
      '<select data-act="vendor" aria-label="Vendor"><option value="">All vendors</option>' + Object.keys(vendors).sort().map(function (v) {
        return '<option' + (v === S.vendor ? ' selected' : '') + '>' + esc(v) + '</option>'; }).join('') + '</select>' +
      '<input type="search" data-act="q" placeholder="Search tags, events, parameters…" value="' + esc(S.q) + '">' +
      '<button class="btn" data-act="copy" title="Copy the findings as text, for a ticket or a message">Copy findings</button></div><div id="flist">' + flist(B) + '</div></div>';
    return h;
  }
  function flist(B) {
    var list = B.findings.filter(shown), h = '';
    if (!list.length) return '<p class="muted">' + (B.findings.length ? 'Nothing matches these filters.' : 'No differences found: Preview behaves like Live on every step of both journeys.') + '</p>';
    ['fail', 'review', 'fixed'].forEach(function (sev) {
      var g = list.filter(function (f) { return f.sev === sev; });
      if (!g.length) return;
      h += '<div class="group"><h3>' + pill(sev, { fail: 'To fix', review: 'To review', fixed: 'Fixed' }[sev]) + ' ' + g.length + '</h3>';
      var kinds = []; g.forEach(function (f) { if (kinds.indexOf(f.kind) < 0) kinds.push(f.kind); });
      kinds.forEach(function (k) {
        var gk = g.filter(function (f) { return f.kind === k; });
        if (kinds.length > 1) h += '<div class="muted" style="margin:10px 0 2px;font-size:12.5px">' + esc(KIND[k] || k) + ' (' + gk.length + ')</div>';
        h += gk.map(finding).join('');
      });
      h += '</div>';
    });
    return h;
  }
  function finding(f) {
    var h = '<details class="f ' + f.sev + '"><summary>' + (f.vendor ? '<span class="vend">' + esc(f.vendor) + '</span>' : '') + '<span class="ttl">' + esc(f.title) + '</span><span class="where">' + esc(whereText(f)) + '</span></summary><div class="fbody">';
    if (f.detail) h += '<p>' + esc(f.detail) + '</p>';
    if (f.why) h += '<div class="why"><b>Why it didn\'t fire:</b> ' + esc(f.why) + '</div>';
    if (f.events && f.events.length) {
      h += '<div class="scroll"><table class="kv"><tr><th>Event</th><th>Live</th><th>Preview</th></tr>' + f.events.map(function (e) {
        return '<tr><td>' + esc(e[0]) + '</td><td>' + esc(e[1]) + '</td><td>' + esc(e[2]) + '</td></tr>'; }).join('') + '</table></div>';
    } else if (f.live || f.preview) {
      h += '<div class="scroll"><table class="kv"><tr><th></th><th>Live</th><th>Preview</th></tr><tr><td>Value</td><td>' + esc(f.live) + '</td><td>' + esc(f.preview) + '</td></tr></table></div>';
    }
    if (f.tags && f.tags.length) h += '<p class="muted">Read by: ' + esc(f.tags.join(', ')) + '</p>';
    h += '<div class="jump"><span class="muted">Open the step:</span>' + Object.keys(f.where).map(function (jk) {
      return f.where[jk].map(function (st) { return '<button class="chip" data-act="go" data-jk="' + jk + '" data-step="' + esc(st) + '" data-vendor="' + esc(f.vendor) + '">' + JL[jk] + ' › ' + esc(st) + '</button>'; }).join('');
    }).join('') + '</div></div></details>';
    return h;
  }

  // ------------------------------------------------------------------ journey explorer

  function counts(st) {
    var c = { fail: 0, review: 0 };
    st.vendors.forEach(function (v) { v.tags.concat(v.calls).forEach(function (r) { if (c[r.sev] != null) c[r.sev]++; }); });
    return c;
  }
  function journey(B) {
    if (!B.journeys.length) return '';
    if (!B.journeys.some(function (j) { return j.key === S.jk; })) S.jk = B.journeys[0].key;
    var J = B.journeys.filter(function (j) { return j.key === S.jk; })[0];
    if (S.step >= J.steps.length) S.step = 0;
    var h = '<div class="card" id="journey"><h2>Step by step</h2><div class="bar"><span class="seg">' + B.journeys.map(function (j) {
      return '<button data-act="jk" data-v="' + j.key + '" aria-pressed="' + (j.key === S.jk) + '">' + esc(j.label) + ' (' + esc(j.choice) + ')</button>'; }).join('') + '</span>' +
      '<label class="right"><input type="checkbox" data-act="diff"' + (S.diff ? ' checked' : '') + '> Only differences</label></div>';
    h += '<div class="steps">' + J.steps.map(function (st, i) {
      var c = counts(st);
      return '<button class="step" data-act="step" data-i="' + i + '" aria-pressed="' + (i === S.step) + '"><span class="dot ' + st.sev + '"></span>' + esc(st.name) +
        (c.fail ? '<span class="cnt fail">' + c.fail + '</span>' : '') + (c.review ? '<span class="cnt review">' + c.review + '</span>' : '') + '</button>';
    }).join('') + '</div><div id="stepbody">' + stepBody(B, J.steps[S.step]) + '</div></div>';
    return h;
  }
  function sideInfo(name, s, site, check) {
    if (!s) return '<div class="side"><h4>' + name + '</h4><p class="none">Not reached</p></div>';
    return '<div class="side"><h4>' + name + (s.status !== 'ok' ? ' ' + pill('review', s.status) : '') + '</h4><p class="mono">' + esc(s.url) + '</p>' +
      (s.error ? '<p>' + esc(s.error) + '</p>' : '') + '<p class="muted">' + esc((s.containers || []).join(' · ')) + '</p>' +
      (s.shot ? '<details class="shots"><summary class="muted">Screenshot</summary><a href="' + esc(site + '/' + check + '/' + s.shot) + '" target="_blank" rel="noopener"><img loading="lazy" alt="' + name + ' screenshot" src="' + esc(site + '/' + check + '/' + s.shot) + '"></a></details>' : '') + '</div>';
  }
  function timeline(ev) {
    return ev && ev.length ? ev.map(function (e) { return '<span>' + esc(e[0]) + (e[1] > 1 ? ' ×' + e[1] : '') + '</span>'; }).join(' → ') : '';
  }
  function stepBody(B, st) {
    ROWS = [];
    var h = '<div class="two">' + sideInfo('Live', st.live, B.site, 'live') + sideInfo('Preview', st.preview, B.site, 'preview') + '</div>';
    if (st.note) h += '<div class="banner">' + esc(st.note) + '</div>';
    if (st.events && (st.events.live.length || st.events.preview.length)) {
      h += '<details style="margin-top:8px"><summary class="muted">GTM events on this step</summary><div class="tl"><b>Live:</b> ' + timeline(st.events.live) + '</div><div class="tl"><b>Preview:</b> ' + timeline(st.events.preview) + '</div></details>';
    }
    var vs = st.vendors.filter(function (v) { return !S.vendor || v.vendor === S.vendor; }), any = false;
    vs.forEach(function (v) {
      var tags = v.tags.filter(rowShown), calls = v.calls.filter(rowShown);
      if (!tags.length && !calls.length) return;
      any = true;
      var nd = v.tags.concat(v.calls).filter(function (r) { return r.sev === 'fail' || r.sev === 'review'; }).length;
      h += '<details class="v"' + (v.sev === 'fail' || v.sev === 'review' || S.vendor || S.q ? ' open' : '') + '><summary><b>' + esc(v.vendor) + '</b>' + pill(v.sev === 'info' ? 'same' : v.sev) +
        '<span class="muted">' + plural(v.tags.length, 'tag') + ' · ' + plural(v.calls.length, 'call') + (nd ? ' · ' + plural(nd, 'difference') : '') + '</span></summary><div class="vbody">';
      if (tags.length) {
        h += '<h3>Tags fired</h3><div class="scroll"><table><tr><th>Result</th><th>Live</th><th>Preview</th><th>Fired on</th></tr>' + tags.map(tagRow).join('') + '</table></div>';
      }
      if (calls.length) {
        h += '<h3>Calls ' + esc(v.vendor) + ' received</h3><div class="scroll"><table><tr><th>Result</th><th>Event</th><th>Account</th><th>Live</th><th>Preview</th></tr>' + calls.map(callRow).join('') + '</table></div>';
      }
      h += '</div></details>';
    });
    if (!any) h += '<p class="muted" style="margin-top:12px">' + (st.vendors.length ? 'Nothing on this step matches the filters.' : 'No tags fired and no vendor calls were sent on this step in either check.') + '</p>';
    if (st.variables && st.variables.length) {
      h += '<h3>Variables that read differently when a tag fired</h3><div class="scroll"><table class="kv"><tr><th>Variable</th><th>Live</th><th>Preview</th><th>Result</th><th>Read by</th></tr>' + st.variables.map(function (r) {
        return '<tr class="' + (r.sev === 'fail' ? 'brk' : '') + '"><td>' + esc(r.name) + '</td><td>' + esc(r.live) + '</td><td>' + esc(r.preview || '(empty)') + '</td><td>' + pill(r.sev === 'info' ? 'same' : r.sev, r.st) + '</td><td>' + esc((r.tags || []).join(', ')) + '</td></tr>';
      }).join('') + '</table></div>';
    }
    if (st.errors && st.errors.length) {
      var ne = st.errors.filter(function (e) { return e.sev === 'review'; }).length;
      h += '<details' + (ne ? ' open' : '') + ' style="margin-top:12px"><summary><b>JavaScript errors on this step</b> <span class="muted">' + st.errors.length + (ne ? ' · ' + ne + ' new in Preview' : '') + '</span></summary><div class="scroll"><table class="kv"><tr><th>Error</th><th>Raised in</th><th>Live</th><th>Preview</th><th>Result</th></tr>' + st.errors.map(function (e) {
        return '<tr class="' + (e.sev === 'review' ? 'chg' : '') + '"><td>' + esc(e.text) + '</td><td>' + esc(e.src) + '</td><td>' + (e.live ? '×' + e.live : '') + '</td><td>' + (e.preview ? '×' + e.preview : '') + '</td><td>' +
          pill(e.sev === 'info' ? 'same' : e.sev, e.sev === 'review' ? 'New' : e.sev === 'info' ? 'Live only' : 'Both') + '</td></tr>'; }).join('') + '</table></div></details>';
    }
    return h;
  }
  function rowShown(r) {
    if (S.diff && (r.sev === 'same' || r.sev === 'info')) return false;
    var t = r.event != null ? r.event + ' ' + r.account : ((r.live && r.live.name) || '') + ' ' + ((r.preview && r.preview.name) || '');
    return match(t + ' ' + JSON.stringify(r.diffs || []) + ' ' + (r.notes || []).join(' '));
  }
  function result(r) { return pill(r.sev === 'info' ? 'info' : r.sev) + (r.st && r.st !== 'same' && r.st !== SEV[r.sev].toLowerCase() ? '<span class="st">' + esc(r.st) + '</span>' : ''); }
  function fired(t) { return t ? esc(t.events.join(', ') || '') + (t.n > 1 ? ' ×' + t.n : '') + (t.failed ? ' <span class="no">failed</span>' : '') : ''; }
  function tagRow(r) {
    var i = ROWS.push(r) - 1, a = r.live, b = r.preview, fa = fired(a), fb = fired(b);
    return '<tr class="r' + (r.sev === 'info' ? ' dim' : '') + '" data-act="row" data-i="' + i + '"><td><span class="caret">▸</span>' + result(r) + '</td><td>' + (a ? esc(a.name) : '<span class="none">' + (r.miss && r.miss.side === 'Live' ? esc(r.miss.name) + ' didn\'t fire' : 'none') + '</span>') +
      '</td><td>' + (b ? esc(b.name) : '<span class="none">' + (r.miss && r.miss.side === 'Preview' ? esc(r.miss.name) + ' didn\'t fire' : 'none') + '</span>') + '</td><td>' +
      (a && b && fa !== fb ? fa + ' → ' + fb : (fb || fa)) + '</td></tr><tr class="d" hidden><td colspan="4"></td></tr>';
  }
  function callRow(r) {
    var i = ROWS.push(r) - 1;
    return '<tr class="r' + (r.sev === 'info' ? ' dim' : '') + '" data-act="row" data-i="' + i + '"><td><span class="caret">▸</span>' + result(r) + '</td><td>' + esc(r.event) + '</td><td class="mono">' + esc(r.account) + '</td><td>' +
      (r.live ? '×' + r.live : '<span class="none">not sent</span>') + '</td><td>' + (r.preview ? '×' + r.preview : '<span class="none">not sent</span>') + '</td></tr><tr class="d" hidden><td colspan="5"></td></tr>';
  }

  // ------------------------------------------------------------------ detail of a row

  function conds(list) {
    return '<ul class="conds">' + list.map(function (c) {
      return '<li>' + (c.ok === true ? '<span class="ok">✓</span>' : c.ok === false ? '<span class="no">✗</span>' : '·') + ' ' + esc(c.t) + (c.v !== '' && c.v != null ? ' <span class="muted">(value: <code>' + esc(c.v) + '</code>)</span>' : '') + '</li>'; }).join('') + '</ul>';
  }
  function consent(c) {
    var k = Object.keys(c || {});
    return k.length ? '<p class="consent">Consent when it fired: ' + k.map(function (n) { return '<span class="' + (c[n] ? 'g' : 'd') + '">' + esc(n.replace('_storage', '')) + ' ' + (c[n] ? '✓' : '✗') + '</span>'; }).join('') + '</p>' : '';
  }
  function tagSide(name, t, B) {
    if (!t) return '<div class="side"><h4>' + name + '</h4><p class="none">Did not fire on this step</p></div>';
    var h = '<div class="side"><h4>' + name + '</h4><p class="nm">' + esc(t.name) + '</p><p class="muted">' + esc([typeName(t.type), t.id != null ? 'tag ID ' + t.id : '', t.once ? 'once per ' + t.once : ''].filter(Boolean).join(' · ')) + '</p>' +
      '<p>Fired ' + (t.n > 1 ? '×' + t.n + ' ' : '') + 'on <b>' + esc(t.events.join(', ') || 'unknown event') + '</b>' + (t.failed ? ' <span class="no">and failed</span>' : '') + '</p>' + consent(t.consent);
    if (t.triggers && t.triggers.length) {
      h += t.triggers.map(function (g) { return '<p>Fired by <b>' + esc(g.name) + '</b> <span class="muted">on ' + esc(g.event) + '</span></p>' + conds(g.conds); }).join('');
    } else if (t.firing && t.firing.length) h += '<p>Firing triggers: ' + esc(t.firing.join('; ')) + '</p>';
    if (t.blocking && t.blocking.length) h += '<p>Blocking triggers (none passed): ' + esc(t.blocking.join('; ')) + '</p>';
    if (t.setup && t.setup.length) h += '<p class="muted">Fires after: ' + esc(t.setup.join(', ')) + '</p>';
    return h + '</div>';
  }
  function miss(m) {
    if (!m) return '';
    var h = '<div class="why"><b>Why ' + esc(m.name) + ' didn\'t fire in ' + esc(m.side === 'Live' ? 'Live' : 'Preview') + ':</b> ';
    if (m.blocked_by && m.blocked_by.length) {
      h += 'its trigger “' + esc(m.blocked_by[0].trigger) + '” passed, but a blocking trigger passed too.' + m.blocked_by.map(function (b) { return '<p>Blocked by <b>' + esc(b.name) + '</b> <span class="muted">on ' + esc(b.event) + '</span></p>' + conds(b.conds); }).join('');
    } else if (m.held && m.held.length) {
      h += 'its trigger “' + esc(m.held[0].trigger) + '” passed on ' + esc(m.held[0].event) + ', but the tag didn\'t start (once per page, tag sequencing, or its consent settings).';
    } else if (m.missed) {
      h += 'the closest trigger was <b>' + esc(m.missed.name) + '</b> <span class="muted">on ' + esc(m.missed.event) + '</span>:' + conds(m.missed.conds);
    } else if (m.firing && m.firing.length) {
      h += 'none of its triggers\' events happened on this step. Its triggers: ' + esc(m.firing.join('; ')) + '.';
    } else h += (m.firing ? 'it has no firing trigger in this version.' : 'trigger details weren\'t recorded for this check.');
    if (m.blocking && m.blocking.length && !(m.blocked_by && m.blocked_by.length)) h += '<p class="muted">Blocking triggers: ' + esc(m.blocking.join('; ')) + '</p>';
    return h + '</div>';
  }
  // marks: {key: severity} from the comparison. Only marked rows are highlighted, so values that differ
  // on every visit (session IDs, timestamps) stay quiet.
  function kv(title, A, B, marks, pairs, open) {
    var keys = Object.keys(A || {}), used = {};
    var rows = keys.map(function (k) { var kb = pairs && pairs[k] && B && pairs[k] in B ? pairs[k] : k; used[kb] = 1; return [k === kb ? k : k + ' → ' + kb, A[k], B && kb in B ? B[kb] : undefined, k]; });
    Object.keys(B || {}).forEach(function (k) { if (!used[k]) rows.push([k, undefined, B[k], k]); });
    if (!rows.length) return '';
    var cls = function (r) { var m = marks && marks[r[3]]; return m === 'fail' ? 'brk' : m === 'fixed' ? 'fix' : m ? 'chg' : ''; };
    rows.sort(function (x, y) { return (cls(y) ? 1 : 0) - (cls(x) ? 1 : 0); });
    var nd = rows.filter(cls).length, both = A && B;
    var cell = function (v) { return v === undefined ? '<span class="none">not set</span>' : esc(v === '' ? '(empty)' : v); };
    return '<details' + (open || (both && nd) ? ' open' : '') + '><summary><b>' + title + '</b> <span class="muted">' + rows.length + (both && nd ? ' · ' + nd + ' differ' : '') + '</span></summary><div class="scroll"><table class="kv"><tr><th></th>' +
      (A ? '<th>Live</th>' : '') + (B ? '<th>Preview</th>' : '') + '</tr>' + rows.map(function (r) {
        return '<tr class="' + (both ? cls(r) : '') + '"><td>' + esc(r[0]) + '</td>' + (A ? '<td>' + cell(r[1]) + '</td>' : '') + (B ? '<td>' + cell(r[2]) + '</td>' : '') + '</tr>'; }).join('') + '</table></div></details>';
  }
  function detail(r, B) {
    var h = '';
    if (r.notes && r.notes.length) h += '<ul class="notes">' + r.notes.map(function (n) { return '<li>' + esc(n) + '</li>'; }).join('') + '</ul>';
    if (r.event != null) {   // a call
      if (r.diffs && r.diffs.length) {
        h += '<div class="scroll"><table class="kv"><tr><th>Parameter</th><th>Live</th><th>Preview</th><th></th></tr>' + r.diffs.map(function (d) {
          return '<tr class="' + (d.sev === 'fail' ? 'brk' : d.sev === 'fixed' ? 'fix' : d.sev === 'review' ? 'chg' : '') + '"><td>' + esc(d.k) + '</td><td>' + esc(d.live) + '</td><td>' + esc(d.preview) + '</td><td>' + pill(d.sev === 'info' ? 'same' : d.sev, d.sev === 'info' ? 'noted' : null) + '</td></tr>'; }).join('') + '</table></div>';
      } else if (r.live && r.preview && r.kind === 'event') h += '<p class="muted">No differences in the parameters compared.</p>';
      var cm = {}; (r.diffs || []).forEach(function (d) { cm[d.k] = d.sev === 'info' ? 'review' : d.sev; });
      h += kv('Parameters of the first call', r.lp && Object.keys(r.lp).length ? r.lp : null, r.pp && Object.keys(r.pp).length ? r.pp : null, cm, null, false);
      return h || '<p class="muted">Nothing more was recorded for this call.</p>';
    }
    var how = { name: 'same name', id: 'same GTM tag ID', you: 'paired by you', match: 'same vendor, settings and firing pattern (' + r.score + '% alike)' }[r.how];
    if (how && (r.live || r.miss) && (r.preview || r.miss)) h += '<p class="muted">Paired by: ' + esc(how) + '</p>';
    h += '<div class="two">' + tagSide('Live', r.live, B) + tagSide('Preview', r.preview, B) + '</div>' + miss(r.miss);
    var marks = {}; (r.diffs || []).forEach(function (d) { marks[d.k] = d.sev === 'info' ? 'review' : d.sev; });
    var a = r.live || {}, b = r.preview || {};
    var has = function (o) { return o && Object.keys(o).length; };
    var vm = {}; (r.vars || []).forEach(function (d) { vm[d.name.split(' → ')[0]] = d.sev === 'info' ? 'review' : d.sev; });
    h += kv('Variables it read', r.live && has(a.vars) ? a.vars : null, r.preview && has(b.vars) ? b.vars : null, vm, B.vpairs, true);
    h += kv('Settings, as resolved when it fired', r.live && has(a.params) ? a.params : null, r.preview && has(b.params) ? b.params : null, marks, null, false);
    return h;
  }

  // ------------------------------------------------------------------ pairing

  function pairs(B) {
    var rows = B.pairs.filter(function (p) { return (!S.fired || p.fired) && (!S.vendor || p.vendor === S.vendor) && match(p.live + ' ' + p.preview + ' ' + p.vendor); });
    var HOW = { name: 'same name', id: 'same tag ID', you: 'paired by you', match: 'matched' };
    var h = '<div class="card" id="pairs"><h2>How tags were paired</h2><p class="muted" style="margin:0 0 6px">A tag with no partner is reported as lost (Live only) or new (Preview only). If a pair is wrong, tell the tool the right one in the release file with <code>pairs = { "Live tag name" = "Preview tag name" }</code> under the brand.</p>' +
      '<label><input type="checkbox" data-act="fired"' + (S.fired ? ' checked' : '') + '> Only tags that fired in a check</label>' +
      '<div class="scroll" style="margin-top:8px"><table><tr><th>Vendor</th><th>Live tag</th><th>Preview tag</th><th>Paired by</th></tr>' + rows.map(function (p) {
        return '<tr><td>' + esc(p.vendor) + '</td><td>' + (p.live ? esc(p.live) : '<span class="none">none</span>') + '</td><td>' + (p.preview ? esc(p.preview) : '<span class="none">none</span>') + '</td><td>' +
          (p.how ? esc(HOW[p.how]) + (p.how === 'match' ? ' <span class="muted">' + p.score + '%</span>' : '') : p.live ? pill('review', 'Live only') : pill('info', 'Preview only')) + '</td></tr>'; }).join('') + '</table></div></div>';
    return h;
  }

  // ------------------------------------------------------------------ page

  function render() {
    var B = brand();
    app.innerHTML = top(B) + (B.skipped ? '' : findings(B) + journey(B) + pairs(B));
  }
  function part(id, html) { var el = document.getElementById(id); if (el) el.outerHTML = html; }
  function copyText(B) {
    var out = ['GTM regression: ' + R.release.name + ' · ' + B.site, B.summary.fail + ' to fix, ' + B.summary.review + ' to review, ' + B.summary.fixed + ' fixed', ''];
    ['fail', 'review', 'fixed'].forEach(function (sev) {
      var g = B.findings.filter(function (f) { return f.sev === sev && shown(f); });
      if (!g.length) return;
      out.push({ fail: 'TO FIX', review: 'TO REVIEW', fixed: 'FIXED' }[sev]);
      g.forEach(function (f) { out.push('- ' + (f.vendor ? '[' + f.vendor + '] ' : '') + f.title + ' (' + whereText(f) + ')' + (f.why ? '\n  Why: ' + f.why : '')); });
      out.push('');
    });
    return out.join('\n');
  }
  app.addEventListener('click', function (e) {
    var el = e.target.closest('[data-act]'); if (!el) return;
    var act = el.getAttribute('data-act'), B = brand();
    if (act === 'brand') { S.b = +el.getAttribute('data-i'); S.step = 0; S.vendor = ''; render(); }
    else if (act === 'sev') { var k = el.getAttribute('data-sev'); S.sev[k] = !S.sev[k]; el.setAttribute('aria-pressed', S.sev[k]); document.getElementById('flist').innerHTML = flist(B); }
    else if (act === 'scen') { S.scen = el.getAttribute('data-v'); part('findings', findings(B)); }
    else if (act === 'jk') { S.jk = el.getAttribute('data-v'); S.step = 0; part('journey', journey(B)); }
    else if (act === 'step') { S.step = +el.getAttribute('data-i'); part('journey', journey(B)); }
    else if (act === 'go') {
      S.jk = el.getAttribute('data-jk');
      var J = B.journeys.filter(function (j) { return j.key === S.jk; })[0], name = el.getAttribute('data-step');
      S.step = Math.max(0, J.steps.map(function (s) { return s.name; }).indexOf(name));
      part('journey', journey(B));
      var v = el.getAttribute('data-vendor'), box = document.getElementById('journey');
      Array.prototype.forEach.call(box.querySelectorAll('details.v'), function (d) { if (v && d.querySelector('summary b').textContent === v) d.open = true; });
      box.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    else if (act === 'row') {
      var d = el.nextElementSibling, open = d.hidden;
      if (open && !d.firstChild.innerHTML) d.firstChild.innerHTML = detail(ROWS[+el.getAttribute('data-i')], B);
      d.hidden = !open; el.classList.toggle('open', open);
    }
    else if (act === 'copy') {
      var t = copyText(B), done = function () { el.textContent = 'Copied'; setTimeout(function () { el.textContent = 'Copy findings'; }, 1500); };
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(t).then(done, function () { window.prompt('Copy the findings:', t); });
      else window.prompt('Copy the findings:', t);
    }
  });
  app.addEventListener('change', function (e) {
    var el = e.target, act = el.getAttribute && el.getAttribute('data-act'), B = brand();
    if (act === 'vendor') { S.vendor = el.value; render(); }
    else if (act === 'diff') { S.diff = el.checked; part('journey', journey(B)); }
    else if (act === 'fired') { S.fired = el.checked; part('pairs', pairs(B)); }
  });
  var timer;
  app.addEventListener('input', function (e) {
    if (e.target.getAttribute('data-act') !== 'q') return;
    S.q = e.target.value; clearTimeout(timer);
    timer = setTimeout(function () { var B = brand(); document.getElementById('flist').innerHTML = flist(B); part('journey', journey(B)); part('pairs', pairs(B)); }, 200);
  });
  render();
})();
