"""gtm-qa add-site, on a made-up shop served from memory (a real browser, no network, no client data).

Run: uv run python tests/test_sitewizard.py"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from gtm_qa_wizard import sitewizard  # noqa: E402

BASE = "https://shop.test"
NAV = '<header><nav><a href="/account/login">Sign in</a><a href="/help">Help</a><a href="/c/skincare/">Skincare</a><a href="/bag">Bag</a></nav></header>'
GTM = "<script>window.google_tag_manager = {'%s': {}};</script>"
BANNER = ('<div id="cookies"><button onclick="this.parentElement.remove()">Accept All Cookies</button>'
          '<button onclick="this.parentElement.remove()">Reject All</button></div>')
PRICES = [("soap", "4.00"), ("balm", "1.50"), ("oil", "12.00"), ("mask", "9.99"), ("serum", "25.00"), ("cream", "18.50")]


def shop(add_button):
    """The shop's pages by path. The cheapest product (balm) is out of stock."""
    tiles = "".join(f'<li class="card"><a class="card-link" href="/item/{n}/"><img alt=""></a><a class="card-link" href="/item/{n}/">{n.title()}</a>'
                    f'<span class="price">£{p}</span></li>' for n, p in PRICES)
    pages = {"/": GTM % "GTM-TEST1" + NAV + BANNER + "<h1>Shop</h1>",
             "/c/skincare/": NAV + f"<ul>{tiles}</ul>",
             "/bag": NAV + '<main id="bag"></main><script>if (localStorage.bag) document.getElementById("bag").innerHTML = '
                           '\'<p>1 item</p><a class="go" href="/checkout/start">Checkout securely</a>\';</script>',
             "/checkout/start": GTM % "GTM-CHK1" + '<form><input id="guestEmail" type="email"></form>'}
    for n, p in PRICES:
        pages[f"/item/{n}/"] = NAV + f'<h1>{n.title()}</h1><span class="price">£{p}</span>' + add_button.replace("<button", "<button disabled" if n == "balm" else "<button")
    return pages


def serve(pages):
    def setup(ctx):
        def handle(route):
            path = route.request.url[len(BASE):].split("?")[0] or "/"
            if route.request.url.startswith(BASE) and path in pages:
                return route.fulfill(status=200, content_type="text/html", body="<!doctype html><html><body>" + pages[path] + "</body></html>")
            route.fulfill(status=404, content_type="text/html", body="Not found")
        ctx.route("**/*", handle)
    return setup


def run(add_button, answers=None, category=""):
    lines, asked = [], []
    def ask(q):
        asked.append(q)
        return next((v for k, v in (answers or {}).items() if k in q), "")
    found, todo = sitewizard.probe(BASE, category, log=lines.append, ask=ask, wait_s=0.2, setup=serve(shop(add_button)))
    return sitewizard.build("Shop", found, todo, BASE), found, todo, lines, asked


def main():
    r, f, todo, lines, asked = run('<button class="btn" onclick="localStorage.bag = 1">Add to bag</button>')
    j = {e["name"]: e.get("url") or e.get("selector") for e in r["journey"]}
    tests = [
        ("the homepage and its GTM container are read", r["url"] == BASE and f["containers"] == ["GTM-TEST1"]),
        ("an unbranded cookie banner's Accept and Reject buttons are found", r["cookie_banner_accept"] == ["button:has-text('Accept All Cookies')"]
         and r["cookie_banner_reject"] == ["button:has-text('Reject All')"]),
        ("a category page is found from the menu, skipping Sign in and Help", j["Category"] == "{base_url}/c/skincare/"),
        ("the product link's selector is worked out, menu links left out", j["Product"] == "a.card-link" and len(f["products"]) == 6 and f["priced"] == 6),
        ("the out-of-stock cheapest product is skipped for the next cheapest", f["product"] == BASE + "/item/soap/"),
        ("the Add to basket button is found by its wording", j["Add to basket"] == "button:has-text('Add to bag')"),
        ("the basket page is found from the site's own link", j["Basket"] == "{base_url}/bag"),
        ("the Checkout button is found and clicked", j["Checkout"] == "a:has-text('Checkout securely')" and f["checkout_url"] == BASE + "/checkout/start"),
        ("a different GTM container on checkout is pointed out", any("GTM-CHK1" in x for x in lines)),
        ("the guest checkout form is recorded", r.get("guest_checkout", {}).get("email") == "#guestEmail"),
        ("nothing was asked and nothing is left to fill in", not asked and not todo and "_todo" not in r),
    ]
    odd = '<button id="buy-now" onclick="localStorage.bag = 1">Get it</button>'
    r, f, todo, lines, asked = run(odd, {"Add to basket button": "#buy-now"}, BASE + "/c/skincare/")
    tests += [
        ("an unrecognised Add to basket button is asked for, and the answer is used", any("Add to basket button" in q for q in asked)
         and r["journey"][2]["selector"] == "#buy-now" and r["journey"][4]["selector"] == "a:has-text('Checkout securely')" and not todo),
    ]
    r, f, todo, lines, asked = run(odd, {}, BASE + "/c/skincare/")
    tests += [
        ("skipping that question saves an unfinished recipe that lists what's missing", len(todo) == 3 and r["_todo"] == todo
         and r["journey"][1]["selector"] == "a.card-link" and r["journey"][2]["selector"] == ""),
    ]
    for name, ok in tests:
        print(("PASS  " if ok else "FAIL  ") + name)
    if not all(ok for _, ok in tests):
        print("\n".join(lines), "\n", r, "\n", todo)
    return 0 if all(ok for _, ok in tests) else 1


if __name__ == "__main__":
    sys.exit(main())
