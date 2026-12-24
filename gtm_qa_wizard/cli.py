"""The gtm-qa command.

  gtm-qa start                                           guided: answer a few questions, it runs live, preview and the report
  gtm-qa add-site <brand>                                guided: create the site recipe for a new brand
  gtm-qa new <release> --sites myprotein,lookfantastic   create a release file to fill in
  gtm-qa list                                            releases and how far each has got
  gtm-qa check <release>                                 check the release file before running
  gtm-qa check-setup                                     check this computer can run the tests
  gtm-qa run <release> live|preview [--only <site>]      run one check on every brand
  gtm-qa report <release> [--live-only] [--classic]      compare live and preview (or report live alone), open report.html
"""
import argparse
import json
import re
import subprocess
import sys
from datetime import datetime

from . import __version__, release


def ask(q, default="", check=None):
    """One question on the terminal; asked again until check(answer) returns no error."""
    while True:
        v = input(f"{q}{f' [{default}]' if default else ''}: ").strip() or default
        err = check(v) if check else ""
        if not err:
            return v
        print(f"  ✗ {err}")


def no_recipe(site, headed=False):
    """Say the brand has no site recipe and create it with the tester. True when it's ready to run."""
    from . import sitewizard
    print(f"\n✗ No site recipe for \"{site}\" yet (recipes so far: {', '.join(release.site_names()) or 'none'}).")
    print("  A recipe tells the tool how to click through the site: its homepage, cookie banner, a category page, and the Add to basket and Checkout buttons.")
    if not ask("  Create it now? (Y/n)", "y").lower().startswith("y"):
        print(f"  Later: uv run gtm-qa add-site {site}")
        return False
    return bool(sitewizard.wizard(site, headed=headed, ask=ask))


def cmd_add_site(a):
    from . import sitewizard
    if not sys.stdin.isatty() and not a.script:
        print("  ✗ gtm-qa add-site asks questions, so it needs a terminal.")
        return 1
    site = sitewizard.wizard(a.site or "", headed=a.headed, ask=ask)
    if not site:
        return 1
    print("Next: uv run gtm-qa start   (it now lists this brand)")
    return 0


def cmd_new(a):
    sites = [x.strip() for x in a.sites.split(",") if x.strip()]
    missing = [x for x in sites if x not in release.site_names()]
    if missing and sys.stdin.isatty():
        missing = [x for x in missing if not no_recipe(x)]
    p = release.create(a.release, sites)
    print(f"Created {p.relative_to(release.ROOT)} with {len(sites)} brand(s): {', '.join(sites)}")
    if missing:
        print(f"! Still no site recipe for: {', '.join(missing)}. Create one with: uv run gtm-qa add-site <brand>")
    print("Open it, paste each brand's GTM Share links (storefront, and checkout if it's a separate container) and your name, then run:")
    print(f"  uv run gtm-qa check {a.release}")


def cmd_start(a):
    """Guided run: asks for the brand and the two Share links, writes the release file, then runs the
    live check, the preview check and the report."""
    from .runner import parse_preview
    if not sys.stdin.isatty() and not a.script:
        print("  ✗ gtm-qa start asks questions, so it needs a terminal. Use gtm-qa new / run / report in scripts.")
        return 1

    def link(must):
        def check(v):
            if not v:
                return "This link is needed." if must else ""
            try:
                parse_preview(v)
            except ValueError:
                return "That isn't a Share link (no gtm_auth / gtm_preview). Copy the whole link."
            return ""
        return check

    sites = release.site_names()
    print("GTM regression test: Live against your workspace.\n")
    print("Brands: " + "  ".join(f"{i + 1}) {x}" for i, x in enumerate(sites)))
    print("For a brand that isn't listed, type its name (lower-case, e.g. espa): its site recipe is created with you first.")
    def pick(v):
        from .sitewizard import SITE_RE
        bad = [x for x in re.split(r"[,\s]+", v) if x and not (x in sites or (x.isdigit() and 0 < int(x) <= len(sites)) or (not x.isdigit() and SITE_RE.match(x)))]
        return f"Not a brand: {', '.join(bad)}. Use a number from the list, or a lower-case name (letters, numbers, -)." if bad or not v else ""
    chosen = [sites[int(x) - 1] if x.isdigit() else x for x in re.split(r"[,\s]+", ask("Which brand(s)? Numbers or names, comma-separated", check=pick)) if x]
    for site in chosen:
        if site not in sites and not no_recipe(site, a.headed):
            print("  ✗ Stopped: the test can't run without that recipe.")
            return 1
    name = ask("Name for this test (lower-case, e.g. mankind-cleanup)", f"{chosen[0]}-{datetime.now():%Y%m%d}",
               lambda v: "" if release.NAME_RE.match(v) and not release.path_of(v).exists() else
               ("That name is taken: pick another." if release.path_of(v).exists() else "Use lower-case letters, numbers, - and _."))
    top = {"tester": ask("Your name (for the report)"), "note": ask("What changed in the workspace? (one line, optional)")}
    brands = []
    for site in chosen:
        print(f"\n{site}")
        print("  Workspace link: GTM › your workspace › Preview › in Tag Assistant ⋮ › Share › copy.")
        pv = ask("  Paste the WORKSPACE Share link", check=link(True))
        print("  Live link: GTM › Admin › Environments › Live › Actions › Share Preview › copy.")
        def live_ok(v, pv=pv):
            err = link(True)(v)
            if not err and parse_preview(v)["gtm_preview"] == parse_preview(pv)["gtm_preview"]:
                return ("This is the same preview as the workspace link, so both checks would load the same version. "
                        "Take the Live link from Admin › Environments › Live › Share Preview.")
            return err
        lv = ask("  Paste the LIVE Share link", check=live_ok)
        b = {"storefront_preview_link": pv, "storefront_live_link": lv}
        if ask("  Does checkout use a different GTM container? (y/N)", "n").lower().startswith("y"):
            b["checkout_preview_link"] = ask("  Paste the checkout WORKSPACE Share link", check=link(True))
            b["checkout_live_link"] = ask("  Paste the checkout LIVE Share link (optional)", check=link(False))
        brands.append(b)
    top["guest_checkout_email"] = ask("\nGuest checkout email, to go one page further into checkout (optional, Enter to skip)")
    release.create(name, chosen)
    p = release.fill(name, top, brands)
    print(f"\nSaved {p.relative_to(release.ROOT)} (edit it later for purchase tests and other options).")
    if cmd_check(argparse.Namespace(release=name)):
        return 1
    if not ask("Run the live check, the preview check and the report now? About "
               f"{len(chosen) * 5} minutes (Y/n)", "y").lower().startswith("y"):
        print(f"Later: uv run gtm-qa run {name} live, then run {name} preview, then report {name}")
        return 0
    for check in release.CHECKS:
        print()
        if cmd_run(argparse.Namespace(release=name, check=check, only=None, headed=a.headed, without_workspace=False, no_tag_assistant=False, trace=False)):
            return 1
    print()
    return cmd_report(argparse.Namespace(release=name, no_open=False, live_only=False, classic=False))


def cmd_list(a):
    names = release.all_names()
    if not names:
        print("No releases yet. Create one with: uv run gtm-qa new <release> --site <site> --url <homepage>")
        return
    for n in names:
        try:
            sites = [b["site"] for b in release.load(n)["brands"]]
        except Exception:
            sites = []
        done = {c: sum((release.RUNS / n / s / c / "results.json").exists() for s in sites) for c in release.CHECKS}
        rep = (release.RUNS / n / "report.html").exists()
        print(f"  {n:34} {len(sites)} brand(s) · live {done['live']}/{len(sites)} · preview {done['preview']}/{len(sites)} · report {'yes' if rep else 'no'}")


def cmd_check(a):
    rel = release.load(a.release)
    probs = release.problems(rel)
    for lvl, msg in probs:
        print(f"  {'✗' if lvl == 'error' else '!'} {msg}")
    if any(l == "error" for l, _ in probs):
        print("Fix the ✗ items above in " + str(release.path_of(a.release).relative_to(release.ROOT)))
        return 1
    print(f"✓ {a.release} is ready: {', '.join(b['site'] for b in rel['brands'])} · journeys {', '.join(rel['journeys'])}")


def cmd_check_setup(a):
    ok = True
    print(f"  ✓ Python {sys.version.split()[0]}")
    try:
        from playwright.sync_api import sync_playwright
        print("  ✓ Playwright installed")
    except ImportError:
        print("  ✗ Playwright missing: run  uv sync")
        return 1
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            b.close()
        print("  ✓ Chromium browser installed")
    except Exception as e:
        ok = False
        print("  ✗ Chromium can't start: run  uv run playwright install chromium")
        print("    (" + str(e).splitlines()[0][:160] + ")")
    sites = sorted(p.stem for p in release.SITES.glob("*.json") if not p.stem.startswith("_"))
    print(f"  ✓ Site recipes: {', '.join(sites) or 'none yet'}")
    print("Ready to run tests." if ok else "Fix the ✗ items above.")
    return 0 if ok else 1


def cmd_run(a):
    from . import runner
    rel = release.load(a.release)
    only = [x.strip() for x in (a.only or "").split(",") if x.strip()]
    if only:
        unknown = [x for x in only if x not in [b["site"] for b in rel["brands"]]]
        if unknown:
            print("  ✗ not in this release: " + ", ".join(unknown))
            return 1
        rel["brands"] = [b for b in rel["brands"] if b["site"] in only]
    check = "preview" if a.check == "preview" else "live"
    errs = [m for l, m in release.problems(rel, None if a.without_workspace else check) if l == "error"]
    if errs:
        for m in errs:
            print("  ✗ " + m)
        return 1
    if a.without_workspace:
        if check != "preview":
            print("  ✗ --without-workspace only applies to the preview check")
            return 1
        for b in rel["brands"]:
            b["preview_links"] = []
        print("Noise test: the preview check runs on the LIVE container, so the report compares Live with Live.\n"
              "Any failure in that report is noise, not a break.")
    n = len(rel["brands"]) * len(rel["journeys"])
    print(f"{a.release} · {check} check · {len(rel['brands'])} brand(s) × {len(rel['journeys'])} journeys "
          f"(about {n} min)")
    res = runner.run_check(a.release, "live" if check == "live" else "preview", headed=a.headed,
                           only=[b["site"] for b in rel["brands"]], log=print,
                           no_preview=a.without_workspace, no_ta=a.no_tag_assistant, trace=a.trace)
    bad = [s for s, r in res.items() if not r["ok"]]
    print(f"\nDone: {len(res) - len(bad)} of {len(res)} brand(s) completed every step." +
          (f" Steps didn't complete on: {', '.join(bad)} (see the screenshots in runs/{a.release}/<brand>/{check}/)." if bad else ""))
    other = "preview" if check == "live" else "live"
    if all((release.RUNS / a.release / s / other / "results.json").exists() for s in res):
        print(f"Next: uv run gtm-qa report {a.release}")
    elif check == "live":
        print(f"Next: uv run gtm-qa run {a.release} preview   (to compare with your workspace)\n"
              f"  or: uv run gtm-qa report {a.release}          (a live-only report, e.g. after publishing)")
    else:
        print(f"Next: uv run gtm-qa run {a.release} live")
    return 0


def cmd_report(a):
    from . import report
    rel = release.load(a.release)
    res = None if (a.live_only or a.classic) else report.build_compare(a.release)
    if res:
        out, brands = res
        print(f"Report: {out.relative_to(release.ROOT)}")
        for b in brands:
            if b.get("skipped"):
                print(f"  – {b['site']:16} {b['skipped']}")
                continue
            s = b["summary"]
            print(f"  {'✗' if s['fail'] else '✓'} {b['site']:16} {s['fail']} to fix · {s['review']} to review · {s['fixed']} fixed")
            for f in [f for f in b["findings"] if f["sev"] == "fail"][:12]:
                where = " · ".join(f"{j}: {', '.join(st) if len(st) < 4 else str(len(st)) + ' steps'}" for j, st in f["where"].items())
                print(f"      ✗ {('[' + f['vendor'] + '] ') if f['vendor'] else ''}{f['title']}  ({where})")
            if not b["stream"]:
                print("      note: recorded without GTM's debug data, so no triggers or variables. Run both checks again to get them.")
        if not a.no_open:
            subprocess.run(["open", str(out)], check=False)
        return 0
    out = report.build(a.release, live_only=a.live_only, classic=a.classic)
    print(f"Report: {out.relative_to(release.ROOT)}")
    for s in report.summary(out) or []:
        if s["status"] == "skip":
            print(f"  – {s['site']:16} not compared yet: run both checks")
        else:
            print(f"  {'✗' if s['failed'] else '✓'} {s['site']:16} {s['failed']} failed of {s['checked']} checked"
                  + (" (live only)" if s.get("mode") == "live-only" else "")
                  + (f" · {'; '.join(s['notes'])}" if s["notes"] else ""))
            if s.get("noise_suggest"):
                print(f"    Noise test: these differ between two identical runs of {s['site']}. If they're timing or")
                print(f"    on-screen events, add them to \"noise_events\" in sites/{s['site']}.json: {json.dumps(s['noise_suggest'])}")
    if not a.no_open:
        subprocess.run(["open", str(out)], check=False)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="gtm-qa", description="Regression tests for GTM releases: the same journey on Live and Preview, compared step by step.")
    ap.add_argument("--version", action="version", version=f"gtm-qa-wizard {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("new", help="create a release file to fill in")
    p.add_argument("release", help="short name, e.g. thg-consent-fix")
    p.add_argument("--sites", required=True, help="site recipes from sites/, comma-separated, e.g. myprotein,lookfantastic")
    p.set_defaults(fn=cmd_new)
    p = sub.add_parser("add-site", help="guided: create the site recipe for a new brand (asks for its URL, then looks at the site)")
    p.add_argument("site", nargs="?", help="short lower-case name for the brand, e.g. espa")
    p.add_argument("--headed", action="store_true", help="show the browser window while the site is looked at")
    p.add_argument("--script", action="store_true", help=argparse.SUPPRESS)
    p.set_defaults(fn=cmd_add_site)
    p = sub.add_parser("start", help="guided: answer a few questions, then it runs live, preview and the report")
    p.add_argument("--script", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--headed", action="store_true", help="show the browser window while it runs")
    p.set_defaults(fn=cmd_start)
    p = sub.add_parser("list", help="releases and how far each has got")
    p.set_defaults(fn=cmd_list)
    p = sub.add_parser("check", help="check a release file before running")
    p.add_argument("release")
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("check-setup", help="check this computer can run the tests")
    p.set_defaults(fn=cmd_check_setup)
    p = sub.add_parser("run", help="run one check: live (before the change) or preview (with your workspace)")
    p.add_argument("release")
    p.add_argument("check", choices=release.CHECKS)
    p.add_argument("--only", help="run only these brands, comma-separated (e.g. to re-run one)")
    p.add_argument("--headed", action="store_true", help="show the browser window while it runs")
    p.add_argument("--without-workspace", action="store_true",
                   help="noise test: run the preview check on the live container, so Live is compared with Live")
    p.add_argument("--no-tag-assistant", action="store_true", help="don't connect Tag Assistant (no tag data, slightly faster)")
    p.add_argument("--trace", action="store_true",
                   help="keep a full Playwright trace of every journey (trace-<journey>.zip), not only of one where a step didn't finish")
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("report", help="compare live and preview and open the report")
    p.add_argument("release")
    p.add_argument("--no-open", action="store_true", help="don't open the report in the browser")
    p.add_argument("--live-only", action="store_true", help="report the live check on its own, even where a preview check exists")
    p.add_argument("--classic", action="store_true", help="the previous report (compared by exact tag name), written to report-classic.html")
    p.set_defaults(fn=cmd_report)
    a = ap.parse_args(argv)
    try:
        return a.fn(a) or 0
    except ValueError as e:
        print("✗ " + str(e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
