"""Real Chromium smoke test. Run with playwright installed."""
import json
import struct
import tempfile
import threading
from pathlib import Path
from http.server import ThreadingHTTPServer
import app
from unittest.mock import patch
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
    page.wait_for_function("""() => !labelPending &&
        document.querySelector('.node-name:not(.hidden-label)')?.textContent.includes('чт.')""")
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


def check_living_atlas(page):
    """Stress the regular UI with 50 populated SQLite sectors and real links."""
    extra = ["Группа " + str(i) for i in range(12, 51)]
    for name in extra:
        app.create_sector(name)
    with app.database() as con:
        con.executemany(
            "INSERT INTO records(sector,title,cluster,created,read_count) VALUES(?,?,?,'2020-01-01 00:00:00',?)",
            [(name, f"Страница {i}", "Примеры", 7 if i == 19 else 0)
             for name in ["Дополнительный раздел", *extra] for i in range(20)])
    a = app.add_record({"sector":extra[0],"title":"Связь A"})
    b = app.add_record({"sector":extra[1],"title":"Связь Б"})
    app.link_records(a, b)
    page.evaluate("async() => {await settingsQueue;await cameraQueue}")
    page.reload()
    page.wait_for_function("() => state?.total===100804 && names.length===50")
    page.evaluate("""() => {
        Object.assign(prefs,{mode:"rings",theme:"ocean",quality:"balanced",low:false});
        overview();
    }""")
    assert page.locator(".sector").count() == 50
    assert page.evaluate("""() => {
        const extent=name=>sectorGeometry.get(name).end;
        const radii=new Set([...satellites.values()].map(({p})=>Math.round(Math.hypot(p[0]-CX,p[1]-CY))));
        return extent("Память")>extent("Группа 12") && radii.size===3;
    }""")
    assert page.evaluate("""() => {
        const rows=[...positions.values()].filter(v=>v.node.sector==="Группа 12");
        const hot=rows.find(v=>v.node.read_count===7), cold=rows.find(v=>!v.node.read_count && !activeRecently(v.node));
        return hot.size>cold.size && hot.opacity>cold.opacity && hot.light?.isConnected && !cold.light;
    }""")
    label=page.locator('.sector[data-sector="Группа 12"] .sector-hit')
    label.evaluate("""el=>el.dispatchEvent(new PointerEvent("pointerover",{
        clientX:1270,clientY:890,bubbles:true}))""")
    box=page.locator("#sectorCard").bounding_box()
    assert box and box["x"]+box["width"]<=1280 and box["y"]+box["height"]<=900
    label.evaluate("""el=>el.dispatchEvent(new PointerEvent("pointerout",{bubbles:true}))""")
    assert page.locator("#sectorCard").is_hidden()
    label.focus()
    page.locator("#sectorCard").wait_for()
    assert page.locator("#cardTitle").inner_text()=="Группа 12"
    assert page.locator("#cardRecords").inner_text()=="21"
    assert page.locator("#cardLinks").inner_text()=="1"
    assert page.locator(".fan-linked").count()==1
    assert page.evaluate("() => new Set([...document.querySelectorAll('.hover-fan')].map(n=>n.getAttribute('stroke'))).size>1")
    page.keyboard.press("Escape")
    assert page.locator("#sectorCard").is_hidden()
    assert page.locator(".hover-fan").count()==0
    for mode in ("rings","hex","command","circles"):
        page.evaluate("mode => {switchMode(mode);overview()}",mode)
        assert page.evaluate("""() => {
            if(modeAnchors.size!==50 || [...positions.values()].some(v=>!v.p.every(Number.isFinite)))return false;
            if(prefs.mode==="command"||prefs.mode==="circles"){
                const radii=[...modeAnchors.values()].map(p=>Math.hypot(p[0]-CX,p[1]-CY));
                return Math.max(...radii)-Math.min(...radii)<.001;
            }
            const pts=[...satellites.values()].map(x=>x.p);
            if(pts.length<50)return false;
            for(let i=0;i<pts.length;i++)for(let j=0;j<i;j++){
                if(Math.hypot(pts[i][0]-pts[j][0],pts[i][1]-pts[j][1])<13)return false;
            }
            return true;
        }"""),mode
        if mode=="hex":
            assert page.locator(".sector polygon.mode-outline").count()==50
            assert page.locator('.actual-satellite[data-sector="Навыки"]').count()>0
            assert page.evaluate("""() => [...modeAnchors.values()].every(([x,y])=>
                x>=hexRadius()*.866 && x<=1100-hexRadius()*.866 && y>=hexRadius() && y<=900-hexRadius())""")
    page.evaluate("async() => {switchMode('rings');await settingsQueue}")
    assert app.load_settings()["theme"]=="ocean"
    assert app.snapshot()["total"]==100804


def check_chat(page):
    """Use only the temporary database and an offline Cloud.ru stand-in."""
    requests = []
    def fake_cloud(key, payload=None, generation=None):
        if key != "test-only":
            raise app.cloud_chat.ChatError("Cloud.ru (401). Ключ отклонён.")
        if not payload:
            yield ["test/a","test/b"]
            return
        requests.append(payload)
        yield "Ответ "
        if payload["messages"][-1]["content"] == "Стоп":
            generation.stopped.wait(5)
            generation.check()
        yield "Искорки <b>текст</b>"

    with patch.object(app.cloud_chat, "cloud_request", fake_cloud):
        page.reload()
        page.wait_for_function("() => document.querySelector('#chatModel').textContent.includes('Настроить')")
        pane = page.locator("#chatPane")
        assert pane.is_visible()
        assert pane.bounding_box()["x"] >= page.locator("main").bounding_box()["width"]-1
        page.click("#chatConnect")
        page.fill("#cloudKey","wrong")
        page.click("#cloudCheck")
        page.wait_for_selector("#cloudFeedback:has-text('401')")
        page.fill("#cloudKey","test-only")
        page.click("#cloudCheck")
        page.select_option("#cloudModels","test/b")
        page.click("#cloudSave")
        page.wait_for_selector("#chatModel.ready")
        assert not page.input_value("#cloudKey")
        assert not requests
        page.fill("#chatInput","Привет")
        page.press("#chatInput","Enter")
        page.wait_for_selector("#chatStop",state="hidden")
        page.wait_for_selector(".answer:has-text('Искорки')")
        assert not page.locator(".answer b").count()
        assert requests[0]["model"]=="test/b"
        page.fill("#chatInput","Продолжи")
        page.click("#chatSend")
        page.wait_for_selector("#chatStop",state="hidden")
        assert len(requests[1]["messages"])==4
        page.click("#chatNew")
        assert not page.locator(".answer").count()
        page.fill("#chatInput","Стоп")
        page.click("#chatSend")
        page.wait_for_selector(".answer:has-text('Ответ')")
        page.click("#chatStop")
        page.wait_for_selector("#chatStatus:has-text('остановлена')")
        page.reload()
        page.wait_for_selector(".answer:has-text('Искорки')")
        assert page.locator(".answer").count()==2
        page.set_viewport_size({"width":360,"height":740})
        page.wait_for_selector("#chatPane",state="hidden")
        page.click("#chatOpen")
        page.click("#chatHistory")
        page.once("dialog",lambda d: d.accept())
        page.click("#threadList button:last-child")
        page.wait_for_selector("#threadList:has-text('пока нет')")
        page.click("#threadsClose")
        page.click("#chatSetup")
        page.once("dialog",lambda d: d.accept())
        page.click("#cloudRemove")
        page.wait_for_selector("#chatConnect")
        assert not app.CHAT.state()["configured"]
        page.click("#chatClose")
        assert not pane.is_visible()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        app.DB=Path(tmp)/"test.sqlite3"
        app.CHAT=app.cloud_chat.CloudChat(app.database,Path(tmp))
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
                check_living_atlas(page)
                assert not errors, errors
                check_chat(page)
                assert not errors, errors
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

if __name__=="__main__":
    main()
