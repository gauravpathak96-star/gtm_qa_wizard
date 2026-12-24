"""Runs one check (live or preview) for every brand in a release.

Each journey runs in a brand-new browser context, so every journey starts as a fresh visitor
with no cookies and no consent choice. The steps are the same in every check:

  Before consent  open the homepage, leave the cookie banner alone
  Home            click Accept all (opt-in) or Reject all (opt-out)
  Category ...    then the site recipe's steps: category, product tile, add to basket,
                  basket, checkout
  Purchase        only when the release says purchase = "yes": the run waits while the tester
                  places the order in the browser window, then records the confirmation page

Every request the page sends is recorded per step, including events inside request bodies
(batched GA4, Meta's form data, TikTok's JSON). capture/qa-capture.js groups them exactly as the
Chrome runs of the old tester did, and adds dataLayer events, consent state, cookies and
containers. For the preview check, the GTM Share link's gtm_auth and gtm_preview are added to the
container's gtm.js request, so the browser loads the workspace instead of the live version.
"""
import json
import re
import select
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlparse, urlunparse

from . import __version__, release

QA_JS = (Path(__file__).parent / "capture" / "qa-capture.js").read_text(encoding="utf-8")
DS_JS = (Path(__file__).parent / "capture" / "debug-stream.js").read_text(encoding="utf-8")
CAPTURE_VERSION = "capture-standard-v4"
WAIT_S = 8
# Requests kept in requests.json, the raw log the report classifies. Left out: the site's own pages,
# styles, fonts, images and media, which are never tracking calls. Scripts from other hosts are kept,
# because some vendors send their events as script requests (Criteo) and a library load shows a tag ran.
OWN_STATIC = {"document", "stylesheet", "font", "media", "image", "script", "manifest", "texttrack", "other"}
NEVER = {"stylesheet", "font", "media", "manifest", "texttrack"}
REDACT = [(re.compile(r"[\w.+-]+(?:@|%40)[\w-]+(?:\.[\w-]+)+"), "[email]"),
          (re.compile(r"((?:^|[?&;])(?:em|email|e_mail|ph|phone|external_id|ud\[[^\]=]*\])=)[^&;]*", re.I), r"\1[redacted]")]
CAPTCHA = ("iframe[src*='recaptcha'][src*='bframe']", "iframe[src*='hcaptcha.com'][src*='challenge']",
           "iframe[src*='challenges.cloudflare.com']", "iframe[src*='geo.captcha-delivery.com']")
# request types that are never tracking calls
IGNORED_TYPES = {"document", "stylesheet", "script", "font", "media", "manifest", "texttrack", "eventsource", "websocket", "other"}
ONETRUST_ACCEPT = ["#onetrust-accept-btn-handler"]
ONETRUST_REJECT = ["#onetrust-reject-all-handler"]
ONETRUST_SETTINGS = ["#onetrust-pc-btn-handler"]
# sign-up pop-ups that can cover a tile or button (Listrak's newsletter offer on THG sites); a recipe
# can add its own with "popup_close"
POPUP_CLOSE = ["listrak-popup[open] [aria-label*='close' i]", "listrak-popup[open] >> text=/^\\s*no,? thanks\\s*$/i",
               "#ltkpopup-container .simpleltkmodal-close", "#ltkpopup-container button.ltkpopup-close",
               ".simpleltkmodal-close", "[class*=ltkpopup] [class*=close]",
               "button:text-matches('^\\s*no,? thanks\\s*$', 'i')", "a:text-matches('^\\s*no,? thanks\\s*$', 'i')",
               "[role=dialog][aria-modal=true] button[aria-label*='close' i]", "[role=dialog] [aria-label*='close' i]"]
ONETRUST_PC_REJECT = [".ot-pc-refuse-all-handler", "#onetrust-pc-sdk button:has-text('Reject All')"]
STD_NAMES = {"home": "Home", "category": "Category", "product": "Product", "add_to_basket": "Add to basket",
             "add_to_cart": "Add to basket", "basket": "Basket", "cart": "Basket", "checkout": "Checkout",
             "begin_checkout": "Checkout"}
VIA_OF_ACTION = {"goto": "direct", "click": "click", "click_random": "click"}
# Product tiles with their price, cheapest first. A tile is the nearest ancestor of the link that holds a
# price element; the price is the lowest amount in it (a sale price is below the RRP). Amounts that
# follow "worth", "save" or "off" aren't prices, and product names ("Worth £665") sit outside the
# price element. A recipe can name its price element with "price_selector".
CHEAPEST_JS = r"""([sel, priceSel]) => {
  const PRICE = priceSel || '[class*=price i], [data-price], [itemprop=price]';
  const out = [];
  [...document.querySelectorAll(sel)].slice(0, 80).forEach((a, i) => {
    if (!a.getClientRects().length) return;
    let t = a, els = [];
    for (let k = 0; k < 8 && t; k++, t = t.parentElement) {
      els = [...t.querySelectorAll(PRICE)].filter(e => !e.querySelector(PRICE));
      if (els.length) break;
    }
    const amounts = [];
    els.forEach(e => {
      const txt = (e.getAttribute('content') || e.getAttribute('data-price') || '') + ' ' + e.innerText;
      for (const m of txt.matchAll(/[£$€]\s?(\d[\d,]*(?:\.\d{1,2})?)/g)) {
        const before = txt.slice(Math.max(0, m.index - 16), m.index), after = txt.slice(m.index + m[0].length, m.index + m[0].length + 6);
        if (/(worth|save|saving|up to)\W*$/i.test(before) || /^\s*off\b/i.test(after)) continue;
        amounts.push(parseFloat(m[1].replace(/,/g, '')));
      }
    });
    const v = amounts.filter(x => x > 0);
    if (v.length) out.push({i, href: a.href, price: Math.min(...v)});
  });
  const seen = new Set();
  return out.sort((x, y) => x.price - y.price).filter(x => !seen.has(x.href) && seen.add(x.href));
}"""
# The value GTM holds for every top-level dataLayer key at the end of a step (what a Data Layer
# Variable would read), so value breaks can name the variable. Objects are written the way Tag
# Assistant shows them (item_id: "123"), which the report's item comparison reads.
DL_VALUES_JS = """() => {
  const g = window.google_tag_manager || {};
  const id = Object.keys(g).find(k => /^GTM-/.test(k) && g[k] && g[k].dataLayer);
  if (!id) return {};
  const keys = new Set(), src = {};
  // src: the last dataLayer push that set each key (its event name, or none), and how many pushes set it
  (window.dataLayer || []).forEach((e, i) => {
    if (!e || typeof e !== 'object' || Array.isArray(e) || '0' in e) return;
    Object.keys(e).forEach(k => { const t = k.split('.')[0]; if (/^(gtm|event|eventCallback|eventTimeout)$/.test(t)) return;
      keys.add(t); src[t] = {event: typeof e.event === 'string' ? e.event : '', push: i + 1, pushes: ((src[t] || {}).pushes || 0) + 1}; });
  });
  const out = {};
  keys.forEach(k => {
    try {
      const v = g[id].dataLayer.get(k);
      if (v === undefined || typeof v === 'function') return;
      let s = typeof v === 'object' ? JSON.stringify(v).replace(/"([A-Za-z_][\\w]*)":/g, '$1:') : String(v);
      out[k] = s.length > 2000 ? s.slice(0, 2000) : s;
    } catch (e) {}
  });
  return {values: out, sources: Object.fromEntries(Object.keys(out).map(k => [k, src[k]]))};
}"""


# Tag Assistant: the tags fired on the newest page, as its Tags tab lists them
TA_READ = """() => [...document.querySelectorAll('.tags-tab__fired-tags .tags-tab__tag')].map(t => ({
  name: ((t.querySelector('.wd-fired-tag-name') || {}).innerText || '').trim(),
  label: ((t.querySelector('.wd-summary-label') || {}).innerText || '').trim()}))"""


class TagAssistant:
    """Tag Assistant in a tab of the same browser context, connected through a GTM Share preview link.
    It opens the site in a new tab in debug mode; the journey then runs in that tab. After each step
    the newest page's Tags tab is read: a page step gets that page's tags, an in-page step (the
    consent click, add to basket, the checkout click) gets only the tags it added. Each new event in
    the page's message list (cheq_response, Window Loaded, ...) is then selected in turn, to record
    which event each tag fired on."""

    def __init__(self, ctx, link):
        self.ctx, self.link = ctx, link
        self.tab = ctx.new_page()
        self.last_groups, self.last, self.seen_msgs = 0, {}, set()

    def connect(self):
        self.tab.goto(self.link, wait_until="domcontentloaded", timeout=45000)
        btn = self.tab.locator("button.wd-start-debugging-button")
        btn.wait_for(timeout=20000)
        with self.ctx.expect_page(timeout=30000) as pi:
            btn.click()
        site = pi.value
        site.wait_for_load_state("domcontentloaded", timeout=45000)
        return site

    def dismiss(self):
        try:
            self.tab.get_by_role("button", name="Continue").click(timeout=1500)
        except Exception:
            pass

    def drain(self):
        """What the container reported since the last call (capture/debug-stream.js), or None when
        the stream isn't there."""
        try:
            return self.tab.evaluate("() => window.__qaDS ? window.__qaDS.drain() : null")
        except Exception:
            return None

    def read(self):
        """Tags fired at this step: [{name, status, count}]."""
        self.dismiss()
        groups = self.tab.locator(".message-list__group .message-list__row--group")
        n = groups.count()
        if not n:
            return []
        groups.first.click(timeout=5000)
        self.tab.wait_for_timeout(1200)
        now = {}
        for t in self.tab.evaluate(TA_READ):
            m = re.search(r"(Fired|Failed)\s+(\d+)\s+time", t["label"])
            if t["name"] and m:
                k = (t["name"], "failed" if m.group(1) == "Failed" else "fired")
                now[k] = now.get(k, 0) + int(m.group(2))
        same_page = n == self.last_groups
        events = self.read_events(same_page)
        out = []
        for (name, status), c in now.items():
            c = c - (self.last.get((name, status), 0) if same_page else 0)
            if c > 0:
                out.append({"name": name, "status": status, "count": c, "events": events.get(name, [])})
        self.last_groups, self.last = n, now
        return out

    def read_events(self, same_page):
        """{tag name: [events it fired on]} for the newest page's events not read before."""
        if not same_page:
            self.seen_msgs = set()
        rows = self.tab.locator(".message-list__group").first.locator(".message-list__row--indented")
        out = {}
        try:
            labels = [x.strip() for x in rows.all_inner_texts()]
        except Exception:
            return out
        for i, lab in enumerate(labels):
            if not lab or lab in self.seen_msgs:
                continue
            try:
                rows.nth(i).click(timeout=3000)
                self.tab.wait_for_timeout(300)
                tags = self.tab.evaluate(TA_READ)
            except Exception:
                continue
            self.seen_msgs.add(lab)
            ev = re.sub(r"^\d+\s+", "", " ".join(lab.split()))
            for t in tags:
                if t["name"] and ev not in out.setdefault(t["name"], []):
                    out[t["name"]].append(ev)
        return {k: v[::-1] for k, v in out.items()}   # the list is newest first: oldest event first


HIDE_TA_BADGE = """(() => { if (window.top !== window) return;
  // the badge sets its own inline styles, so it's hidden from a timer rather than a style sheet
  const hide = () => document.querySelectorAll('iframe.__TAG_ASSISTANT_BADGE, .__TAG_ASSISTANT_BADGE').forEach(e => {
    e.style.setProperty('display', 'none', 'important'); e.style.setProperty('pointer-events', 'none', 'important'); });
  setInterval(hide, 300); document.addEventListener('DOMContentLoaded', hide); })()"""


def with_site_url(link, site):
    """Tag Assistant opens the site only when its link says which one (url=...). A Share link of a
    published version often has none, which leaves the Connect button disabled: add the homepage."""
    if re.search(r"[#?&]url=", link) or "#" not in link:
        return link
    head, frag = link.split("#", 1)
    return head + "#/?url=" + quote(site.rstrip("/") + "/", safe="") + "&" + re.sub(r"^/?\??", "", frag)


def parse_preview(link):
    """Container ID, gtm_auth and gtm_preview from a GTM Share preview link."""
    txt = link
    for _ in range(3):
        txt = unquote(txt)
    cid = re.search(r"(GTM-[A-Z0-9]+)", txt)
    auth = re.search(r"gtm_auth=([^&#\s\"']+)", txt)
    prev = re.search(r"gtm_preview=([^&#\s\"']+)", txt)
    if not (auth and prev):
        raise ValueError("A preview link has no gtm_auth / gtm_preview. Copy it from Tag Assistant › ⋮ › Share.")
    return {"container": cid.group(1) if cid else None, "gtm_auth": auth.group(1), "gtm_preview": prev.group(1)}


def redact(text, limit):
    """Email addresses and phone / user-data parameters removed, then cut to `limit` characters."""
    if not text:
        return text
    for rx, to in REDACT:
        text = rx.sub(to, text)
    return text if len(text) <= limit else text[:limit] + "…"


def stream_tags(events):
    """The tags a step's events started, in the shape the Tag fired columns have always had:
    [{name, status, count, events}]. Tag Assistant's own names for GTM's built-in events are used."""
    out = {}
    for ev in events:
        for t in ev.get("tags") or []:
            if t["name"].startswith("_implicit_"):   # GTM's own listeners for visibility, timer and group triggers
                continue
            k = (t["name"], "failed" if t.get("status") == "failed" else "fired")
            e = out.setdefault(k, {"name": t["name"], "status": k[1], "count": 0, "events": []})
            e["count"] += 1
            label = EVENT_LABEL.get(ev.get("name"), ev.get("name") or "")
            if label and label not in e["events"]:
                e["events"].append(label)
    return list(out.values())


EVENT_LABEL = {"gtm.init_consent": "Consent Initialization", "gtm.init": "Initialization", "gtm.js": "Container Loaded",
               "gtm.dom": "DOM Ready", "gtm.load": "Window Loaded", "gtm.historyChange": "History Change",
               "gtm.historyChange-v2": "History Change", "gtm.click": "Click", "gtm.linkClick": "Link Click",
               "gtm.formSubmit": "Form Submit", "gtm.scrollDepth": "Scroll Depth", "gtm.timer": "Timer",
               "gtm.elementVisibility": "Element Visibility", "gtm.triggerGroup": "Trigger Group", "gtm.video": "YouTube Video",
               "gtm.pageError": "JavaScript Error"}


def split_batch(url, post):
    """One URL per event: GA4 batches events as lines of the POST body, Meta sends multipart form data
    and TikTok a JSON body, while the capture script reads events from URLs."""
    if not post:
        return [url]
    sep = "&" if "?" in url else "?"
    pd = post.strip()
    if "Content-Disposition: form-data" in pd[:400]:
        fields = dict(re.findall(r'name="([^"]+)"\r?\n\r?\n([^\r\n]*)', pd))
        return [url + (sep + urlencode(fields) if fields else "")]
    if pd.startswith("{"):
        try:
            j = json.loads(pd)
            flat = {k: v for k, v in j.items() if isinstance(v, (str, int, float)) and not isinstance(v, bool)}
            return [url + (sep + urlencode(flat) if flat else "")]
        except Exception:
            return [url]
    lines = [l.strip() for l in pd.splitlines() if re.match(r"^[\w.\[\]%-]+=", l.strip())]
    return [url + sep + l for l in lines] if lines else [url]


def journey_steps(recipe):
    """The recipe's steps after Home, grouped into standard steps. An entry with "step" joins that
    step (e.g. a guest e-mail field as part of Checkout). Purchase steps are never run."""
    out = []
    for e in recipe["journey"]:
        key = (e.get("step") or e.get("name") or "").strip()
        name = STD_NAMES.get(key.lower().replace(" ", "_"), key)
        if name == "Home" or e.get("is_purchase") or name.lower() == "purchase":
            continue
        if out and e.get("step") and out[-1]["name"] == name:
            out[-1]["parts"].append(e)
            continue
        out.append({"name": name, "parts": [e]})
    return out


class StepBlocked(Exception):
    """A step that couldn't finish for a reason outside the tool (a CAPTCHA)."""


class Journey:
    """One journey (opt-in or opt-out) in its own fresh browser context."""

    def __init__(self, browser, brand, recipe, check, journey, product_url, log, ta_link="", trace=False, headed=False):
        self.brand, self.recipe, self.check, self.journey, self.log = brand, recipe, check, journey, log
        self.base = brand["url"].rstrip("/")
        self.product_url = product_url
        self.purchase = bool(release.yes_no(brand.get("purchase")))
        self.product_choice = brand.get("product_choice", "cheapest")
        self.guest_email = brand.get("guest_checkout_email", "")
        self.current = "Before consent"
        self.urls = {}
        self.reqs = {}        # step -> the raw requests sent during it (requests.json)
        self.by_req = {}
        self.gtm = {}         # container -> its tags, triggers and variables, as the debug stream reported them
        self.events = {}     # (container, page, GTM event ID) -> that event's records, one per step it reached
        self.stream = False
        self.previews = {}
        self.applied = []
        if check == "preview":
            for l in brand["preview_links"]:
                p = parse_preview(l)
                self.previews[p["container"] or "*"] = p
        ua = recipe.get("user_agent") or ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                                          "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
        self.ctx = browser.new_context(viewport={"width": 1366, "height": 900}, user_agent=ua, locale="en-GB",
                                       ignore_https_errors=True)
        self.errs = {}        # step -> JavaScript errors the site's pages raised during it
        self.ctx.on("console", self.on_console)
        self.ctx.on("weberror", self.on_weberror)
        if self.previews:
            loader = re.compile("|".join(recipe.get("gtm_loader_patterns") or [r"googletagmanager\.com/gtm\.js"]), re.I)
            self.ctx.route(loader, self.route_loader)
        self.ctx.on("request", self.on_request)
        self.ctx.on("response", self.on_response)
        self.ctx.on("requestfailed", self.on_failed)
        self.ctx.add_init_script(QA_JS)
        if ta_link:
            self.ctx.add_init_script(DS_JS)   # only acts in the Tag Assistant tab
        # A trace is always recorded and kept when a step doesn't finish, so a failure can be replayed.
        # --trace keeps every journey's, with page snapshots.
        try:
            self.ctx.tracing.start(screenshots=True, snapshots=bool(trace))
            self.tracing = True
        except Exception:
            self.tracing = False
        self.trace = trace
        self.ta = TagAssistant(self.ctx, ta_link) if ta_link else None
        if self.ta:   # Tag Assistant's "Connected" badge sits over the cookie banner: hide it (it keeps working)
            self.ctx.add_init_script(HIDE_TA_BADGE)
        self.ta_note = ""
        self.headed = headed
        self.page = None if self.ta else self.ctx.new_page()

    def js_error(self, kind, text, url, line, page_url):
        if "tagassistant.google.com" in (page_url or "") or not text:
            return
        src = re.sub(r"[?#].*$", "", url or "")
        self.errs.setdefault(self.current, []).append({"kind": kind, "text": redact(str(text), 400), "src": src + (f":{line}" if src and line else "")})

    def on_console(self, msg):
        """console.error from the site's own pages. Failed requests are left out: requests.json has them."""
        try:
            if msg.type != "error" or msg.text.startswith("Failed to load resource"):
                return
            loc = msg.location or {}
            self.js_error("console.error", msg.text, loc.get("url"), loc.get("lineNumber"), msg.page.url if msg.page else "")
        except Exception:
            pass

    def on_weberror(self, err):
        """An uncaught exception on a page: a script (a tag's, or the site's) threw and nothing caught it."""
        try:
            e = err.error
            stack = getattr(e, "stack", "") or ""
            m = re.search(r"\((https?://[^\s)]+?):(\d+):\d+\)|at (https?://[^\s)]+?):(\d+):\d+", stack)
            self.js_error("uncaught", getattr(e, "message", "") or str(e), m and (m.group(1) or m.group(3)), m and (m.group(2) or m.group(4)),
                          err.page.url if err.page else "")
        except Exception:
            pass

    def on_request(self, req):
        if not req.url.startswith("http"):
            return
        try:   # only the site's own tab, never Tag Assistant's
            if self.page is None or (req.frame and req.frame.page is not self.page):
                return
        except Exception:
            pass
        rtype = req.resource_type
        try:
            post = req.post_data
        except Exception:
            post = None
        if post is None and req.method == "POST":
            # beacons sent while a page unloads sometimes have no text body; read the raw bytes instead
            try:
                post = (req.post_data_buffer or b"").decode("utf-8", "ignore") or None
            except Exception:
                post = None
        own = urlparse(req.url).hostname == urlparse(self.base).hostname
        if rtype not in NEVER and not (own and rtype in OWN_STATIC):
            r = {"u": redact(req.url, 6000), "m": req.method, "t": rtype}
            if post:
                r["b"] = redact(post, 6000)
            self.reqs.setdefault(self.current, []).append(r)
            self.by_req[req] = r
        if rtype not in IGNORED_TYPES:
            self.urls.setdefault(self.current, []).extend(split_batch(req.url, post))

    def on_response(self, resp):
        r = self.by_req.get(resp.request)
        if r is not None:
            r["s"] = resp.status

    def on_failed(self, req):
        r = self.by_req.get(req)
        if r is not None:
            r["f"] = (req.failure or "failed")[:80]

    def captcha(self):
        """True when a CAPTCHA challenge is showing. The tool never solves one."""
        for sel in CAPTCHA:
            try:
                loc = self.page.locator(sel).first
                if loc.is_visible(timeout=200) and (loc.bounding_box() or {}).get("height", 0) > 150:
                    return True
            except Exception:
                pass
        return False

    def read_stream(self, rec):
        """The step's part of the debug stream: its events with the tags, triggers and variable values,
        plus the container's own lists the first time they arrive. Returns False without a stream."""
        d = self.ta.drain() if self.ta else None
        if not d:
            return False
        step = {"events": [], "pushes": [], "consent": [], "hits": [], "pages": []}

        def event(x, name=""):
            """The step's record of a GTM event (its ID and name: a gtag command sent while an event is
            handled reuses the ID). A tag can start steps after its event did: it's then recorded at
            the step it started in, with the event's trigger results."""
            k = (x.get("c"), x.get("pg"), x.get("eid"), name)
            all_ = self.events.setdefault(k, [])
            for e in all_:
                if any(e is s for s in step["events"]):
                    return e
            first = all_[0] if all_ else {}
            e = {"c": k[0], "pg": k[1], "eid": k[2], "name": first.get("name") or name, "consent": first.get("consent") or {},
                 "tags": [], "rules": first.get("rules") if all_ else []}
            if all_:
                e["late"] = True
            all_.append(e)
            step["events"].append(e)
            return e

        for x in d.get("q") or []:
            t = x.pop("t", "")
            if t == "init":
                g = self.gtm.setdefault(x["c"], {"env": x.get("env"), "version": x.get("ver"), "tags": [], "triggers": []})
                if not x.get("same"):
                    g["tags"] = x.get("tags") or []
            elif t == "rules":
                self.gtm.setdefault(x["c"], {"tags": [], "triggers": []})["triggers"] = x.get("defs") or []
            elif t == "ev":
                e = event(x, x.get("name"))
                e["name"], e["consent"] = x.get("name") or e["name"], x.get("consent") or {}
            elif t == "rl":
                e = event(x, x.get("name"))
                e["rules"][:] = x.get("rules") or []
            elif t == "tag":
                e = event(x, x.get("ename"))
                e["tags"].append({k: x[k] for k in ("name", "id", "fn", "status", "res", "refs", "consent") if k in x} | {"vars": {}})
            elif t == "ts":
                for e in reversed(self.events.get((x.get("c"), x.get("pg"), x.get("eid"), x.get("ename"))) or []):
                    tg = next((g for g in reversed(e["tags"]) if g["name"] == x.get("name")), None)
                    if tg:
                        tg["status"] = x.get("status") or tg["status"]
                        break
            elif t == "tv":
                for e in self.events.get((x.get("c"), x.get("pg"), x.get("eid"), x.get("name"))) or []:
                    for tg in e["tags"]:
                        for n in tg.get("refs") or []:
                            if n in (x.get("vars") or {}) and n not in tg["vars"]:
                                tg["vars"][n] = x["vars"][n]
            elif t == "dl":
                step["pushes"].append(x)
            elif t in ("consent", "hit", "page"):
                step[{"consent": "consent", "hit": "hits", "page": "pages"}[t]].append(x)
            elif t == "err":
                self.ta_note = self.ta_note or "The debug stream hit an error: " + str(x.get("m"))[:120]
        for c, v in (d.get("vars") or {}).items():
            g = self.gtm.setdefault(c, {"tags": [], "triggers": []})
            g.setdefault("variables", {}).update({n: {"type": (v.get("types") or {}).get(n, ""), "reads": i} for n, i in (v.get("ids") or {}).items()})
        step["variables"] = {c: v.get("vals") or {} for c, v in (d.get("vars") or {}).items()}
        if step["events"] or self.stream:
            self.stream = True
            rec["gtm"] = step
            rec["tags"] = stream_tags(step["events"])
        return self.stream

    def route_loader(self, route, request):
        q = dict(parse_qsl(urlparse(request.url).query, keep_blank_values=True))
        cid = q.get("id")
        p = self.previews.get(cid) or self.previews.get("*")
        if p and p["container"] in (None, cid):
            q.update({"gtm_auth": p["gtm_auth"], "gtm_preview": p["gtm_preview"], "gtm_cookies_win": "x"})
            if cid not in self.applied:
                self.applied.append(cid)
            return route.continue_(url=urlunparse(urlparse(request.url)._replace(query=urlencode(q))))
        return route.continue_()

    def label_containers(self, conts):
        """The preview is added by request routing, so the page's script tag still reads as live."""
        out = []
        for c in conts:
            cid = c.split(" ")[0]
            if cid in self.applied:
                p = self.previews.get(cid) or self.previews.get("*") or {}
                env = re.sub(r"\D", "", p.get("gtm_preview", ""))
                c = cid + (f" (PREVIEW env-{env})" if env else " (PREVIEW)")
            if c not in out:
                out.append(c)
        return out

    def settle(self):
        try:
            self.page.wait_for_load_state("load", timeout=20000)
        except Exception:
            pass
        self.page.wait_for_timeout(WAIT_S * 1000)

    def close_popups(self):
        """Close a sign-up pop-up covering the page. Returns True if one was closed."""
        for sel in (self.recipe.get("popup_close") or []) + POPUP_CLOSE:
            try:
                loc = self.page.locator(sel).first
                if loc.is_visible(timeout=300):
                    loc.click(timeout=3000)
                    self.page.wait_for_timeout(800)
                    return True
            except Exception:
                pass
        try:   # last resort: most pop-ups close on Escape
            self.page.keyboard.press("Escape")
            self.page.wait_for_timeout(800)
            return True
        except Exception:
            return False

    def click(self, loc, timeout):
        """Click; if a pop-up covers the element, close it and click again."""
        try:
            loc.click(timeout=min(timeout, 8000))
        except Exception:
            if not self.close_popups():
                raise
            loc.click(timeout=timeout)

    def click_first(self, selectors, wait_s):
        deadline = time.time() + wait_s
        while True:
            for sel in selectors:
                try:
                    loc = self.page.locator(sel).first
                    if loc.is_visible(timeout=300):
                        loc.click(timeout=3000)
                        return sel
                except Exception:
                    pass
            if time.time() >= deadline:
                return None
            self.page.wait_for_timeout(400)

    def banner_visible(self, wait_s):
        sels = (self.recipe.get("cookie_banner_accept") or []) + ONETRUST_ACCEPT
        deadline = time.time() + wait_s
        while time.time() < deadline:
            for sel in sels:
                try:
                    if self.page.locator(sel).first.is_visible(timeout=300):
                        return True
                except Exception:
                    pass
            self.page.wait_for_timeout(400)
        return False

    def do(self, part, info):
        a = part.get("action", "goto")
        sel = part.get("selector")
        p = self.page
        if a == "goto":
            p.goto(part["url"].replace("{base_url}", self.base), wait_until="domcontentloaded", timeout=45000)
            return "Opened " + part["url"].replace("{base_url}", self.base)
        if a == "click":
            self.click(p.locator(sel).first, part.get("timeout", 15000))
            return "Clicked " + sel
        if a == "click_random":
            loc = p.locator(sel)
            hrefs = loc.evaluate_all("els => els.map(e => e.href || '')")
            vis = [i for i in range(min(len(hrefs), 60)) if loc.nth(i).is_visible()]
            if not vis:
                raise RuntimeError("No product tiles found for " + sel)
            if self.product_url:
                want = urlparse(self.product_url).path.rstrip("/")
                same = [i for i in vis if urlparse(hrefs[i]).path.rstrip("/") == want]
                if not same:
                    # the agreed product isn't on the category page: open it directly and say so
                    p.goto(self.product_url, wait_until="domcontentloaded", timeout=45000)
                    info["via"] = "direct"
                    info["note"] = "The agreed product wasn't on the category page, so its URL was opened directly"
                    return "Opened " + self.product_url + " directly"
                i = same[0]
            elif self.product_choice == "cheapest":
                return self.open_cheapest(sel, part, info)
            else:
                i = vis[min(int(self.recipe.get("product_index", 0)), len(vis) - 1)]   # the same tile in every check
            el = loc.nth(i)
            el.scroll_into_view_if_needed(timeout=5000)
            self.click(el, part.get("timeout", 15000))
            return "Clicked the product tile (" + urlparse(hrefs[i]).path + ") on the category page"
        if a == "fill":
            for s, v in part["fields"].items():
                p.locator(s).first.fill(str(v), timeout=10000)
            return "Filled " + ", ".join(part["fields"])
        if a == "wait":
            if sel:
                p.locator(sel).first.wait_for(timeout=part.get("timeout", 20000))
            else:
                p.wait_for_timeout(part.get("ms", 2000))
            return "Waited"
        raise ValueError("Unknown action in the recipe: " + a)

    def add_selector(self):
        for e in self.recipe["journey"]:
            key = (e.get("step") or e.get("name") or "").strip().lower().replace(" ", "_")
            if STD_NAMES.get(key) == "Add to basket" and e.get("action", "click") == "click" and e.get("selector"):
                return e["selector"]
        return None

    def open_cheapest(self, sel, part, info, tries=6):
        """Open the lowest-priced product on the category page that can be added to the basket.
        A product whose Add to basket button is missing or disabled (out of stock, or a variant to
        choose first) is skipped for the next cheapest."""
        p = self.page
        category = p.url
        tiles = p.evaluate(CHEAPEST_JS, [sel, self.recipe.get("price_selector")])
        if not tiles:
            raise RuntimeError("No product prices found on the category page for " + sel +
                               ". Add \"price_selector\" to the recipe, or set product = \"first\" in the release file")
        add = self.add_selector()
        skipped = []
        for t in tiles[:tries]:
            if p.url != category:
                p.goto(category, wait_until="domcontentloaded", timeout=45000)
                p.wait_for_timeout(2000)
            el = p.locator(sel).nth(t["i"])
            try:
                el.scroll_into_view_if_needed(timeout=5000)
                self.click(el, part.get("timeout", 15000))
                p.wait_for_load_state("domcontentloaded", timeout=30000)
                if add:
                    btn = p.locator(add).first
                    btn.wait_for(state="visible", timeout=10000)
                    if not btn.is_enabled():
                        raise RuntimeError("Add to basket disabled")
            except Exception as e:
                skipped.append(urlparse(t["href"]).path + " (" + str(e).splitlines()[0][:80] + ")")
                continue
            if skipped:
                info["note"] = (f"Cheapest product that can be added to the basket. Skipped {len(skipped)} cheaper one(s) "
                                f"that couldn't be added: {', '.join(skipped)}")
            return f"Clicked the cheapest product tile ({urlparse(t['href']).path}, {t['price']:.2f}) on the category page"
        raise RuntimeError(f"None of the {len(skipped)} cheapest products could be added to the basket: {', '.join(skipped)}")

    def guest_checkout(self):
        """Type the guest email into the checkout form, decline marketing if asked, continue as guest."""
        g, p = self.recipe["guest_checkout"], self.page
        field = p.locator(g["email"]).first
        field.wait_for(state="visible", timeout=20000)
        field.fill(self.guest_email, timeout=10000)
        if g.get("decline_marketing"):
            try:
                box = p.locator(g["decline_marketing"]).first
                if box.is_visible(timeout=1000):
                    box.check(timeout=3000)
            except Exception:
                pass
        before = p.url
        self.click(p.locator(g["continue"]).first, 15000)
        try:
            p.wait_for_url(lambda u: u != before, timeout=20000)
        except Exception:
            if self.captcha():
                self.solve_captcha()
                try:
                    p.wait_for_url(lambda u: u != before, timeout=20000)
                except Exception:
                    pass
        if p.url == before:
            raise StepBlocked("Continue as guest didn't leave the page" + (": a CAPTCHA is showing" if self.captcha() else ""))
        return "Continued as guest with " + self.guest_email

    def solve_captcha(self):
        """A CAPTCHA only a person can answer. With a browser window and a terminal the run waits for
        the tester to answer it; otherwise the step is reported as blocked."""
        if not (self.headed and sys.stdin.isatty()):
            raise StepBlocked("A CAPTCHA stopped this step. Run with --headed to answer it yourself when it shows")
        try:
            self.page.bring_to_front()
        except Exception:
            pass
        self.log("    → A CAPTCHA is showing in the browser window. Answer it there, then press Enter here (s and Enter to skip).")
        if self.wait_for_enter() == "s":
            raise StepBlocked("CAPTCHA skipped by the tester")

    def wait_for_enter(self):
        """Wait for Enter in the terminal while the browser keeps working (the preview routing and
        request recording need the Playwright connection running). Returns what was typed."""
        while True:
            try:
                self.page.wait_for_timeout(500)
            except Exception:
                return "s"   # the window was closed
            if select.select([sys.stdin], [], [], 0)[0]:
                line = sys.stdin.readline()
                return line.strip().lower() if line else "s"   # end of input: nobody to place the order

    def manual_purchase(self, out_dir, n):
        """The tester places the order; everything sent until they press Enter is the Purchase step."""
        self.current = "Purchase"
        try:
            self.page.evaluate("() => window.QA && QA.mark()")
            self.page.bring_to_front()
        except Exception:
            pass
        self.log(f"    → Purchase ({self.check} check, {self.journey}): place the order in the browser window.\n"
                 "      When the order confirmation page shows, press Enter here. To skip the purchase, type s and press Enter.")
        if self.wait_for_enter() == "s":
            return self.save("Purchase", "manual", [], "partial", "Purchase skipped by the tester", out_dir, n)
        self.settle()
        return self.save("Purchase", "manual", ["Order placed by the tester; confirmation page " + self.page.url.split("?")[0]],
                         "ok", "", out_dir, n)

    def save(self, name, via, actions, status, error, out_dir, n):
        rec = {"name": name, "status": status, "via": via, "actions": actions, "wait_s": WAIT_S}
        if error:
            rec["error"] = error
        shot = f"screenshots/{self.journey}-{n:02d}-{re.sub(r'[^a-z]+', '-', name.lower()).strip('-')}.jpg"
        try:
            self.page.screenshot(path=str(out_dir / shot), type="jpeg", quality=55)
            rec["screenshot"] = shot
        except Exception:
            pass
        try:
            cap = self.page.evaluate("([n, how, urls]) => QA.step(n, how, urls)",
                                     [name, {"via": via, "actions": actions, "wait_s": WAIT_S, "version": CAPTURE_VERSION},
                                      self.urls.get(name, [])])
            for k in ("url", "containers", "referrer", "consent", "hits", "datalayer", "cookies", "capture"):
                rec[k] = cap.get(k)
            rec["containers"] = self.label_containers(rec.get("containers") or [])
        except Exception as e:
            rec["url"] = self.page.url.split("?")[0]
            rec["capture_gaps"] = ["all vendors (the capture script couldn't run on this page)"]
            rec["notes"] = "Capture failed: " + str(e).splitlines()[0][:200]
        if self.ta and not self.read_stream(rec) and not self.ta_note:
            try:   # no debug stream: read Tag Assistant's own screens, as before
                rec["tags"] = self.ta.read()
            except Exception as e:
                rec["tags"] = []
                self.ta_note = "Tag Assistant stopped answering at " + name + ": " + str(e).splitlines()[0][:120]
        errs = {}
        for e in self.errs.get(name) or []:
            k = (e["kind"], e["text"], e["src"])
            errs.setdefault(k, dict(e, count=0))["count"] += 1
        rec["js_errors"] = list(errs.values())[:60]
        if status == "ok" and self.captcha():
            rec["status"], rec["error"] = "partial", "A CAPTCHA is showing on this page, so the step may not have finished"
            status, error = rec["status"], rec["error"]
        try:
            dl = self.page.evaluate(DL_VALUES_JS) or {}
            rec["variables"], rec["variable_sources"] = dl.get("values", {}), dl.get("sources", {})
        except Exception:
            rec["variables"] = {}
        named = sorted({h["vendor"] for h in rec.get("hits") or [] if not str(h["vendor"]).startswith("Unrecognised")})
        calls = sum(h.get("count", 1) for h in rec.get("hits") or [])
        mark = "✓" if status == "ok" else "✗"
        tags = f" · {len(rec['tags']):2} tags" if self.ta and "tags" in rec else ""
        self.log(f"    {mark} {name:15} {calls:4} calls · {len(named):2} vendors{tags}" + (f" · {error}" if error else ""))
        return rec

    def run(self, out_dir):
        steps, n = [], 1
        choice = "Accept all" if self.journey == "opt-in" else "Reject all"
        try:
            # Before consent: the landing page as a fresh visitor, banner untouched
            self.current = "Before consent"
            if self.ta:
                try:
                    self.page = self.ta.connect()   # Tag Assistant opens the site in debug mode
                except Exception as e:
                    self.ta_note = "Tag Assistant didn't connect: " + str(e).splitlines()[0][:120]
                    self.log("    ! " + self.ta_note + ". Continuing without tag data.")
                    self.ta = None
                    self.page = self.ctx.new_page()
            if not self.ta:
                self.page.goto(self.base + "/", wait_until="domcontentloaded", timeout=45000)
            seen = self.banner_visible(WAIT_S)
            self.settle()
            steps.append(self.save("Before consent", "direct", ["Opened " + self.base + "/ as a fresh visitor",
                                   "Cookie banner " + ("shown, left alone" if seen else "not seen")], "ok", "", out_dir, n))
            # Home: the consent choice
            n += 1
            self.current = "Home"
            self.page.evaluate("() => window.QA && QA.mark()")
            sels = (self.recipe.get("cookie_banner_accept") or []) + ONETRUST_ACCEPT if self.journey == "opt-in" \
                else (self.recipe.get("cookie_banner_reject") or []) + ONETRUST_REJECT
            clicked = self.click_first(sels, 6)
            if not clicked and self.journey == "opt-out":
                # OneTrust banners often have no Reject button: Cookie settings › Reject All instead
                if self.click_first(self.recipe.get("cookie_settings") or ONETRUST_SETTINGS, 2):
                    self.page.wait_for_timeout(1500)
                    inner = self.click_first(self.recipe.get("cookie_settings_reject") or ONETRUST_PC_REJECT, 4)
                    clicked = inner and "Cookie settings › " + inner
            self.page.wait_for_timeout(WAIT_S * 1000)
            if clicked:
                steps.append(self.save("Home", "action", [f"Clicked {choice} ({clicked})"], "ok", "", out_dir, n))
            else:
                steps.append(self.save("Home", "action", [], "partial", f"{choice} button not found on the cookie banner", out_dir, n))
        except Exception as e:
            steps.append(self.save(self.current, "direct", [], "failed", type(e).__name__ + ": " + str(e).splitlines()[0][:200], out_dir, n))
            return steps
        for grp in journey_steps(self.recipe):
            n += 1
            name = grp["name"]
            self.current = name
            actions, info, via = [], {}, ""
            try:
                before = self.page.url.split("?")[0]
                for part in grp["parts"]:
                    act = part.get("action", "goto")
                    if act != "goto":
                        self.page.evaluate("() => window.QA && QA.mark()")
                    try:
                        actions.append(self.do(part, info))
                    except Exception:
                        if not part.get("optional"):
                            raise
                        continue   # an optional click (e.g. a pop-up that doesn't always show)
                    via = via or info.get("via") or VIA_OF_ACTION.get(act, "action")
                if name == "Checkout" and self.guest_email and self.recipe.get("guest_checkout"):
                    actions.append(self.guest_checkout())
                # a click that stays on the same page (Add to basket) is an in-page action
                if via == "click" and self.page.url.split("?")[0] == before:
                    via = "action"
                self.settle()
                rec = self.save(name, via, actions, "ok", "", out_dir, n)
                if info.get("note"):
                    rec["notes"] = info["note"]
                steps.append(rec)
                if name == "Product" and not self.product_url:
                    self.product_url = self.page.url.split("?")[0]
            except StepBlocked as e:
                self.settle()
                steps.append(self.save(name, via or "direct", actions, "partial", str(e), out_dir, n))
                break
            except Exception as e:
                err = type(e).__name__ + ": " + str(e).splitlines()[0][:200]
                steps.append(self.save(name, via or "direct", actions, "failed", err, out_dir, n))
                break   # later steps would start from the wrong page
        if self.purchase and steps and steps[-1]["status"] == "ok":
            n += 1
            steps.append(self.manual_purchase(out_dir, n))
        return steps

    def close(self, trace_path=None, keep=False):
        """keep: save the trace (a step didn't finish, or --trace). Returns the path when it was saved."""
        saved = None
        if self.tracing:
            try:
                if trace_path and (keep or self.trace):
                    self.ctx.tracing.stop(path=str(trace_path))
                    saved = trace_path
                else:
                    self.ctx.tracing.stop()
            except Exception:
                pass
        try:
            self.ctx.close()
        except Exception:
            pass
        return saved


def run_check(name, check, headed=False, only=None, log=print, no_preview=False, no_ta=False, trace=False):
    """Run one check for every brand of the release (or just `only`). Returns {site: summary}."""
    from playwright.sync_api import sync_playwright
    rel = release.load(name)
    brands = [b for b in rel["brands"] if not only or b["site"] in only]
    if no_preview:
        for b in brands:
            b["preview_links"] = []
    for b in brands:
        b["product_choice"] = rel["product"]
    buyers = [b["site"] for b in brands if release.yes_no(b.get("purchase"))]
    if buyers:
        if not sys.stdin.isatty():
            raise ValueError("purchase = \"yes\" needs you at the terminal to say when each order is placed: run gtm-qa from a terminal")
        log(f"Purchase: you'll place {len(rel['journeys'])} order(s) per brand in this check ({', '.join(buyers)}). "
            "The browser window opens so you can pay.")
        headed = True
    out = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not headed)
        for b in brands:
            recipe = release.recipe(b["site"])
            st = release.state(name).get(b["site"], {})
            product = b.get("product_url") or st.get("product_url") or ""
            out_dir = release.RUNS / name / b["site"] / check
            (out_dir / "screenshots").mkdir(parents=True, exist_ok=True)
            log(f"\n{b['site']} · {check}" + (f" · product {urlparse(product).path}" if product else ""))
            started = datetime.now().isoformat(timespec="seconds")
            results = {"meta": {}, "steps": [], "optout": {"steps": []}}
            requests, gtm, stream = {}, {}, False
            applied, loaded, ta_used, ta_notes = set(), set(), False, []
            ta_prev, ta_live = b.get("ta_links") or ("", "")
            if not no_ta and b["preview_links"] and not ta_live:
                ta_notes.append("Tag Assistant not used: it runs only when the brand has a live-version Share link too, "
                                "because its debug mode changes how some tags behave and both checks must run the same way")
                log("  Tag Assistant skipped: add storefront_live_link to record tags in both checks")
            for j in rel["journeys"]:
                log(f"  {j} journey (fresh visitor, {'Accept all' if j == 'opt-in' else 'Reject all'})")
                # Tag Assistant's debug mode changes how some tags behave, so it runs in both checks or in neither
                # with both links Tag Assistant runs in both checks; with only a live link, in the live check (live only)
                ta_link = "" if no_ta or not ta_live or (check == "preview" and not ta_prev) else \
                    with_site_url(ta_prev if check == "preview" else ta_live, b["url"])
                jr = Journey(browser, b, recipe, check, j, product, log, ta_link, trace=trace, headed=headed)
                steps, tfile = None, out_dir / f"trace-{j}.zip"
                tfile.unlink(missing_ok=True)
                try:
                    steps = jr.run(out_dir)
                finally:
                    kept = jr.close(tfile, keep=steps is None or any(s.get("status") != "ok" for s in steps))
                if kept:
                    log(f"    trace saved: uv run playwright show-trace {kept.relative_to(release.ROOT)}")
                requests[j] = jr.reqs
                stream = stream or jr.stream
                for c, g in jr.gtm.items():
                    if g.get("tags") or c not in gtm:
                        gtm[c] = g
                product = product or jr.product_url
                ta_used = ta_used or bool(jr.ta)
                if jr.ta_note:
                    ta_notes.append(f"{j}: {jr.ta_note}")
                applied.update(jr.applied)
                for s in steps:
                    loaded.update(s.get("containers") or [])
                if j == "opt-in":
                    results["steps"] = steps
                else:
                    results["optout"]["steps"] = steps
            if check == "preview" and not no_preview:
                missing = [p for p in (parse_preview(l)["container"] for l in b["preview_links"]) if p and p not in applied]
                if missing:
                    log(f"  ! preview not applied to {', '.join(missing)}: that container never loaded on these pages")
            results["meta"] = {"url": b["url"], "site": b["site"], "check": check, "env": "production",
                               "noise_test": bool(no_preview),
                               "tester": rel.get("tester", ""), "started": started, "product_url": product,
                               "capture_version": CAPTURE_VERSION, "capture_method": "playwright",
                               "tool": "gtm-qa-wizard " + __version__,
                               "tag_assistant": ("connected through the " + ("workspace" if check == "preview" else "live version") + " Share link"
                                                 + ("; " + "; ".join(ta_notes) if ta_notes else "")) if ta_used else
                                                ("; ".join(ta_notes) or "not used: findings come from the calls that reached each vendor"),
                               "gtm_containers_loaded": sorted(loaded), "preview_applied_to": sorted(applied),
                               "debug_stream": stream}
            if gtm:
                results["gtm"] = gtm   # each container's tags, triggers and variables, as it reported them
            (out_dir / "results.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
            (out_dir / "requests.json").write_text(json.dumps(requests), encoding="utf-8")
            if product and not st.get("product_url"):
                release.save_state(name, **{b["site"]: dict(st, product_url=product)})
            bad = [s["name"] for s in results["steps"] + results["optout"]["steps"] if s["status"] != "ok"]
            out[b["site"]] = {"ok": not bad, "bad": bad, "path": out_dir / "results.json"}
            log(f"  saved {(out_dir / 'results.json').relative_to(release.ROOT)}" + (f" · steps not completed: {', '.join(bad)}" if bad else ""))
        browser.close()
    return out
