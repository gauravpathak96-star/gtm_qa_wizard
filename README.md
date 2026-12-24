# gtm-qa-wizard

Regression tests for GTM releases. The same scripted shopping journey runs twice on each brand: once on the **Live** container and once with your **unpublished workspace** loaded (**Preview**). The two runs are then compared step by step, vendor by vendor. A row fails only when tracking actually breaks; renamed tags and timing noise never fail.

A script (Playwright) runs every check in its own browser, so every check does exactly the same steps. You start it from a terminal. Claude is optional: it can help build a site recipe or explain a report, but it never runs a check.

## How it works

The quickest way is the guided run. It asks for the brand, your name and the two Share links, checks them (it refuses a Live link that points at the same preview as the workspace link), saves the release file for you, then runs the live check, the preview check and the report:

```
uv run gtm-qa start
```

A brand that isn't in the list yet needs a site recipe. Type its name at the brand question and `start` says so and creates the recipe with you first (see [Site recipes](#site-recipes)); `gtm-qa add-site <brand>` does the same on its own.

The same steps one at a time, for several brands, re-runs or scripts:

```
gtm-qa add-site <brand>            create the site recipe for a new brand (asks for its URL, then looks at the site)
gtm-qa new <release> --sites a,b   create releases/<release>.toml (one block per brand) and fill it in
gtm-qa run <release> live          every brand on its Live container, before your change
gtm-qa run <release> preview       every brand with your workspace loaded through its Share preview link
gtm-qa report <release>            compare the two and open report.html
```

**Every check runs two journeys per brand,** each in a brand-new browser (a fresh visitor with no cookies):

- **Opt-in:** Accept all on the cookie banner.
- **Opt-out:** Reject all. If the banner has no Reject button, the check uses Cookie settings › Reject All.

**The steps:**

1. **Before consent:** the homepage, with the banner left alone.
2. **Home:** the consent click.
3. **Category, Product, Add to basket, Basket, Checkout.** The product tile is clicked on the category page, not opened by URL. By default it's the **cheapest product on the category page** that can be added to the basket: a cheaper one that's out of stock or needs a variant chosen first is skipped. Set `product = "first"` in the release file to use the recipe's `product_index` tile instead. Live and Preview always test the same product.
4. **Purchase**, only when the release file says `purchase = "yes"`. The browser window opens and the run stops after Checkout. You place the order yourself, then press Enter in the terminal once the confirmation page shows (type `s` and Enter to skip it). That's one real order per journey per check: 4 with both journeys. With `purchase = "no"` (the default) no order is placed.

If the release file has a `guest_checkout_email`, the Checkout step also types it into the site's guest checkout form, declines marketing if the form asks, and clicks Continue as guest (the recipe's `guest_checkout` says where those are). Leave it empty to stop at the checkout start page.

There's a fixed 8-second wait after each step. If a sign-up pop-up covers a tile or button, it's closed and the click is tried again.

**Live only (e.g. after publishing):** run only the live check, then the report:
```
uv run gtm-qa run <release> live
uv run gtm-qa report <release>
```
A brand with no preview check gets a live-only section in the same table format, with Live columns only. With nothing to compare against, a row fails when a vendor sends calls before the consent choice or after Reject all (strictly necessary vendors excepted; Google only when its calls say consent was granted), when Tag Assistant shows a failed tag, or when a call carries a broken value (`[object Object]`, `NaN`, `{}`). No preview link is needed; with `storefront_live_link`, Tag Assistant records the tags fired. `gtm-qa report <release> --live-only` reports the live check alone even where a preview check exists.

**What it records at every step:**

- every request the page sends to a vendor, including events inside request bodies (batched GA4, Meta form data, TikTok JSON);
- dataLayer events, the Google consent state, cookies, the GTM containers that loaded, and a screenshot;
- the value GTM holds for every dataLayer key at the end of the step (what a Data Layer Variable reads), such as ecommerce, currency and page type.

The terminal prints each step as it runs.

**How Preview works:** your GTM Share preview link contains two codes, `gtm_auth` and `gtm_preview`. In the preview check, whenever the site asks Google for that container's `gtm.js`, the tool adds those codes to the request. Google then serves your unpublished workspace instead of the live version, with no Google sign-in and no Tag Assistant. The report shows which version loaded, for example `GTM-TLLKQLXB (PREVIEW env-5824)`.

**Results:**

- `runs/<release>/<brand>/<live|preview>/results.json` and `screenshots/`, one set per check.
- `requests.json` next to each `results.json`: every request the page sent at each step, with its status (emails and hashed IDs redacted).
- `runs/<release>/report.html`, a single file you open in any browser. See "The Live vs Preview report" below.

  The first check's product is reused by the second, so both test the same item.

## Setup (once per computer)

Company Macs inspect downloads with Aikido, and the built-in macOS Python can't read its certificates. So setup uses `uv`, which installs its own Python and uses the Mac's certificate store. If `uv` isn't installed, ask IT.

```
git clone git@github.com:gauravpathak96-star/gtm_qa_wizard.git
cd gtm_qa_wizard
uv sync --native-tls
uv run playwright install chromium
uv run gtm-qa check-setup
```

`check-setup` should end with "Ready to run tests". Never get around a certificate error by switching off certificate checks. If Aikido blocks a package, use **Request Access** in the Aikido app.

## Testing a release

1. Create the release file, one brand per site recipe:
   ```
   uv run gtm-qa new thg-consent-fix --sites myprotein,lookfantastic
   ```
2. Open `releases/thg-consent-fix.toml` and fill it in:
   - your name;
   - for each brand, its GTM Share links. Every brand has its own containers, so each needs its own links:
     - `storefront_preview_link`: the workspace (GTM › Preview › Tag Assistant › ⋮ › Share). If the site uses one container for the whole site, this is the only one you need.
     - `storefront_live_link`: the published live version (GTM › Versions › the live version › Preview › Share). Optional: it lets Tag Assistant record which tags fired.
     - `checkout_preview_link` and `checkout_live_link`: only when checkout uses a separate container. Leave them empty otherwise.

   Each field has a `# =====` header saying what goes in it. Older release files with `preview_links` / `live_links` still work.
3. Check it, then run both checks and the report:
   ```
   uv run gtm-qa check thg-consent-fix
   uv run gtm-qa run thg-consent-fix live
   uv run gtm-qa run thg-consent-fix preview
   uv run gtm-qa report thg-consent-fix
   ```

Useful options:

- `--only myprotein` re-runs one brand.
- `--headed` shows the browser window while it runs.
- `uv run gtm-qa list` shows every release and how far it has got.

Each brand takes about 2 minutes per check, so 6 brands take about 25 minutes for both checks.

### Noise test: how far to trust a report

```
uv run gtm-qa run <release> preview --without-workspace
```

This runs the preview check on the live container, so the report compares Live with Live. Anything that fails there is noise, not a break.

When a noise test finds events that differ between two identical runs, the report command names them and suggests adding them to `noise_events` in the site's recipe. Those events are typically on-screen widgets or timers. LookFantastic's chat icon, `GA4:ring_icon_viewed`, is one. Once listed, they're left out of every report for that site and shown under "Not compared", so nothing is hidden silently. You decide what goes in the list.

With that one event listed, LookFantastic's noise test gives 0 failed of 142 checked.

### Optional: container exports

To pair renamed and re-created tags and to list settings changes, add each brand's exports to the release file:

- `exports_before`: the live version export (GTM › Versions › the live version › Export).
- `exports_after`: the workspace export (Admin › Export Container).

Release files and results stay on your computer. They're git-ignored because preview links give access to your workspace, and results contain client data.

## Site recipes

`sites/<site>.json` describes how to click through a site. Every check follows it exactly. It holds:

- `url`: the homepage;
- the cookie banner's Accept and Reject buttons;
- `journey`: the category page, the product tile selector, and the Add to basket and Checkout buttons;
- optionally, `product_index`, the tile to use when the release says `product = "first"`;
- optionally, `price_selector`, the CSS selector of the price inside a product tile, if the cheapest pick can't find prices;
- `noise_events`: events a noise test showed differ between identical runs (see above).

### A new brand: `gtm-qa add-site`

When a brand has no recipe, `start`, `new`, `check` and `run` say so. In a terminal, `start` and `new` offer to create it on the spot; `add-site` creates it at any time:

```
uv run gtm-qa add-site espa            # add --headed to watch the browser
```

It asks three things: the brand's name for the report, the homepage URL, and the URL of a category page (Enter to have one looked for in the site's menu). It then visits the site once as a fresh visitor, about half a minute, and works out the rest:

| Step | What it looks for |
|---|---|
| Homepage | the GTM containers on the site, and whether `gtm.js` comes from the site's own domain (then that address is added to `gtm_loader_patterns`) |
| Cookie banner | OneTrust, Cookiebot, Didomi, Usercentrics, TrustArc, Osano, CookieYes, Complianz, Shopify's, or any banner with plainly worded Accept and Reject buttons |
| Category | the links that are products: a link counts when the nearest block around it that holds a price holds only that product |
| Product | the Add to basket / bag / cart button, on the cheapest product that has it enabled; it is clicked |
| Basket | the basket page, from the site's own basket link or the usual addresses |
| Checkout | the Checkout button; it is clicked once, to see where it leads, whether checkout loads a different GTM container, and whether there's a guest checkout form |

What it can't find, it asks for: it tells you which button, you paste its CSS selector, and it tries it on the page that's open. If you skip a question, the recipe is saved with a `_todo` list and no release runs on it until those are filled in. Nothing is typed into a form, no order is placed, and a CAPTCHA is never solved (`--headed` waits for you to solve it). The cookie banner is closed with Reject where there is one.

Checked against two existing recipes (it arrived at the same selectors and URLs) and by running a full live check on a recipe it wrote. It has not been tried on a site outside the THG platform; the made-up shop in `tests/test_sitewizard.py` is the only cover for unbranded banners and unknown layouts.

### Fixing a recipe

When a site changes and a step fails, the screenshots show where it stopped, and the saved trace shows the click that didn't land. Fix the recipe, then run both checks again with the fixed recipe. `sites/_template.json` shows every field.

Recipes so far: myprotein, lookfantastic, christophe-robin, myvitamins, cult-beauty, mankind.

## The Live vs Preview report

`gtm-qa report <release>` compares the two checks (`gtm_qa_wizard/compare.py`) and writes one page:

- **Counts at the top:** to fix, to review, fixed, unchanged. Click one to hide or show that group.
- **What changed:** one line per difference, grouped across steps ("GA4: ep.page_category changed · Opt-in: 4 steps"). Open a line for the reason, the values on each side, and buttons that jump to the step. Filter by journey, vendor or search text; "Copy findings" puts the list on the clipboard as text.
- **Step by step:** pick a journey (opt-in or opt-out) and a step. Each vendor lists the tags that fired and the calls it received, Live next to Preview. Click a tag for the event it fired on, the trigger that fired it with every condition and the value it saw (✓ or ✗), its blocking triggers, the consent state when it fired, the variables it read and its settings as resolved. Click a call for its parameters. Screenshots of both checks are under each step.
- **How tags were paired:** every Live tag and the Preview tag it was matched to.

**Tags are paired before anything is judged,** because a clean-up release renames or re-creates most of them. A tag is paired by its name, then its GTM tag ID, then by what it is and does: same vendor, same type, similar settings, firing at the same steps. A renamed tag that still fires is "same". If a pair is wrong, set it yourself under the brand in the release file:

```toml
pairs = { "Old tag name" = "New tag name" }
```

**How a difference is judged:**

| | When |
|---|---|
| **Fail** | A tag that fired on Live has no counterpart firing in Preview. A tag fails in Preview only. A vendor stops getting a call. A key value (value, currency, items, IDs) is lost or broken. A variable had a value when the tag fired on Live and has none in Preview. Something new fires before the consent choice or after Reject all. |
| **Review** | A new tag or call. A tag that fires on another event or another number of times. A value that changed. A tag that stopped firing while its vendor still gets the same calls. A step the two checks didn't finish the same way. |
| **Fixed** | A tag that failed on Live and succeeds in Preview; a broken value that's right in Preview. |

**Not counted:** heartbeat pings, scroll and engagement events, promotion events (the promotions on a page differ between visits), values that differ on every visit (session and visitor IDs, timestamps), text sent as a number (`ep.value` → `epn.value`), and a tag or call that only moved to the step before or after (a late request lands in the next step). Under consent mode a Google tag may start without consent, so a Google tag is judged by the calls it sends.

**On-screen triggers** (Element Visibility, Scroll Depth, Timer, clicks) differ from run to run, so a tag on one that misses a step isn't counted. But when such a tag fired at two or more steps on Live and its counterpart never fires anywhere in Preview, it's a Fail, and the report names the trigger setting that changed. In testing this found a tag whose Element Visibility selector had been changed in the workspace to one that matched nothing on the pages tested.

**When a tag didn't fire, the report says why,** from the triggers the container evaluated: the blocking trigger that passed, the condition that wasn't met and the value it saw, or that none of its trigger events happened on that step.

`gtm-qa report <release> --classic` writes the previous report (tags matched by exact name) to `report-classic.html`. A live-only report still uses it.

**One run is one sample.** A site doesn't behave identically twice: in testing, one of four runs lost a GA4 `view_cart` after Reject all that the others sent. Before acting on a Fail, check that it's there on a second run, or run the noise test below.

## What the report can and can't see

**Vendor calls:** what reached each vendor, at every step of both journeys: calls, events and the key parameters (value, currency, items, IDs).

**Key values:** dataLayer values that carry tracking data (value, price, currency, items and item IDs, transaction ID, pixel and account IDs, consent). These fail when they're empty, broken or different in Preview. Values that change on every visit, such as visitor IDs and timestamps, are left out.

**Likely cause:** with the container exports loaded, every failed row names the tag that most likely caused it. That's a tag of the same vendor whose name matches the event that broke. The row shows:

- the tag's old and new names;
- the trigger before and after;
- the settings that changed.

For MYP_NC, for example: "Pinterest - Search → Pinterest - Pixel - Search. Trigger was: Custom event view_item_list. Trigger now: elysiumEvent on /search/ only". It's labelled "likely" because it's matched from the exports, not seen firing.

**Tags fired:** when a brand has both a workspace Share link (`storefront_preview_link`) and a Share link of the published live version (`storefront_live_link`), each journey connects Tag Assistant in the tool's own browser. It follows one container per run: the storefront's, or the checkout's when only the checkout has both links. If a live link has no site URL in it, the tool adds the homepage so Tag Assistant can connect. No sign-in or remote debugging is needed.

- **Page steps** record the tags fired on that page.
- **In-page steps** (the consent click, Add to basket, the Checkout click) record only the tags that action added.

**Where the tag data comes from:** in debug mode the container sends Tag Assistant a full account of what it does: its tags, triggers and variables, and for every event which triggers passed (each condition with the value it saw), which tags started and with what settings, and every variable's value. The tool records that stream as it arrives (`capture/debug-stream.js`), so it needs no clicking through Tag Assistant's screen. If the stream is missing, it falls back to reading the tag names from the screen, and the report says triggers and variables weren't recorded.

To get a live-version link: GTM › Admin › Environments › Live › Share Preview. The Preview button's own link is no use for Live: every user has one quick-preview slot per container, and it serves whichever workspace was previewed last.

**CAPTCHA:** if a step ends on a CAPTCHA (Mankind's guest checkout shows a reCAPTCHA), the step is marked incomplete and isn't compared. The tool never solves one. With `--headed` it waits for you to solve it in the window.

## What Playwright does for the run

The tool is a browser harness: Playwright launches Chromium, the recipe's steps drive it, and the run collects what each step produced. What it uses:

| Playwright feature | Used for |
|---|---|
| A new browser context per journey | A fresh visitor every time: no cookies, no cache, no earlier consent. |
| Request routing | Adding your Share link's codes to the `gtm.js` request, so your workspace loads with no sign-in. |
| Request and response events | Every request of every step, with its status, in `requests.json`. |
| Init scripts | The capture script on the site, and the debug-stream reader in the Tag Assistant tab. |
| Console and page-error events | **JavaScript errors per step.** An uncaught exception or `console.error` that no step of Live's journey shows is listed as "New JavaScript error in Preview" (to review): a tag's script, or code it calls, now throws. |
| Tracing | **A trace of every journey, kept when a step doesn't finish** (`trace-<journey>.zip` next to the results; the run prints the command to open it). It replays each action with a screenshot strip, the network and the console. `--trace` keeps every journey's, with page snapshots. |
| Screenshots | One per step, per check. |
| Headed mode (`--headed`) | Watching a run, paying in a purchase test, solving a CAPTCHA yourself. |

Kept fixed on purpose: the steps come from the recipe, not from an AI deciding what to click, because Live and Preview must do exactly the same thing for a difference to mean anything.

**Tag Assistant runs in both checks or in neither.** Its debug mode changes how some tags behave. On LookFantastic, a preview check with Tag Assistant against a live check without it showed 14 failures; with neither using it, there was 1. So without a live-version link, Tag Assistant is skipped in both checks and the run says so. `--no-tag-assistant` turns it off.

## Tests

```
uv run python tests/test_compare.py
uv run python tests/test_sitewizard.py
uv run python tests/test_report.py
```

`test_sitewizard.py` runs `add-site` in a real browser against a made-up shop served from memory (no network): an unbranded cookie banner, a category found from the menu, product links told apart from menu links, an out-of-stock cheapest product skipped, the basket and Checkout found, a different GTM container on checkout pointed out, an unrecognised button asked for, and a skipped question saved as `_todo`.

`test_compare.py` checks the Live vs Preview rules on a small made-up journey: renamed tags are paired, a lost tag fails and names its blocking trigger, `ep.value` → `epn.value` isn't a failure, a lost variable fails, a tag after Reject all fails, a call that only moved a step isn't reported, an on-screen tag that never fires in Preview fails and names the changed setting, and a JavaScript error new in Preview is flagged.

`test_report.py` checks that the classic report reproduces the MYP_NC release: 3 failed of 123 checked. The data is client data, so it's kept outside git, in `tests/fixtures/`, and the test skips without it.

## Build status

| Step | What | Status |
|---|---|---|
| 1 | Project, install, `gtm-qa` command, release files | Done |
| 2 | Runner: both journeys, fresh visitor, preview loading, progress output, several brands per release | Done |
| 3 | Report: comparison and export matching, checked against MYP_NC and a LookFantastic noise test | Done |
| 4 | Recipes for MyProtein, Christophe Robin, Myvitamins, Cult Beauty and Mankind | Done |
| 5 | A teammate installs and runs it from this README alone | To do |

Later: reading Tag Assistant from your own Chrome, and Claude-assisted recipe repair.

## Change notes

Every change adds an entry to `CHANGELOG.md`.
