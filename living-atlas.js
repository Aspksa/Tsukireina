"use strict";

// Geometry is computed from full sector counts, independently of the visible page.
function ringExtent(count, peak){
    const fraction=Math.sqrt(count/Math.max(1,peak));
    return 156+(count?30+Math.min(96,4*Math.sqrt(count))+16*fraction:23)*(.65+.45*prefs.shape);
}
function slotLayout(total,a,b,r0,r1,style){
    const mid=(a+b)/2, span=b-a, length=r1-r0;
    const width=Math.max(1,2*r0*Math.tan(Math.min(.67,span*.44)));
    const columns=Math.max(1,Math.min(36,Math.floor(width/2.1),
        Math.round(Math.sqrt(total*width/length)*(.8+.055*(style%4)))));
    const rows=Math.ceil(total/columns), pitch=width/columns;
    const ux=Math.cos(mid),uy=Math.sin(mid);
    return j=>{
        const r=r0+(Math.floor(j/columns)+.5)*length/rows;
        const t=(j%columns+.5-columns/2)*pitch;
        return [CX+r*ux-t*uy,CY+r*uy+t*ux];
    };
}
function drawCluster(group,items,g,a,b,color,capacity,style){
    const n=Math.max(capacity,items.length,4);
    const layout=slotLayout(n,a,b,156,g.end,style);
    // Distribute records over the lane. The faint guide remains a single path.
    let scaff="",next=0;
    for(let j=0;j<n;j++){
        const p=layout(j);
        if(next<items.length && j===Math.floor((next+.5)*n/items.length)){
            addDot(group,items[next++],p,color,items.length>400?1:1.55);
        } else scaff+="M"+p[0].toFixed(1)+" "+p[1].toFixed(1)+"h.01";
    }
    if(scaff)group.append(el("path",{d:scaff,stroke:color,"stroke-width":1.95,class:"scaffold"}));
    return g.end;
}

const seaColors=["#46d8bf","#81baff","#28d0b1","#f2b567","#a394f6","#7bc9fc",
    "#98dcd8","#838ff2","#58d7b4","#eab677","#9ab3de","#6da0f2"];
function recordLight(node,now){
    const time=Date.parse((node.last_read||node.created||"").replace(" ","T")+"Z");
    const age=now-time, reads=Math.max(0,node.read_count||0);
    const fresh=age>=0&&age<60000;
    const energy=Math.min(1,.21*Math.log2(1+reads)+(fresh ? .72 : age<3600000 ? .24 : 0));
    return {energy,active:fresh||reads>=5};
}
function refreshLights(){
    const now=Date.now(), groups=new Map();
    for(const v of positions.values()){
        const {energy,active}=recordLight(v.node,now);
        v.size=v.baseSize*(.68+energy*.91);
        v.opacity=(.40+.60*energy)*(v.square ? .88 : 1);
        v.lit=false;
        if(!active||v.halo||v.hidden)continue;
        if(!groups.has(v.node.sector))groups.set(v.node.sector,[]);
        groups.get(v.node.sector).push(v);
    }
    // A bulk import must not create thousands of glowing rings.
    const cap=["eco","fast"].includes(effectiveQuality())?1:names.length>30?2:4;
    for(const group of groups.values()){
        group.sort((a,b)=>b.opacity-a.opacity||b.node.id-a.node.id);
        for(const v of group.slice(0,cap))v.lit=true;
    }
    for(const v of positions.values())if(v.dot?.isConnected) paintRecord(v);
}
function paintRecord(v){
    const d=v.dot,p=v.current||v.p;
    attr(d,"opacity",v.opacity);
    d.classList.toggle("neural-recent",prefs.mode==="neural"&&activeRecently(v.node));
    if(v.square){
        attr(d,"width",2*v.size);attr(d,"height",2*v.size);
        attr(d,"x",p[0]-v.size);attr(d,"y",p[1]-v.size);
    }else attr(d,"r",Math.min(v.size,6/detailScale));
    if(!v.lit||v.hidden){v.light?.remove();return}
    const light=v.light??=el("circle",{class:"active-outline",fill:"none","pointer-events":"none"});
    light.classList.toggle("dim",v.emphasis===-1);
    attr(light,"cx",p[0]);attr(light,"cy",p[1]);attr(light,"stroke",v.c);
    attr(light,"r",Math.min(v.size+1.6,9/detailScale));
    if(!light.isConnected)v.group.insertBefore(light,d);
}

// A sector owns a disjoint angular interval. Keep neighboring groups apart
// and break long rows into runs of icons from the same folder.
const orbitRadii=[389,405,421];
function orbitRecords(name,i,g,nodes){
    const capacity=Math.max(1,Math.floor((g.b-g.a)*orbitRadii[0]/15));
    const count=stats(name).count;
    const depth=count>=100?3:count>=32?2:1;
    const max=prefs.low?Math.min(8,capacity):Math.min(72,capacity*depth);
    const rows=nodes.slice(0,max).sort((a,b)=>a.cluster.localeCompare(b.cluster)||b.id-a.id);
    let offset=0;
    for(const radius of orbitRadii){
        if(offset>=rows.length)break;
        const slots=[];
        let last,slot=0;
        while(offset<rows.length){
            const n=rows[offset];
            if(last!==undefined&&last!==n.cluster)slot+=.65;
            if(slot>=capacity)break;
            slots.push({slot,n});
            offset++;slot++;last=n.cluster;
        }
        const mid=slots.at(-1).slot/2;
        for(const {n,slot} of slots){
            const p=point(radius,g.mid+(slot-mid)*15/radius);
            const c=positions.get(n.id)?.c||sectorColor(i);
            outerIcon(n,p,positions.get(n.id).p,c,i);
        }
    }
}

// Balanced axial hex rings. The final partial ring is spaced around the core.
function hexPlan(){
    const depth=Math.max(1,Math.ceil((Math.sqrt(1+4*names.length/3)-1)/2));
    const cells=[];
    for(let ring=1;ring<=depth;ring++){
        const layer=[];
        for(let q=-ring;q<=ring;q++)for(let s=-ring;s<=ring;s++){
            if(Math.max(Math.abs(q),Math.abs(s),Math.abs(q+s))!==ring)continue;
            layer.push([q+s/2,Math.sqrt(3)*s/2]);
        }
        layer.sort((a,b)=>Math.atan2(a[1],a[0])-Math.atan2(b[1],b[0]));
        const count=Math.min(layer.length,names.length-cells.length);
        for(let k=0;k<count;k++)cells.push(layer[Math.floor(k*layer.length/count)]);
    }
    const width=Math.max(1,...cells.map(p=>Math.abs(p[0])));
    const height=Math.max(1,...cells.map(p=>Math.abs(p[1])));
    const gutter=11;
    const fit=Math.min((538-gutter*width)/(Math.sqrt(3)*(width+.5)),
                       (438-gutter*height)/(Math.sqrt(3)*height+1));
    const radius=Math.max(Math.min(fit,51),Math.min(106,fit)*prefs.clusterSize),step=Math.sqrt(3)*radius+gutter;
    return {radius,anchors:cells.map(([x,y])=>[CX+x*step,CY+y*step])};
}
let hexLayout;
function hexRadius(){return hexLayout.radius}
function hexAnchors(){hexLayout=hexPlan();return hexLayout.anchors}
function drawOuterRecords(name,i,g,anchor,mode,r,nodes){
    if(!expanded&&focused!==name)return;
    if(mode==="rings"){orbitRecords(name,i,g,nodes);return}
    if(name==="Навыки"&&mode!=="hex")return;
    const limit=mode==="hex"?(r<66?6:10)
        :mode==="circles"?Math.min(42,Math.floor(TAU*r/14)):8;
    const shown=nodes.slice(0,prefs.low?Math.min(limit,8):limit);
    shown.forEach((n,j)=>{
        let p;
        if(mode==="hex"){
            // Each edge gets its midpoint first and a second slot only if needed.
            const side=j%6,angle=side*TAU/6;
            const offset=side===4?-r*.23:side===5?r*.23:
                j>=6?r*.205:j+6<shown.length?-r*.205:0;
            const edge=r*Math.sqrt(3)/2-4;
            p=[anchor[0]+edge*Math.cos(angle)-offset*Math.sin(angle),
               anchor[1]+edge*Math.sin(angle)+offset*Math.cos(angle)];
        }else{
            const a=j*TAU/shown.length+Math.PI/6,rr=mode==="circles"?r-1:r+8;
            p=[anchor[0]+rr*Math.cos(a),anchor[1]+rr*Math.sin(a)];
        }
        outerIcon(n,p,positions.get(n.id)?.p||anchor,sectorColor(i),i);
    });
}
function circleAnchors(){
    const step=TAU/names.length;
    return names.map((_,i)=>point(327,-Math.PI/2+i*step));
}
function circleRadius(n){
    const room=327*Math.sin(Math.PI/names.length)-3;
    return Math.max(8,Math.min(room,86,(25+Math.log2(n+1)*6.5)*prefs.clusterSize));
}

// Draw a bounded fan. Prefer cross-sector neighbors, then the sector's own
// records and satellites. Stop at the label margin so the caption stays clear.
function drawHoverFan(name,folder,linked){
    const group=[...$("sectors").querySelectorAll(".sector")].find(g=>g.dataset.sector===name);
    const label=group?.querySelector(".sector-label");
    const box=folder===null && label && getComputedStyle(label).visibility==="visible"
        ? label.getBBox():null;
    if(box && group.querySelector(".sector-count")?.getBoundingClientRect().width){
        box.height+=12;
    }
    const target=box?[box.x+box.width/2,box.y+box.height/2]
        :folderPositions.get(name+"\u0000"+folder)?.p||modeAnchors.get(name);
    if(!target)return;
    const neighbors=[],local=[],outer=[];
    for(const id of linked){
        const v=positions.get(id);
        if(!v||v.hidden)continue;
        const own=v.node.sector===name&&(folder===null||v.node.cluster===folder);
        (own?local:neighbors).push({p:v.p,c:v.c});
    }
    for(const item of satellites.values()){
        if(item.n.sector===name&&(folder===null||folder===item.n.cluster)
            && !positions.get(item.n.id)?.hidden)outer.push(item);
    }
    const layer=document.createDocumentFragment(),cap=prefs.low?8:24;
    function rays(items,limit,kind){
        const take=Math.min(items.length,limit);
        for(let i=0;i<take;i++){
            const {p,c}=items[Math.floor(i*items.length/take)];
            const dx=p[0]-target[0],dy=p[1]-target[1],length=Math.hypot(dx,dy);
            if(length<6)continue;
            const margin=box?Math.min((box.width/2+4)/Math.abs(dx),(box.height/2+3)/Math.abs(dy)):5/length;
            if(margin>=1)continue;
            const end=[target[0]+dx*margin,target[1]+dy*margin];
            layer.append(el("path",{class:"hover-fan fan-"+kind,d:edgePath(p,end),stroke:c}));
        }
    }
    rays(local,cap,"local");rays(outer,Math.ceil(cap/2),"outer");rays(neighbors,cap,"linked");
    $("links").append(layer);
}

const scopeTarget=".sector-hit,.sector-label,.mode-outline,.command-marker,.folder-node,.actual-satellite";
function placeCard(x,y){
    const card=$("sectorCard");
    if(card.hidden)return;
    const w=card.offsetWidth,h=card.offsetHeight;
    const left=x+w+22<innerWidth?x+16:x-w-16;
    const top=y+h+22<innerHeight?y+16:y-h-16;
    card.style.left=Math.max(6,Math.min(innerWidth-w-6,left))+"px";
    card.style.top=Math.max(6,Math.min(innerHeight-h-6,top))+"px";
}
function inspectScope(e){
    if(drag?.moved)return;
    const target=e.target.closest?.(scopeTarget);
    if(!target||(e.relatedTarget instanceof Node&&target.contains(e.relatedTarget)))return;
    const name=target.closest("[data-sector]")?.dataset.sector;
    if(!name)return;
    const folder=target.dataset.folder??null;
    showScope(name,folder);
    if(target.classList.contains("actual-satellite")){
        const n=positions.get(Number(target.dataset.recordIcon))?.node;
        if(n){$("tooltip").textContent=recordTooltip(n);$("tooltip").hidden=false}
        return;
    }
    const card=$("sectorCard"), s=stats(name);
    const links=edges.filter(edge=>{
        const a=positions.get(edge.source),b=positions.get(edge.target);
        return !a.hidden && !b.hidden && (a.node.sector===name || b.node.sector===name);
    });
    $("cardTitle").textContent=name;
    $("cardRecords").textContent=s.count.toLocaleString("ru-RU");
    $("cardFolders").textContent=s.clusters?.length||0;
    $("cardActivity").textContent=s.activity||0;
    $("cardLinks").textContent=links.length;
    $("cardFolder").hidden=folder===null;
    $("cardFolder").textContent=folder||"";
    card.style.setProperty("--sector",sectorColor(names.indexOf(name)));
    card.hidden=false;
    const rect=target.getBoundingClientRect();
    placeCard(e.clientX??rect.right,e.clientY??rect.top);
}
function exitScope(e){
    const target=e.target.closest?.(scopeTarget);
    if(!target||(e.relatedTarget instanceof Node&&target.contains(e.relatedTarget)))return;
    clearScope();
    $("tooltip").hidden=true;
}
function bindInspection(){
    const map=$("map");
    for(const event of ["pointerover","focusin"])map.addEventListener(event,inspectScope);
    for(const event of ["pointerout","focusout"])map.addEventListener(event,exitScope);
    map.addEventListener("pointermove",e=>{
        if(drag?.moved&&hoverScope)clearScope();
        else placeCard(e.clientX,e.clientY);
    });
    map.addEventListener("pointerleave",()=>{if(hoverScope)clearScope()});
    document.addEventListener("keydown",e=>{if(e.key==="Escape"&&hoverScope)clearScope()});
    window.addEventListener("blur",()=>{if(hoverScope)clearScope()});
}

// Reserve a small gap in the crown for the two SQLite maintenance controls.
function drawCenterCrown(){
    if(!["hex","circles"].includes(prefs.mode))return;
    const folders=(state?.sectors||[]).filter(s=>s.count);
    const radius=43, span=TAU-1, spacing=span/Math.max(1,folders.length);
    const size=Math.min(5,radius*spacing*.42);
    folders.forEach((s,i)=>{
        const p=point(radius,2.77+(i+.5)*spacing),idx=names.indexOf(s.name);
        const g=el("g",{class:"satellite crown-node",style:"color:"+sectorColor(idx),
            transform:"translate("+p.join(" ")+") scale("+size/5+")",
            role:"button",tabindex:0,"data-sector":s.name,"aria-label":s.name});
        g.append(el("circle",{cx:0,cy:0,r:5}));
        glyph(g,0,0,idx);
        interactive(g,()=>focusSector(s.name));
        $("satellites").append(g);
    });
}
