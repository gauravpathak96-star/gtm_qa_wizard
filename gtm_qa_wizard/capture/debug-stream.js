/* GTM debug stream – runs in the Tag Assistant tab.
 *
 * In debug mode a container reports everything it does to Tag Assistant with window.postMessage:
 * every dataLayer event, every trigger with each condition's result, every tag that started with
 * its settings resolved, and every variable's value. Tag Assistant's screens are drawn from these
 * messages. This script listens to the same messages and keeps a short record of each, so the
 * runner reads what the container did without clicking through Tag Assistant's screens.
 *
 *   __qaDS.drain()   everything recorded since the last call, plus each container's variable
 *                    values as they stand now. The runner calls it at the end of every step.
 *
 * Records (c = container ID, pg = page ID, eid = GTM's event ID):
 *   init    the container: every tag (id, name, type, settings) and variable (name, type, what it
 *           reads). Sent in full once per container version, then as {same: true}.
 *   rules   every trigger: name, conditions, the tags it fires and blocks. Sent once per version.
 *   ev      a GTM event started: its ID, name and the consent state.
 *   rl      that event's triggers: the ones that passed or nearly passed (the event matched but
 *           another condition didn't), each condition with the value it saw.
 *   tag     a tag started on an event: its settings as resolved, the variables it reads, consent.
 *   ts      that tag's outcome (succeeded / failed).
 *   tv      the values of the variables an event's tags read.
 *           The runner joins rl, tag, ts and tv to their event by ID and name.
 *   dl      a dataLayer push: the keys it set.
 *   consent a consent default / update command and the tag that sent it.
 *   hit     a GA4 / Google tag request as the tag built it.
 *   page    a page the container loaded on.
 */
(function () {
  if (location.host !== 'tagassistant.google.com' || window.top !== window || window.__qaDS) return;
  var Q = [], snap = {}, cur = {}, sent = {}, seen = {}, want = {}, STR = 300;
  var pick = function (vals, names) { var o = {}; (names || []).forEach(function (n) { if (vals && n in vals) o[n] = vals[n]; }); return o; };
  var cut = function (v, n) {
    if (v === undefined) return 'undefined';
    var s = v === null ? 'null' : typeof v === 'object' ? JSON.stringify(v) : String(v);
    return s.length > (n || STR) ? s.slice(0, n || STR) + '…' : s;
  };
  var isMacro = function (x) { return x && typeof x === 'object' && x.type === 'macro' && typeof x.name === 'string'; };
  // a setting as GTM shows it: {{Variable}} for a variable, text for a template, plain values otherwise
  function tpl(x) {
    if (isMacro(x)) return '{{' + x.name + '}}';
    if (x && typeof x === 'object') {
      if (x.type === 'template' && Array.isArray(x.tokens)) return x.tokens.map(function (t) { return typeof t === 'string' ? t : tpl(t); }).join('');
      if (x.type === 'map' && Array.isArray(x.pairs)) { var o = {}; x.pairs.forEach(function (p) { o[String(tpl(p[0]))] = tpl(p[1]); }); return o; }
      if (Array.isArray(x)) return x.map(tpl);
      var r = {}; Object.keys(x).forEach(function (k) { r[k] = tpl(x[k]); }); return r;
    }
    return x;
  }
  function refs(x, out) {
    if (isMacro(x)) out[x.name] = 1;
    else if (x && typeof x === 'object') (Array.isArray(x) ? x : Object.keys(x).map(function (k) { return x[k]; })).forEach(function (y) { refs(y, out); });
    return out;
  }
  // key/value pairs of settings, nested ones as a.b; lists of {parameter, parameterValue} or {name, value} by their name
  function flat(x, p, out) {
    if (x && typeof x === 'object') {
      if (Array.isArray(x)) {
        x.forEach(function (e, i) {
          var nm = e && typeof e === 'object' && !Array.isArray(e) ? (e.parameter != null ? e.parameter : e.name != null ? e.name : e.key != null ? e.key : null) : null;
          var val = nm == null ? e : ('parameterValue' in e ? e.parameterValue : 'value' in e ? e.value : e);
          flat(val, p + (nm == null ? '[' + i + ']' : '.' + nm), out);
        });
      } else Object.keys(x).forEach(function (k) { flat(x[k], p ? p + '.' + k : k, out); });
    } else out[p] = cut(x, 400);
    return out;
  }
  var SKIP = /^(function|metadata|tag_id|priority)$/;
  // settings of a tag or variable. In the container's own list a value is the template; once a tag has
  // started each value is [template, resolved value].
  function settings(td, pair) {
    var def = {}, res = {}, rf = {};
    Object.keys(td || {}).forEach(function (k) {
      if (SKIP.test(k)) return;
      var v = td[k], t = pair && Array.isArray(v) && v.length === 2 ? v[0] : v, r = pair && Array.isArray(v) && v.length === 2 ? v[1] : undefined;
      var key = k.replace(/^vtp_/, '');
      refs(t, rf);
      if (!pair) def[key] = cut(tpl(t), 1500);
      else if (/^(setup_tags|teardown_tags)$/.test(k)) { /* tag sequencing: in the definition */ }
      else flat(r, key, res);
    });
    return { def: def, res: res, refs: Object.keys(rf) };
  }
  var num = function (v) { return Array.isArray(v) ? v[v.length - 1] : v; };
  function consentOf(cd) {
    var o = {}, f = (cd && cd.fullConsentList) || {};
    Object.keys(f).forEach(function (k) { o[k] = f[k] && f[k].isConsentGranted ? 1 : 0; });
    return o;
  }
  function identity(m) {   // what a variable reads, so renamed variables can be paired
    var d = m.macroData || {}, g = function (k) { var v = d['vtp_' + k]; return Array.isArray(v) ? tpl(v[0]) : tpl(v); };
    var t = m.type;
    if (t === 'v') return 'dataLayer:' + g('name');
    if (t === 'k') return 'cookie:' + g('name');
    if (t === 'c') return 'constant:' + cut(g('value'), 80);
    if (t === 'u') return 'url:' + g('component') + (g('queryKey') ? ':' + g('queryKey') : '');
    if (t === 'j') return 'js variable:' + g('name');
    if (t === 'd') return 'dom:' + g('elementId') + ':' + (g('attributeName') || '');
    if (t === 'aev') return 'auto-event:' + g('varType') + ':' + (g('attribute') || '');
    if (t === 'jsm') return 'custom js:' + cut(String(g('javascript') || '').replace(/\s+/g, ' '), 600);
    if (t === 'smm' || t === 'remm') return (t === 'smm' ? 'lookup' : 'regex table') + ':' + cut(g('input'), 80) + ':' + cut(JSON.stringify(g('map') || ''), 400);
    return t + ':' + cut(JSON.stringify(Object.keys(d).filter(function (k) { return /^vtp_/.test(k); }).map(function (k) { return [k, tpl(Array.isArray(d[k]) ? d[k][0] : d[k])]; })), 400);
  }
  function handle(d) {
    if (!d || typeof d !== 'object') return;
    if (d.type === 'PAGE_SUMMARY' && d.data) { Q.push({ t: 'page', pg: d.uId, href: String(d.data.href || '').split('#')[0], title: cut(d.data.title, 120) }); return; }
    if (d.type !== 'MEMO' || !d.data || !d.data.memo) return;
    var s = d.data.memo.sanitized || {}, key = s.key || {}, c = key.publicId, pg = d.data.pageId, mt = s.messageType, ck = pg + '|' + c;
    if (!c || !/^GTM-/.test(c)) {   // a Google tag (G-…, AW-…) reports only the requests it sends
      if (mt === 'GTAG_HIT') Q.push({ t: 'hit', c: c, pg: pg, eid: key.eventId, url: cut(s.url, 3000) });
      return;
    }
    if (mt === 'INIT') {
      var ver = c + '|' + s.environment + '|' + s.version + '|' + (s.tagInfo || []).length;
      var names = (s.tagInfo || []).map(function (t) { return t.name; });
      snap[c] = snap[c] || { vals: {}, ids: {}, types: {} };
      snap[c].tagNames = names; snap[c].ver = ver;
      if (sent[ver]) { Q.push({ t: 'init', c: c, pg: pg, same: true, env: s.environment, ver: s.version }); return; }
      sent[ver] = 1;
      Q.push({ t: 'init', c: c, pg: pg, env: s.environment, ver: s.version, product: s.containerProduct,
        tags: (s.tagInfo || []).map(function (t) { var td = t.tagData || {}, st = settings(td, false);
          return { id: num(td.tag_id), name: t.name, fn: String(td.function || '').replace(/^__/, ''), def: st.def, refs: st.refs,
            setup: (td.setup_tags || []).map(function (x) { return names[x[1]]; }).filter(Boolean),
            teardown: (td.teardown_tags || []).map(function (x) { return names[x[1]]; }).filter(Boolean),
            once: td.once_per_load ? 'page' : td.once_per_event ? 'event' : td.unlimited ? 'unlimited' : '' }; }) });
      return;
    }
    var S = snap[c] = snap[c] || { vals: {}, ids: {}, types: {} };
    // Every message names its own event: a tag can start long after its event did, so tags, trigger
    // results and values go out as their own records and the runner joins them by event. An event is
    // its ID and its name together: a gtag command sent while an event is handled reuses that event's ID.
    var eid = key.eventId, en = key.eventName, ek = ck + '|' + eid + '|' + en;
    if (mt === 'EVENT_STARTED') {
      cur[ck] = eid;
      Q.push({ t: 'ev', c: c, pg: pg, eid: eid, name: key.eventName, consent: consentOf(s.consentData) });
    } else if (mt === 'MACRO_RESOLVED') {
      var rules = s.ruleInfo || [], names2 = S.tagNames || [];
      if (!sent['r|' + S.ver]) {
        sent['r|' + S.ver] = 1;
        Q.push({ t: 'rules', c: c, defs: rules.map(function (r) { return { name: r.name,
          preds: (r.predicates || []).map(function (p) { return { fn: p.function, a0: cut(tpl((p.arg0 || [])[0]), 200), a1: cut(tpl((p.arg1 || [])[0]), 300), neg: p.negative ? 1 : 0, ic: p.ignore_case ? 1 : 0 }; }),
          fire: (r.firingTags || []).map(function (i) { return names2[i]; }), block: (r.blockingTags || []).map(function (i) { return names2[i]; }) }; }) });
      }
      var kept = [];
      rules.forEach(function (r, i) {
        var P = r.predicates || [], evp = P.filter(function (p) { return isMacro((p.arg0 || [])[0]) && p.arg0[0].name === '_event'; });
        // kept: triggers that passed, and near misses (the event matched but another condition didn't)
        if (!r.pass && !(evp.length ? evp.every(function (p) { return p.pass; }) : false)) return;
        kept.push({ i: i, pass: r.pass ? 1 : 0, p: P.map(function (p) { return [p.pass ? 1 : 0, cut((p.arg0 || [])[1], 160)]; }) });
      });
      Q.push({ t: 'rl', c: c, pg: pg, eid: eid === undefined ? cur[ck] : eid, name: key.eventName, rules: kept });
    } else if (mt === 'TAG_STARTED') {
      (s.tagInfo || []).forEach(function (t) { var td = t.tagData || {}, st = settings(td, true);
        Q.push({ t: 'tag', c: c, pg: pg, eid: eid, ename: en, name: t.name, id: num(td.tag_id), fn: String(num(td.function) || '').replace(/^__/, ''),
          status: 'started', res: st.res, refs: st.refs, consent: consentOf(s.consentData) });
        // the values of the variables the tag reads, as they stood at its event (sent with the event's
        // values when they arrive; straight away, from the latest values, when they already have)
        if (seen[ek]) Q.push({ t: 'tv', c: c, pg: pg, eid: eid, name: en, late: 1, vars: pick(S.vals, st.refs) });
        else { want[ek] = want[ek] || {}; st.refs.forEach(function (n) { want[ek][n] = 1; }); }
      });
    } else if (mt === 'TAG_STATUS') {
      (s.tagInfo || []).forEach(function (t) { Q.push({ t: 'ts', c: c, pg: pg, eid: eid, ename: en, name: t.name, status: String(t.execute || '').replace(/^execute_?/, '') || 'started' }); });
    } else if (mt === 'DATA_LAYER') {
      var vals = {};
      (s.macroInfo || []).forEach(function (m) {
        vals[m.name] = 'resolvedValue' in m ? cut(m.resolvedValue) : 'undefined';
        if (!S.ids[m.name]) { S.ids[m.name] = identity(m); S.types[m.name] = m.type; }
      });
      S.vals = vals;
      seen[ek] = 1;
      if (want[ek]) { Q.push({ t: 'tv', c: c, pg: pg, eid: eid, name: en, vars: pick(vals, Object.keys(want[ek])) }); delete want[ek]; }
      var msg = s.message;
      if (msg && typeof msg === 'object' && !Array.isArray(msg)) {
        var keys = Object.keys(msg).filter(function (k) { return !/^gtm\./.test(k); });
        if (keys.length) Q.push({ t: 'dl', c: c, pg: pg, eid: key.eventId, event: typeof msg.event === 'string' ? msg.event : '', keys: keys.slice(0, 40), msg: cut(msg, 1500) });
      }
    } else if (mt === 'CONSENT_STATE') {
      Q.push({ t: 'consent', c: c, pg: pg, eid: key.eventId, command: s.command, details: s.details, tag: s.tagName || '' });
    } else if (mt === 'GTAG_HIT') {
      Q.push({ t: 'hit', c: c, pg: pg, eid: key.eventId, url: cut(s.url, 3000) });
    }
  }
  window.addEventListener('message', function (e) { try { handle(e.data); } catch (x) { Q.push({ t: 'err', m: String(x && x.stack || x).slice(0, 300) }); } }, true);
  window.__qaDS = {
    drain: function () {
      var vars = {};
      Object.keys(snap).forEach(function (c) { vars[c] = { vals: snap[c].vals, ids: snap[c].ids, types: snap[c].types }; });
      return { q: Q.splice(0), vars: vars };
    }
  };
})();
