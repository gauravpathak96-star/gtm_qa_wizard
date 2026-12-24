"""The Live vs Preview rules, on a small made-up journey (no browser, no client data).

Run: uv run python tests/test_compare.py"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from gtm_qa_wizard import compare  # noqa: E402

C = "GTM-TEST"
GA4 = "https://www.google-analytics.com/g/collect?v=2&tid=G-TEST1&gcs=G111&en="
META = "https://www.facebook.com/tr/?id=111&ev="
STEPS = ["Before consent", "Home", "Product", "Basket"]


def tag(name, fn="html", status="succeeded", res=None, vars_=None):
    return {"name": name, "id": None, "fn": fn, "status": status, "res": res or {}, "refs": list(vars_ or {}), "vars": vars_ or {}}


def check(tags, triggers, steps, requests, variables=None, errors=None):
    """results.json and requests.json as the runner writes them. steps: {journey: {step: [(event, [tags], [rules])]}}."""
    def build(j):
        out = []
        for n in STEPS:
            evs = [{"c": C, "pg": "p", "eid": i, "name": e, "consent": {}, "tags": t, "rules": r} for i, (e, t, r) in enumerate(steps.get(j, {}).get(n, []))]
            out.append({"name": n, "status": "ok", "url": "https://shop.test/" + n.lower().replace(" ", "-"), "gtm": {"events": evs, "variables": {C: {}}},
                        "js_errors": [{"kind": "uncaught", "text": t, "src": "https://shop.test/app.js:1", "count": 1} for t in (errors or {}).get(j, {}).get(n, [])]})
        return out
    results = {"meta": {"url": "https://shop.test", "debug_stream": True},
               "gtm": {C: {"env": "env-1", "version": "1", "tags": [{"id": i, "name": n, "fn": fn, "def": d} for i, (n, fn, d) in enumerate(tags)],
                           "triggers": triggers, "variables": variables or {}}},
               "steps": build("opt-in"), "optout": {"steps": build("opt-out")}}
    reqs = {j: {n: [{"u": u, "m": "GET", "t": "image", "s": 200} for u in requests.get(j, {}).get(n, [])] for n in STEPS} for j in ("opt-in", "opt-out")}
    return compare.load_check(results, reqs)


PAGE = [{"fn": "eq", "a0": "{{_event}}", "a1": "gtm.js", "neg": 0, "ic": 0}]
PASS = [{"i": 0, "pass": 1, "p": [[1, "gtm.js"]]}]
VIS = [{"fn": "eq", "a0": "{{_event}}", "a1": "gtm.elementVisibility", "neg": 0, "ic": 0}]


def live():
    tags = [("GA4 - view_item", "gaawe", {"eventName": "view_item"}), ("Facebook Pixel - Page View", "html", {"html": "fbq('track','PageView')"}),
            ("Criteo - Product Page", "html", {"html": "criteo_q.push viewItem"}), ("Awin JS", "html", {"html": "dwin1.com"}),
            ("GA4 - chat_icon", "gaawe", {"eventName": "chat_icon"}), ("_implicit_Auto Event Listener (gtm.elementVisibility) Chat Icon", "evl", {"elementSelector": ".chat"})]
    trig = [{"name": "All Pages", "preds": PAGE, "fire": [t[0] for t in tags[:4]], "block": []}, {"name": "Chat Icon", "preds": VIS, "fire": ["GA4 - chat_icon"], "block": []}]
    seen = ("gtm.elementVisibility", [tag("GA4 - chat_icon", "gaawe")], [{"i": 1, "pass": 1, "p": [[1, "gtm.elementVisibility"]]}])
    steps = {"opt-in": {"Product": [("gtm.js", [tag("GA4 - view_item", "gaawe", vars_={"DLV - price": "7.99"}), tag("Facebook Pixel - Page View"), tag("Criteo - Product Page")], PASS)],
                        "Basket": [("gtm.js", [tag("Awin JS")], PASS)]}}
    steps["opt-in"]["Product"].append(seen)
    steps["opt-in"]["Basket"].append(seen)
    reqs = {"opt-in": {"Product": [GA4 + "view_item&ep.value=7.99&ep.currency=GBP", META + "PageView"], "Basket": [GA4 + "view_cart&ep.currency=GBP", GA4 + "page_view", GA4 + "chat_icon"]}}
    return check(tags, trig, steps, reqs, {"DLV - price": {"type": "v", "reads": "dataLayer:ecommerce.price"}},
                 {"opt-in": {"Home": ["widget is not defined"]}})


def preview():
    tags = [("GA4 - Event - View Item", "gaawe", {"eventName": "view_item"}), ("Meta - cHTML - PageView", "html", {"html": "fbq('track','PageView')"}),
            ("Criteo - OneTag - Product Page", "html", {"html": "criteo_q.push viewItem"}), ("Awin - Master", "html", {"html": "dwin1.com"}),
            ("GA4 - Event - Chat Icon", "gaawe", {"eventName": "chat_icon"}), ("_implicit_Auto Event Listener (gtm.elementVisibility) EV - Chat Icon", "evl", {"elementSelector": "#chat-new"})]
    trig = [{"name": "All Pages", "preds": PAGE, "fire": [t[0] for t in tags[:4]], "block": []},
            {"name": "Exclude - Desktop", "preds": [{"fn": "eq", "a0": "{{Is Mobile}}", "a1": "no", "neg": 0, "ic": 0}], "fire": [], "block": ["Criteo - OneTag - Product Page"]},
            {"name": "EV - Chat Icon", "preds": VIS, "fire": ["GA4 - Event - Chat Icon"], "block": []}]
    both = PASS + [{"i": 1, "pass": 1, "p": [[1, "no"]]}]
    steps = {"opt-in": {"Product": [("gtm.js", [tag("GA4 - Event - View Item", "gaawe", vars_={"DLV - ecommerce.price": "undefined"}), tag("Meta - cHTML - PageView")], both)],
                        "Basket": [("gtm.js", [tag("Awin - Master")], PASS)]},
             "opt-out": {"Product": [("gtm.js", [tag("Meta - cHTML - PageView")], PASS)]}}
    reqs = {"opt-in": {"Product": [GA4 + "view_item&epn.value=7.99&ep.currency=GBP", META + "PageView", GA4 + "page_view"], "Basket": [GA4 + "view_cart"]},
            "opt-out": {"Product": [META + "PageView"]}}
    return check(tags, trig, steps, reqs, {"DLV - ecommerce.price": {"type": "v", "reads": "dataLayer:ecommerce.price"}},
                 {"opt-in": {"Product": ["widget is not defined", "fbq is not defined"]}})


def main():
    m = compare.compare(live(), preview(), "shop")
    F = m["findings"]
    has = lambda sev, kind, text: any(f["sev"] == sev and f["kind"] == kind and text in f["title"] for f in F)
    pairs = {p["live"]: p["preview"] for p in m["pairs"]}
    tests = [
        ("renamed tags are paired", pairs.get("Facebook Pixel - Page View") == "Meta - cHTML - PageView" and pairs.get("GA4 - view_item") == "GA4 - Event - View Item"),
        ("a renamed tag that still fires isn't reported", not any("Facebook Pixel" in f["title"] and f["kind"] == "tag-lost" for f in F)),
        ("a tag that stopped firing fails", has("fail", "tag-lost", "Criteo - Product Page")),
        ("…and says which blocking trigger stopped it", any("Exclude - Desktop" in (f.get("why") or "") for f in F)),
        ("text sent as a number isn't a lost value (ep.value → epn.value)", not any("value" in f["title"] and f["kind"] == "value" and f["sev"] == "fail" for f in F)),
        ("a key value that's no longer sent fails", has("fail", "value", "ep.currency")),
        ("a variable that lost its value fails", has("fail", "variable", "DLV - price")),
        ("a tag firing after Reject all in Preview only fails", has("fail", "consent", "Meta - cHTML - PageView")),
        ("a call that only moved to the next step isn't reported", not any("page_view" in f["title"] for f in F)),
        ("an on-screen tag that fired at several steps on Live and never in Preview fails", has("fail", "tag-lost", "GA4 - chat_icon")),
        ("…and names the trigger setting that changed", any("elementSelector: .chat → #chat-new" in (f.get("why") or "") for f in F)),
        ("…its missing call isn't reported a second time", not any(f["kind"] == "call-lost" and "chat_icon" in f["title"] for f in F)),
        ("a JavaScript error new in Preview is flagged", has("review", "error", "fbq is not defined")),
        ("…an error Live's journey shows too isn't", not any("widget is not defined" in f["title"] for f in F)),
    ]
    for name, ok in tests:
        print(("PASS  " if ok else "FAIL  ") + name)
    if not all(ok for _, ok in tests):
        for f in F:
            print("   ", f["sev"], f["kind"], f["vendor"], "|", f["title"], "|", f["where"], "|", f.get("why", ""))
    return 0 if all(ok for _, ok in tests) else 1


if __name__ == "__main__":
    sys.exit(main())
