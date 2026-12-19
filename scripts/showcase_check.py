import sys

from playwright.sync_api import expect, sync_playwright

url = sys.argv[1]
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome" if sys.platform == "win32" else None)
    page = b.new_page(viewport={"width": 1440, "height": 940})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url, timeout=60000)
    expect(page.get_by_text("What would you like to know?")).to_be_visible()
    page.screenshot(path=".data/showcase.png")
    page.locator(".suggestions button").first.click()
    expect(page.locator("article p").first).to_contain_text("10")
    page.locator(".cite").first.click()
    expect(page.locator("blockquote")).to_contain_text("10")
    page.get_by_label("Close", exact=True).click()
    page.get_by_label("Question", exact=True).fill("How many leave days can I carry forward?")
    page.get_by_label("Question", exact=True).press("Enter")
    expect(page.locator("article p").last).to_contain_text("10")
    page.get_by_role("button", name="Library").first.click()
    expect(page.locator(".item")).to_have_count(5)
    page.get_by_role("button", name="Evaluation", exact=True).click()
    page.get_by_role("button", name="Partial answers", exact=True).click()
    expect(page.locator(".ev-audit")).to_contain_text("99 full")
    assert page.request.get(url + "/api/history").status == 404
    assert page.request.post(url + "/api/auth/register", data={}).status >= 400
    assert page.request.post(url + "/api/documents", data={}).status >= 400
    assert page.request.get(url + "/.env").status == 404
    assert page.request.get(url + "/api/members").status == 404
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(url)
    expect(page.locator(".suggestions button").first).to_be_visible()
    assert page.locator("article").count() == 0
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert not errors, errors
    b.close()
print("PASS visitor chat, citations, search, library, evaluation, restricted routes, mobile")
