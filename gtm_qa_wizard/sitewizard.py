"""Create a site recipe by asking a few questions and looking at the site.

gtm-qa add-site <brand> asks for the brand's name, its homepage and a category page. It then walks
the standard journey once as a visitor (cookie banner, category, product, add to basket, basket,
checkout button) and writes down the selector that worked at each step. What it can't find, it
asks for. Nothing is typed into a form and no order is placed; a CAPTCHA is never solved.
"""
import json
import re
import time
from datetime import date
from urllib.parse import urlparse

from . import release
from .runner import CAPTCHA, CHEAPEST_JS, ONETRUST_SETTINGS, POPUP_CLOSE, USER_AGENT

WAIT_S = 3
SITE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
DEFAULT_LOADER = r"googletagmanager\.com/gtm\.js"
# consent tool, its Accept all button, its Reject all button
BANNERS = [
    ("OneTrust", "#onetrust-accept-btn-handler", "#onetrust-reject-all-handler"),
    ("Cookiebot", "#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll", "#CybotCookiebotDialogBodyButtonDecline"),
    ("Didomi", "#didomi-notice-agree-button", "#didomi-notice-disagree-button"),
    ("Usercentrics", "[data-testid='uc-accept-all-button']", "[data-testid='uc-deny-all-button']"),
    ("TrustArc", "#truste-consent-button", "#truste-consent-required"),
    ("Osano", ".osano-cm-accept-all", ".osano-cm-denyAll, .osano-cm-deny"),
    ("CookieYes", ".cky-btn-accept", ".cky-btn-reject"),
    ("Complianz", ".cmplz-btn.cmplz-accept", ".cmplz-btn.cmplz-deny"),
    ("Shopify", "#shopify-pc__banner__btn-accept", "#shopify-pc__banner__btn-decline"),
    ("A cookie banner", "button:text-matches('^\\s*(accept|allow|agree)( to)?( all)?( cookies)?\\s*$', 'i')",
     "button:text-matches('^\\s*((reject|decline|deny|refuse)( all)?( non-essential| optional)?( cookies)?|(only )?(necessary|essential)( cookies)?( only)?)\\s*$', 'i')"),
]
# product links already seen on the platforms the recipes cover; tried before anything is worked out
KNOWN_TILES = ["a.product-item[href*='/p/']", "a[data-astro-prefetch='viewport'][href*='/p/']", "a.productBlock_link"]
ADD = ["#add-to-basket", "#add-to-cart", "#addToCart", "#add-to-bag", "[data-testid*='add-to-basket' i]", "[data-testid*='add-to-cart' i]",
       "[data-testid*='add-to-bag' i]", "[data-test*='add-to' i]", "form[action*='/cart/add'] [type=submit]", "button[name='add']",
       "button:text-matches('^\\s*add to (basket|bag|cart|trolley)\\s*$', 'i')", "[role=button]:text-matches('^\\s*add to (basket|bag|cart|trolley)\\s*$', 'i')",
       "button:has-text('Add to basket')", "button:has-text('Add to bag')", "button:has-text('Add to cart')"]
CHECKOUT = ["#summary-checkout-btn", "#desktop-checkout-start", "#checkout", "button[name='checkout']", "[data-testid*='checkout' i]",
            "a:text-matches('^\\s*(proceed to |go to |secure )?check ?out( securely| now)?\\s*$', 'i')",
            "button:text-matches('^\\s*(proceed to |go to |secure )?check ?out( securely| now)?\\s*$', 'i')",
            "main a[href*='checkout']", "a:has-text('Checkout')", "button:has-text('Checkout')"]
BASKET_PATHS = ["/basket/", "/cart", "/my.basket", "/bag", "/checkout/cart/"]
GUEST = {"email": "#guestEmail", "decline_marketing": "input[id*='I_DO_NOT_CONSENT']", "continue": "button:has-text('Continue as guest')"}
STEPS = [("category", "the category page URL and the product link's selector (journey › Category and Product)"),
         ("product", "the Add to basket button's selector (journey › Add to basket)"),
         ("basket", "the basket page URL (journey › Basket)"),
         ("checkout", "the Checkout button's selector (journey › Checkout)")]

# Product links on a category page. A link counts when the nearest block around it that holds a price
# holds only that product's links (a menu link's nearest priced block is the whole grid). Each
# candidate selector (a known one, a class, a data attribute, a path pattern) is scored by how many
# different products it finds and how few other links it catches.
TILES_JS = r"""(known) => {
  const PRICE = '[class*=price i], [data-price], [itemprop=price]';
  const vis = e => e.getClientRects().length > 0;
  const all = [...document.querySelectorAll('a[href]')].filter(a => vis(a) && a.origin === location.origin && a.pathname.length > 1 && a.pathname !== location.pathname);
  const good = new Map();
  all.forEach(a => {
    let t = a;
    for (let k = 0; k < 8 && t && t !== document.body; k++, t = t.parentElement) if (t.querySelector(PRICE)) break;
    if (!t || t === document.body || !t.querySelector(PRICE) || !/[£$€]\s?\d/.test(t.innerText)) return good.set(a, false);
    good.set(a, new Set([...t.querySelectorAll('a[href]')].map(x => x.pathname)).size <= 4);
  });
  const cands = new Set(known);
  all.forEach(a => {
    if (!good.get(a)) return;
    a.classList.forEach(c => { if (/^[A-Za-z_][\w-]*$/.test(c)) cands.add('a.' + c); });
    ['data-testid', 'data-test', 'data-qa', 'data-component'].forEach(at => { const v = a.getAttribute(at); if (v && /^[\w-]+$/.test(v)) cands.add(`a[${at}='${v}']`); });
    const segs = a.pathname.split('/').filter(Boolean);
    segs.slice(0, -1).forEach((s, i) => { if ((i === 0 && s.length <= 12 && !/\d{3,}/.test(s)) || /^(p|pd|dp|prod|product|products|item|items)$/i.test(s)) cands.add(`a[href*='/${s}/']`); });
    if (/\.html?$/.test(a.pathname)) cands.add("a[href$='.html']");
  });
  const out = [];
  cands.forEach(sel => {
    let els;
    try { els = [...document.querySelectorAll(sel)].filter(vis); } catch (e) { return; }
    if (!els.length) return;
    const ok = els.filter(a => good.get(a));
    out.push({sel, n: new Set(ok.map(a => a.pathname)).size, ratio: ok.length / els.length, known: known.includes(sel)});
  });
  return out.filter(x => x.n >= 3 && x.ratio >= 0.8).sort((a, b) => (b.known - a.known) || (b.n - a.n) || (b.ratio - a.ratio) || (a.sel.length - b.sel.length));
}"""
# Menu links worth trying as a category page, likeliest first
NAV_JS = r"""() => {
  const seen = new Set(), out = [];
  document.querySelectorAll('nav a[href], header a[href], [role=navigation] a[href]').forEach(a => {
    const p = a.pathname;
    if (a.origin !== location.origin || p.length < 2 || seen.has(p)) return;
    if (/(account|login|log-in|sign|register|basket|cart|bag|help|blog|store|about|contact|wish|search|track|order|reward|refer|student|gift-card|app)/i.test(p)) return;
    seen.add(p);
    out.push({href: a.href.split('#')[0], likely: /(\/c\/|collection|categor|shop|view-all|best)/i.test(p) ? 1 : 0});
  });
  return out.sort((a, b) => b.likely - a.likely).slice(0, 6).map(x => x.href);
}"""
BASKET_LINKS_JS = r"""() => {
  const n = {};
  document.querySelectorAll('a[href]').forEach(a => {
    if (a.origin === location.origin && /(^|\/)(my\.)?(basket|cart|bag|trolley)(\/|\.|$)/i.test(a.pathname)) { const u = a.origin + a.pathname; n[u] = (n[u] || 0) + 1; }
  });
  return Object.keys(n).sort((a, b) => n[b] - n[a]).slice(0, 3);
}"""
CONTAINERS_JS = "() => Object.keys(window.google_tag_manager || {}).filter(k => /^GTM-/.test(k))"


class Probe:
    """One visit to the site in a fresh browser context. found holds what was worked out, todo what
    wasn't. ask(question) returns what the tester typed ('' to skip); log prints a line."""

    def __init__(self, browser, log, ask, wait_s=WAIT_S, setup=None, headed=False):
        self.log, self.ask, self.wait_s, self.headed = log, ask, wait_s, headed
        self.ctx = browser.new_context(viewport={"width": 1366, "height": 900}, user_agent=USER_AGENT, locale="en-GB", ignore_https_errors=True)
        if setup:
            setup(self.ctx)
        self.loaders = set()
        self.ctx.on("request", self.on_request)
        self.page = self.ctx.new_page()
        self.found, self.todo = {}, []

    def on_request(self, req):
        u = urlparse(req.url)
        if re.search(r"(^|&)id=GTM-", u.query) and u.path.endswith(".js") and not (u.hostname or "").endswith("googletagmanager.com"):
            self.loaders.add(re.escape(u.hostname) + re.escape(u.path))

    # ---- helpers
    def open(self, url):
        """Open a page and let it settle. Returns the HTTP status (0 when it didn't open)."""
        try:
            resp = self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception as e:
            self.log(f"  ✗ Couldn't open {url}: {str(e).splitlines()[0][:120]}")
            return 0
        self.settle()
        return resp.status if resp else 200

    def settle(self):
        try:
            self.page.wait_for_load_state("load", timeout=15000)
        except Exception:
            pass
        self.page.wait_for_timeout(int(self.wait_s * 1000))

    def visible(self, sel):
        try:
            return self.page.locator(sel).first.is_visible(timeout=300)
        except Exception:
            return False

    def first_visible(self, selectors, wait_s):
        deadline = time.time() + wait_s
        while True:
            for sel in selectors:
                if self.visible(sel):
                    return sel
            if time.time() >= deadline:
                return None
            self.page.wait_for_timeout(300)

    def close_popups(self):
        for sel in POPUP_CLOSE:
            if self.visible(sel):
                try:
                    self.page.locator(sel).first.click(timeout=3000)
                    self.page.wait_for_timeout(600)
                    return True
                except Exception:
                    pass
        return False

    def click(self, sel):
        loc = self.page.locator(sel).first
        try:
            loc.click(timeout=8000)
        except Exception:
            if not self.close_popups():
                raise
            loc.click(timeout=8000)

    def blocked(self):
        """True when a CAPTCHA stands in the way. It is never solved here: with --headed the tester can."""
        if not any(self.visible(s) for s in CAPTCHA):
            return False
        if self.headed:
            self.ask("  A CAPTCHA is showing. Solve it in the browser window, then press Enter")
            if not any(self.visible(s) for s in CAPTCHA):
                return False
        self.log("  ✗ A CAPTCHA is showing on " + self.page.url.split("?")[0] + ". Run again with --headed to solve it yourself.")
        return True

    def tidy(self, sel):
        """A selector for the same element that reads well in the recipe: its #id when it has a
        hand-written one, or its own text in place of a pattern."""
        p = self.page
        try:
            el = p.locator(sel).first.element_handle(timeout=2000)
            i = el.evaluate("e => e.id || ''")
            if re.fullmatch(r"[A-Za-z][\w-]*", i) and not re.search(r"\d{4,}", i) and p.locator(f"#{i}").count() == 1:
                return f"#{i}"
            if "text-matches" in sel:
                tag, text = el.evaluate("e => [e.tagName.toLowerCase(), (e.innerText || '').trim().replace(/\\s+/g, ' ')]")
                new = f"{tag}:has-text('{text}')"
                if text and len(text) <= 40 and "'" not in text and p.locator(new).first.evaluate("(e, o) => e === o", el):
                    return new
        except Exception:
            pass
        return sel

    def ask_selector(self, what, test=None):
        """Ask the tester for a selector until one matches on the page now open, or they skip."""
        while True:
            v = self.ask(f"  Paste the CSS selector of {what} (right-click it › Inspect › right-click the highlighted line › Copy › Copy selector), or Enter to skip")
            if not v:
                return ""
            try:
                n = self.page.locator(v).count()
            except Exception:
                n = -1
            if n > 0 and (not test or test(v)):
                return v
            self.log("  ✗ " + ("That isn't a selector the browser understands." if n < 0 else "Nothing on this page matches that." if n == 0 else "That matches, but it didn't work here."))

    # ---- the journey
    def home(self, url):
        f = self.found
        if not self.open(url):
            return False
        if self.blocked():
            return False
        u, given = urlparse(self.page.url), urlparse(url).path.rstrip("/")
        f["base"] = f"{u.scheme}://{u.netloc}" + (given if given and u.path.startswith(given) else "")
        self.origin = f"{u.scheme}://{u.netloc}"
        accepts, rejects = [b[1] for b in BANNERS], [b[2] for b in BANNERS]
        self.first_visible(accepts + rejects, 10)
        acc, rej = self.first_visible(accepts, 0), self.first_visible(rejects, 0)
        name = next((b[0] for b in BANNERS if b[1] == acc), "A cookie banner")
        if not acc:
            self.log("  ! No cookie banner recognised.")
            acc = self.ask_selector("the banner's Accept button (Enter if the site has no cookie banner)")
            if acc:
                rej = self.ask_selector("the banner's Reject button")
        elif not rej and self.visible(ONETRUST_SETTINGS[0]):
            f["reject_via_settings"] = True   # the runner goes Cookie settings › Reject All
        elif not rej:
            self.log(f"  ! {name}: Accept button found, but no Reject button.")
            rej = self.ask_selector("the banner's Reject button")
        f["banner"], f["accept"], f["reject"] = name, acc and self.tidy(acc), rej and self.tidy(rej)
        f["containers"] = self.page.evaluate(CONTAINERS_JS)
        if f["containers"]:
            self.log(f"  ✓ GTM container{'s' if len(f['containers']) > 1 else ''} on the site: {', '.join(f['containers'])}"
                     + (" (loaded from the site's own domain)" if self.loaders else ""))
        else:
            self.log("  ! No GTM container seen on the homepage. Tags can't be recorded without one: check the URL, or that GTM isn't blocked for this browser.")
        if acc:
            how = "Accept and Reject buttons found" if rej else "Reject is under Cookie settings" if f.get("reject_via_settings") else \
                "Accept button found, NO Reject button: the opt-out journey will stop at Home until cookie_banner_reject is filled in"
            self.log(f"  {'✓' if rej or f.get('reject_via_settings') else '!'} Cookie banner: {name} ({how})")
            try:   # close the banner; Reject where there is one, so tracking stays off during this visit
                self.page.locator(rej or acc).first.click(timeout=5000)
                self.page.wait_for_timeout(1200)
            except Exception:
                pass
        else:
            self.log("  ! Cookie banner: none. The Home step (the consent click) will be marked incomplete in every run.")
        return True

    def tiles(self):
        self.page.evaluate("() => window.scrollBy(0, 700)")
        self.page.wait_for_timeout(600)
        self.close_popups()
        return self.page.evaluate(TILES_JS, KNOWN_TILES)

    def category(self, url=""):
        f, cands = self.found, [url] if url else []
        if not url:
            cands = self.page.evaluate(NAV_JS)
            self.log(f"  Looking for a category page among {len(cands)} menu links…")
        best = None   # from the menu: the first page with 8 products or more, else the one with most
        for c in cands:
            if not self.open(c) or self.blocked():
                continue
            t = (self.tiles() or [None])[0]
            if t and (not best or t["n"] > best["n"]):
                best = dict(t, url=self.page.url)
            if t and (url or t["n"] >= 8):
                break
        if best and not url and best["n"] < 3:
            best = None
        if best and best["url"] != self.page.url and self.open(best["url"]):
            self.tiles()
        sel = best and best["sel"]
        if not sel:
            self.log("  ✗ " + ("No product links recognised on " + url if url else "No category page found from the menu."))
            if not url:
                url = self.ask("  Paste the URL of a category page (a page that lists products), or Enter to skip")
                if url:
                    return self.category(url)
                return False
            sel = self.ask_selector("a product's link on this page (the <a> around a product's picture or name)")
            if not sel:
                return False
        u = urlparse(self.page.url)
        f["category"] = (("{base_url}" + self.page.url[len(f["base"]):]) if self.page.url.startswith(f["base"]) else self.page.url).split("#")[0]
        f["tile"] = sel
        priced = self.page.evaluate(CHEAPEST_JS, [sel, None])
        hrefs = [x["href"] for x in priced] or self.page.locator(sel).evaluate_all("els => [...new Set(els.filter(e => e.getClientRects().length).map(e => e.href))]")
        f["products"], f["priced"] = hrefs, len(priced)
        self.log(f"  ✓ Category page {u.path}: {len(hrefs)} products" + (f", {len(priced)} with a readable price" if priced else "") + f"   ({sel})")
        if len(priced) < 2:
            self.log("  ! Prices couldn't be read from the product tiles, so \"cheapest\" can't be picked. Set product = \"first\" in the release file, or add price_selector to the recipe.")
        return bool(hrefs)

    def product(self):
        f, why = self.found, "no Add to basket button recognised"
        for href in f["products"][:5]:
            if not self.open(href) or self.blocked():
                continue
            self.close_popups()
            sel = self.first_visible(ADD, 4)
            if not sel:
                continue
            try:
                if not self.page.locator(sel).first.is_enabled():
                    why = "its Add to basket button was disabled (out of stock, or an option to choose first)"
                    continue
            except Exception:
                continue
            return self.add(self.tidy(sel))
        self.log(f"  ✗ Product page: {why} on the {min(5, len(f['products']))} products tried.")
        sel = self.ask_selector("the Add to basket button on this product page")
        return bool(sel) and self.add(sel)

    def add(self, sel):
        f = self.found
        f["product"], f["add"] = self.page.url.split("?")[0], sel
        try:
            self.click(sel)
        except Exception as e:
            self.log(f"  ✗ Add to basket ({sel}) couldn't be clicked: {str(e).splitlines()[0][:100]}")
            return False
        self.page.wait_for_timeout(int((self.wait_s + 1) * 1000))
        self.log(f"  ✓ Product page {urlparse(f['product']).path}: Add to basket clicked   ({sel})")
        return not self.blocked()

    def basket(self, url=""):
        f = self.found
        cands = [url] if url else self.page.evaluate(BASKET_LINKS_JS) + [self.origin + p for p in BASKET_PATHS]
        seen = set()
        for c in cands:
            if c.rstrip("/") in seen:
                continue
            seen.add(c.rstrip("/"))
            status = self.open(c)
            if not status or status >= 400 or self.blocked():
                continue
            self.close_popups()
            sel = self.first_visible(CHECKOUT, 4)
            if sel or url:
                f["basket"] = ("{base_url}" + c[len(f["base"]):]) if c.startswith(f["base"]) else c
                f["checkout_found"] = sel
                self.log(f"  ✓ Basket page {urlparse(c).path}" + ("" if sel else ", but no Checkout button recognised on it"))
                return True
        self.log("  ✗ Basket page not found (tried " + ", ".join(sorted(urlparse(c).path for c in seen)) + ").")
        url = self.ask("  Paste the basket page's URL (open the basket on the site and copy the address), or Enter to skip")
        return bool(url) and self.basket(url)

    def checkout(self):
        f = self.found
        sel = f.get("checkout_found") and self.tidy(f["checkout_found"])
        if not sel:
            sel = self.ask_selector("the Checkout button on this basket page")
            if not sel:
                return False
        f["checkout"], before = sel, self.page.url
        try:
            self.click(sel)
            deadline = time.time() + 12
            while self.page.url == before and time.time() < deadline:
                self.page.wait_for_timeout(300)
            self.settle()
        except Exception as e:
            self.log(f"  ✗ Checkout ({sel}) couldn't be clicked: {str(e).splitlines()[0][:100]}")
            return False
        f["checkout_url"] = self.page.url.split("?")[0]
        if self.blocked():
            return True   # the button works; what follows it needs a person
        try:
            f["checkout_containers"] = self.page.evaluate(CONTAINERS_JS)
        except Exception:
            f["checkout_containers"] = []
        f["guest"] = self.visible(GUEST["email"])
        self.log(f"  ✓ Checkout button clicked   ({sel})  →  {f['checkout_url']}")
        other = [c for c in f["checkout_containers"] if c not in f["containers"]]
        if other:
            self.log(f"  ! Checkout loads a different GTM container ({', '.join(other)}): give its Share links too when you start a test.")
        self.log("  ✓ Guest checkout form found: guest_checkout_email in a release goes one page further" if f["guest"] else
                 "  · No guest checkout form recognised, so runs stop at the page after the Checkout click.")
        return True

    def walk(self, url, category=""):
        if not self.home(url):
            self.todo += ["the homepage URL (url)"] + [label for _, label in STEPS]
            return
        for i, (step, _) in enumerate(STEPS):
            if not (self.category(category) if step == "category" else getattr(self, step)()):
                self.todo += [label for _, label in STEPS[i:]]
                return


def build(name, found, todo, url=""):
    """The recipe, in the layout of sites/_template.json. Values that weren't found are left empty
    and listed under _todo; a release won't run on a recipe that still has it."""
    f = found
    r = {"_help": f"{name} recipe. Browsing only, never an order. Written {date.today().isoformat()} by gtm-qa add-site from a visit to the live site.",
         "site_name": name, "url": f.get("base") or url,
         "gtm_loader_patterns": [DEFAULT_LOADER] + sorted(f.get("loaders") or []),
         "cookie_banner_accept": [f["accept"]] if f.get("accept") else [],
         "cookie_banner_reject": [f["reject"]] if f.get("reject") else ["#onetrust-reject-all-handler"] if f.get("reject_via_settings") else [],
         "product_index": 0, "noise_events": [],
         "journey": [{"name": "Category", "action": "goto", "url": f.get("category", "")},
                     {"name": "Product", "action": "click_random", "selector": f.get("tile", "")},
                     {"name": "Add to basket", "action": "click", "selector": f.get("add", "")},
                     {"name": "Basket", "action": "goto", "url": f.get("basket", "")},
                     {"name": "Checkout", "action": "click", "selector": f.get("checkout", "")}]}
    if f.get("guest"):
        r["_guest_checkout_help"] = "Used when the release file has guest_checkout_email: at Checkout the email is typed into the guest form, marketing is declined if asked, and Continue as guest is clicked."
        r["guest_checkout"] = dict(GUEST)
    if todo:
        r["_todo"] = todo
    return r


def probe(url, category="", headed=False, log=print, ask=lambda q: "", wait_s=WAIT_S, setup=None):
    """Visit the site and return (found, todo)."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not headed)
        try:
            p = Probe(browser, log, ask, wait_s, setup, headed)
            try:
                p.walk(url, category)
            except Exception as e:   # a page that behaves unexpectedly shouldn't lose what was found so far
                log(f"  ✗ Stopped: {type(e).__name__}: {str(e).splitlines()[0][:160]}")
                p.todo += [label for key, label in STEPS if not p.found.get({"category": "tile", "product": "add"}.get(key, key))]
            p.found["loaders"] = p.loaders
            return p.found, p.todo
        finally:
            browser.close()


def wizard(site="", headed=False, ask=None, log=print, wait_s=WAIT_S, setup=None):
    """Ask for what's needed, look at the site, write sites/<site>.json. ask(question, default, check)
    returns the answer. Returns the recipe's name when it is ready to run, None when it isn't."""
    if not site:
        site = ask("Short name for the brand's recipe (lower-case, e.g. espa)", "",
                   lambda v: "" if SITE_RE.match(v) else "Use lower-case letters, numbers and -.")
    if not SITE_RE.match(site):
        raise ValueError(f'"{site}" can\'t be a recipe name: use lower-case letters, numbers and - (e.g. espa).')
    path = release.SITES / f"{site}.json"
    if path.exists() and not ask(f"sites/{site}.json already exists. Replace it? (y/N)", "n").lower().startswith("y"):
        return site
    log("Three questions, then the site is opened and the rest is worked out (about a minute). Nothing is typed into a form and no order is placed.")
    name = ask("  Brand name, as the report should show it", site.replace("-", " ").title())
    def web(must):
        return lambda v: "" if (not v and not must) or re.match(r"^https?://[^\s/]+\.[^\s/]+", v) else "That isn't a web address: it should start with https://"
    url = ask("  Homepage URL (e.g. https://www.example.com)", "", web(True))
    category = ask("  URL of a category page, one that lists products (Enter to have one looked for)", "", web(False))
    log(f"\nOpening {url}" + (" (watch the browser window)" if headed else "") + " …")
    found, todo = probe(url, category, headed, log, lambda q: ask(q, ""), wait_s, setup)
    release.SITES.mkdir(exist_ok=True)
    path.write_text(json.dumps(build(name, found, todo, url), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if todo:
        log(f"\n! Saved sites/{site}.json, but it isn't finished. Still to fill in:")
        for t in todo:
            log("    - " + t)
        log(f"  Fill those in the file and delete its \"_todo\" line, or run this again: uv run gtm-qa add-site {site} --headed")
        return None
    log(f"\n✓ Saved sites/{site}.json. Every step of the journey worked on this visit.")
    return site
