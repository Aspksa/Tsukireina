"""Real Chromium smoke test. Run with playwright installed."""
import json
import tempfile
import threading
from pathlib import Path
from http.server import ThreadingHTTPServer
import app
from playwright.sync_api import sync_playwright

def main():
    with tempfile.TemporaryDirectory() as tmp:
        app.DB=Path(tmp)/"test.sqlite3"
        app.init_db()
        a=app.add_record({"sector":"Память","title":"Test A","cluster":"A"})
        b=app.add_record({"sector":"Память","title":"Test B","cluster":"A"})
        app.link_records(a,b)
        server=ThreadingHTTPServer(("127.0.0.1",0),app.Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            with sync_playwright() as pw:
                browser=pw.chromium.launch()
                page=browser.new_page(viewport={"width":1280,"height":900})
                errors=[]
                page.on("pageerror",lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                page.wait_for_function("document.querySelectorAll('.record-dot').length === 2")
                assert page.locator("aside").count()==0
                assert page.locator("#coreButton text").count()==0
                page.locator("#settingsButton").click()
                for theme in ("imperial","cosmic","emerald","ruby","adaptive","lunar"):
                    page.locator("#theme").select_option(theme)
                    assert page.locator(".record-dot").count()==2
                page.locator("#lowPower").check()
                page.locator("#closeDesign").click()
                page.locator("#historyButton").click()
                page.wait_for_function("document.querySelectorAll('#historyPlot rect').length > 0")
                page.locator("#closeHistory").click()
                page.locator("#contemplate").click()
                assert page.locator("body.contemplate").count()==1
                page.keyboard.press("Escape")
                assert page.locator("body.contemplate").count()==0
                page.locator(f'[data-id="{a}"]').click(force=True)
                page.wait_for_function("document.querySelector('#panel .detail')?.textContent.includes('Чтений: 1')")
                page.locator("#close").click()
                page.locator("#reset").click()
                assert not errors, errors
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

if __name__=="__main__":
    main()
