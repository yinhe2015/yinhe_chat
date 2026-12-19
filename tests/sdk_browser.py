"""Optional: python -m tests.sdk_browser (requires Chrome and Python Playwright)."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from playwright.sync_api import sync_playwright

from app import create_app
from yinhe_chat import Client
from .test_sdk import serve


def receive(client):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        batch = client.poll()
        if batch:
            msg, = batch
            return msg
        sleep(0.1)
    raise TimeoutError("No browser message received")


def check(browser, url, client, path, name, subtle):
    page = browser.new_page()
    page.set_default_timeout(12000)
    page.goto(url)
    page.fill("[name=username]", name)
    page.fill("[name=password]", "demo-test")
    page.click("#register")
    page.wait_for_url("**/chat.html")
    page.get_by_role("button", name="小助手", exact=True).click()
    assert page.evaluate("!!crypto.subtle") == subtle
    page.fill("textarea", "网页消息 🌐")
    page.click(".primary")
    assert receive(client).text == "网页消息 🌐"
    client.send_message(name, "Python 回复 🐍", automated=True)
    page.get_by_text("Python 回复 🐍").wait_for()
    page.set_input_files("#file", str(path))
    msg = receive(client)
    assert msg.filename == path.name
    assert client.download_file(msg) == path.read_bytes()
    client.send_file(name, path)
    with page.expect_download() as download:
        page.locator("article:not(.mine) button").click()
    assert download.value.suggested_filename == path.name
    assert download.value.path().read_bytes() == path.read_bytes()
    page.close()
    print(name, "双向文本及文件互通通过")


if __name__ == "__main__":
    with TemporaryDirectory() as folder, sync_playwright() as pw:
        root = Path(folder)
        app = create_app(dict(TESTING=True, DATABASE=root/"db", UPLOADS=root/"uploads"))
        path = root / "测试文件.bin"
        path.write_bytes(os.urandom(1024 * 1024))
        with serve(app) as url, Client(url, key_dir=root/"keys") as client:
            client.register("小助手", "temp")
            client.login("小助手", "temp")
            with pw.chromium.launch(channel="chrome", args=[
                "--no-proxy-server", "--host-resolver-rules=MAP sdk.test 127.0.0.1"
            ]) as browser:
                check(browser, url, client, path, "WebCrypto", True)
                check(browser, url.replace("127.0.0.1", "sdk.test"), client, path, "Noble", False)
