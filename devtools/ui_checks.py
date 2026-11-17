"""
The app's window, driven in a real browser (Playwright) against devtools/mock_ollama.py and the small test Wikipedia.
Each check starts its own mock Ollama and app server. Screenshots go to $WIKIAI_SHOTS (default: a temp folder).

    pip install playwright && python -m playwright install chromium      (once; or set CHROME_PATH)
    python devtools/ui_checks.py                  all checks
    python devtools/ui_checks.py plan download    only these

Checks: smoke, links, plan, render, download, offline.
"""

import shutil
import sys
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

import common

APP_PORT, MOCK_PORT = 8765, 11600
B = ""  # the running app's address, set by run()
RESULTS = []


def check(ok, label, detail=""):
    RESULTS.append(bool(ok))
    print(f"  {'OK  ' if ok else 'FAIL'} {label}" + (f": {detail}" if detail else ""))


def page(p, width=1400, height=900):
    browser = common.launch_browser(p)
    pg = browser.new_page(viewport={"width": width, "height": height})
    errors = []
    pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    pg.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
    return browser, pg, errors


def shot(pg, name, **kw):
    common.SHOTS.mkdir(parents=True, exist_ok=True)
    pg.screenshot(path=str(common.SHOTS / name), **kw)


def ask(pg, text):
    n = pg.locator(".bot").count()
    pg.fill("#input", text)
    pg.keyboard.press("Enter")
    pg.wait_for_function(f"document.querySelectorAll('.bot').length === {n + 1}")
    pg.wait_for_selector("#send:not(.stop)", timeout=30000)


def smoke(p):
    """Main Page, links, asking, follow-ups, History: search, reopen, rename, delete."""
    browser, pg, errors = page(p)
    pg.goto(B)
    frame = pg.frame_locator("#frame")
    frame.locator("#banner").wait_for()
    check(frame.locator("h2").count() >= 3, "Main Page sections", str(frame.locator("h2").all_inner_texts()))
    frame.locator("#mp-otd a, .mp-body a", has_text="Analytical Engine").first.click()
    pg.wait_for_function("document.querySelector('#pagetitle').textContent === 'Analytical Engine'")
    pg.click("#home")
    frame.locator("#banner").wait_for()
    frame.locator("a", has_text="Commons").first.click()  # an external link must not navigate the frame
    pg.wait_for_timeout(400)
    check(frame.locator("#banner").count() == 1, "external link leaves the left pane alone")
    shot(pg, "smoke_1_home.png")

    ask(pg, "What did Ada Lovelace publish about Bernoulli numbers?")
    check(pg.inner_text("#chattitle").startswith("What did Ada"), "chat titled after the question")
    ask(pg, "And when was she born?")
    pg.click("#clear")
    ask(pg, "SKIP what did Ada publish?")
    pg.click("#histbtn")
    pg.wait_for_selector("#hist:not([hidden]) .hitem")
    check(pg.locator(".hitem").count() == 2, "History lists both chats", str(pg.locator(".hitem .ht").all_inner_texts()))
    pg.fill("#hsearch", "born")
    check(pg.locator(".hitem").count() == 1, "History search finds text inside a chat")
    pg.fill("#hsearch", "")
    pg.locator(".hitem", has_text="Bernoulli").click()
    pg.wait_for_selector("#hist", state="hidden")
    check(pg.locator(".bot").count() == 2 and pg.locator(".call").count() >= 2, "reopened chat shows its turns and tool cards")
    row = pg.locator(".hitem", has_text="Bernoulli")
    pg.click("#histbtn")
    pg.wait_for_selector("#hist:not([hidden]) .hitem")
    row.hover()
    row.locator("button", has_text="Rename").click()
    pg.fill(".hitem input.rename", "Ada and her notes")
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".hitem .ht:has-text('Ada and her notes')")
    check(pg.inner_text("#chattitle") == "Ada and her notes", "rename updates the open chat's title")
    row = pg.locator(".hitem", has_text="SKIP")
    row.hover()
    row.locator("button", has_text="Delete").click()
    pg.locator(".hitem.confirm button", has_text="Delete").click()
    pg.wait_for_function("document.querySelectorAll('.hitem').length === 1")
    check(True, "delete asks first, then removes the chat")
    shot(pg, "smoke_2_history.png")
    check(not errors, "no page errors", "; ".join(errors))
    browser.close()


def links(p):
    """[[Title#Section]] links open the article at that section; missing articles are red."""
    browser, pg, errors = page(p)
    pg.goto(B)
    pg.frame_locator("#frame").locator("#banner").wait_for()
    pg.uncheck("#autolook")
    ask(pg, "SECTIONLINK where are her notes?")
    found = pg.eval_on_selector_all(".bot .answer a.wl", "els => els.map(a => [a.textContent, a.className])")
    check(found and "missing" not in found[0][1] and "missing" in found[-1][1], "section link valid, missing article red", str(found))
    pg.click(".bot .answer a.wl >> nth=0")
    pg.wait_for_function("document.querySelector('#frame').contentWindow.location.pathname.includes('Ada_Lovelace')")
    where = pg.evaluate("(() => { const l = document.querySelector('#frame').contentWindow.location; return l.pathname + l.hash })()")
    check(where.endswith("Ada_Lovelace#Work"), "opens at the section", where)
    check(not errors, "no page errors", "; ".join(errors))
    browser.close()


def plan(p):
    """deepseek-r1:14b's plan-and-JSON replies: calls run, the plan stays in Thinking, never in the answer."""
    bad = ["structured approach", "Tool Calls", "I will", "```", '"name"', "Answer:", "telephone", "Next, I will"]
    browser, pg, errors = page(p, 1250, 1500)
    pg.goto(B)
    pg.frame_locator("#frame").locator("#banner").wait_for()
    pg.uncheck("#autolook")
    pg.evaluate("""() => { window.seen = new Set(); new MutationObserver(() => {
        const a = document.querySelector('.bot .answer'); if (a && a.innerText.trim()) window.seen.add(a.innerText); })
        .observe(document.querySelector('#chat'), {subtree: true, childList: true, characterData: true}); }""")
    pg.fill("#input", "EMUPLAN give me a history of Ada Lovelace")
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".bot .sources:not([hidden])", timeout=30000)
    seen = pg.evaluate("[...window.seen]")
    leaks = sorted({b for b in bad for t in seen if b in t})
    check(not leaks, "the answer area never showed the plan or JSON", str(leaks))
    check(pg.inner_text(".bot .answer").startswith("Ada Lovelace published"), "final answer is the real one")
    pg.click(".bot details.think summary")
    think = pg.inner_text(".bot details.think pre")
    check("structured approach" in think and not any(b in think for b in ['"name"', "```", "telephone"]),
          "plan is in Thinking, without the JSON or the made-up answer")
    cards = pg.locator(".bot .call").all_inner_texts()
    check(len(cards) == 2 and "search_wikipedia" in cards[0] and "read_article" in cards[1], "both calls ran", str(cards))
    check("written as text and run by the app" in pg.inner_text(".bot .sources .note"), "footer says how the calls were made")
    shot(pg, "plan.png", clip={"x": 620, "y": 0, "width": 630, "height": 1500})
    check(not errors, "no page errors", "; ".join(errors))
    browser.close()


def render(p):
    """Markdown in answers (code blocks, numbered lists), and the note under an answer made without lookups."""
    md = 'Intro.\n\n**Step 1** ```json\n{ "a": 1 }\n```\n\n1. First\n```python\nprint("x < y")\n```\n2. Second\n3. Third'
    browser, pg, errors = page(p)
    pg.goto(B)
    pg.frame_locator("#frame").locator("#banner").wait_for()
    html = pg.evaluate("md => renderMd(md)", md)
    check(html.count('<pre class="code">') == 2 and '<ol start="2">' in html and "x &lt; y" in html,
          "code blocks and list numbering", html[:160])
    pg.uncheck("#autolook")
    ask(pg, "STUBBORN who was Ada?")
    check("answered from its own memory" in pg.inner_text(".bot .memory-note"), "memory note under an unsearched answer")
    check(not errors, "no page errors", "; ".join(errors))
    browser.close()


def download(p):
    """Setup: the newest snapshot is on no mirror, so the app offers the previous one, which downloads and loads."""
    browser, pg, errors = page(p, 1200, 950)
    pg.goto(B)
    pg.wait_for_selector("#setup:not([hidden])")
    pg.wait_for_function("document.querySelector('#t-latest').textContent.startsWith('Newest on Kiwix')", timeout=20000)
    pg.click("#a-wiki button:has-text('Download Wikipedia')")
    pg.wait_for_selector("#a-wiki button:has-text('instead')", timeout=30000)
    check("HTTP 404" in pg.inner_text("#e-wiki"), "error names the real problem", pg.inner_text("#e-wiki")[:120])
    shot(pg, "download_1_unavailable.png")
    pg.click("#a-wiki button:has-text('instead')")
    pg.wait_for_function("document.querySelector('#t-wiki').textContent.startsWith('Using')", timeout=60000)
    check("2026-10" in pg.inner_text("#t-wiki"), "previous snapshot downloaded, verified and in use", pg.inner_text("#t-wiki"))
    shot(pg, "download_2_done.png")
    check(not errors, "no page errors", "; ".join(errors))
    browser.close()


def offline(p):
    """Use every part of the app and list any request from the window that tries to leave this computer."""
    outside, failed = [], []
    browser, pg, errors = page(p)

    def on_request(r):
        host = urlparse(r.url).hostname or ""
        if r.url.startswith(("http:", "https:", "ws:", "wss:")) and host not in ("127.0.0.1", "localhost"):
            outside.append(r.url)
    pg.context.on("request", on_request)
    pg.context.on("requestfailed", lambda r: failed.append(f"{r.url} ({r.failure})"))
    pg.goto(B)
    frame = pg.frame_locator("#frame")
    frame.locator("#banner").wait_for()
    frame.locator("a", has_text="Ada Lovelace").first.click()
    pg.wait_for_function("document.querySelector('#pagetitle').textContent === 'Ada Lovelace'")
    pg.fill("#q", "Bernoulli")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(800)
    pg.click("#random")
    pg.wait_for_timeout(600)
    pg.click("#home")
    frame.locator("#banner").wait_for()
    ask(pg, "What did Ada Lovelace publish about Bernoulli numbers?")
    pg.click("#histbtn")
    pg.wait_for_selector("#hist:not([hidden]) .hitem")
    pg.click("#hclose")
    pg.click("#opensetup")
    pg.wait_for_function("document.querySelector('#t-latest').textContent && "
                         "!document.querySelector('#t-latest').textContent.startsWith('Checking')", timeout=30000)
    pg.click("#opennow")
    check(not outside, "nothing in the window tried to reach the internet", str(outside[:5]))
    check(not failed, "no failed requests", str(failed[:5]))
    # Without internet, "Check for a newer version" answers 502 by design (Setup then says you're offline)
    errors = [e for e in errors if "status of 502" not in e]
    check(not errors, "no page errors", "; ".join(errors))
    browser.close()


def run(name, mock_env=None, edition="clean", ready=True, **app_kw):
    print(f"== {name}")
    global B
    mock = common.start_mock(MOCK_PORT, **(mock_env or {}))
    app = None
    try:
        app, base, _ = common.start_app(APP_PORT, MOCK_PORT, edition=edition, ready=ready, **app_kw)
        B = base + "/"
        with sync_playwright() as p:
            CHECKS[name](p)
    finally:
        common.stop(app, mock)


CHECKS = {"smoke": smoke, "links": links, "plan": plan, "render": render, "download": download, "offline": offline}


def main():
    wanted = sys.argv[1:] or list(CHECKS)
    unknown = [w for w in wanted if w not in CHECKS]
    if unknown:
        raise SystemExit(f"unknown check(s) {unknown}; choose from {list(CHECKS)}")
    for name in wanted:
        if name == "plan":
            run(name, {"MOCK_STOCK_TOOLS": 1, "MOCK_SILENT_AFTER_TOOLS": 1, "MOCK_MODELS": "deepseek-r1:14b"}, "existing")
        elif name == "download":
            from fake_kiwix import FakeKiwix
            source = common.TMP / "kiwix-source"
            shutil.rmtree(source, ignore_errors=True)
            source.mkdir()
            zim = common.test_zim_dir() / "wikipedia_en_all_maxi_2026-10.zim"
            for n in ("wikipedia_en_all_maxi_2026-10.zim", "wikipedia_en_all_maxi_2026-11.zim"):
                shutil.copy(zim, source / n)
            empty = common.TMP / "download-target"
            shutil.rmtree(empty, ignore_errors=True)
            empty.mkdir()
            with FakeKiwix(source, missing=["wikipedia_en_all_maxi_2026-11.zim"], rate=20_000) as fk:
                run(name, zim_dir=empty, ready=False, WIKIAI_KIWIX_URL=fk.base + "/zim/wikipedia/")
        else:
            run(name)
    print(f"\n{sum(RESULTS)} of {len(RESULTS)} checks passed; screenshots in {common.SHOTS}")
    sys.exit(0 if all(RESULTS) else 1)


if __name__ == "__main__":
    main()
