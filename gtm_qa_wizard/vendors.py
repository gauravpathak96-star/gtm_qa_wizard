"""Which vendor a request or a tag belongs to.

Requests are classified when the report is built, from the raw log a run saves (requests.json), so a
vendor added here shows in old runs too without running them again.

  kind "event"  a tracking call: it carries an event or a conversion
  kind "load"   a vendor's library or sync call: it shows the vendor's tag ran, but carries no event
"""
import json
import re
from urllib.parse import parse_qsl, urlparse

# (vendor, URL pattern, kind, parameters that name the event, parameters that name the account)
REQUESTS = [
    ("GA4", r"/g/collect\b", "event", ("en",), ("tid",)),
    ("Google Ads", r"googleads\.g\.doubleclick\.net/pagead/(viewthroughconversion|conversion)|google(adservices)?\.[a-z.]+/pagead/(1p-)?(user-list|conversion)|/pagead/1p-conversion|pagead2\.googlesyndication\.com/measurement/conversion", "event", ("label", "en"), ("tid", "~path2")),
    ("Google Ads", r"/ccm/collect|/rmkt/collect|googlesyndication\.com/ccm|/pagead/landing|/pagead/form-data", "event", ("en",), ("tid",)),
    ("Google Ads", r"cm\.g\.doubleclick\.net/pixel|googleads\.g\.doubleclick\.net/pagead/id|google\.[a-z.]+/ads/ga-audiences", "load", (), ()),
    ("Floodlight", r"fls\.doubleclick\.net|ad\.doubleclick\.net/(activity|ddm/activity)|/activityi", "event", ("~floodlight",), ("src",)),
    ("Meta", r"facebook\.com/tr\b", "event", ("ev",), ("id",)),
    ("Meta", r"connect\.facebook\.net/.*(fbevents|signals/config)", "load", (), ()),
    ("TikTok", r"analytics\.tiktok\.com/api/v2/pixel", "event", ("event",), ("pixel_code", "sdkid")),
    ("TikTok", r"analytics\.tiktok\.com/i18n/pixel", "load", (), ()),
    ("Snapchat", r"tr\d*\.snapchat\.com/(p|cm/)", "event", ("ev",), ("pid",)),
    ("Snapchat", r"sc-static\.net/scevent", "load", (), ()),
    ("Pinterest", r"ct\.pinterest\.com/(v3|user)", "event", ("event",), ("tid",)),
    ("Pinterest", r"s\.pinimg\.com/ct/", "load", (), ()),
    ("Bing", r"bat\.bing\.(com|net)/action", "event", ("evt", "ea"), ("ti",)),
    ("Bing", r"bat\.bing\.(com|net)/(bat\.js|p/|actionp)|c\.bing\.com/c\.gif", "load", (), ()),
    ("X/Twitter", r"analytics\.twitter\.com/(1/)?i/adsct|t\.co/(1/)?i/adsct", "event", ("events", "txn_id"), ("txn_id",)),
    ("Criteo Retail Media", r"\.criteo\.(com|net)/rm(/|\?|$)", "event", ("ev",), ()),
    ("Criteo", r"criteo\.(com|net)/event\b", "event", ("~criteo",), ("a",)),
    ("Criteo", r"(dynamic|static)\.criteo\.(com|net)/js/ld|criteo\.(com|net)/.*\.js|(gum|gumi|dis)\.criteo\.(com|net)/", "load", (), ()),
    ("Listrak", r"//[^/?#]*listrak(bi)?\.(com|net)/", "event", (), ()),
    ("Dynamic Yield", r"dynamicyield\.com/(st|batch|var|uia|dpx|pd|spa)", "event", (), ()),
    ("Contentsquare", r"contentsquare\.net/(pageview|dvar|v2/events|events)", "event", (), ()),
    ("Contentsquare", r"contentsquare\.net/.*\.js", "load", (), ()),
    ("Line", r"tr\.line\.me", "event", ("e",), ()),
    ("Xandr", r"adnxs\.com/(px|pixie)", "event", ("e",), ("id", "pi")),
    ("Yandex", r"mc\.yandex", "event", (), ()),
    ("AppsFlyer", r"appsflyer", "event", (), ()),
    ("CHEQ", r"seroundprince|cheqzone", "event", (), ()),
    ("RTB House", r"creativecdn\.com/tags", "event", ("~rtb",), ()),
    ("Awin", r"(dwin1|awin1)\.com/(sread|a/|awin|cread)", "event", ("tt", "ch"), ("merchant", "awinmid")),
    ("Awin", r"(dwin1|awin1)\.com/\d+\.js|awin1\.com/.*\.js", "load", (), ("~awin",)),
    ("Reddit", r"reddit\.com/rp|alb\.reddit\.com", "event", ("event",), ("id",)),
    ("Made With Intent", r"madewithintent|intently|intent\.ly", "event", (), ()),
    ("RingCentral", r"ringcentral\.com/", "load", (), ()),
    ("OneTrust", r"cookielaw\.org|onetrust\.com", "load", (), ()),
    ("THG Altitude", r"thgaltitude", "event", (), ()),
]
REQUESTS = [(v, re.compile(p, re.I), k, ev, acc) for v, p, k, ev, acc in REQUESTS]
# loaded on every page whatever the container does: never a finding
IGNORE = re.compile(r"googletagmanager\.com/(gtm\.js|gtag/js|debug|td\b|a\?)|tagassistant\.google\.com|google\.com/recaptcha|gstatic\.com", re.I)
TRACKERISH = re.compile(r"collect|pixel|track|event|beacon|/tr\b|/p\b|activity|conversion|adsct|analytics|tag", re.I)
STATIC = re.compile(r"\.(png|jpe?g|gif|webp|svg|woff2?|css|ico|mp4|avif)(\?|$)", re.I)

NON_GTM = {"THG Altitude", "OneTrust", "RingCentral"}          # sent by the site itself or a CMP, not by a tag we compare
NECESSARY = {"CHEQ", "OneTrust", "Consent", "RingCentral"}     # allowed before the consent choice
GOOGLE = {"GA4", "Google Ads", "Floodlight"}                   # consent mode: cookieless pings are expected
HEARTBEAT = {"CHEQ", "Contentsquare", "Dynamic Yield"}         # timed and session pings: only presence is compared
NOT_COMPARED = {"Criteo Retail Media"}                         # sponsored-ad beacons depend on which ads the site shows
BEHAVIOUR = re.compile(r"^(scroll|user_engagement|first_visit|session_start|form_start|form_submit|click|file_download|video_\w+)$", re.I)

# a tag's vendor from its name
TAG_NAMES = [(r"\bga4\b|google analytics|google tag\b", "GA4"), (r"floodlight|\bsa360\b|search ads 360", "Floodlight"),
             (r"google ads|adwords|remarketing|smart pixel|youtube micro|conversion linker", "Google Ads"),
             (r"\bmeta\b|facebook|\bfb\b", "Meta"), (r"tik ?tok", "TikTok"), (r"snap", "Snapchat"), (r"pinterest", "Pinterest"),
             (r"\bbing\b|microsoft ad(s|vertising)|\buet\b", "Bing"), (r"criteo", "Criteo"), (r"listrak", "Listrak"),
             (r"dynamic yield|^dy\b", "Dynamic Yield"), (r"content ?square", "Contentsquare"), (r"xandr|appnexus", "Xandr"),
             (r"reddit", "Reddit"), (r"\bawin\b", "Awin"), (r"rtb ?house", "RTB House"), (r"\bcheq\b", "CHEQ"),
             (r"twitter", "X/Twitter"), (r"yandex", "Yandex"), (r"intent\.?ly|made with intent", "Made With Intent"),
             (r"appsflyer", "AppsFlyer"), (r"ring ?central", "RingCentral"),
             (r"consent|one ?trust|optanon|cookie", "Consent")]
TAG_NAMES = [(re.compile(p, re.I), v) for p, v in TAG_NAMES]
# ... from its type
TAG_TYPES = {"gaawe": "GA4", "gaawc": "GA4", "googtag": "GA4", "awct": "Google Ads", "sp": "Google Ads", "gclidw": "Google Ads",
             "awud": "Google Ads", "awcc": "Google Ads", "flc": "Floodlight", "fls": "Floodlight", "crto": "Criteo", "awj": "Awin",
             "baut": "Bing", "pntr": "Pinterest", "twitter_website_tag": "X/Twitter", "bzi": "LinkedIn"}
# ... and from what a Custom HTML tag or template contains
TAG_CODE = [(r"fbq\(|connect\.facebook\.net", "Meta"), (r"\bttq\.|analytics\.tiktok", "TikTok"), (r"snaptr\(", "Snapchat"),
            (r"pintrk\(", "Pinterest"), (r"\buetq\b|bat\.bing", "Bing"), (r"criteo_q|criteo\.(com|net)", "Criteo"),
            (r"dwin1|\bAWIN\b", "Awin"), (r"_uxa\b|contentsquare", "Contentsquare"), (r"creativecdn|rtbhouse", "RTB House"),
            (r"_ltk\b|listrak", "Listrak"), (r"dynamicyield|\bDY\.", "Dynamic Yield"), (r"adnxs|pixie\(", "Xandr"),
            (r"\brdt\(", "Reddit"), (r"\btwq\(", "X/Twitter"), (r"ringcentral", "RingCentral"),
            (r"Optanon|OneTrust|gtag\(\s*['\"]consent", "Consent")]
TAG_CODE = [(re.compile(p), v) for p, v in TAG_CODE]


def tag_vendor(name, fn="", definition=None):
    """The vendor a tag sends to: its type, then its name, then what its code contains."""
    fn = (fn or "").replace("__", "")
    if fn in TAG_TYPES:
        v = TAG_TYPES[fn]
        if v == "GA4" and re.search(r"\bAW-\d", json.dumps(definition or {})):
            return "Google Ads"
        return v
    for rx, v in TAG_NAMES:
        if rx.search(name or ""):
            return v
    code = json.dumps(definition or {})
    for rx, v in TAG_CODE:
        if rx.search(code):
            return v
    return "Other"


CRITEO_EVENTS = {"vh": "viewHome", "vl": "viewList", "vp": "viewItem", "vb": "viewBasket", "vc": "trackTransaction", "vs": "viewSearch"}


def _params(url, body):
    """The parameters a request carries, one dict per event: GA4 batches events as lines of the body."""
    u = urlparse(url)
    base = dict(parse_qsl(u.query, keep_blank_values=True))
    for seg in u.path.split(";")[1:]:           # Floodlight keeps its parameters in the path
        if "=" in seg:
            k, v = seg.split("=", 1)
            base[k] = v
    body = (body or "").strip()
    if not body:
        return [base]
    if "Content-Disposition: form-data" in body[:400]:
        base.update(dict(re.findall(r'name="([^"]+)"\r?\n\r?\n([^\r\n]*)', body)))
        return [base]
    if body.startswith("{") or body.startswith("["):
        try:
            j = json.loads(body.rstrip("…"))
            for x in (j if isinstance(j, list) else [j]):
                if isinstance(x, dict):
                    _flat(x, "", base)
        except Exception:
            pass
        return [base]
    lines = [l for l in body.splitlines() if re.match(r"^[\w.\[\]%~-]+=", l.strip())]
    if len(lines) > 1 or (lines and "&" in lines[0] and "/g/collect" in url):
        return [dict(base, **dict(parse_qsl(l.strip(), keep_blank_values=True))) for l in lines]
    if lines:
        base.update(dict(parse_qsl(lines[0].strip(), keep_blank_values=True)))
    return [base]


def _flat(x, p, out, depth=0):
    for k, v in x.items():
        key = f"{p}.{k}" if p else str(k)
        if isinstance(v, dict) and depth < 3:
            _flat(v, key, out, depth + 1)
        elif isinstance(v, (str, int, float)) and not isinstance(v, bool):
            out[key] = str(v)
        elif isinstance(v, list):
            out[key] = json.dumps(v)[:300]


def _event(vendor, names, p, url):
    for n in names:
        if n == "~floodlight":
            return (p.get("type", "") + "/" + p.get("cat", "")).strip("/")
        if n == "~criteo":   # Criteo OneTag: p0=e%3Dvp%26p%3D123 … the event code of each part
            evs = [m for k, v in sorted(p.items()) if re.match(r"^p\d+$", k) for m in re.findall(r"(?:^|&)e=([a-z]+)", v)]
            evs = [CRITEO_EVENTS.get(e, e) for e in evs if e not in ("ce", "exd", "dis")]
            return " + ".join(dict.fromkeys(evs))
        if n == "~rtb":
            m = re.search(r"/tags\?.*?id=[^&]*_([a-z]+)", url)
            return m.group(1) if m else ""
        if p.get(n) and p[n] != "{}":
            return p[n]
    return ""


def _account(names, p, url):
    for n in names:
        if n == "~path2":
            m = re.search(r"/(?:viewthroughconversion|conversion|user-list)/(\d+)", url)
            if m:
                return "AW-" + m.group(1)
        elif n == "~awin":
            m = re.search(r"/(\d+)\.js", url)
            if m:
                return m.group(1)
        elif p.get(n):
            return p[n]
    return ""


def classify(req, own_host=""):
    """[{vendor, kind, event, account, params, status}] for one logged request; [] when it's nothing we track.
    A host we don't know that looks like a tracker comes back as vendor "Unrecognised: <host>"."""
    url = req.get("u") or ""
    if IGNORE.search(url):
        return []
    status = "failed" if req.get("f") else req.get("s")
    for vendor, rx, kind, evn, acc in REQUESTS:
        if not rx.search(url):
            continue
        if kind == "event" and isinstance(status, int) and 300 <= status < 400:
            return []   # a redirect: the request it leads to is the call
        if kind == "event" and req.get("t") == "script" and re.search(r"\.js(\?|$)", url):
            kind = "load"
        out = []
        for p in _params(url, req.get("b")):
            out.append({"vendor": vendor, "kind": kind, "event": _event(vendor, evn, p, url) if kind == "event" else "",
                        "account": _account(acc, p, url), "params": p, "status": status})
        return out
    u = urlparse(url)
    if u.hostname and u.hostname != own_host and req.get("t") not in ("script", "image") and TRACKERISH.search(u.path) and not STATIC.search(u.path):
        return [{"vendor": "Unrecognised: " + u.hostname, "kind": "event", "event": "", "account": "", "params": {}, "status": status}]
    return []
