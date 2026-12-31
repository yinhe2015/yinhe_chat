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
    client.send_message(name, "Python 回复 🐍")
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


def check_multi(browser, url, sender, path):
    with Client(url, key_dir=path.parent / "sdk") as sdk:
        sdk.register("多端", "temp")
        sdk.login("多端", "temp")
        pages = []
        for address in (url, url.replace("127.0.0.1", "sdk.test")):
            page = browser.new_page()
            page.set_default_timeout(12000)
            page.goto(address)
            page.fill("[name=username]", "多端")
            page.fill("[name=password]", "temp")
            page.click(".primary")
            page.get_by_role("button", name="小助手", exact=True).click()
            pages.append(page)
        mid = sender.send_message("多端", "一起收")
        sender.send_file("多端", path)
        text, attachment = sdk.poll()
        assert (text.id, text.text) == (mid, "一起收")
        assert sdk.download_file(attachment) == path.read_bytes()
        for index, page in enumerate(pages):
            page.get_by_text("一起收").wait_for()
            with page.expect_download() as download:
                page.locator("article button").click()
            assert download.value.path().read_bytes() == path.read_bytes()
            page.fill("textarea", f"网页{index}")
            page.click(".primary")
            assert receive(sender).text == f"网页{index}"
        for i, page in enumerate(pages):
            page.locator("article.mine").filter(has_text=f"网页{1-i}").wait_for()
            assert page.locator("article.mine").count() == 2
        pages[0].set_input_files("#file", str(path))
        with pages[1].expect_download() as download:
            pages[1].locator("article.mine button").click()
        assert download.value.path().read_bytes() == path.read_bytes()
        assert sender.download_file(receive(sender)) == path.read_bytes()
        copies = sdk.poll(include_sent=True)
        assert [m.text for m in copies[:2]] == ["网页0", "网页1"]
        assert all(m.outgoing and m.peer == "小助手" for m in copies)
        assert sdk.download_file(copies[2]) == path.read_bytes()
        for page in pages:
            page.click("#assistant")
        pages[0].fill("textarea", "我的笔记")
        pages[0].click(".primary")
        pages[1].get_by_text("我的笔记").wait_for()
        assert sender.space_history("assistant") == []
        assert sdk.space_history("assistant")[0].text == "我的笔记"
        sdk.send_space_file("assistant", path)
        with pages[1].expect_download() as download:
            pages[1].locator("article button").click()
        assert download.value.path().read_bytes() == path.read_bytes()
        pages[1].reload()
        pages[1].click("#assistant")
        pages[1].get_by_text("我的笔记").wait_for()
        for page in pages:
            page.click("#shared")
        sender.send_space_message("shared", "公共消息")
        for page in pages:
            page.get_by_text("公共消息").wait_for()
            assert page.locator("article .author").inner_text() == "小助手"
        pages[0].set_input_files("#file", str(path))
        pages[1].locator("article.mine button").wait_for()
        assert sender.download_file(sender.space_history("shared")[-1]) == path.read_bytes()
        for page in pages:
            page.get_by_role("button", name="小助手", exact=True).click()
        print("多端已发私聊、助手历史和共享文件通过")
        pages[0].click("#logout")
        pages[0].wait_for_url(url + "/")
        sdk.send_message("小助手", "SDK 回复")
        assert receive(sender).text == "SDK 回复"
        pages[1].locator("article.mine").filter(has_text="SDK 回复").wait_for()
        sender.send_message("多端", "仍在线")
        pages[1].get_by_text("仍在线").wait_for()
        assert receive(sdk).text == "仍在线"
        for page in pages:
            page.close()
        print("双网页与 SDK 同账号收发、独立登出通过")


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
                check_multi(browser, url, client, path)
