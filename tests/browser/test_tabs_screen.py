"""The sidebar with a tab per client, in a real browser."""

from __future__ import annotations

import pytest
from conftest import make_pipeline, text_pdf
from test_screen import Server, browser, page  # noqa: F401

from intakeflow.api import create_app


@pytest.fixture
def p(tmp_path, script):
    return make_pipeline(tmp_path, "purchase_order", script)


def test_add_a_tab_work_in_it_and_come_back(page, p, tmp_path):  # noqa: F811
    with Server(create_app(p, start_workers=False)) as s:
        page.goto(s.url)
        page.get_by_role("button", name="+ Add a tab").click()
        page.get_by_label("Name").fill("North Freight")
        page.locator("#newtab select").select_option(label="Bills of lading")
        page.get_by_role("button", name="Add tab").click()
        page.wait_for_url("**/tab/north-freight/")
        tabs = page.get_by_role("navigation", name="Tabs")
        assert tabs.locator("a.on").inner_text() == "North Freight"
        assert "North Freight" in page.title()

        # every page of the tab stays in the tab, also after loading it again
        for name, path in (("Add documents", "/add"), ("Instructions", "/instructions"), ("Dashboard", "/dashboard"), ("Settings", "/settings")):
            page.locator("#side").get_by_role("link", name=name).click()
            page.wait_for_url(f"**/tab/north-freight{path}")
            page.reload()
            assert tabs.locator("a.on").inner_text() == "North Freight"
        page.locator("#side").get_by_role("link", name="Add documents").click()
        bill = tmp_path / "bill.pdf"
        bill.write_bytes(text_pdf("BILL OF LADING|B-1"))
        with page.expect_response("**/tab/north-freight/api/upload") as r:
            page.locator("input[type=file]").first.set_input_files(str(bill))
            send = page.get_by_role("button", name="Upload")
            if send.count():
                send.first.click()
        assert r.value.status == 202
        page.locator("#side").get_by_role("link", name="Layouts").click()
        page.wait_for_url("**/tab/north-freight/layouts")
        assert tabs.locator("a.on").inner_text() == "North Freight"
        page.locator("#side").get_by_role("link", name="Approve").click()
        page.wait_for_url("**/tab/north-freight/")

        page.locator("#side").get_by_role("link", name="Settings").click()
        page.get_by_role("button", name="Rename this tab").click()
        page.get_by_role("textbox", name="Name").fill("North Freight Lines")
        page.get_by_role("button", name="Save").click()
        page.locator("#side a.on", has_text="North Freight Lines").wait_for()

        tabs.get_by_role("link", name=p.cfg.tenant).click()
        page.wait_for_url(s.url + "/")
        assert page.evaluate("fetch('/api/jobs').then(r => r.json()).then(r => r.total + r.processing.length)") == 0


def test_hidden_names_stay_hidden_and_small_screens_work(page, p):  # noqa: F811
    with Server(create_app(p, start_workers=False)) as s:
        page.goto(s.url)
        page.evaluate("fetch('/api/tabs', {method: 'POST', headers: {'content-type': 'application/json', 'x-requested-with': 'intakeflow'}, body: JSON.stringify({name: 'North Freight', template: 'bill_of_lading'})})")
        page.goto(s.url + "/tab/north-freight/")
        tabs = page.get_by_role("navigation", name="Tabs")
        page.get_by_role("button", name="Hide the sidebar").click()
        for path in ("/", "/layouts", "/tab/north-freight/layouts", "/tab/north-freight/"):
            page.goto(s.url + path)
            page.get_by_role("button", name="Show the sidebar").wait_for()
            assert not tabs.is_visible() and page.get_by_role("navigation", name="Main").is_visible()
            assert "North Freight" not in page.locator("#side").inner_text()
        page.get_by_role("button", name="Show the sidebar").click()
        assert tabs.is_visible()
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 800})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_the_three_colours_and_readable_text(page, p):  # noqa: F811
    """Beige, gray and copper, also on a computer set to dark; and text that can be read on each of them."""
    page.emulate_media(color_scheme="dark")
    with Server(create_app(p, start_workers=False)) as s:
        for path in ("/", "/settings", "/layouts"):
            page.goto(s.url + path)
            page.locator("#side .pages a.on").wait_for()
            assert page.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(245, 240, 231)"
            assert page.evaluate("getComputedStyle(document.querySelector('#side')).backgroundColor") == "rgb(85, 82, 78)"
        low = page.evaluate("""() => {
          const css = getComputedStyle(document.documentElement), v = (n) => { let x = css.getPropertyValue(n).trim(); const m = /^var\\((.+)\\)$/.exec(x); if (m) x = css.getPropertyValue(m[1]).trim(); return x.length === 4 ? '#' + [...x.slice(1)].map((c) => c + c).join('') : x; };
          const lum = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255).map((x) => (x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4)).reduce((a, x, i) => a + x * [0.2126, 0.7152, 0.0722][i], 0);
          const ratio = (a, b) => { const [x, y] = [lum(v(a)), lum(v(b))].sort((m, n) => n - m); return (x + 0.05) / (y + 0.05); };
          const pairs = [['--ink', '--bg'], ['--mut', '--bg'], ['--mut', '--soft'], ['--acc', '--bg'], ['--acc', '--card'], ['--acc', '--acc-soft'], ['--acc-ink', '--acc'], ['--err', '--err-soft'], ['--warn', '--warn-soft'], ['--ok', '--ok-soft'], ['--beige', '--gray']];
          return pairs.filter(([a, b]) => !(ratio(a, b) >= 4.5));
        }""")
        assert low == []
