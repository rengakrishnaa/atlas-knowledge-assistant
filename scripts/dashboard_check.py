"""Exercise the published report without issuing generation requests."""

import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

comparison = json.loads(Path("benchmark/comparison.json").read_text(encoding="utf8"))
report = comparison["optimized"]
with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome" if os.name == "nt" else None)
    page = browser.new_page(viewport={"width": 1440, "height": 980})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(15000)
    page.goto("http://127.0.0.1:8080")
    page.get_by_text("Explore demo workspace").click()
    page.get_by_role("button", name="Evaluation", exact=True).click()
    expect(page.get_by_text("Synthetic benchmark · 120 questions")).to_be_visible()
    values = page.locator(".ev-grid strong").all_text_contents()
    summary = report["summary"]
    for i, name in enumerate(["answer_relevancy", "context_precision", "context_recall"]):
        before, after = values[i].split("→")
        assert abs(float(after) - summary[name]) <= 0.00051
        assert abs(float(before) - comparison["baseline"]["summary"][name]) <= 0.00051
    assert values[3].endswith(str(summary["correct_abstentions"]) + " / 20")
    page.screenshot(path=".data/dashboard.png")
    if comparison.get("grounding"):
        replay = page.get_by_text("After the generation fix", exact=False)
        replay.click()
        for run in comparison["grounding"]:
            rows = [r for r in run["checks"] if r["id"].startswith("Q")]
            passed = sum(r["mode"] == "abstained" and not r["citations"] for r in rows)
            line = (
                page.locator("details")
                .filter(has=replay)
                .locator("p")
                .filter(has_text=run["model"])
            )
            expect(line).to_contain_text(f"{passed} / {len(rows)} abstained without citations")
        replay.click()
    with page.expect_download() as download:
        page.get_by_role("button", name="Export JSON").click()
    assert json.loads(download.value.path().read_text(encoding="utf8")) == comparison
    if "partial" in comparison:
        page.get_by_role("button", name="Partial answers", exact=True).click()
        report_after = comparison["partial"]["after"]
        values = page.locator(".ev-grid strong").all_text_contents()
        for i, key in enumerate(("answer_relevancy", "faithfulness", "citation_recall")):
            assert abs(float(values[i].split("→")[1]) - report_after["summary"][key]) < 0.000051
        assert values[3].endswith("20 / 20")
        expect(page.locator(".ev-audit")).to_contain_text("99 full · 1 partial · 0 missed")
        page.get_by_text("Judge calibration", exact=False).click()
        expect(page.locator(".ev-audit")).to_contain_text("Director approval")
        page.get_by_text("Judge calibration", exact=False).click()
        page.get_by_role("button", name="1 Partial answer").click()
        page.screenshot(path=".data/partial-dashboard.png")
        page.locator("button.ev-line").first.click()
        expect(page.locator("dialog")).to_contain_text("Q022")
        expect(page.locator("dialog")).to_contain_text("Roomboard")
        expect(page.locator("dialog")).to_contain_text("10 minutes")
        page.get_by_role("button", name="Close details").click()
        page.get_by_role("button", name="Judge disagreement").click()
        page.locator("button.ev-line").first.click()
        expect(page.locator("dialog")).to_contain_text("Second review")
        page.get_by_role("button", name="Close details").click()
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.locator(".scroll").evaluate("e => e.scrollWidth<=e.clientWidth")
        page.set_viewport_size({"width": 1440, "height": 980})
    if "generation" in comparison:
        page.get_by_role("button", name="Generation fix", exact=True).click()
        runs = comparison["generation"]
        values = page.locator(".ev-grid strong").all_text_contents()
        for i, key in enumerate(("answer_relevancy", "faithfulness", "citation_recall")):
            for side, value in zip(("before", "after"), values[i].split("→"), strict=True):
                assert abs(float(value) - runs[side]["summary"][key]) < 0.000051
        expect(page.locator(".ev-audit")).to_contain_text("identical ranked passages")
        page.screenshot(path=".data/generation-dashboard.png")
        page.locator("button.ev-line").first.click()
        expect(page.locator("dialog")).to_contain_text("Claim verification")
        page.get_by_role("button", name="Close details").click()
        page.get_by_role("button", name="Missed answer").click()
        missed = runs["after"]["summary"]["false_abstentions"]
        assert page.locator("button.ev-line").count() == min(10, missed)
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.locator(".scroll").evaluate("e => e.scrollWidth<=e.clientWidth")
        page.set_viewport_size({"width": 1440, "height": 980})
        page.get_by_role("button", name="Compare", exact=True).click()
    page.get_by_role("button", name="Better retrieval").click()
    expect(page.locator(".ev-pages")).to_contain_text("of 8")
    page.get_by_role("button", name="Better retrieval").click()
    page.get_by_label("Comparison baseline").select_option("control")
    expect(page.locator(".ev-summary")).to_contain_text("Qwen")
    page.get_by_role("button", name="Next page").click()
    expect(page.locator(".ev-pages")).to_contain_text("11–20")
    page.get_by_label("Search questions").fill("Q026")
    page.locator("button.ev-line").first.click()
    expect(page.locator(".evidence")).to_contain_text("Facilities")
    expect(page.locator(".evidence .passage").first).to_contain_text("Workplace")
    expect(page.locator(".evidence")).to_contain_text("access badge")
    page.screenshot(path=".data/question.png")
    page.keyboard.press("Escape")
    page.get_by_role("button", name="Before", exact=True).click()
    expect(page.locator(".ev-grid strong").nth(2)).to_have_text("0.980")
    page.get_by_role("button", name="After", exact=True).click()
    expect(page.locator(".ev-grid strong").nth(2)).to_have_text("1.000")
    page.get_by_role("button", name="Compare", exact=True).click()
    page.get_by_role("button", name="Unsupported 20").click()
    expect(page.locator(".ev-pages")).to_contain_text("of 20")
    page.get_by_role("button", name="All 120").click()
    page.get_by_label("Outcome", exact=True).select_option("Needs review")
    page.get_by_label("Sort questions").select_option("context_recall")
    page.set_viewport_size({"width": 390, "height": 844})
    page.locator(".scroll").evaluate("e => e.scrollTop=0")
    assert page.locator(".scroll").evaluate("e => e.scrollWidth<=e.clientWidth")
    page.screenshot(path=".data/dashboard-mobile.png")
    page.locator("button.ev-line").first.click()
    expect(page.get_by_role("dialog")).to_be_visible()
    assert not errors, errors
    browser.close()
    print("PASS dashboard values, export, pagination, filters, evidence and mobile layout")
