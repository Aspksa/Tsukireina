"use strict";
(()=>{
    const el=id=>document.getElementById(id);
    const pane=el("chatPane"), scroll=el("chatScroll"), input=el("chatInput");
    const messages=el("chatMessages"), dialog=el("cloudDialog"), history=el("threadsDialog");
    const narrow=matchMedia("(max-width:850px)");
    const call=(name,body={})=>post("/api/chat/"+name,body);
    let config,thread=null,first=null,active=null,loading=false,checked=false;
    function openPane(on){
        pane.hidden=!on;
        el("chatOpen").setAttribute("aria-expanded",String(on));
        if(on)scroll.scrollTop=scroll.scrollHeight;
    }
    openPane(!narrow.matches);
    narrow.addEventListener("change",()=>openPane(!narrow.matches));
    el("chatOpen").onclick=()=>openPane(pane.hidden);
    el("chatClose").onclick=()=>{openPane(false);el("chatOpen").focus()};
    function notice(text,error=false,where="chatStatus"){
        el(where).textContent=text;
        el(where).classList.toggle("error",error);
    }
    function controls(){
        const busy=!!active||loading;
        for(const name of ["chatSetup","chatNew","chatHistory","chatEarlier","chatModel","chatConnect"])
            el(name).disabled=busy;
        el("chatSend").hidden=!!active;
        el("chatStop").hidden=!active;
        el("chatSend").disabled=busy||!input.value.trim();
    }
    function refreshUI(data){
        config=data;
        const ready=config.configured;
        el("chatModel").textContent=ready?"Cloud.ru · "+config.model:"Cloud.ru · Настроить";
        el("chatModel").title=ready?config.model+" · Настройки Cloud.ru":"Настройки Cloud.ru";
        el("chatModel").classList.toggle("ready",ready);
        el("chatConnect").hidden=ready;
        el("chatIdeas").hidden=!ready;
        el("chatIntro").textContent=ready?"Задайте вопрос или выберите тему для разговора.":"Подключите Cloud.ru, чтобы начать диалог с Искоркой.";
        controls();
    }
    function autosize(){
        input.style.height="auto";
        input.style.height=Math.min(155,input.scrollHeight)+"px";
        controls();
    }
    function message(role,text,model=""){
        const node=document.createElement("div");
        node.className="chatLine "+role;
        const content=document.createElement("div");
        content.textContent=text;
        if(role==="answer"){
            const head=document.createElement("div"),name=document.createElement("span");
            head.className="replyBy";
            name.textContent=model;
            const copy=document.createElement("button");
            copy.textContent="Копировать";
            copy.onclick=async()=>{
                try{
                    await navigator.clipboard.writeText(content.textContent);
                    copy.textContent="Скопировано";
                    setTimeout(()=>copy.textContent="Копировать",1500);
                }catch{notice("Выделите текст и скопируйте вручную.",true)}
            };
            head.append("Искорка",name,copy);
            node.append(head);
        }
        node.append(content);
        return {node,content};
    }
    async function readThread(id,older=false){
        if(active||loading)return;
        loading=true;controls();
        try{
            const data=id?await call("history",{thread:id,...(older?{before:first}:{})}):{turns:[]};
            const h=scroll.scrollHeight;
            if(!older){messages.replaceChildren();thread=id;first=null;notice("")}
            const fragment=document.createDocumentFragment();
            for(const turn of data.turns){
                fragment.append(message("ask",turn.question).node,message("answer",turn.answer,turn.model).node);
            }
            first=data.turns[0]?.id??first;
            messages.prepend(fragment);
            el("chatEarlier").hidden=!data.more;
            el("chatWelcome").hidden=messages.childElementCount>0;
            scroll.scrollTop=older?scroll.scrollTop+scroll.scrollHeight-h:scroll.scrollHeight;
        }catch(e){notice(e.message,true)}
        finally{loading=false;controls()}
    }
    el("chatEarlier").onclick=()=>readThread(thread,true);
    el("chatNew").onclick=()=>{input.value="";autosize();readThread(null);input.focus()};
    function renderList(){
        const list=el("threadList");
        list.replaceChildren();
        if(!config.threads.length)list.textContent="Сохранённых диалогов пока нет.";
        for(const chat of config.threads){
            const row=document.createElement("div"),open=document.createElement("button"),remove=document.createElement("button");
            open.textContent=chat.title;remove.textContent="Удалить";
            open.onclick=()=>{history.close();readThread(chat.id)};
            remove.onclick=async()=>{
                if(!confirm("Удалить этот диалог из локальной базы?"))return;
                try{
                    refreshUI(await call("delete",{thread:chat.id}));
                    if(thread===chat.id)await readThread(null);
                    renderList();
                }catch(e){history.close();notice(e.message,true)}
            };
            row.append(open,remove);list.append(row);
        }
    }
    el("chatHistory").onclick=async()=>{
        try{refreshUI(await call("state"));renderList();history.showModal()}
        catch(e){notice(e.message,true)}
    };
    el("threadsClose").onclick=()=>history.close();

    const key=el("cloudKey"),model=el("cloudModel"),models=el("cloudModels"),remember=el("cloudRemember");
    const feedback=(text,error=false)=>notice(text,error,"cloudFeedback");
    function resetModels(){
        models.hidden=true;models.replaceChildren();
        el("cloudOptions").replaceChildren();
        checked=false;feedback("");
    }
    function setup(){
        if(!config){notice("Нет связи с локальным сервером. Обновите страницу.",true);return}
        resetModels();key.value="";model.value=config.model;
        key.placeholder=config.configured?"Ключ уже задан · оставьте пустым":"Вставьте Key Secret";
        remember.checked=config.remembered&&config.windows;
        el("rememberLabel").hidden=!config.windows;
        el("cloudRemove").hidden=!config.configured&&!config.remembered;
        remember.onchange=()=>el("cloudStorage").textContent=remember.checked?
            "Ключ будет зашифрован Windows и сохранён отдельно от SQLite.":
            "Ключ останется в памяти до остановки сервера.";
        remember.onchange();
        dialog.showModal();
        (config.configured?model:key).focus();
    }
    for(const id of ["chatSetup","chatModel","chatConnect"])el(id).onclick=setup;
    dialog.onclose=()=>{key.value="";resetModels()};
    el("cloudClose").onclick=()=>dialog.close();
    key.oninput=resetModels;
    models.onchange=()=>{if(models.value)model.value=models.value};
    model.oninput=()=>{models.value=model.value};
    el("cloudCheck").onclick=async()=>{
        if(!key.value.trim()&&!config.configured){feedback("Введите API-ключ.",true);key.focus();return}
        el("cloudCheck").disabled=true;
        resetModels();feedback("Запрашиваю список моделей…");
        const guard=new AbortController();
        const cancel=()=>guard.abort();
        dialog.addEventListener("close",cancel,{once:true});
        key.addEventListener("input",cancel,{once:true});
        try{
            const data=await call("models",{key:key.value.trim()});
            if(guard.signal.aborted)return;
            models.append(new Option("Выберите модель из списка",""));
            for(const id of data.models){
                models.append(new Option(id,id));
                el("cloudOptions").append(new Option(id,id));
            }
            models.hidden=false;checked=true;
            if(data.models.includes(model.value))models.value=model.value;
            else if(data.models.length===1)models.value=model.value=data.models[0];
            else model.value="";
            feedback("Ключ принят. Моделей в списке: "+data.models.length+". Выберите текстовую модель.");
        }catch(e){if(!guard.signal.aborted)feedback(e.message,true)}
        finally{
            el("cloudCheck").disabled=false;
            dialog.removeEventListener("close",cancel);
            key.removeEventListener("input",cancel);
        }
    };
    el("cloudForm").onsubmit=async e=>{
        e.preventDefault();
        if(!key.value.trim()&&!config.configured){feedback("Введите API-ключ.",true);key.focus();return}
        const id=model.value.trim();
        if(checked&&![...models.options].some(o=>o.value===id)){feedback("Выберите доступную модель.",true);return}
        const save=el("cloudSave");
        save.disabled=true;
        try{
            const updated=await call("configure",{key:key.value.trim(),model:id,remember:remember.checked});
            key.value="";
            refreshUI(updated);
            dialog.close();notice("");input.focus();
        }catch(e){feedback(e.message,true)}
        finally{save.disabled=false}
    };
    el("cloudRemove").onclick=async()=>{
        if(!confirm("Удалить ключ с этого компьютера? История диалогов сохранится."))return;
        try{refreshUI(await call("disconnect"));dialog.close();notice("Ключ удалён.")}
        catch(e){feedback(e.message,true)}
    };
    for(const chip of el("chatIdeas").children)chip.onclick=()=>{input.value=chip.textContent;autosize();input.focus()};
    input.oninput=autosize;
    input.onkeydown=e=>{
        if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing){
            e.preventDefault();
            if(!active)el("chatForm").requestSubmit();
        }
    };
    el("chatStop").onclick=()=>{
        if(!active)return;
        call("stop",{request:active.id}).catch(()=>{});
        active.controller.abort();
    };
    el("chatForm").onsubmit=async e=>{
        e.preventDefault();
        const question=input.value.trim();
        if(!question||active||loading)return;
        if(!config?.configured){setup();return}
        if(!state){notice("Локальный сервер недоступен.",true);return}
        active={id:crypto.randomUUID(),controller:new AbortController()};
        const request=active;
        const reply=message("answer","",config.model),ask=message("ask",question);
        el("chatWelcome").hidden=true;
        messages.append(ask.node,reply.node);
        input.value="";autosize();notice("Искорка отвечает…");scroll.scrollTop=scroll.scrollHeight;
        const answer=document.createTextNode("");
        reply.content.append(answer);
        try{
            const response=await fetch("/api/chat/send",{
                method:"POST",headers:{"Content-Type":"application/json","X-Local-Token":state.token},
                body:JSON.stringify({thread,text:question,model:config.model,request:request.id}),
                signal:request.controller.signal
            });
            if(!response.ok)throw Error("Ошибка локального сервера. Обновите страницу.");
            const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
            let pending="",doneId;
            for(;;){
                const part=await reader.read();
                if(part.done)break;
                const lines=(pending+part.value).split("\n");
                pending=lines.pop();
                const follow=scroll.scrollHeight-scroll.scrollTop-scroll.clientHeight<70;
                for(const line of lines){
                    if(!line)continue;
                    const event=JSON.parse(line);
                    if(event.error)throw Error(event.error);
                    if(event.text)answer.appendData(event.text);
                    if(event.done)doneId=event.thread;
                }
                if(follow)scroll.scrollTop=scroll.scrollHeight;
            }
            if(!doneId)throw Error("Соединение прервано. Проверьте историю диалога.");
            thread=doneId;notice("");
        }catch(error){
            if(!input.value)input.value=question;
            if(!answer.length){ask.node.remove();reply.node.remove()}
            else{
                const note=document.createElement("small");
                note.textContent="Неполный ответ · не сохранён";
                reply.node.append(note);
            }
            el("chatWelcome").hidden=messages.childElementCount>0;
            notice(request.controller.signal.aborted?"Генерация остановлена.":error.message,true);
        }finally{active=null;autosize()}
    };
    async function init(){
        controls();
        try{
            refreshUI(await call("state"));
            if(config.threads.length)await readThread(config.threads[0].id);
        }catch(e){notice(e.message,true)}
    }
    if(state)init();else document.addEventListener("atlas-ready",init,{once:true});
})();
