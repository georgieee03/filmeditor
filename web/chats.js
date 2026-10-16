'use strict';
(()=>{
  let context=null, chats=[], activeId=null, nameMode='create';
  let lastSnapshot=null, lastBusy=false, queuedMutations=0, mutationGeneration=0;
  let mutationTail=Promise.resolve();
  const $=id=>document.getElementById(id);
  const active=()=>chats.find(chat=>chat.id===activeId&&!chat.archived);
  function render(snapshot,busy=lastBusy){
    if(snapshot){
      lastSnapshot=snapshot;
      chats=Array.isArray(snapshot.chats)?snapshot.chats:chats;
      activeId=snapshot.active_chat_id||snapshot.chat_id||activeId;
    }else snapshot=lastSnapshot;
    lastBusy=Boolean(busy);
    if(!snapshot)return;
    const blocked=lastBusy||queuedMutations>0;
    const current=active();
    const available=chats.filter(chat=>!chat.archived).length;
    $('chat-manager-summary').textContent=(current?.name||'Chats')+' · '+available+' available';
    const select=$('chat-select'), selected=select.value;
    select.replaceChildren();
    for(const chat of chats){
      const option=document.createElement('option');
      option.value=chat.id;
      option.textContent=chat.name+(chat.archived?' · archived':'');
      option.disabled=Boolean(chat.archived);
      select.append(option);
    }
    if(activeId)select.value=activeId;
    if(!activeId&&selected)select.value=selected;
    select.disabled=blocked||available<2;
    $('rename-chat').disabled=blocked||!current;
    $('archive-chat').disabled=blocked||!current||available<2;
    $('new-chat').disabled=blocked;
    $('chat-manager-note').textContent=blocked?(lastBusy?'Wait for this turn to finish before changing chats.':'Wait for this chat update to finish.'):'Chats share this project’s timeline.';
    const meter=$('token-meter');
    if(meter)meter.setAttribute('aria-label','Token usage for '+(current?.name||'active chat'));
  }
  function openNameDialog(mode){
    nameMode=mode;
    const current=active();
    $('chat-name-kicker').textContent=mode==='create'?'PROJECT CHAT':'RENAME CHAT';
    $('chat-name-title').textContent=mode==='create'?'New chat':'Rename chat';
    $('chat-name-save').textContent=mode==='create'?'Create chat':'Save name';
    $('chat-name-input').value=mode==='create'?'Chat '+(chats.length+1):(current?.name||'');
    $('chat-name-dialog').showModal();
    $('chat-name-input').focus();
    $('chat-name-input').select();
  }
  function mutate(route,body){
    if(!context)throw new Error('Chat manager is not ready');
    const generation=++mutationGeneration;
    queuedMutations++;
    if(queuedMutations===1)context.beforeChange();
    render(lastSnapshot,lastBusy);
    const run=async()=>{
      try{
        const result=await context.api(route,body);
        if(generation===mutationGeneration){render(result,false);context.changed(result);}
        return result;
      }catch(error){
        if(generation===mutationGeneration){context.failed();render(lastSnapshot,context.isBusy?.()??lastBusy);}
        throw error;
      }finally{
        queuedMutations--;
        render(lastSnapshot,context.isBusy?.()??lastBusy);
      }
    };
    const operation=mutationTail.then(run,run);
    mutationTail=operation.catch(()=>{});
    return operation;
  }
  $('new-chat').onclick=()=>openNameDialog('create');
  $('rename-chat').onclick=()=>openNameDialog('rename');
  $('chat-name-cancel').onclick=()=>$('chat-name-dialog').close();
  $('chat-name-form').onsubmit=async event=>{
    event.preventDefault();
    const save=$('chat-name-save');save.disabled=true;
    try{
      const name=$('chat-name-input').value.trim();
      if(nameMode==='create')await mutate('/api/codex/chats/create',{name});
      else if(activeId)await mutate('/api/codex/chats/rename',{id:activeId,name});
      $('chat-name-dialog').close();
    }catch(error){context?.notice(error.message||String(error),true);}
    finally{save.disabled=false;}
  };
  $('chat-select').onchange=async()=>{
    const id=$('chat-select').value;
    if(!id||id===activeId)return;
    try{await mutate('/api/codex/chats/switch',{id});}
    catch(error){context?.notice(error.message||String(error),true);render(lastSnapshot,context?.isBusy());}
  };
  $('archive-chat').onclick=()=>{
    const current=active();if(!current)return;
    $('chat-archive-description').textContent='“'+current.name+'” will leave the active chat list. Its history and saved session will be kept.';
    $('chat-archive-dialog').showModal();
  };
  $('chat-archive-cancel').onclick=()=>$('chat-archive-dialog').close();
  $('chat-archive-confirm').onclick=async()=>{
    const button=$('chat-archive-confirm');button.disabled=true;
    try{if(activeId)await mutate('/api/codex/chats/archive',{id:activeId});$('chat-archive-dialog').close();}
    catch(error){context?.notice(error.message||String(error),true);}
    finally{button.disabled=false;}
  };
  window.FilmEditorChatManager={
    initialize(value){context=value;},
    render,
    activeId:()=>activeId,
    clear(){chats=[];activeId=null;render({chats:[],active_chat_id:null});},
  };
})();
