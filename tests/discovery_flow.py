#!/usr/bin/env python3
"""
The discovery journeys, driven through a real browser.

    python3 tests/discovery_flow.py          # needs gallery/app.py running on :5111

Discover -> select -> provide data -> render, the three ways in: by look, by
purpose, and with data. Checks what a person does and sees, keyboard-only where
the brief asks for it, and at phone width. Same style as acceptance_flow.py: a
product check that fails when the journey breaks.
"""
import sys

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5111"
ok, fail = [], []


def check(label, cond, detail=""):
    (ok if cond else fail).append(label)
    print(("  PASS  " if cond else "  FAIL  ") + label + (f"   {detail}" if detail else ""))


def settled(pg):
    pg.wait_for_function("() => document.getElementById('results-region')"
                         ".getAttribute('aria-busy') === 'false'", timeout=10000)


def count_text(pg):
    return pg.locator("#result-count").inner_text().strip()


def chart_ok(pg, timeout=15000):
    pg.wait_for_function("""() => { const d = document.getElementById('chart');
        return d && d.data && d.data.length && !d.hidden; }""", timeout=timeout)
    return True


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 900})
        pg = ctx.new_page()
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))

        print("\n— browse by look")
        pg.goto(BASE + "/")
        pg.fill("#q", "chloropleth")
        pg.wait_for_selector("#suggest:not([hidden]) [role=option]", timeout=5000)
        check("autocomplete offers a correction while typing",
              "choropleth" in pg.locator("#suggest").inner_text().lower() or
              "shaded map" in pg.locator("#suggest").inner_text().lower())
        pg.keyboard.press("Escape")
        pg.keyboard.press("Enter")
        settled(pg)
        check("misspelled search finds the maps", "2 charts match" in count_text(pg), count_text(pg))
        check("the correction is said", "Read “chloropleth” as “choropleth”" in
              pg.locator(".understood").inner_text())
        check("URL holds the query", "q=chloropleth" in pg.url, pg.url)

        pg.goto(BASE + "/?q=Colorful+stacked+bar")
        first = pg.locator("#results .card h2").first.inner_text()
        check("visual query ranks the colourful stacked bars first",
              first == "How much school adults have finished", first)

        print("\n— describe what to show")
        pg.goto(BASE + "/?q=Explain+where+revenue+growth+is+coming+from")
        titles = pg.locator("#results .card h2").all_inner_texts()[:2]
        check("purpose query reaches part-to-whole over time",
              set(titles) == {"Who owns stock, by income", "Each borough’s share of 311",
                              "Each borough's share of 311"} or
              all("share" in t.lower() or "stock" in t.lower() for t in titles), str(titles))
        check("interpretation is shown", "Parts of a whole" in pg.locator(".understood").inner_text())

        print("\n— keyboard only")
        pg.goto(BASE + "/")
        pg.keyboard.press("Tab")          # brand
        pg.keyboard.press("Tab")          # Browse
        pg.keyboard.press("Tab")          # Start with your data
        pg.keyboard.press("Tab")          # search (the library page has no header search;
                                          # the developer view moved to the footer)
        check("search is reached by Tab", pg.evaluate("document.activeElement.id") == "q")
        pg.keyboard.type("map")
        pg.wait_for_selector("#suggest:not([hidden]) [role=option]", timeout=5000)
        pg.keyboard.press("ArrowDown")
        active = pg.evaluate("document.activeElement.getAttribute('aria-activedescendant')")
        check("arrow keys move through suggestions", bool(active))
        pg.keyboard.press("Enter")
        settled(pg)
        check("Enter picks the suggestion", "2 charts" in count_text(pg), count_text(pg))
        # Every facet but purpose (the pill row) is in one Filters panel: open it
        # from the keyboard, Tab to the first visual style, and tick it.
        pg.focus("details.fmore > summary")
        pg.keyboard.press("Space")
        for _ in range(40):
            pg.keyboard.press("Tab")
            if pg.evaluate("document.activeElement.name") == "style":
                break
        pg.keyboard.press("Space")
        settled(pg)
        check("a filter toggles from the keyboard", pg.locator(".chips .chip").count() == 1)
        check("focus survives the re-render",
              pg.evaluate("document.activeElement.matches('input[type=checkbox]')"))
        pg.keyboard.press("Escape")
        pg.focus(".quick-btn")
        pg.keyboard.press("Enter")
        pg.wait_for_selector("dialog#quick[open] #quick-title", timeout=5000)
        check("quick look opens from the keyboard",
              pg.evaluate("document.activeElement.id") == "quick-title")
        pg.keyboard.press("Escape")
        check("Escape closes it and focus returns",
              pg.evaluate("document.activeElement.classList.contains('quick-btn')"))
        check("focus is visible", pg.evaluate(
            "getComputedStyle(document.activeElement).outlineStyle") != "none")

        print("\n— nothing matches")
        pg.goto(BASE + "/?q=scatter+plot")
        text = pg.locator(".empty-state").inner_text()
        check("absent chart type is understood and said", "no scatter plot template" in text.lower())
        check("no fake alternatives are offered", pg.locator(".card").count() == 0)
        pg.goto(BASE + "/?q=map&family=bar")
        pg.locator(".recover a.chip").first.click()
        settled(pg)
        check("a recovery action leads to results", "2 charts" in count_text(pg), count_text(pg))

        print("\n— start with data")
        pg.goto(BASE + "/start")
        pg.click("#example")
        pg.wait_for_selector(".rec", timeout=20000)
        n = pg.locator(".rec").count()
        check("recommendations appear for the example", n >= 3, f"{n}")
        check("each says why and what you'd see",
              pg.locator(".rec").first.locator(".rec-why").count() == 1 and
              pg.locator(".rec").first.locator(".rec-see").count() == 1)
        check("the profile reads the columns", "Dates, monthly" in pg.locator("#profile").inner_text())
        pg.wait_for_selector(".rec-shot .main-svg", timeout=20000)
        check("the person's own data is drawn in the suggestion",
              "Electronics" in pg.locator(".rec-shot").first.inner_text())
        pg.locator(".rec a.btn").nth(1).click()
        chart_ok(pg)
        pg.wait_for_selector(".note.binding", timeout=10000)
        grid_head = pg.locator("#grid thead").inner_text()
        check("the chosen chart opens with the person's data",
              "Product category" in grid_head and "Revenue" in grid_head, grid_head)
        title = pg.input_value("[data-caption=title]")
        check("its title describes their data, not the story's", "Revenue" in title, title)

        print("\n— switch charts without losing data")
        href = pg.locator("a[data-carry]").first.get_attribute("href")
        check("similar charts carry the data", "data=session" in (href or ""), href)
        pg.locator("a[data-carry]").first.click()
        chart_ok(pg)
        pg.wait_for_function("() => document.querySelector('#grid thead').innerText.includes('Revenue')",
                             timeout=10000)
        check("the next chart opens with the same data", True)
        back = pg.locator("a.back").get_attribute("href")
        check("back returns to the results, not the top", back != "/", back)

        print("\n— mapping")
        pg.evaluate("""() => {
          const rows = []; for (let m = 1; m <= 12; m++)
            rows.push(['2024-' + String(m).padStart(2, '0'), 100 + m, 50 - m]);
          sessionStorage.setItem('chartgen.data', JSON.stringify({columns: ['Month', 'Revenue', 'Cost'],
            kinds: ['date', 'number', 'number'], rows: rows, header: true, source: 'paste'}));
        }""")
        pg.goto(BASE + "/workspace/story-sp500-year?data=session")
        chart_ok(pg)
        pg.wait_for_selector("select[data-map-role]", timeout=10000)
        pg.select_option("select[data-map-role]", "Cost")
        pg.wait_for_function("() => document.querySelector('#grid thead').innerText.includes('Cost')",
                             timeout=10000)
        check("a column can be switched for a role", True)
        check("the generated title follows the switch",
              pg.input_value("[data-caption=title]") == "Cost over Month")

        print("\n— review fixes")
        # A table carried from a chart has no text. The start page must use it
        # whole -- not rebuild a 200-row, unquoted paste and overwrite the save.
        pg.evaluate("""() => {
          const rows = []; for (let i = 0; i < 1000; i++)
            rows.push(['2024-' + String(1 + i % 12).padStart(2, '0'), 'Washington, DC ' + (i % 4), i]);
          sessionStorage.setItem('chartgen.data', JSON.stringify({columns: ['Month', 'Place', 'Value'],
            kinds: ['date', 'text', 'number'], rows: rows, header: true, source: 'paste'}));
        }""")
        pg.goto(BASE + "/start")
        pg.wait_for_selector(".rec", timeout=20000)
        check("carried-over data is used as it is, not re-pasted",
              pg.input_value("#paste") == "" and "1000 rows" in pg.get_attribute("#paste", "placeholder"))
        pg.click("#go")
        pg.wait_for_selector(".rec", timeout=20000)
        kept = pg.evaluate("JSON.parse(sessionStorage.getItem('chartgen.data')).rows.length")
        check("submitting again keeps all 1000 rows", kept == 1000, f"{kept}")
        pg.fill("#goal", "where is it coming from")
        pg.wait_for_timeout(900)
        check("a goal re-ranks without re-checking every chart",
              pg.locator(".rec").count() > 0 and not pg.is_disabled("#go"))

        pg.evaluate("sessionStorage.removeItem('chartgen.data')")
        pg.goto(BASE + "/start")
        pg.uncheck("#header")
        pg.fill("#paste", "North,Spring,3\nSouth,Spring,5\nNorth,Fall,4\nSouth,Fall,2")
        pg.click("#go")
        pg.wait_for_selector("#profile:not([hidden])", timeout=20000)
        names = pg.locator(".pcol-n").all_inner_texts()
        check("an unticked header box is honoured", names[:1] == ["Column 1"], str(names))
        check("and stays unticked", not pg.is_checked("#header"))

        pg.evaluate("sessionStorage.removeItem('chartgen.data')")
        pg.goto(BASE + "/workspace/CHT-77B304")
        chart_ok(pg)
        before = pg.locator("a[data-carry]").first.get_attribute("href")
        pg.click("#open-replace")
        pg.fill("#paste", "Team,Score\nA,3\nB,5\nC,4")
        pg.click("#use-paste")
        pg.wait_for_function("() => document.querySelector('#grid thead').innerText.includes('Team')",
                             timeout=10000)
        after = pg.locator("a[data-carry]").first.get_attribute("href")
        check("data pasted on a chart travels to similar charts",
              "data=session" not in before and "data=session" in after, f"{before} -> {after}")

        pg.goto(BASE + "/?dev=1")
        pg.fill("#q", "map")
        pg.wait_for_timeout(400)
        pg.press("#q", "Enter")
        pg.wait_for_function("() => location.search.includes('q=map')", timeout=10000)
        settled(pg)
        check("developer view survives a search",
              "dev=1" in pg.url and pg.locator("#results .devbox").count() == 2, pg.url)

        print("\n— phone width")
        m = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True,
                                has_touch=True)
        mp = m.new_page()
        for path in ["/", "/?q=compare+categories", "/?q=scatter+plot", "/start",
                     "/workspace/story-311-boroughs"]:
            mp.goto(BASE + path)
            mp.wait_for_timeout(600)
            w = mp.evaluate("document.documentElement.scrollWidth")
            check(f"no sideways scroll at 390px: {path}", w <= 392, f"{w}px")
        mp.goto(BASE + "/?q=line")
        check("quick look is reachable on touch", mp.locator(".quick-btn").first.is_visible())

        check("no script errors", not errors, "; ".join(errors[:3]))
        browser.close()

    print(f"\n{len(ok)} passed, {len(fail)} failed")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
