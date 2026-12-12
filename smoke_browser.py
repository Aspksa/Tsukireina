"""Real Chromium smoke test. Run with playwright installed."""
import json
import struct
import tempfile
import threading
from pathlib import Path
from http.server import ThreadingHTTPServer
import app
from playwright.sync_api import sync_playwright

def check_viewport(page, first_id):
    """Use a fixed quality tier so CI hardware cannot change the animation policy."""
    page.evaluate("""() => {
        prefs.quality="balanced";
        render();
        window.originalDot=document.querySelector(".record-dot");
    }""")
    page.wait_for_function("() => document.querySelectorAll('.neural-signal').length===1")
    assert page.evaluate("""() => {
        const signal=document.querySelector(".neural-signal");
        return signal.getAttribute("d")===document.querySelector(".actual-link").getAttribute("d")
            && signal.getAnimations().length===1;
    }""")
    # Use an off-centre cursor so a zoom about the canvas centre fails the check.
    page.evaluate("""() => {
        const map=document.querySelector("#map");
        const p=new DOMPoint(390,300).matrixTransform(map.getScreenCTM());
        map.dispatchEvent(new WheelEvent("wheel",{clientX:p.x,clientY:p.y,deltaY:-175}));
    }""")
    page.wait_for_function("() => wheelTarget===null && zoom>1")
    assert page.evaluate("() => Math.abs(panX-160*(zoom-1))<2 && Math.abs(panY-150*(zoom-1))<2")
    page.evaluate("() => setZoom(10)")
    page.wait_for_function("() => visibleIds.size===0 && document.querySelectorAll('.record-dot,.neural-signal,.node-name').length===0")
    page.evaluate("id => {prefs.low=true;centerOn(positions.get(id).p,7)}",first_id)
    page.wait_for_function("() => document.querySelector('.node-name:not(.hidden-label)')?.textContent.includes('чт.')")
    assert page.evaluate("() => window.originalDot.isConnected && !document.querySelector('.neural-signal')")
    page.evaluate("""async() => {
        prefs.low=false;
        prefs.quality="auto";
        overview();
        await cameraQueue;
        await settingsQueue;
    }""")


def check_fast_reload(page):
    # Hold the first write until navigation cancels it. Only the last requested
    # choice should survive, even when the previous SQLite value was different.
    page.evaluate("""async() => {
        await settingsQueue;
        const send=window.fetch;
        window.fetch=(url,options)=>url==="/api/settings" && options?.method==="POST"
            ? new Promise(()=>{}) : send(url,options);
    }""")
    page.locator("#atlasMode").select_option("circles")
    page.locator("#atlasMode").select_option("hex")
    assert app.load_settings()["mode"]=="rings"
    page.reload()
    page.wait_for_function("""() => document.querySelector("#map").dataset.cameraReady==="true"
        && document.querySelector("#atlasMode").value==="hex"
        && document.querySelectorAll(".record-dot").length===2 && !settingsDirty""")
    assert app.load_settings()["mode"]=="hex"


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
                page=browser.new_page(viewport={"width":1280,"height":900},accept_downloads=True)
                errors=[]
                page.on("pageerror",lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                page.wait_for_function("() => document.querySelectorAll('.record-dot').length === 2")
                check_viewport(page, a)
                assert page.locator("aside").count()==0
                assert page.locator("#coreButton text").count()==0
                assert page.locator(".actual-satellite").count()==2
                assert page.locator(".folder-node").count()==1
                assert page.locator(".job-node").count()==2
                assert page.locator(".core-wave").count()==0
                assert page.locator("#atlasBar").is_hidden()
                page.locator("#menuToggle").click()
                assert page.locator("#atlasBar").is_visible()
                page.keyboard.press("Escape")
                assert page.locator("#atlasBar").is_hidden()
                def menu():
                    if page.locator("#atlasBar").is_hidden():
                        page.locator("#menuToggle").click()
                menu()
                page.locator("#settingsButton").click()
                assert page.locator(".palette-sample").count()==12
                for theme in ("imperial","cosmic","emerald","ruby","adaptive","metal","rubric","ocean","neon","burgundy","paper","lunar"):
                    page.locator("#theme").select_option(theme)
                    assert page.locator(".record-dot").count()==2
                page.locator("#lowPower").check()
                page.locator("#closeDesign").click()
                menu()
                for mode in ("circles","hex","force","plate","hud","command","rings"):
                    page.locator("#atlasMode").select_option(mode)
                    assert page.locator(".record-dot").count()==2, mode
                    assert page.locator(".actual-link").count()==1, mode
                    if mode=="hex":
                        assert page.locator(".mode-outline").first.evaluate("(el)=>el.tagName.toLowerCase()")=="polygon"
                page.locator("#opsButton").click()
                assert page.locator("#opsJobs .op-row").count()==2
                page.locator("#closeOps").click()
                menu()
                page.locator("#collapseAll").click()
                assert page.locator(".record-dot").count()==0
                page.locator("#expandAll").click()
                assert page.locator(".record-dot").count()==2
                page.locator("#groupMode").select_option("sector")
                page.locator("#groupMode").select_option("cluster")
                check_fast_reload(page)
                # With no pending change the next load must use the committed value.
                page.reload()
                page.wait_for_function("() => document.querySelector('#atlasMode').value==='hex' && document.querySelectorAll('.record-dot').length===2")
                menu()
                page.locator("#atlasMode").select_option("rings")
                with page.expect_download(timeout=20000) as dl:
                    page.locator("#exportPNG").click()
                png=Path(dl.value.path()).read_bytes()
                assert png[:8]==b"\x89PNG\r\n\x1a\n"
                assert struct.unpack(">II",png[16:24])==(2200,1800)
                for fmt,expected in [("2k",(2560,1440)),("4k",(3840,2160)),("8k",(7680,4320)),("svg",None)]:
                    menu()
                    page.locator("#settingsButton").click()
                    page.locator("#exportSize").select_option(fmt)
                    page.locator("#closeDesign").click()
                    menu()
                    with page.expect_download(timeout=30000) as dl:
                        page.locator("#exportPNG").click()
                    exported=Path(dl.value.path()).read_bytes()
                    if expected:
                        assert struct.unpack(">II",exported[16:24])==expected
                    else:
                        import xml.etree.ElementTree as ET
                        assert ET.fromstring(exported).tag.endswith("svg")
                menu()
                page.locator("#searchButton").click()
                page.locator("#searchQuery").fill("test b")
                page.locator("#searchForm button").click()
                page.locator("#searchResults .search-row").filter(has_text="Test B").wait_for()
                page.locator("#searchResults .find-node").click()
                page.wait_for_function("() => document.querySelectorAll('.record-dot.related').length > 0")
                menu()
                page.locator("#reset").click()
                menu()
                page.locator("#historyButton").click()
                page.wait_for_function("() => document.querySelectorAll('#historyPlot rect').length > 0")
                page.locator("#closeHistory").click()
                menu()
                page.locator("#contemplate").click()
                assert page.locator("body.contemplate").count()==1
                page.keyboard.press("Escape")
                assert page.locator("body.contemplate").count()==0
                page.locator(f'[data-id="{a}"]').click(force=True)
                page.wait_for_function("() => document.querySelector('#panel .detail')?.textContent.includes('Чтений: 1')")
                page.locator("#close").click()
                menu()
                page.locator("#reset").click()
                page.wait_for_function("() => document.querySelector('#scene').getAttribute('transform').includes('scale(1)')")
                page.wait_for_function("() => fetch('/api/camera').then(r=>r.json()).then(r=>Math.abs((r.camera.rings?.zoom||0)-1)<0.00001)")
                page.locator("#plus").click()
                page.wait_for_function("() => Math.abs(document.querySelector('#scene').getCTM().a / document.querySelector('#map').getCTM().a - 1.2)<0.00001")
                page.wait_for_function("() => fetch('/api/camera').then(r=>r.json()).then(r=>Math.abs((r.camera.rings?.zoom||0)-1.2)<0.00001)")
                page.wait_for_function("() => fetch('/api/settings').then(r=>r.json()).then(r=>r.settings?.mode==='rings')")
                page.reload()
                page.wait_for_function("() => document.querySelector('#map').dataset.cameraReady === 'true'")
                restored=page.evaluate("() => ({mode:document.querySelector('#atlasMode').value, transform:document.querySelector('#scene').getAttribute('transform'), zoom:document.querySelector('#scene').transform.baseVal.getItem(2).matrix.a})")
                print("Restored camera:", restored, "DB:", app.load_camera())
                assert restored["mode"]=="rings" and abs(restored["zoom"]-1.2)<0.00001, restored
                menu()
                assert not errors, errors
                # Fresh browser origin, no inherited localStorage: settings live in SQLite.
                other=ThreadingHTTPServer(("127.0.0.1",0),app.Handler)
                other_thread=threading.Thread(target=other.serve_forever,daemon=True)
                other_thread.start()
                try:
                    page.locator("#atlasMode").select_option("hud")
                    page.wait_for_function("() => fetch('/api/settings').then(r=>r.json()).then(r=>r.settings?.mode==='hud')")
                    fresh=browser.new_page()
                    fresh.goto(f"http://127.0.0.1:{other.server_port}/")
                    fresh.wait_for_function("() => document.querySelector('#atlasMode').value==='hud' && document.querySelectorAll('.record-dot').length===2")
                    fresh.close()
                finally:
                    other.shutdown()
                    other.server_close()
                    other_thread.join(timeout=5)
                # Independent new graph smoke: real data, local traversal, typed links and sector creation.
                menu()
                page.locator("#neuralButton").click()
                page.locator("#localRoot").fill(str(a))
                page.locator("#localGraph").click()
                page.wait_for_function("() => document.querySelector('#atlasMode').value==='neural' && document.querySelectorAll('.record-dot').length===2")
                assert page.locator(".actual-link").count()==1
                menu()
                page.locator("#neuralButton").click()
                page.locator("#newSector").fill("Дополнительный раздел")
                page.locator("#addSector").click()
                page.wait_for_function("() => document.querySelector('#neuralMessage').textContent.includes('Раздел создан')")
                page.locator("#fullGraph").click()
                page.wait_for_function("() => document.querySelectorAll('.neural-sector').length===11")
                menu()
                page.locator("#atlasMode").select_option("rings")
                page.wait_for_function("() => fetch('/api/settings').then(r=>r.json()).then(r=>r.settings?.mode==='rings')")
                # Real browser load and focus with 100,000 rows, no fake nodes.
                import time
                with app.database() as con:
                    con.executemany("INSERT INTO records(sector,title,cluster) VALUES(?,?,?)",[(app.SECTORS[i%10],f"Bulk {i}","Bulk") for i in range(100000)])
                start=time.perf_counter()
                page.reload()
                page.wait_for_function("() => document.querySelector('#headerTotal').textContent.includes('100002')")
                menu()
                page.locator("#atlasMode").select_option("rings")
                page.locator("#reset").click()
                page.locator('.sector[data-sector="Память"] .sector-hit').evaluate("(el) => el.dispatchEvent(new MouseEvent('click', {bubbles:true}))")
                page.wait_for_function("() => document.querySelector('#nodePage').textContent.includes('1000')")
                page.wait_for_function("() => document.querySelectorAll('.sector[data-sector=\"Память\"] .record-dot').length===1000")
                elapsed=time.perf_counter()-start
                print(f"Chromium 100k rows overview+focus: {elapsed:.3f}s")
                assert elapsed<30, elapsed
                assert not errors, errors
                # The logical page stays intact when the DOM is windowed.
                page.evaluate("""() => {
                    const v=[...positions.values()].find(v=>v.node.sector==="Память");
                    centerOn(v.p,15);
                }""")
                page.wait_for_function("""() => document.querySelectorAll('.record-dot').length>0
                    && document.querySelectorAll('.record-dot').length<1000
                    && [...positions.values()].filter(v=>v.node.sector==="Память").length===1000""")
                page.evaluate("() => overview()")
                page.wait_for_function("() => document.querySelectorAll('.record-dot').length===positions.size")
                assert not errors, errors
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

if __name__=="__main__":
    main()
