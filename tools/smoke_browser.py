"""Optional cross-session, desktop and mobile checks against a running local UI."""
import csv
import io
import json
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8511"


def text(page, label):
    return page.get_by_text(label, exact=True)


def download(page, label):
    with page.expect_download() as event:
        text(page, label).click()
    return event.value.path().read_bytes().decode("utf-8-sig")


def trial(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.set_default_timeout(8000)
    page.goto(URL, wait_until="networkidle")
    text(page, "立即体验示例").click()
    text(page, "待复核").last.click()
    expect(text(page, "名称候选接近，缺少可区分主体的证据。")).to_be_visible()
    text(page, "按法人分组").click()
    exported = download(page, "下载完整结果 · CSV（7 条）")
    rows = list(csv.DictReader(io.StringIO(exported)))
    assert len(rows) == 7 and rows[0]["entity_id"] == rows[1]["entity_id"] == "org-0001"
    assert rows[2]["entity_id"] != rows[3]["entity_id"]
    assert all(not r["entity_id"] for r in rows[4:])

    mobile = browser.new_page(viewport={"width": 390, "height": 844})
    mobile.goto(URL, wait_until="networkidle")
    expect(text(mobile, "立即体验示例")).to_be_visible()
    assert mobile.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    text(mobile, "查看两份真实公告的对齐结果").click()
    report = json.loads(download(mobile, "下载完整结果 · JSON（2 条）"))
    assert {r["entity_id"] for r in report} == {"org-0001"}
    expect(text(page, "对齐完成 · 7 条记录")).to_be_visible()
    mobile.close()
    text(page, "重新开始").click()
    for fmt in ("CSV", "JSON"):
        template = download(page, f"下载 {fmt} 模板")
        page.locator('input[type=file]').set_input_files({
            "name": "test." + fmt.lower(), "mimeType": "text/plain",
            "buffer": template.replace("武汉", "潮州").encode(),
        })
        page.get_by_role("button", name="开始对齐", exact=True).click()
        result = download(page, f"下载完整结果 · {fmt}（3 条）")
        rows = json.loads(result) if fmt == "JSON" else list(csv.DictReader(io.StringIO(result)))
        assert rows[2]["entity_id"] == "org-0002"
        text(page, "重新开始").click()
    page.locator('input[type=file]').set_input_files({
        "name": "invalid.json", "mimeType": "application/json", "buffer": b'[{}]'
    })
    expect(page.get_by_text("缺少必填字段", exact=False)).to_be_visible()
    text(page, "重新选择文件").click()
    expect(text(page, "立即体验示例")).to_be_visible()
    expect(page.get_by_text("下载完整结果", exact=False)).to_have_count(0)
    page.close()


if __name__ == "__main__":
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            trial(browser)
            print("浏览器试用通过")
        finally:
            browser.close()
