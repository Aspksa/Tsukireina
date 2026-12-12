"use strict";

// Only one SQLite write at a time. A tab can recover its last unacknowledged
// choice if reload cancels the HTTP request. Never replay it on a new server.
const pendingDesign = "tsukireina.pending.design";
let savingDesign = false;
function persistPrefs(){
    settingsDirty = true;
    if(!state) return;
    try { sessionStorage.setItem(pendingDesign, JSON.stringify({server:state.instance, prefs})) } catch {}
    if(savingDesign) return settingsQueue;
    savingDesign = true;
    settingsQueue = (async()=>{
        try {
            while(settingsDirty && state){
                const snapshot = {...prefs};
                await post("/api/settings", snapshot);
                if(JSON.stringify(snapshot) === JSON.stringify(prefs)){
                    settingsDirty = false;
                    try { sessionStorage.removeItem(pendingDesign) } catch {}
                }
            }
        } catch(error){
            notify("Настройки не сохранены в SQLite: "+error.message);
        } finally { savingDesign = false }
    })();
    return settingsQueue;
}
function restorePrefs(){
    if(!state) return;
    if(settingsLoaded){
        if(settingsDirty && !savingDesign) persistPrefs();
        return;
    }
    let pending;
    try { pending = JSON.parse(sessionStorage.getItem(pendingDesign)) } catch {}
    if(!settingsDirty && pending?.server === state.instance && pending.prefs){
        prefs = validated(pending.prefs);
        settingsDirty = true;
    }
    if(state.settings && !settingsDirty) prefs = validated(state.settings);
    else persistPrefs();
    settingsLoaded = true;
    syncControls();
}

// Keep the coordinates for search, layout and navigation even when an SVG
// element has never been created. Reuse mounted nodes across structural edits.
function addDot(group,node,p,c,size,square=false){
    const old = recordPool.get(node.id);
    const dot = old?.square === square ? old.dot : null;
    positions.set(node.id,{node,p,c,size,baseSize:size,square,group,dot,label:old?.label,
        fresh:lastRender && node.id>maxKnownId, emphasis:0, hidden:false});
}
function attr(element,key,value){
    if(element.getAttribute(key)!==String(value)) element.setAttribute(key,value);
}
function styleDot(v){
    if(!v.dot) return;
    v.dot.classList.toggle("related",v.emphasis===1);
    v.dot.classList.toggle("dim",v.emphasis===-1);
    v.dot.classList.toggle("neural-hidden",v.hidden);
    v.dot.classList.toggle("neural-match",matchIds.has(v.node.id));
    v.label?.classList.toggle("neural-hidden",v.hidden);
    if(v.light){ v.light.classList.toggle("neural-hidden",v.hidden); v.light.classList.toggle("dim",v.emphasis===-1) }
}
function emphasize(v,yes){
    const next = yes==null ? 0 : yes ? 1 : -1;
    if(v.emphasis!==next){ v.emphasis=next; styleDot(v) }
}
function mountRecord(v){
    const {node,size,square,group,c}=v;
    const dot = v.dot ??= el(square?"rect":"circle");
    const attrs = {fill:c,class:"record-dot"+(v.fresh&&motion()?" born":""),
        opacity:v.opacity,"data-id":node.id,role:"button","aria-label":node.title};
    Object.assign(attrs,square?{width:2*size,height:2*size,rx:.45}:{r:size});
    for(const [key,value] of Object.entries(attrs)) attr(dot,key,value);
    v.fresh=false;
    const neural=prefs.mode==="neural";
    dot.classList.toggle("neural-pin",neural && pinMap.has(node.id));
    styleDot(v);
    setDotPosition(v,v.current||v.p);
    group.append(dot);
    paintRecord(v);
    if(v.halo) group.append(v.halo,v.projectLabel);
}
function setDotPosition(v,p){
    v.current=p;
    if(!v.dot) return;
    attr(v.dot,"cx",p[0]); attr(v.dot,"cy",p[1]);
    if(v.square){ attr(v.dot,"x",p[0]-v.size); attr(v.dot,"y",p[1]-v.size) }
    if(v.light){attr(v.light,"cx",p[0]);attr(v.light,"cy",p[1])}
    if(v.halo){
        attr(v.halo,"cx",p[0]); attr(v.halo,"cy",p[1]);
        attr(v.projectLabel,"x",p[0]+8); attr(v.projectLabel,"y",p[1]-6);
    }
    if(v.label) placeLabel(v,p)
}
function unmountRecord(v){
    v.dot?.remove(); v.light?.remove(); v.label?.remove(); v.halo?.remove(); v.projectLabel?.remove();
}
function placeLabel(v,p){
    attr(v.label,"x",p[0]);
    // Leave room for font descenders, collision padding and subpixel rounding.
    attr(v.label,"y",p[1]-(v.square?v.size:Math.min(v.size,6/detailScale))-8/detailScale);
}
function labelObstacles(){
    // Reserve the marks themselves before placing captions in free space.
    const rects=[];
    if(zoom<2.8) return rects;
    const matrix=$("scene").getScreenCTM();
    if(!matrix) return rects;
    for(const id of visibleIds||[]){
        const v=positions.get(id);
        if(!v || v.hidden) continue;
        const p=v.current||v.p, x=p[0]*matrix.a+matrix.e, y=p[1]*matrix.d+matrix.f;
        const r=(v.square?v.size*detailScale:Math.min(v.size*detailScale,6))+1;
        rects.push({id:-1,l:x-r,r:x+r,t:y-r,b:y+r});
    }
    return rects;
}
function updateDetail(v,level){
    if(!level || v.hidden || v.halo){ v.label?.remove(); return }
    const label=v.label ??= el("text",{class:"node-name hidden-label","text-anchor":"middle"});
    const {node}=v, p=v.current||v.p;
    const title=node.title.length>28 ? node.title.slice(0,27)+"…" : node.title;
    const text=level===2 ? title+"  ·  #"+node.id+"  ·  "+(node.read_count||0)+" чт." : title;
    if(label.textContent!==text) label.textContent=text;
    placeLabel(v,p);
    if(!label.isConnected) v.group.append(label);
}

// Use the actual SVG viewport, including the letterboxed area of a wide screen.
let viewportScale=1, detailShown=-1, detailScale=1, lastScale=0;
function measureViewport(){
    const map=$("map");
    viewportScale=Math.min(map.clientWidth/1100,map.clientHeight/900)||1;
    applyZoom();
}
function visibleBounds(){
    const w=$("map").clientWidth/(2*viewportScale*zoom)+12;
    const h=$("map").clientHeight/(2*viewportScale*zoom)+12;
    const x=CX-panX/zoom, y=CY-panY/zoom;
    return {l:x-w,r:x+w,t:y-h,b:y+h};
}
function scheduleCull(){
    if(!cullFrame) cullFrame=requestAnimationFrame(syncViewport);
}
function syncViewport(){
    if(cullFrame) cancelAnimationFrame(cullFrame);
    cullFrame=0;
    const bounds=visibleBounds(), {l,r,t,b}=bounds, visible=new Set();
    for(let x=Math.floor(l/64);x<=Math.floor(r/64);x++){
        for(let y=Math.floor(t/64);y<=Math.floor(b/64);y++){
            for(const id of spatial.get(x+":"+y)||[]){
                const [px,py]=positions.get(id).p;
                if(px>=l && px<=r && py>=t && py<=b) visible.add(id);
            }
        }
    }
    const level=!prefs.labels||zoom<2.8 ? 0 : zoom<6 ? 1 : 2;
    if(visibleIds) for(const id of visibleIds) if(!visible.has(id)) unmountRecord(positions.get(id));
    let labelsMounted=false;
    for(const id of visible){
        const v=positions.get(id), entering=!visibleIds?.has(id);
        if(entering) mountRecord(v);
        if(entering || lastScale!==detailScale){
            if(!v.square) attr(v.dot,"r",Math.min(v.size,6/detailScale));
            if(v.light) attr(v.light,"r",Math.min(v.size+1.6,9/detailScale));
        }
        if(entering || detailShown!==level || (level && lastScale!==detailScale)){
            updateDetail(v,level);
            if(level && (entering || detailShown!==level)) labelsMounted=true;
        }
    }
    // A slow frame can mount hidden labels after the camera's label timer fired.
    if(labelsMounted) scheduleLabels();
    lastScale=detailScale;
    detailShown=level;
    visibleIds=visible;
    syncSatellites(bounds);
    syncLinks(bounds);
}
function intersects(a,b,box){
    return !(a[0]<box.l && b[0]<box.l || a[0]>box.r && b[0]>box.r ||
             a[1]<box.t && b[1]<box.t || a[1]>box.b && b[1]>box.b);
}
function mountPath(path,show){
    if(show && !path.isConnected) $("links").append(path);
    else if(!show && path.isConnected) path.remove();
}

// Only real record_links receive signals. The moving dash follows the same
// geometry as its edge, including while nodes change their positions.
function syncLinks(bounds){
    for(const m of membershipEdges){
        const v=positions.get(m.recordId);
        const a=v && m.recordAtStart ? v.p : m.a;
        const b=v && !m.recordAtStart ? v.p : m.b;
        mountPath(m.path,!v?.hidden && intersects(a,b,bounds));
    }
    let budget=motion()?animationBudget():0;
    const candidates=[];
    for(const e of edges){
        const a=positions.get(e.source), b=positions.get(e.target);
        const show=!a.hidden && !b.hidden && intersects(a.p,b.p,bounds);
        mountPath(e.path,show);
        if(show && budget && !e.path.classList.contains("dim") &&
           (visibleIds.has(e.source)||visibleIds.has(e.target))) candidates.push(e);
        else e.signal?.remove();
    }
    for(const e of candidates){
        if(budget--<=0){e.signal?.remove();continue}
        if(!e.signal){
            e.signal=el("path",{class:"neural-signal",pathLength:100,stroke:e.path.style.getPropertyValue("--edge"),
                style:"animation-delay:-"+((e.source*13+e.target*7)%29/10)+"s"});
        }
        if(!e.signal.isConnected){
            e.signal.setAttribute("d",e.path.getAttribute("d"));
            $("links").append(e.signal);
        }
    }
}
function cancelCamera(){
    cancelAnimationFrame(cameraFrame);
    wheelTarget=null;
}
let wheelTarget=null;
function wheelZoom(event){
    event.preventDefault();
    if(!event.deltaY) return;
    const at=viewPoint(event.clientX,event.clientY);
    const delta=event.deltaY*(event.deltaMode===1?16:event.deltaMode===2?800:1);
    const factor=Math.exp(-Math.max(-240,Math.min(240,delta))*.00125);
    const z=Math.min(20,Math.max(.5,(wheelTarget??zoom)*factor));
    if(!motion()){setZoom(z,at);return}
    const ratio=z/zoom;
    lastInput=Date.now();
    cameraDirty=true;
    const x=at.x-CX-(at.x-CX-panX)*ratio, y=at.y-CY-(at.y-CY-panY)*ratio;
    rememberCamera({zoom:z,x,y});
    cameraTo(z,x,y,false,155);
    wheelTarget=z;
}

// An outer icon can be on screen while the associated record is not.
const satellites=new Map();
function outerIcon(n,p,from,c,i){
    const folder=folderPositions.get(n.sector+"\u0000"+n.cluster);
    if(folder) from=folder.p;
    satellites.set(n.id,{n,p,c,i});
    membership(from,p,c,n.sector,n.cluster,folder?null:n.id,!folder);
    if(activeRecently(n)) animateEdge(from,p,c);
}
function makeSatellite(item){
    const {p,c,i,n}=item;
    const icon=el("g",{class:"satellite actual-satellite"+(n.sector==="Навыки"?" skill-node":""),
        style:"color:"+c,tabindex:0,role:"button","data-sector":n.sector,
        "data-record-icon":n.id,"aria-label":n.title});
    icon.append(el("circle",{cx:p[0],cy:p[1],r:6.5}),el("circle",{cx:p[0],cy:p[1],r:4.9,class:"icon-inner"}));
    precisionGlyph(icon,p,i);
    icon.append(el("title"));
    interactive(icon,()=>openRecord(item.n));
    item.icon=icon;
    return icon;
}
function patchSatellite({icon,n}){
    if(!icon) return;
    attr(icon,"opacity",activeRecently(n)?1:Math.min(.92,.64+.10*Math.log2(1+(n.read_count||0))));
    const title=icon.querySelector("title"), value=recordTooltip(n);
    if(title.textContent!==value) title.textContent=value;
}
function syncSatellites({l,r,t,b}){
    for(const item of satellites.values()){
        const [x,y]=item.p;
        if(x<l || x>r || y<t || y>b){
            if(item.icon?.isConnected) item.icon.remove();
            continue;
        }
        if(item.icon?.isConnected) continue;
        const icon=item.icon||makeSatellite(item);
        patchSatellite(item);
        const type=graphFilter.type;
        icon.classList.toggle("neural-hidden",type!=="all" && type!=="record"
            && !(type==="skill" && item.n.sector==="Навыки"));
        $("satellites").append(icon);
    }
}
