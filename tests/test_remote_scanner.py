"""Real jsQR decoding and pairing via the existing HTTP API, no physical camera."""
import io
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from test_remote import remote  # noqa: F401 -- share the real HTTP server fixture
import test_remote
import jarvis_remote


ROOT = Path(__file__).resolve().parent.parent
FAKE = "FakePairingCode123456789"  # 24 URL-safe chars, test only


def test_local_assets_and_packaging(remote, monkeypatch, tmp_path):
    for url, asset in [("/jsqr.js", "third_party/jsqr/jsQR.js"), ("/pair-scanner.js", "pair-scanner.js")]:
        with urllib.request.urlopen(test_remote.BASE + url) as response:
            assert response.headers.get_content_type() == "application/javascript"
            assert response.read() == (ROOT / "ui" / asset).read_bytes()
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(test_remote.BASE + "/third_party/../jarvis_settings.json")
    assert error.value.code == 404
    assert "'ui'" in (ROOT / "Jarvis.spec").read_text()
    # PyInstaller's frozen resource root, not the process working directory.
    import sys
    monkeypatch.setattr(sys, "_MEIPASS", str(ROOT), raising=False)
    assert jarvis_remote._page("third_party/jsqr/jsQR.js").startswith(b"(function")
    assert "Apache License" in (ROOT / "ui/third_party/jsqr/LICENSE").read_text()


@pytest.fixture(params=["chromium", "webkit"])
def page(request):
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as p:
        try:
            browser = getattr(p, request.param).launch()
        except playwright.Error as error:
            pytest.skip(f"{request.param} unavailable: {str(error).splitlines()[0]}")
        context = browser.new_context(viewport={"width": 375, "height": 812}, device_scale_factor=1, is_mobile=True)
        page = context.new_page()
        yield page
        context.close()
        browser.close()


def picture(text):
    qrcode = pytest.importorskip("qrcode")
    out = io.BytesIO()
    qrcode.make(text).save(out, format="PNG")
    return {"name": "pairing-test.png", "mimeType": "image/png", "buffer": out.getvalue()}


def upload(page, file):
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Scan pairing code").click()
    chooser.value.set_files(file)


def test_scan_pairs_locally_and_keeps_polling(remote, page):
    from playwright.sync_api import expect
    remote.pending = (FAKE, time.monotonic() + 600)
    requests = []
    errors = []
    page.on("request", lambda r: requests.append(r))
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(test_remote.BASE)
    expect(page.locator("#pair")).to_be_visible()
    assert page.locator("#scan-file").get_attribute("capture") == "environment"
    assert page.locator("#scan-file").get_attribute("accept") == "image/*"
    upload(page, picture(test_remote.BASE + "/#" + FAKE))
    expect(page.locator("#main")).to_be_visible()
    assert len(remote.phones()) == 1
    assert page.evaluate("location.hash") == ""
    assert FAKE not in page.locator("body").inner_text()
    page.wait_for_timeout(2200)
    state = [r for r in requests if r.url.endswith("/state")]
    assert len(state) >= 2  # successful poll must release its busy guard
    assert all(r.post_data == "{}" for r in state)
    assert all(r.url.startswith((test_remote.BASE + "/", "blob:" + test_remote.BASE + "/")) for r in requests)
    assert not errors


def test_retry_invalid_unreadable_cancel_and_expired(remote, page):
    from playwright.sync_api import expect
    page.goto(test_remote.BASE)
    status = page.locator("#scan-status")
    for url in ["https://example.com/#" + FAKE, test_remote.BASE + "/other#" + FAKE,
                test_remote.BASE + "/?leak=x#" + FAKE, test_remote.BASE + "/#short",
                "javascript:alert(1)"]:
        upload(page, picture(url))
        expect(status).to_contain_text("isn’t a pairing code")
        expect(page.locator("#scan")).to_be_enabled()
        assert not remote.phones()
    from PIL import Image
    blank = io.BytesIO()
    Image.new("RGB", (200, 200), "white").save(blank, format="PNG")
    upload(page, {"name": "blank.png", "mimeType": "image/png", "buffer": blank.getvalue()})
    expect(status).to_contain_text("No QR code found")
    upload(page, {"name": "broken.jpg", "mimeType": "image/jpeg", "buffer": b"not an image"})
    expect(status).to_contain_text("Couldn’t read that picture")
    with page.expect_file_chooser():
        page.locator("#scan").click()
    page.locator("#scan-file").dispatch_event("cancel")
    expect(status).to_contain_text("cancelled")
    expect(page.locator("#scan")).to_be_enabled()
    # Structurally valid, but expired / not pending: existing auth refuses it.
    upload(page, picture(test_remote.BASE + "/#" + FAKE))
    expect(status).to_contain_text("Couldn’t pair")
    expect(page.locator("#scan")).to_be_enabled()
    remote.pending = (FAKE, time.monotonic() + 600)
    upload(page, picture(test_remote.BASE + "/#" + FAKE))
    expect(page.locator("#main")).to_be_visible()


def test_mobile_before_after_and_validation(remote, page):
    from playwright.sync_api import expect
    folder = os.environ.get("QR_SCREENSHOTS")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        before = subprocess.check_output(["git", "show", "origin/main:ui/remote.html"], cwd=ROOT)
        page.route(test_remote.BASE + "/", lambda route: route.fulfill(body=before, content_type="text/html"))
        page.goto(test_remote.BASE)
        page.screenshot(path=str(Path(folder) / "before.png"), full_page=True)
        page.unroute(test_remote.BASE + "/")
    page.goto(test_remote.BASE)
    expect(page.locator("#scan")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.get_by_role("button", name="Scan pairing code").focus()
    assert page.locator("#scan").evaluate("(e) => e === document.activeElement")
    validate = "(x) => JarvisPairScanner.pairingKey(x)"
    assert page.evaluate(validate, test_remote.BASE + "/#" + FAKE) == FAKE
    for bad in [test_remote.BASE.replace("127.0.0.1", "localhost") + "/#" + FAKE,
                test_remote.BASE + "/#" + FAKE + "x", test_remote.BASE + "/#%41" + FAKE]:
        assert page.evaluate(validate, bad) is None
    if folder:
        page.screenshot(path=str(Path(folder) / "after.png"), full_page=True)
