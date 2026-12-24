"""Live vs Preview: what changed between two checks of the same journey.

Input: each check's results.json (and requests.json, the raw request log, when the run saved one).
Output: one model per brand that the report page draws. Nothing here touches a browser.

How a difference is judged
  fail     tracking broke: a tag that fired on Live has no counterpart firing in Preview, a tag fails,
           a call a vendor got on Live isn't sent, a key value is lost or broken, or something new
           fires before the consent choice or after Reject all
  review   behaviour changed and someone should confirm it's meant: a new tag or call, a tag that now
           fires on another event or another number of times, a value that changed
  fixed    wrong on Live, right in Preview
  same     no difference (a renamed or re-created tag that still fires is "same")

Tags are paired Live to Preview before anything is judged, because a clean-up release renames or
re-creates most of them: by name, then by GTM tag ID, then by what they are and do (vendor, type,
settings, the steps they fire on). The report lists every pair and how it was made.
"""
import json
import re
from pathlib import Path

from . import vendors as V

JOURNEYS = (("opt-in", "Opt-in", "Accept all"), ("opt-out", "Opt-out", "Reject all"))
SEV = {"fail": 0, "review": 1, "fixed": 2, "info": 3, "same": 4}
EVENT_LABEL = {"gtm.init_consent": "Consent Initialization", "gtm.init": "Initialization", "gtm.js": "Container Loaded",
               "gtm.dom": "DOM Ready", "gtm.load": "Window Loaded", "gtm.historyChange": "History Change",
               "gtm.historyChange-v2": "History Change", "gtm.click": "Click", "gtm.linkClick": "Link Click",
               "gtm.formSubmit": "Form Submit", "gtm.scrollDepth": "Scroll Depth", "gtm.timer": "Timer",
               "gtm.elementVisibility": "Element Visibility", "gtm.triggerGroup": "Trigger Group"}
TIMED = {"Element Visibility", "Scroll Depth", "Timer", "YouTube Video", "Click", "Link Click"}
OPS = {"eq": "equals", "cn": "contains", "re": "matches RegEx", "sw": "starts with", "ew": "ends with", "css": "matches CSS selector",
       "lt": "is less than", "le": "is less than or equal to", "gt": "is greater than", "ge": "is greater than or equal to"}
NOT_OPS = {"eq": "does not equal", "cn": "does not contain", "re": "does not match RegEx", "sw": "does not start with",
           "ew": "does not end with", "css": "does not match CSS selector"}
BROKEN = re.compile(r"^(undefined|null|NaN|\[object Object\]|\{\}|\[\])$")
# values that differ on every visit: never compared
SESSION_KEY = re.compile(r"session|visit(or)?_?id|cart_?id|basket_?id|event_?id|user_?id|client_?id|customer_?id|chumewe|email|hash|token|"
                         r"consentid|gclid|fbclid|msclkid|uuid|guid|unique|random|timestamp|\btime\b|\bdate\b|nonce|cache", re.I)
SESSION_VAL = re.compile(r"^\[?\"?(\d{10,}[.\w]*|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]{20,}|[0-9a-f]{20,})\"?\]?$", re.I)
KEY_PARAM = re.compile(r"(^|[.\[_])(value|revenue|currency|cu|transaction_?id|order_?id|items?|content_ids?|price|quantity|qty|"
                       r"num_items|label|tid|en|ev|event)(\]|$)|^pr\d+$|^e_(pr|cur|iids)$", re.I)
IDENTITY = re.compile(r"(measurementId|measurementIdOverride|tagId|conversionId|conversionLabel|pixelId|accountId|trackingId|eventName|sendTo)$")
# what a call is compared on, per vendor; everything else a request carries is transport detail
GA4_KEYS = re.compile(r"^(en|cu|gcs|npa|dma|tid|pr\d+|(ep|epn)\..+)$")
GA4_USER = re.compile(r"^(up|upn)\..+$")
CALL_KEYS = re.compile(r"^(ev|event|evt|ea|ec|el|gv|gc|label|value|currency|cu|gcs|npa|dma|src|type|cat|u\d+|qty|cost|ord|"
                       r"transaction_id|order_id|e_pr|e_cur|e_iids|cd\[.*\]|content_.*|price|num_items|search_string|tt|ch|parts)$")


def step_key(n):
    return re.sub(r"[^a-z]+", " ", str(n or "").lower()).strip()


def norm(v):
    """A value with preview parameters and number formatting taken out, so 7.990 equals 7.99."""
    s = "" if v is None else (json.dumps(v) if isinstance(v, (dict, list)) else str(v))
    s = re.sub(r"([?&])(gtm_debug|gtm_preview|gtm_auth|gtm_cookies_win|_gl)=[^&#\"]*&?", r"\1", s).rstrip("?&").strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", s):
        s = repr(float(s)).rstrip("0").rstrip(".") if "." in s else s
    return s


def broken(v):
    """A value no tag should send: undefined, null, NaN, [object Object], {} or []."""
    return bool(BROKEN.match(norm(v))) or norm(v) in ("'undefined'", '"undefined"')


def empty(v):
    return norm(v) == ""


def session_like(key, a, b):
    key = re.sub(r"[\s-]+", "_", key or "")
    return bool(SESSION_KEY.search(key)) or (bool(SESSION_VAL.match(norm(a))) and bool(SESSION_VAL.match(norm(b))))


# ---------------------------------------------------------------- loading a check

def load_check(results, requests=None, noise=()):
    """One check in the shape the comparison reads: per journey, per step, the tags that fired (with
    triggers and values when the run recorded the debug stream) and the calls each vendor got."""
    if not results:
        return None
    meta = results.get("meta") or {}
    own = (re.sub(r"^https?://", "", meta.get("url", "")).split("/")[0]) or ""
    gtm = results.get("gtm") or {}
    main = _main_container(results, gtm)
    out = {"meta": meta, "gtm": gtm, "main": main, "stream": bool(meta.get("debug_stream")), "journeys": {}}
    for jk, raw in (("opt-in", results.get("steps") or []), ("opt-out", (results.get("optout") or {}).get("steps") or [])):
        steps = []
        for s in raw:
            reqs = ((requests or {}).get(jk) or {}).get(s.get("name"))
            steps.append({"name": s.get("name"), "key": step_key(s.get("name")), "status": "failed" if s.get("error") and s.get("status") == "ok" else s.get("status", "ok"),
                          "error": s.get("error", ""), "url": s.get("url", ""), "containers": s.get("containers") or [],
                          "shot": s.get("screenshot", ""), "actions": s.get("actions") or [], "notes": s.get("notes", ""),
                          "consent": s.get("consent") or {}, "raw": reqs is not None,
                          "calls": _calls_from_requests(reqs, own, noise) if reqs is not None else _calls_from_hits(s.get("hits") or [], noise),
                          "tags": _tags(s, gtm.get(main) or {}), "events": [e for e in ((s.get("gtm") or {}).get("events") or []) if e.get("c") == main],
                          "consent_cmds": (s.get("gtm") or {}).get("consent") or [], "errors": s.get("js_errors") or [],
                          "variables": ((s.get("gtm") or {}).get("variables") or {}).get(main) or {},
                          "dl": {x for d in (s.get("datalayer") or []) for x in (d.get("event"), d.get("event_name")) if x}})
        out["journeys"][jk] = steps
    out["tagdefs"] = {t["name"]: t for t in (gtm.get(main) or {}).get("tags") or []}
    out["triggers"] = (gtm.get(main) or {}).get("triggers") or []
    out["vardefs"] = (gtm.get(main) or {}).get("variables") or {}
    return out


def _main_container(results, gtm):
    """The container the run followed: the one the debug stream reported most events for."""
    if not gtm:
        return ""
    n = {c: 0 for c in gtm}
    for s in (results.get("steps") or []) + ((results.get("optout") or {}).get("steps") or []):
        for e in (s.get("gtm") or {}).get("events") or []:
            n[e.get("c")] = n.get(e.get("c"), 0) + 1
    return max(n, key=n.get)


def _is_noise(vendor, event, noise):
    for n in noise or ():
        v, e = n.split(":", 1) if ":" in n else ("", n)
        if (not v or v == vendor) and e == event:
            return True
    return False


def _merge(calls):
    m = {}
    for c in calls:
        k = (c["vendor"], c["kind"], c["event"], c["account"])
        e = m.setdefault(k, {"vendor": c["vendor"], "kind": c["kind"], "event": c["event"], "account": c["account"], "n": 0, "all": [], "bad": 0})
        e["n"] += c.get("n", 1)
        e["all"].append(c.get("params") or {})
        if c.get("status") == "failed" or (isinstance(c.get("status"), int) and c["status"] >= 400):
            e["bad"] += 1
    return list(m.values())


def _calls_from_requests(reqs, own, noise):
    out = []
    for r in reqs or []:
        for c in V.classify(r, own):
            if not _is_noise(c["vendor"], c["event"], noise):
                out.append(c)
    return _merge(out)


def _calls_from_hits(hits, noise):
    """Runs from before the raw request log: the grouped calls the capture script kept."""
    out = []
    for h in hits:
        p = h.get("params") or {}
        v = h.get("vendor") or "Other"
        ev = p.get("en") or p.get("ev") or p.get("evt") or (p.get("event") if p.get("event") != "{}" else "") or ""
        if v == "Floodlight" and p.get("type"):
            ev = p.get("type", "") + "/" + p.get("cat", "")
        if v == "Google Ads" and p.get("label"):
            ev = p["label"]
        raw = str(h.get("event") or "")
        if not ev and re.fullmatch(r"[A-Za-z][\w\-]*", raw):
            ev = raw
        if _is_noise(v, ev, noise) or _is_noise(v, raw, noise):
            continue
        out.append({"vendor": v, "kind": "event", "event": ev, "account": p.get("tid") or p.get("id") or "", "params": p, "n": h.get("count", 1)})
    return _merge(out)


def _tags(step, gdef):
    """{name: {n, failed, events, fires}}: from the debug stream when the step has one, else from the
    names Tag Assistant's screen listed."""
    out = {}
    evs = (step.get("gtm") or {}).get("events")
    if evs is not None:
        for e in evs:
            label = EVENT_LABEL.get(e.get("name"), e.get("name") or "")
            for t in e.get("tags") or []:
                if t["name"].startswith("_implicit_"):
                    continue
                x = out.setdefault(t["name"], {"name": t["name"], "n": 0, "failed": False, "events": [], "fires": [], "fn": t.get("fn", ""), "id": t.get("id")})
                x["n"] += 1
                x["failed"] = x["failed"] or t.get("status") == "failed"
                if label not in x["events"]:
                    x["events"].append(label)
                x["fires"].append({"event": label, "eid": e.get("eid"), "res": t.get("res") or {}, "vars": t.get("vars") or {}, "consent": t.get("consent") or e.get("consent") or {}})
        return out
    for t in step.get("tags") or []:
        out[t["name"]] = {"name": t["name"], "n": t.get("count", 1), "failed": t.get("status") == "failed", "events": t.get("events") or [], "fires": [], "fn": "", "id": None}
    return out


# ---------------------------------------------------------------- pairing tags and variables

SYN = [(r"face ?book|\bfb\b", "meta"), (r"tik ?tok", "tiktok"), (r"content ?square", "contentsquare"), (r"bing|\buet\b|microsoft ad(s|vertising)", "microsoftads"),
       (r"page[ _-]?view", "pageview"), (r"add[ _-]?to[ _-]?(cart|basket)", "addtocart"), (r"basket", "cart"),
       (r"view[ _-]?item[ _-]?list|list page|category", "listpage"), (r"view[ _-]?item|view[ _-]?content|product page", "productpage"),
       (r"view[ _-]?home|home ?page", "homepage"), (r"view[ _-]?cart|cart page", "cartpage"), (r"begin[ _-]?checkout", "checkout"),
       (r"config(uration)?|google tag", "config"), (r"sold out|out of stock", "outofstock"), (r"zero search results|no search results", "nosearchresults")]
STOP = {"chtml", "html", "custom", "pixel", "template", "tag", "event", "the", "and", "for", "js", "file", "all", "pages", "ga4", "google",
        "ads", "onetag"}


def words(name):
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(name or "")).lower()
    for rx, to in SYN:
        s = re.sub(rx, " " + to + " ", s)
    return {w for w in re.split(r"[^a-z0-9]+", s) if len(w) > 1 and w not in STOP}


def jac(a, b):
    if not a and not b:
        return 0.0
    return len(a & b) / len(a | b)


def _def_tokens(d):
    """A tag's settings as a set of tokens, variable names taken out (the variables were renamed too)."""
    out = set()
    for k, v in (d or {}).items():
        s = re.sub(r"\{\{[^}]*\}\}", " ", str(v))
        ws = [w for w in re.split(r"[^A-Za-z0-9_]+", s) if len(w) > 2][:60]
        out.update(k + ":" + w.lower() for w in ws)
        if not ws:
            out.add(k)
    return out


def tag_features(check):
    """Every tag the check knows (the container's own list plus anything seen firing): vendor, type,
    settings, and where it fired."""
    F = {}
    for name, t in (check.get("tagdefs") or {}).items():
        if name.startswith("_implicit_"):
            continue
        F[name] = {"name": name, "id": t.get("id"), "fn": t.get("fn", ""), "def": t.get("def") or {}, "profile": set(), "events": set(), "n": 0}
    for jk, steps in check["journeys"].items():
        for s in steps:
            for name, t in s["tags"].items():
                f = F.setdefault(name, {"name": name, "id": t.get("id"), "fn": t.get("fn", ""), "def": {}, "profile": set(), "events": set(), "n": 0})
                f["profile"].add((jk, s["key"]))
                f["events"].update(t["events"])
                f["n"] += t["n"]
    for f in F.values():
        f["vendor"] = V.tag_vendor(f["name"], f["fn"], f["def"])
        f["words"] = words(f["name"])
        f["tok"] = _def_tokens(f["def"])
        f["timed"] = bool(f["events"]) and f["events"] <= TIMED
    return F


def pair_tags(L, P, overrides=None):
    """{live name: {preview, how, score}}, one to one. how: name, id, match (same vendor and behaviour)."""
    pairs, usedP = {}, set()

    def take(a, b, how, score=100):
        pairs[a] = {"preview": b, "how": how, "score": score}
        usedP.add(b)

    for a, b in (overrides or {}).items():
        if a in L and b in P:
            take(a, b, "you")
    for a in L:
        if a not in pairs and a in P and a not in usedP:
            take(a, a, "name")
    byid = {f["id"]: n for n, f in P.items() if f.get("id") is not None and n not in usedP}
    for a, f in L.items():
        b = byid.get(f.get("id"))
        if a not in pairs and b and b not in usedP and P[b]["fn"] == f["fn"]:
            take(a, b, "id")
    cand = []
    for a, fa in L.items():
        if a in pairs:
            continue
        for b, fb in P.items():
            if b in usedP:
                continue
            sc = _score(fa, fb)
            if sc is not None:
                cand.append((sc, a, b))
    for sc, a, b in sorted(cand, key=lambda x: -x[0]):
        if a not in pairs and b not in usedP:
            take(a, b, "match", round(sc * 100))
    return pairs


def _score(a, b):
    known = a["vendor"] != "Other" and b["vendor"] != "Other"
    if known and a["vendor"] != b["vendor"]:
        return None
    name = jac(a["words"], b["words"])
    ea, eb = (a["def"] or {}).get("eventName"), (b["def"] or {}).get("eventName")
    lit = lambda x: x and "{{" not in str(x)
    if lit(ea) and lit(eb):
        if ea != eb:
            return None           # two GA4 event tags for different events are never the same tag
        name = max(name, 0.9)
    fired = bool(a["profile"]) and bool(b["profile"])
    prof = jac(a["profile"], b["profile"]) if fired else None
    if bool(a["profile"]) != bool(b["profile"]):
        prof = 0.0
    sett = jac(a["tok"], b["tok"]) if a["tok"] and b["tok"] and a["fn"] == b["fn"] else None
    fn = 1.0 if a["fn"] and a["fn"] == b["fn"] else 0.0
    parts = [(name, 0.35)]
    if prof is not None:
        parts.append((prof, 0.40))
    if sett is not None:
        parts.append((sett, 0.15))
    if a["fn"] or b["fn"]:
        parts.append((fn, 0.10))
    sc = sum(v * w for v, w in parts) / sum(w for _, w in parts)
    if not known and name < 0.5:
        return None
    if prof is not None and prof < 0.34 and name < 0.6:
        return None
    return sc if sc >= 0.42 else None


def pair_variables(L, P):
    """{live variable: preview variable}: the same name, else the same thing read (dataLayer key,
    cookie, constant, …), else a close name of the same type."""
    out, used = {}, set()
    for n in L:
        if n in P:
            out[n] = n
            used.add(n)
    by = {}
    for n, d in P.items():
        if n not in used and d.get("reads"):
            by.setdefault((d.get("type"), d["reads"]), []).append(n)
    for n, d in L.items():
        if n in out:
            continue
        c = [x for x in by.get((d.get("type"), d.get("reads")), []) if x not in used]
        if c:
            best = max(c, key=lambda x: jac(words(n), words(x)))
            out[n] = best
            used.add(best)
    flat = lambda x: re.sub(r"[^a-z0-9]", "", x.lower())
    byflat = {}
    for n in P:
        if n not in used:
            byflat.setdefault(flat(n), n)
    for n in L:
        m = byflat.get(flat(n))
        if n not in out and m and m not in used:   # the same name with other spacing or capitals
            out[n] = m
            used.add(m)
    return out


# ---------------------------------------------------------------- why a tag fired or didn't

def _cond(p):
    op = (NOT_OPS if p.get("neg") else OPS).get(p["fn"], p["fn"])
    left = "Event" if p["a0"] == "{{_event}}" else p["a0"]
    return f"{left} {op} {p['a1']}"


def trigger_view(check, tag, step):
    """For a tag at a step: the triggers that fired it (each condition with the value it saw), its
    blocking triggers, and when it didn't fire, the nearest miss."""
    T = check.get("triggers") or []
    if not T:
        return None
    fire = [i for i, t in enumerate(T) if tag in (t.get("fire") or [])]
    block = [i for i, t in enumerate(T) if tag in (t.get("block") or [])]
    out = {"firing": [T[i]["name"] for i in fire], "blocking": [T[i]["name"] for i in block], "fired_by": [], "blocked_by": [], "missed": None}

    def view(i, r, ev):
        return {"name": T[i]["name"], "event": EVENT_LABEL.get(ev.get("name"), ev.get("name")),
                "conds": [{"t": _cond(p), "ok": bool(r["p"][k][0]) if k < len(r["p"]) else None, "v": r["p"][k][1] if k < len(r["p"]) else ""}
                          for k, p in enumerate(T[i]["preds"])]}

    best = None
    for ev in step.get("events") or []:
        started = any(t["name"] == tag for t in ev.get("tags") or [])
        R = {r["i"]: r for r in ev.get("rules") or []}
        passed = [i for i in fire if i in R and R[i]["pass"]]
        if started:
            out["fired_by"] += [view(i, R[i], ev) for i in passed]
        elif passed:
            out["blocked_by"] += [dict(view(i, R[i], ev), trigger=T[passed[0]]["name"]) for i in block if i in R and R[i]["pass"]]
            if not any(i in R and R[i]["pass"] for i in block):
                out.setdefault("held", []).append({"trigger": T[passed[0]]["name"], "event": EVENT_LABEL.get(ev.get("name"), ev.get("name"))})
        else:
            for i in fire:
                if i in R:
                    v = view(i, R[i], ev)
                    miss = sum(1 for c in v["conds"] if c["ok"] is False)
                    if best is None or miss < best[0]:
                        best = (miss, v)
    out["missed"] = best[1] if best else None
    return out


def why_not(check, tag, step):
    """One sentence on why a tag didn't fire at a step, from the triggers the container evaluated."""
    tv = trigger_view(check, tag, step)
    if not tv:
        return ""
    if tv["blocked_by"]:
        b = tv["blocked_by"][0]
        return f"Its trigger “{b['trigger']}” passed on {b['event']}, but the blocking trigger “{b['name']}” passed too"
    if tv.get("held"):
        h = tv["held"][0]
        return f"Its trigger “{h['trigger']}” passed on {h['event']}, but the tag didn't start (once per page, tag sequencing, or its consent settings)"
    if tv["missed"]:
        m = tv["missed"]
        bad = [c for c in m["conds"] if c["ok"] is False]
        return f"Trigger “{m['name']}” on {m['event']}: " + "; ".join(f"{c['t']} wasn't met (value: {c['v'] or 'empty'})" for c in bad[:3])
    if not tv["firing"]:
        return "It has no firing trigger in this version"
    evs = sorted({p["a1"] for t in (check.get("triggers") or []) if tag in (t.get("fire") or []) for p in t["preds"] if p["a0"] == "{{_event}}"})
    seen = sorted({e.get("name") for e in step.get("events") or []})
    return ("None of its triggers' events happened at this step (it waits for: " + ", ".join(EVENT_LABEL.get(e, e) for e in evs[:4]) + ")"
            + (". Events seen: " + ", ".join(EVENT_LABEL.get(e, e) for e in seen[:8]) if seen else ""))


# ---------------------------------------------------------------- comparing values

def diff_params(vendor, A, B, keep=None):
    """[{k, live, preview, kind, sev}] for the parameters of one event's calls. A and B are the lists
    of parameter dicts each check sent; a value counts as lost only when none of Preview's calls has it."""
    keep = keep or (GA4_KEYS if vendor == "GA4" else CALL_KEYS)
    out = []

    def vals(L, k):
        return [norm(p[k]) for p in L if k in p]

    base = lambda k: re.sub(r"^(epn|ep|upn|up)\.", lambda m: m.group(1)[:2] + ".", k)
    keys = []
    for p in A + B:
        for k in p:
            if keep.match(k) and k not in keys:
                keys.append(k)
    done = set()
    for k in keys:
        b0 = base(k)
        if b0 in done:
            continue
        done.add(b0)
        twins = [x for x in keys if base(x) == b0]
        a = [v for x in twins for v in vals(A, x)]
        b = [v for x in twins for v in vals(B, x)]
        ka = next((x for x in twins if vals(A, x)), None)
        kb = next((x for x in twins if vals(B, x)), None)
        label = kb or ka or k
        if a and b and set(a) & set(b):
            if ka != kb:
                out.append({"k": label, "live": f"{ka} = {a[0]}", "preview": f"{kb} = {b[0]}", "kind": "type", "sev": "info",
                            "text": f"{b0.split('.', 1)[-1]} is now sent as {'a number' if kb.startswith(('epn', 'upn')) else 'text'} ({ka} → {kb})"})
            continue
        if session_like(k, a[0] if a else "", b[0] if b else ""):
            continue
        if re.fullmatch(r"pr\d+", k) and a and b:
            out += _diff_item(k, a[0], b[0])
            continue
        if a and not b:
            if all(broken(v) for v in a):
                out.append({"k": label, "live": a[0], "preview": "(not sent)", "kind": "fixed", "sev": "fixed", "text": f"{label} carried a broken value on Live ({a[0] or 'empty'}); Preview no longer sends it"})
            else:
                out.append({"k": label, "live": a[0], "preview": "(not sent)", "kind": "lost", "sev": "fail" if KEY_PARAM.search(k) else "review", "text": f"{label} is no longer sent (was {a[0][:80]})"})
        elif b and not a:
            bad = all(broken(v) for v in b)
            out.append({"k": label, "live": "(not sent)", "preview": b[0], "kind": "new", "sev": "review" if bad else "info",
                        "text": f"{label} is new" + (f" and carries a broken value ({b[0] or 'empty'})" if bad else f" ({b[0][:80]})")})
        elif a and b:
            if all(broken(v) or empty(v) for v in b) and not all(broken(v) or empty(v) for v in a):
                out.append({"k": label, "live": a[0], "preview": b[0], "kind": "broken", "sev": "fail", "text": f"{label} broke: {a[0][:80]} → {b[0] or 'empty'}"})
            elif all(broken(v) for v in a) and not all(broken(v) or empty(v) for v in b):
                out.append({"k": label, "live": a[0], "preview": b[0], "kind": "fixed", "sev": "fixed", "text": f"{label} was broken on Live ({a[0] or 'empty'}); Preview sends {b[0][:80]}"})
            else:
                out.append({"k": label, "live": a[0], "preview": b[0], "kind": "changed", "sev": "review", "text": f"{label} changed: {a[0][:80]} → {b[0][:80]}"})
    return out


def _item(v):
    """A GA4 item (pr1=idSKU~nmName~pr7.99~qt1…) as {field: value}."""
    out = {}
    for seg in str(v).split("~"):
        m = re.match(r"^(id|nm|br|pr|qt|ca\d?|va|ds|cp|ps|li|ln|lp|pi|pn|cn|cs|af|k\d+|v\d+)(.*)$", seg)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def _diff_item(k, a, b):
    A, B, out = _item(a), _item(b), []
    names = {"id": "item ID", "nm": "item name", "pr": "price", "qt": "quantity", "br": "brand", "va": "variant", "ds": "discount"}
    for f in A:
        if f in B and norm(A[f]) != norm(B[f]):
            key = f in ("id", "pr", "qt")
            out.append({"k": f"{k} {names.get(f, f)}", "live": A[f], "preview": B[f], "kind": "changed", "sev": "fail" if key and broken(B[f]) else "review",
                        "text": f"{k} {names.get(f, f)} changed: {A[f][:60]} → {B[f][:60] or 'empty'}"})
        elif f not in B and A[f]:
            out.append({"k": f"{k} {names.get(f, f)}", "live": A[f], "preview": "(not sent)", "kind": "lost", "sev": "fail" if f in ("id", "pr", "qt") else "review",
                        "text": f"{k} {names.get(f, f)} is no longer sent (was {A[f][:60]})"})
    new = [f for f in B if f not in A and B[f]]
    if new:
        out.append({"k": k, "live": "", "preview": ", ".join(f"{names.get(f, f)}={B[f][:30]}" for f in new), "kind": "new", "sev": "info",
                    "text": f"{k} has new item fields: " + ", ".join(names.get(f, f) for f in new)})
    return out


def diff_settings(fa, fb):
    """Resolved settings of a paired tag at the same step: what the tag was given each time it fired
    (fa, fb: one dict per firing). A setting differs only when no Live value appears in Preview. The
    calls are what's judged; here only a value that broke or an ID that changed is raised."""
    out = []
    keys = list(dict.fromkeys(k for f in fa + fb for k in f))
    vals = lambda F, k: list(dict.fromkeys(norm(f[k]) for f in F if k in f))
    for k in keys:
        if re.search(r"(^|\.)(html|javascript|supportDocumentWrite|convertJsValuesToExpressions|usePostscribe|gtmOnSuccess|gtmOnFailure)$", k):
            continue
        a, b = vals(fa, k), vals(fb, k)
        if set(a) & set(b) or session_like(k, a[0] if a else "", b[0] if b else "") or any(CONTENT.search(x) for x in a + b if k.endswith("eventName")):
            continue
        ident = bool(IDENTITY.search(k))
        va, vb = (a[0] if a else ""), (b[0] if b else "")
        bad = lambda L: all(broken(v) or empty(v) for v in L)
        if a and not b:
            sev, text = ("review" if ident else "info"), f"{k} is no longer set (was {va[:80]})"
        elif b and not a:
            sev, text = "info", f"{k} is new ({vb[:80] or 'empty'})"
        elif bad(b) and not bad(a):
            sev, text = "fail", f"{k} broke: {va[:80]} → {vb or 'empty'}"
        elif all(broken(v) for v in a) and not bad(b):
            sev, text = "fixed", f"{k} was {va} on Live; Preview has {vb[:80]}"
        else:
            sev, text = ("review" if ident and len(fa) == 1 and len(fb) == 1 else "info"), f"{k}: {va[:80]} → {vb[:80]}"
        out.append({"k": k, "live": va[:300], "preview": vb[:300], "sev": sev, "text": text})
    return out


def diff_vars(fa, fb, vpairs):
    """The variables a paired tag read when it fired, Live against Preview. A variable counts as broken
    when it had a value every time on Live and has none in Preview."""
    out = []
    gone = lambda L: all(broken(v) or empty(v) for v in L)
    for n in dict.fromkeys(k for f in fa for k in f["vars"]):
        m = vpairs.get(n)
        if not m or n.startswith("_"):
            continue
        a = list(dict.fromkeys(norm(f["vars"][n]) for f in fa if n in f["vars"]))
        b = list(dict.fromkeys(norm(f["vars"][m]) for f in fb if m in f["vars"]))
        if not b or set(a) & set(b) or session_like(n + " " + m, a[0], b[0]):
            continue
        if gone(b) and not gone(a):
            sev, st = "fail", "lost its value"
        elif gone(a) and not gone(b):
            sev, st = "info", "has a value now"
        else:
            sev, st = "info", "changed"
        out.append({"name": n if n == m else f"{n} → {m}", "live": a[0][:300], "preview": b[0][:300], "sev": sev, "st": st})
    return out


CONTENT = re.compile(r"promotion|banner", re.I)   # which promotions a page shows differs between visits


def _moved(c, count, side):
    """Where the other check did this instead ("at Basket", "earlier in the journey"), or "". A request
    sent as the page unloads is counted in the next step, and that can shift a whole run of page
    views by one step, so the running totals are compared as well as the neighbouring steps. Never
    across the consent choice."""
    i = c["LS"].index(c["ls"])
    if i < 1:
        return ""
    rows = []
    for l in c["LS"][1:]:
        p = next((x for x in c["PS"] if x["key"] == l["key"]), None)
        rows.append((l["name"], count(l, "l"), count(p, "p") if p else 0))
    k = i - 1
    mine, other = (1, 2) if side == "lost" else (2, 1)       # lost: Live has it here, Preview doesn't
    so_far = lambda col, upto: sum(r[col] for r in rows[:upto + 1])
    nxt = rows[k + 1] if k + 1 < len(rows) else None
    prv = rows[k - 1] if k >= 1 else None
    if so_far(other, k) >= so_far(mine, k):
        return "earlier in the journey"
    if nxt and nxt[other] > nxt[mine]:
        return "at " + nxt[0]
    if prv and prv[other] > prv[mine]:
        return "at " + prv[0]
    if side == "new" and nxt and so_far(1, len(rows)) == so_far(2, len(rows)) and so_far(other, k + 1) >= so_far(mine, k):
        return "at " + nxt[0]      # same number over the journey, each one a step later
    return ""


# ---------------------------------------------------------------- the comparison

def compare(live, preview, site="", noise=(), overrides=None):
    """The model of one brand: findings first, then every journey, step, vendor, tag and call."""
    FL, FP = tag_features(live), tag_features(preview)
    pairs = pair_tags(FL, FP, overrides)
    back = {p["preview"]: a for a, p in pairs.items()}
    vpairs = pair_variables(live.get("vardefs") or {}, preview.get("vardefs") or {})
    findings, journeys, notes = {}, [], []
    counts = {"fail": 0, "review": 0, "fixed": 0, "same": 0}
    # Events sent by tags on on-screen triggers (Element Visibility, Scroll Depth, …). They differ from
    # run to run, so one missing at a step isn't counted. But a tag that fired at several steps on Live
    # whose counterpart never fires anywhere in Preview is lost, not late.
    gone = {n for n, f in FL.items() if f["timed"] and len(f["profile"]) >= 2 and not (pairs.get(n) and FP[pairs[n]["preview"]]["profile"])}
    timed_ev = {}
    for F_, lost in ((FP, set()), (FL, gone)):
        for n, f in F_.items():
            en = (f["def"] or {}).get("eventName")
            if f["timed"] and en and "{{" not in str(en):
                timed_ev[en] = {"tag": n, "lost": n in lost}

    def find(sev, kind, vendor, subject, title, jk, step, **extra):
        if sev not in ("fail", "review", "fixed"):
            return
        f = findings.setdefault((sev, kind, vendor, subject), dict({"sev": sev, "kind": kind, "vendor": vendor, "title": title, "where": {}, "rows": []}, **extra))
        f["where"].setdefault(jk, [])
        if step not in f["where"][jk]:
            f["where"][jk].append(step)
        for k, v in extra.items():
            if v and not f.get(k):
                f[k] = v
        return f

    for jk, jl, choice in JOURNEYS:
        LS, PS = live["journeys"].get(jk) or [], preview["journeys"].get(jk) or []
        if not LS or not PS:
            if LS or PS:
                notes.append(f"{jl} journey wasn't run in both checks, so it wasn't compared")
            continue
        steps = []
        for ls in LS:
            ps = next((s for s in PS if s["key"] == ls["key"]), None)
            st = {"name": ls["name"], "live": _side(ls), "preview": _side(ps) if ps else None, "vendors": [], "variables": [], "sev": "same", "note": ""}
            st["events"] = {"live": _event_names(ls), "preview": _event_names(ps) if ps else []}
            steps.append(st)
            if not ps:
                st["note"], st["sev"] = "Not reached in Preview", "review"
                find("review", "journey", "", ls["name"] + "|missing", f"{ls['name']} wasn't reached in Preview", jk, ls["name"],
                     detail="The Preview journey stopped before this step, so nothing here was compared.")
                continue
            bad = [(n, s) for n, s in (("Live", ls), ("Preview", ps)) if s["status"] != "ok"]
            same_page = _page(ls["url"]) == _page(ps["url"])
            if bad or not same_page:
                st["sev"] = "review"
                st["note"] = ("; ".join(f"{n}: {s['error'] or s['status']}" for n, s in bad) if bad else
                              f"The two checks ended on different pages (Live: {_page(ls['url'])}, Preview: {_page(ps['url'])})")
                find("review", "journey", "", ls["name"] + "|" + st["note"], f"{ls['name']} wasn't compared: " + ("the step didn't finish" if bad else "the journeys ended on different pages"),
                     jk, ls["name"], detail=st["note"] + ". What each check recorded is still listed under the step.")
            comparable = not bad and same_page
            strict = jk == "opt-out" or "before consent" in ls["key"]
            when = "before the consent choice" if "before consent" in ls["key"] else "after Reject all"
            ctx = dict(live=live, preview=preview, FL=FL, FP=FP, pairs=pairs, back=back, jk=jk, ls=ls, ps=ps, LS=LS, PS=PS,
                       strict=strict, when=when, comparable=comparable, find=find, vpairs=vpairs, varrows={}, gone=gone, timed_ev=timed_ev)
            st["vendors"] = _vendors(ctx)
            st["variables"] = sorted(ctx["varrows"].values(), key=lambda r: (SEV.get(r["sev"], 9), r["name"]))
            st["errors"] = _errors(ctx)
            for v in st["vendors"]:
                for r in v["tags"] + v["calls"]:
                    if comparable:
                        counts[r["sev"] if r["sev"] in counts else "same"] += 1
            rows = [r["sev"] for v in st["vendors"] for r in v["tags"] + v["calls"]] + [r["sev"] for r in st["variables"]]
            if comparable and rows:
                st["sev"] = min(rows, key=lambda s: SEV.get(s, 9))
                st["sev"] = st["sev"] if st["sev"] in ("fail", "review") else "same"
        journeys.append({"key": jk, "label": jl, "choice": choice, "steps": steps})

    lost = {(f["vendor"], jk, st_) for f in findings.values() if f["sev"] == "fail" and f["kind"] in ("tag-lost", "call-lost") for jk, ss in f["where"].items() for st_ in ss}
    for k, f in list(findings.items()):
        if f.get("load"):
            f["where"] = {jk: [x for x in ss if (f["vendor"], jk, x) not in lost] for jk, ss in f["where"].items()}
            f["where"] = {jk: ss for jk, ss in f["where"].items() if ss}
            if not f["where"]:
                del findings[k]
    F = sorted(findings.values(), key=lambda f: (SEV[f["sev"]], _kind_order(f["kind"]), f["vendor"], f["title"]))
    for i, f in enumerate(F):
        f["id"] = i
        f["steps"] = sum(len(v) for v in f["where"].values())
    summary = {s: sum(1 for f in F if f["sev"] == s) for s in ("fail", "review", "fixed")}
    summary["rows"] = counts
    return {"site": site, "summary": summary, "findings": F, "journeys": journeys, "notes": notes,
            "pairs": _pair_table(FL, FP, pairs), "vpairs": {a: b for a, b in vpairs.items() if a != b}, "container": _container_diff(live, preview, FL, FP, pairs),
            "checks": {"live": _check_info(live), "preview": _check_info(preview)},
            "stream": bool(live.get("stream") and preview.get("stream"))}


def _kind_order(k):
    order = ["tag-lost", "tag-failed", "call-lost", "value", "consent", "variable", "error", "tag-new", "call-new", "tag-changed", "journey"]
    return order.index(k) if k in order else 20


def _page(u):
    return re.sub(r"^https?://", "", str(u or "")).split("?")[0].rstrip("/")


def _side(s):
    return {"status": s["status"], "error": s["error"], "url": s["url"], "shot": s["shot"], "containers": s["containers"], "actions": s["actions"],
            "notes": s.get("notes", ""), "consent": s.get("consent") or {}}


def _event_names(s):
    """The GTM events of a step in order, repeats folded (debug stream runs only)."""
    out = []
    for e in s.get("events") or []:
        n = EVENT_LABEL.get(e.get("name"), e.get("name") or "")
        if n and not e.get("late") and (not out or out[-1][0] != n):
            out.append([n, 1])
        elif n and not e.get("late"):
            out[-1][1] += 1
    return out


def _check_info(c):
    m = c["meta"]
    g = (c.get("gtm") or {}).get(c.get("main")) or {}
    return {"started": m.get("started", ""), "containers": m.get("gtm_containers_loaded") or [], "product": m.get("product_url", ""),
            "tag_assistant": m.get("tag_assistant", ""), "stream": bool(c.get("stream")), "container": c.get("main", ""),
            "version": g.get("version", ""), "env": g.get("env", ""), "tags": sum(1 for n in c.get("tagdefs") or {} if not n.startswith("_implicit_")), "noise_test": bool(m.get("noise_test"))}


def _tag_side(check, step, t, vp=None):
    """What the report shows for one tag in one check at one step."""
    if not t:
        return None
    d = (check.get("tagdefs") or {}).get(t["name"]) or {}
    fire = t["fires"][0] if t["fires"] else {}
    tv = trigger_view(check, t["name"], step)
    return {"name": t["name"], "n": t["n"], "failed": t["failed"], "events": t["events"], "type": t.get("fn") or d.get("fn", ""),
            "id": t.get("id") if t.get("id") is not None else d.get("id"),
            "triggers": (tv or {}).get("fired_by") or [], "firing": (tv or {}).get("firing") or [], "blocking": (tv or {}).get("blocking") or [],
            "params": fire.get("res") or {}, "vars": fire.get("vars") or {}, "consent": fire.get("consent") or {},
            "setup": d.get("setup") or [], "once": d.get("once", "")}


def _vendors(c):
    ls, ps, jk, find = c["ls"], c["ps"], c["jk"], c["find"]
    live, preview, FL, FP, pairs, back = c["live"], c["preview"], c["FL"], c["FP"], c["pairs"], c["back"]
    vend = {}

    def V_(name):
        return vend.setdefault(name, {"vendor": name, "tags": [], "calls": [], "sev": "same"})

    callsL, callsP = _by_vendor(ls["calls"]), _by_vendor(ps["calls"])
    call_rows = {}
    for v in sorted(set(callsL) | set(callsP)):
        if v.startswith("Unrecognised") or v in V.NON_GTM or v in V.NOT_COMPARED:
            continue
        call_rows[v] = _calls(c, v, callsL.get(v, {}), callsP.get(v, {}))
        V_(v)["calls"] = call_rows[v]

    def calls_intact(v):
        rows = call_rows.get(v) or []
        return bool(rows) and any(r["live"] and r["preview"] for r in rows) and not any(r["sev"] == "fail" for r in rows)

    seenP = set()
    for name, t in ls["tags"].items():
        f = FL[name]
        v = f["vendor"]
        pr = pairs.get(name)
        pn = pr["preview"] if pr else None
        pt = ps["tags"].get(pn) if pn else None
        if pt:
            seenP.add(pn)
        row = {"vendor": v, "live": _tag_side(live, ls, t), "preview": _tag_side(preview, ps, pt), "how": pr["how"] if pr else "", "score": pr["score"] if pr else 0,
               "notes": [], "diffs": [], "sev": "same", "st": "same"}
        label = name if not pn or pn == name else f"{name} → {pn}"
        if not c["comparable"]:
            row["st"] = "not compared"
        elif pt:
            row["st"] = "same" if pn == name else "renamed"
            if pt["failed"] and not t["failed"]:
                row["sev"], row["st"] = "fail", "failed"
                row["notes"].append("The tag started but failed in Preview")
                find("fail", "tag-failed", v, label, f"{pn} fails in Preview", jk, ls["name"], detail="It fired and succeeded on Live; in Preview it starts and then reports a failure.")
            elif t["failed"] and not pt["failed"]:
                row["sev"], row["st"] = "fixed", "fixed"
                find("fixed", "tag-failed", v, label, f"{pn} no longer fails", jk, ls["name"], detail=f"{name} failed on Live; its counterpart succeeds in Preview.")
            ea, eb = set(t["events"]), set(pt["events"])
            if ea != eb and ea and eb and not (f["timed"] or FP[pn]["timed"]):
                row["notes"].append(f"Fires on {', '.join(pt['events'])} in Preview (on Live: {', '.join(t['events'])})")
                if row["sev"] == "same":
                    row["sev"], row["st"] = "review", "trigger changed"
                find("review", "tag-changed", v, label + "|events", f"{label} fires on a different event", jk, ls["name"],
                     detail=f"Live: {', '.join(t['events'])}. Preview: {', '.join(pt['events'])}.")
            elif t["n"] != pt["n"] and not (f["timed"] or FP[pn]["timed"]):
                row["notes"].append(f"Fired ×{pt['n']} in Preview, ×{t['n']} on Live")
                if row["sev"] == "same":
                    row["sev"], row["st"] = "review", "count changed"
                find("review", "tag-changed", v, label + "|count", f"{label} fires a different number of times", jk, ls["name"], detail=f"Live ×{t['n']}, Preview ×{pt['n']}.")
            if row["live"]["params"] and row["preview"]["params"] and FL[name]["fn"] == FP[pn]["fn"]:
                row["diffs"] = diff_settings([f["res"] for f in t["fires"]], [f["res"] for f in pt["fires"]])
                for d in row["diffs"]:
                    if d["sev"] in ("fail", "review", "fixed"):
                        if SEV[d["sev"]] < SEV[row["sev"]]:
                            row["sev"] = d["sev"]
                            row["st"] = {"fail": "value broke", "review": "value changed", "fixed": "fixed"}[d["sev"]]
                        find(d["sev"], "value", v, label + "|" + d["k"], f"{pn}: {d['text']}", jk, ls["name"], live=d["live"], preview=d["preview"],
                             detail="Read from the tag's settings as the container resolved them when it fired.")
            row["vars"] = diff_vars(t["fires"], pt["fires"], c["vpairs"]) if c["comparable"] else []
            for d in row["vars"]:
                r = c["varrows"].setdefault(d["name"], dict(d, tags=[]))
                r["tags"].append(pn)
                if d["sev"] == "fail":
                    row["sev"], row["st"] = "fail", "variable broke"
                    f = find("fail", "variable", v, d["name"], f"Variable {d['name']} lost its value", jk, ls["name"], live=d["live"], preview=d["preview"] or "(empty)", tags=[],
                             detail="Its value at the moment the tag fired, as the container resolved it: it had one on Live and has none in Preview.")
                    if pn not in f["tags"]:
                        f["tags"].append(pn)
        else:
            elsewhere = [s["name"] for s in c["PS"] if pn and pn in s["tags"]]
            why = why_not(preview, pn, ps) if pn else ""
            row["st"] = "lost"
            if pn:
                row["miss"] = dict(trigger_view(preview, pn, ps) or {}, side="Preview", name=pn)
            row["notes"].append((f"{pn} didn't fire at this step in Preview" if pn else "Nothing in Preview was matched to this tag")
                                + (f"; it does fire at: {', '.join(elsewhere)}" if elsewhere else ""))
            if why:
                row["notes"].append(why)
                row["why"] = why
            moved = _moved(c, lambda st_, side: (st_["tags"].get(pn if side == "p" else name) or {}).get("n", 0), "lost") if pn else ""
            if name in c["gone"]:
                diff = _listener_diff(live, preview, name, pn)
                row["sev"] = "fail"
                row["notes"].append(f"It fired at {len(f['profile'])} steps on Live; in Preview " + (f"{pn} never fires" if pn else "nothing replaces it"))
                if diff:
                    row["notes"].append(diff)
                    row["why"] = diff
                find("fail", "tag-lost", v, label, f"{name} fired on Live; " + (f"{pn} never fires in Preview" if pn else "nothing replaces it in Preview"), jk, ls["name"], why=diff or why,
                     detail=f"It fires on {', '.join(sorted(f['events']))}, which depends on what's on screen, so one missed step wouldn't count. "
                            f"But Live fired it at {len(f['profile'])} steps across the journeys and Preview at none.")
            elif f["timed"] or v in V.HEARTBEAT:
                row["sev"] = "info"
                row["notes"].append("Its trigger depends on timing or on what was on screen, so this isn't counted")
            elif t["failed"]:
                row["sev"] = "info"
                row["notes"].append("It failed on Live too")
            elif moved:
                row["sev"], row["st"] = "info", "moved"
                row["notes"].append(f"Preview fired it {moved} instead: it started just before or after the step changed, so this isn't counted")
            elif calls_intact(v):
                row["sev"] = "review"
                find("review", "tag-lost", v, label, f"{name} no longer fires, but {v} still gets the same calls", jk, ls["name"], why=why,
                     detail=(f"Matched to {pn} in Preview, which didn't fire here. " if pn else "No Preview tag was matched to it. ")
                     + f"{v}'s calls at these steps are unchanged, so another tag probably does its job now. Confirm that's meant.")
            else:
                row["sev"] = "fail"
                find("fail", "tag-lost", v, label, f"{name} fired on Live; " + (f"{pn} doesn't fire in Preview" if pn else "nothing replaces it in Preview"), jk, ls["name"], why=why,
                     detail=(f"Matched to {pn} ({_how(pr)})." if pn else f"No {v} tag in Preview does the same job at this step.")
                     + (f" In Preview it fires at: {', '.join(elsewhere)}." if elsewhere else ""))
        V_(v)["tags"].append(row)
    for name, t in ps["tags"].items():
        if name in seenP:
            continue
        f = FP[name]
        v = f["vendor"]
        ln = back.get(name)
        row = {"vendor": v, "live": None, "preview": _tag_side(preview, ps, t), "how": pairs[ln]["how"] if ln else "", "score": pairs[ln]["score"] if ln else 0,
               "notes": [], "diffs": [], "sev": "info", "st": "new"}
        label = name if not ln or ln == name else f"{ln} → {name}"
        elsewhere = [s["name"] for s in c["LS"] if ln and ln in s["tags"]]
        why = why_not(live, ln, ls) if ln else ""
        if ln:
            row["miss"] = dict(trigger_view(live, ln, ls) or {}, side="Live", name=ln)
        row["notes"].append((f"{ln} didn't fire at this step on Live" if ln else "No Live tag was matched to this one: it's new in Preview")
                            + (f"; on Live it fires at: {', '.join(elsewhere)}" if elsewhere else ""))
        if why:
            row["notes"].append("On Live: " + why)
        moved = _moved(c, lambda st_, side: (st_["tags"].get(name if side == "p" else ln) or {}).get("n", 0), "new") if ln else ""
        if not c["comparable"]:
            row["st"] = "not compared"
        elif f["timed"] or v in V.HEARTBEAT:
            row["notes"].append("Its trigger depends on timing or on what was on screen, so this isn't counted")
        elif moved:
            row["st"] = "moved"
            row["notes"].append(f"Live fired it {moved} instead: it started just before or after the step changed, so this isn't counted")
        elif c["strict"] and v not in V.NECESSARY and v != "Other":
            # consent mode lets Google tags start without consent: they're judged by the calls they send
            sends = [r for r in (call_rows.get(v) or []) if r["preview"] and not r["live"]]
            if v in V.GOOGLE and not any(r["sev"] == "fail" for r in sends):
                row["sev"] = "review"
                find("review", "tag-new", v, label, f"{name} fires {c['when']} in Preview only", jk, ls["name"],
                     detail=f"{v} tags may start without consent under consent mode. No new {v} call with consent granted was sent here, but confirm the tag is meant to fire.")
            else:
                row["sev"], row["st"] = "fail", "consent"
                find("fail", "consent", v, label, f"{name} fires {c['when']} in Preview only", jk, ls["name"],
                     detail=(f"On Live {ln} doesn't fire here. " if ln else "Nothing on Live matches it. ") + f"A {v} tag that fires {c['when']} needs a decision before publishing.")
        elif t["failed"]:
            row["sev"], row["st"] = "fail", "failed"
            find("fail", "tag-failed", v, label, f"{name} is new and fails in Preview", jk, ls["name"], detail="")
        else:
            row["sev"] = "review"
            find("review", "tag-new", v, label, f"{name} fires here in Preview; {ln} doesn't on Live" if ln else f"{name} is new: it fires in Preview only", jk, ls["name"],
                 detail=(f"Matched to {ln} ({_how(pairs[ln])}), which doesn't fire at this step on Live." + (f" On Live it fires at: {', '.join(elsewhere)}." if elsewhere else "")
                         if ln else "No Live tag does this. If it's meant to be new, nothing to do."))
        V_(v)["tags"].append(row)
    out = []
    for v in vend.values():
        rows = v["tags"] + v["calls"]
        v["sev"] = min((r["sev"] for r in rows), key=lambda s: SEV.get(s, 9)) if rows else "same"
        v["tags"].sort(key=lambda r: (SEV.get(r["sev"], 9), (r["live"] or r["preview"])["name"]))
        out.append(v)
    return sorted(out, key=lambda v: (SEV.get(v["sev"], 9), v["vendor"] == "Other", v["vendor"]))


def _listener_diff(live, preview, name, pn):
    """What changed in the settings of an on-screen trigger (selector, how much must be visible, …)
    between a Live tag and its Preview counterpart, as one sentence."""
    def settings(check, tag):
        out = {}
        for t in check.get("triggers") or []:
            if tag in (t.get("fire") or []):
                for n, d in (check.get("tagdefs") or {}).items():
                    if n.startswith("_implicit_") and n.endswith(") " + t["name"]):
                        out.update({k: str(x) for k, x in (d.get("def") or {}).items() if k != "uniqueTriggerId"})
        return out
    a, b = settings(live, name), settings(preview, pn) if pn else {}
    d = [f"{k}: {a.get(k, 'not set')} → {b.get(k, 'not set')}" for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
    return ("Its trigger's settings differ. " + "; ".join(d[:4])) if a and b and d else ""


def _how(pr):
    return {"name": "same name", "id": "same GTM tag ID", "you": "paired by you", "match": f"same vendor and behaviour, {pr['score']}% alike"}[pr["how"]]


def _by_vendor(calls):
    out = {}
    for c in calls:
        out.setdefault(c["vendor"], {})[(c["kind"], c["event"], c["account"])] = c
    return out


def _calls(c, v, A, B):
    """Rows for one vendor's calls at a step: per event and account, Live against Preview."""
    jk, find, step = c["jk"], c["find"], c["ls"]["name"]
    rows = []
    # an event sent to another account in Preview pairs with the Live one when there's exactly one of each
    keys = sorted(set(A) | set(B), key=lambda k: (k[0] != "event", k[1], k[2]))
    for k in keys:
        kind, ev, acc = k
        a, b = A.get(k), B.get(k)
        name = ev or ("library / sync" if kind == "load" else "calls")
        row = {"event": name, "kind": kind, "account": acc, "live": a["n"] if a else 0, "preview": b["n"] if b else 0, "diffs": [], "notes": [], "sev": "same", "st": "same"}
        if kind == "event":
            keep = GA4_KEYS if v == "GA4" else CALL_KEYS
            row["lp"] = {q: str(x)[:300] for q, x in (a["all"][0] if a else {}).items() if keep.match(q)}
            row["pp"] = {q: str(x)[:300] for q, x in (b["all"][0] if b else {}).items() if keep.match(q)}
        rows.append(row)
        if not c["comparable"]:
            row["st"] = "not compared"
            continue
        if kind == "event" and ev and V.BEHAVIOUR.match(ev):
            row["sev"], row["st"] = "info", "not compared"
            row["notes"].append("Interaction event (scroll, engagement): depends on timing")
            continue
        if kind == "event" and ev and CONTENT.search(ev):
            row["sev"], row["st"] = "info", "not compared"
            row["notes"].append("Promotion event: which promotions a page shows differs from visit to visit")
            continue
        n_of = lambda st_, side: sum(x["n"] for x in st_["calls"] if x["vendor"] == v and (x["kind"], x["event"], x["account"]) == k)
        te = c["timed_ev"].get(ev) if kind == "event" and bool(a) != bool(b) else None
        if te:   # sent by a tag on an on-screen trigger: judged on the tag, not per step
            row["st"] = "lost" if a else "new"
            row["sev"] = "fail" if a and te["lost"] else "info"
            row["notes"].append(f"Sent by {te['tag']}, which never fires in Preview: see the tag" if row["sev"] == "fail"
                                else f"Sent by a tag on an on-screen trigger ({te['tag']}): depends on what was on screen, so this isn't counted")
            continue
        cookieless = lambda x: v in V.GOOGLE and x and all(str(p.get("gcs", "")) in ("G100", "") and not re.match(r"^G1(1.|.1)$", str(p.get("gcs", ""))) for p in x["all"])
        title = f"{v} {name}" + (f" ({acc})" if acc else "")
        if a and not b:
            other = [x for x in B if x[0] == kind and x[1] == ev and x not in A]
            if other:
                continue   # the same event to another account: reported from that row
            row["st"] = "lost"
            moved = _moved(c, n_of, "lost")
            if v in V.HEARTBEAT or kind == "load":
                row["sev"] = "info" if v in V.HEARTBEAT else "review"
                if kind == "load" and v not in V.HEARTBEAT:
                    find("review", "call-lost", v, title, f"{v}'s library or sync call isn't requested in Preview", jk, step, load=True,
                         detail="No event is lost by this alone; it usually means the vendor's tag didn't run here.")
            elif moved:
                row["sev"], row["st"] = "info", "moved"
                row["notes"].append(f"Preview sent it {moved} instead: a request that arrives late is counted in the next step")
            else:
                row["sev"] = "fail"
                find("fail", "call-lost", v, title, f"{title} is sent on Live but not in Preview", jk, step, detail=f"Live sent it ×{a['n']} at this step.")
        elif b and not a:
            was = [x for x in A if x[0] == kind and x[1] == ev and x not in B]
            if was:
                row["st"], row["sev"] = "account changed", "review"
                row["notes"].append(f"Live sent this to {was[0][2] or 'no account'}")
                find("review", "value", v, title + "|account", f"{v} {name} goes to a different account: {was[0][2]} → {acc}", jk, step, detail="")
                continue
            row["st"] = "new"
            moved = _moved(c, n_of, "new") if kind == "event" else ""
            if v in V.HEARTBEAT:
                row["sev"] = "info"
            elif moved:
                row["sev"], row["st"] = "info", "moved"
                row["notes"].append(f"Live sent it {moved} instead: a request that arrives late is counted in the next step")
            elif c["strict"] and v not in V.NECESSARY and not cookieless(b) and kind == "event":
                row["sev"], row["st"] = "fail", "consent"
                find("fail", "consent", v, title, f"{title} is sent {c['when']} in Preview only", jk, step,
                     detail="Live sends nothing like it here." + (" The call says consent was granted (gcs " + str(b["all"][0].get("gcs")) + ")." if v in V.GOOGLE else ""))
            else:
                row["sev"] = "review" if kind == "event" else "info"
                if kind == "event":
                    find("review", "call-new", v, title, f"{title} is sent in Preview only", jk, step,
                         detail="Live doesn't send it at this step." + (" It's a cookieless consent-mode ping (gcs G100)." if c["strict"] and cookieless(b) else ""))
        else:
            if kind != "event":
                continue
            if b["bad"] and not a["bad"]:
                row["sev"], row["st"] = "fail", "request failed"
                find("fail", "call-lost", v, title + "|status", f"{title} gets an error response in Preview", jk, step, detail="The request was sent but failed or returned an error; on Live it succeeded.")
            if a["n"] != b["n"] and v not in V.HEARTBEAT:
                row["notes"].append(f"Sent ×{b['n']} in Preview, ×{a['n']} on Live")
            if re.search(r"promotion", ev or "", re.I):
                continue   # which promotions a page shows differs between visits
            row["diffs"] = diff_params(v, a["all"], b["all"])
            _value_findings(c, v, name, row)
    if v == "GA4" and c["comparable"]:
        # user properties ride on whichever event is sent first on a page: compared per step
        ua = [p for x in A.values() if x["kind"] == "event" for p in x["all"] if any(GA4_USER.match(q) for q in p)]
        ub = [p for x in B.values() if x["kind"] == "event" for p in x["all"] if any(GA4_USER.match(q) for q in p)]
        if ua and ub:
            row = {"event": "user properties", "kind": "props", "account": "", "live": len(ua), "preview": len(ub), "notes": [], "sev": "same", "st": "same",
                   "diffs": diff_params(v, ua, ub, GA4_USER)}
            _value_findings(c, v, "user properties", row)
            if row["diffs"]:
                rows.append(row)
    return rows


VALUE_TITLE = {"lost": "is no longer sent", "changed": "changed", "broken": "broke", "new": "is new and carries a broken value", "fixed": "was broken on Live and is right in Preview"}


def _value_findings(c, v, name, row):
    """One finding per vendor and parameter, whatever the event: a parameter usually changes on every
    event at once. Each event's values are listed inside it."""
    for d in row["diffs"]:
        if d["sev"] not in ("fail", "review", "fixed"):
            continue
        if SEV[d["sev"]] < SEV[row["sev"]]:
            row["sev"] = d["sev"]
            row["st"] = {"fail": "value broke", "review": "value changed", "fixed": "fixed"}[d["sev"]]
        f = c["find"](d["sev"], "value", v, f"{d['k']}|{d['kind']}", f"{v}: {d['k']} {VALUE_TITLE.get(d['kind'], 'changed')}", c["jk"], c["ls"]["name"], events=[],
                      detail="A parameter of the calls the vendor received.")
        if not any(e[0] == name and e[1] == d["live"] and e[2] == d["preview"] for e in f["events"]):
            f["events"].append([name, d["live"], d["preview"]])


def _err_key(e):
    """A JavaScript error without the parts that differ on every visit (IDs, timestamps, query strings)."""
    return e.get("kind", ""), re.sub(r"\d{3,}|[0-9a-f]{8}-[0-9a-f-]{20,}", "#", re.sub(r"\?[^\s\"')]*", "", e.get("text", "")))[:200]


def _errors(c):
    """JavaScript errors at a step: an uncaught exception or console.error that no step of Live's
    journey shows is new in Preview (a tag's script, or code it calls, now throws)."""
    live_all = {_err_key(e) for s in c["LS"] for e in s["errors"]}
    A = {_err_key(e): e for e in c["ls"]["errors"]}
    B = {_err_key(e): e for e in c["ps"]["errors"]}
    rows = []
    for k in list(B) + [k for k in A if k not in B]:
        a, b = A.get(k), B.get(k)
        e = b or a
        new = bool(b) and k not in live_all
        rows.append({"kind": e["kind"], "text": e["text"], "src": e.get("src", ""), "live": a["count"] if a else 0, "preview": b["count"] if b else 0,
                     "sev": "review" if new and c["comparable"] else "same" if a and b else "info"})
        if new and c["comparable"]:
            c["find"]("review", "error", "", "|".join(k), f"New JavaScript error in Preview: {e['text'][:140]}", c["jk"], c["ls"]["name"],
                      detail=("An uncaught exception" if e["kind"] == "uncaught" else "A console.error") + " that no step of the Live journey shows."
                      + (f" Raised in {e['src']}." if e.get("src") else "") + " If a tag you changed runs there, open the trace or the page's console to see it.")
    return sorted(rows, key=lambda r: (SEV.get(r["sev"], 9), r["text"]))


def _pair_table(FL, FP, pairs):
    rows = []
    back = {p["preview"] for p in pairs.values()}
    for a, f in FL.items():
        p = pairs.get(a)
        rows.append({"live": a, "preview": p["preview"] if p else "", "how": p["how"] if p else "", "score": p["score"] if p else 0, "vendor": f["vendor"],
                     "fired": bool(f["profile"]) or bool(p and FP[p["preview"]]["profile"])})
    for b, f in FP.items():
        if b not in back:
            rows.append({"live": "", "preview": b, "how": "", "score": 0, "vendor": f["vendor"], "fired": bool(f["profile"])})
    return sorted(rows, key=lambda r: (r["vendor"], r["live"] or "~" + r["preview"]))


def _container_diff(live, preview, FL, FP, pairs):
    """What the two container versions hold, from their own lists (debug stream runs only)."""
    if not live.get("tagdefs") or not preview.get("tagdefs"):
        return None
    back = {p["preview"] for p in pairs.values()}
    removed = sorted(a for a in live["tagdefs"] if a in FL and a not in pairs)
    added = sorted(b for b in preview["tagdefs"] if b in FP and b not in back)
    renamed = sorted((a, p["preview"]) for a, p in pairs.items() if p["preview"] != a)
    tl, tp = {t["name"] for t in live.get("triggers") or []}, {t["name"] for t in preview.get("triggers") or []}
    vl, vp = set(live.get("vardefs") or {}), set(preview.get("vardefs") or {})
    return {"tags": {"live": len(FL), "preview": len(FP), "removed": removed, "added": added, "renamed": [list(x) for x in renamed]},
            "triggers": {"live": len(tl), "preview": len(tp)}, "variables": {"live": len(vl), "preview": len(vp)}}


# ---------------------------------------------------------------- files

def read_check(folder, noise=()):
    """load_check from a check's folder (runs/<release>/<site>/<live|preview>), or None."""
    folder = Path(folder)
    f = folder / "results.json"
    if not f.exists():
        return None
    rq = folder / "requests.json"
    return load_check(json.loads(f.read_text(encoding="utf-8")), json.loads(rq.read_text(encoding="utf-8")) if rq.exists() else None, noise)
