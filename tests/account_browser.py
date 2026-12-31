"""Run with python -m tests.account_browser using a disposable local database."""
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from app import create_app
from .test_sdk import serve


def sign_in(page, url, name, password, register=True):
    page.goto(url)
    page.fill('[name=username]', name)
    page.fill('[name=password]', password)
    page.click('#register' if register else '.primary')
    page.wait_for_url('**/chat.html')
    expect(page.locator('#me')).to_have_text(name)


def check(browser, url):
    a = browser.new_page(viewport={'width': 360, 'height': 720})
    b = browser.new_page()
    sign_in(a, url, '小星', 'demo')
    sign_in(b, url, '小月', 'demo')
    expect(a.locator('header')).to_be_hidden()
    expect(a.locator('aside')).to_be_hidden()
    assert a.locator('#thread').bounding_box()['height'] > 600
    assert a.locator('#mobile-settings').bounding_box()['x'] < 10
    expect(b.locator('#settings')).to_be_visible()
    expect(b.locator('#mobile-settings')).to_be_hidden()
    a.click('#switch-chat')
    a.click('#assistant')
    expect(a.locator('#audience')).to_have_text('仅自己可见')
    a.click('#switch-chat')
    a.click('#shared')
    expect(a.locator('#audience')).to_have_text('所有登录用户可见')
    a.fill('textarea', '旋转时的草稿')
    a.click('#switch-chat')
    for width, height in [(844, 390), (568, 320), (960, 540)]:
        a.set_viewport_size({'width': width, 'height': height})
        expect(a.locator('#chats')).to_be_hidden()
        expect(a.locator('.shell > aside')).to_be_visible()
        expect(a.locator('#switch-chat')).to_be_hidden()
        expect(a.locator('header')).to_be_hidden()
        expect(a.locator('textarea')).to_have_value('旋转时的草稿')
        rail = a.locator('aside').bounding_box()
        settings = a.locator('#mobile-settings').bounding_box()
        thread = a.locator('#thread').bounding_box()
        assert settings['x'] == rail['x'] == 0
        assert abs(settings['width'] - rail['width']) < 1
        assert settings['y'] + settings['height'] == height
        assert thread['x'] == rail['width'] and thread['height'] >= height - 105
    a.click('#mobile-settings')
    expect(a.locator('#mobile-logout')).to_be_in_viewport()
    a.click('#close-account')
    a.get_by_role('button', name='小月', exact=True).click()
    a.set_viewport_size({'width': 360, 'height': 720})
    expect(a.locator('#switch-chat')).to_be_visible()
    expect(a.locator('aside')).to_be_hidden()
    expect(a.locator('#peer')).to_have_text('小月')
    a.fill('textarea', '改名前')
    a.click('.primary')
    expect(b.locator('article')).to_contain_text('改名前')

    a.click('#mobile-settings')
    expect(a.locator('#account-name')).to_have_text('小星')
    a.click('button[data-mode=password]')
    a.click('#close-account')
    a.click('button[data-mode=rename]')
    expect(a.locator('[name=new_password]')).to_be_hidden()
    a.fill('[name=current_password]', 'wrong')
    a.fill('[name=new_username]', '星星')
    a.click('#save')
    expect(a.locator('#account-error')).to_have_text('当前密码错误')
    a.fill('[name=current_password]', 'demo')
    a.click('#save')
    expect(a.locator('#me')).to_have_text('星星')
    expect(b.locator('#peer')).to_have_text('星星')
    expect(b.locator('article')).to_contain_text('改名前')

    a.click('#mobile-settings')
    a.click('button[data-mode=password]')
    a.fill('[name=current_password]', 'demo')
    a.fill('[name=new_password]', 'new-demo')
    a.fill('[name=repeat_password]', 'different')
    a.click('#save')
    expect(a.locator('#account-error')).to_contain_text('不一致')
    a.fill('[name=repeat_password]', 'new-demo')
    a.click('#save')
    expect(a.locator('#account')).to_be_hidden()
    a.click('#mobile-settings')
    a.click('#mobile-logout')
    a.wait_for_url(url + '/')
    b.fill('textarea', '离线消息')
    b.click('.primary')
    expect(b.locator('article.mine')).to_contain_text('离线消息')
    sign_in(a, url, '星星', 'new-demo', False)
    expect(a.locator('article')).to_contain_text('离线消息')

    a.click('#mobile-settings')
    a.click('button[data-mode=delete]')
    a.fill('[name=current_password]', 'new-demo')
    a.click('#save')
    expect(a.locator('#account')).to_be_visible()
    a.check('[name=confirm]')
    a.click('#save')
    a.wait_for_url(url + '/')
    expect(b.locator('nav button')).to_have_count(0)
    expect(b.locator('article')).to_have_count(0)
    assert not a.evaluate("localStorage.getItem('yinhe.session')")
    print('PASS: rename, contacts, password, offline delivery, deletion')


if __name__ == '__main__':
    with TemporaryDirectory() as folder, sync_playwright() as pw:
        root = Path(folder)
        app = create_app(dict(TESTING=True, DATABASE=root/'db', UPLOADS=root/'uploads'))
        with serve(app) as url, pw.chromium.launch(channel='chrome') as browser:
            check(browser, url)
