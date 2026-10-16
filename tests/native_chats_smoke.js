/* Native UI management acceptance: fixture history, no model turns or media. */
(async()=>{
  const report={passed:false,checks:{},errors:[]};
  window.addEventListener('error',e=>report.errors.push(e.message));
  window.addEventListener('unhandledrejection',e=>report.errors.push(String(e.reason)));
  const $=id=>document.getElementById(id);
  const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  async function until(predicate,label){const end=Date.now()+30000;while(Date.now()<end){if(await predicate()){report.checks[label]=true;return;}await wait(100);}throw new Error(label+' timed out');}
  function check(value,label){if(!value)throw new Error(label);report.checks[label]=true;}
  try{
    await until(()=>$('messages').textContent.includes('Preserved legacy response'),'legacy history visible');
    await until(()=>$('quickstart-dialog')?.open,'first-run quickstart visible');
    const dismiss=[...$('quickstart-dialog').querySelectorAll('button')].find(button=>button.textContent==='Start editing');
    check(Boolean(dismiss),'quickstart dismiss control present');dismiss.click();
    await until(()=>!$('quickstart-dialog').open,'quickstart dismissed before chat actions');
    check($('token-meter').textContent.includes('1,240'),'legacy token meter visible');
    $('chat-manager').open=true;
    const old=FilmEditorChatManager.activeId();
    $('new-chat').click();
    await until(()=>$('chat-name-dialog').open,'new chat dialog');
    $('chat-name-input').value='Planning';$('chat-name-save').click();
    await until(()=>FilmEditorChatManager.activeId()!==old&&!$('chat-name-dialog').open,'create named chat');
    const second=FilmEditorChatManager.activeId();
    await until(()=>$('messages').textContent==='','new history empty');
    check(!$('token-meter').textContent.includes('1,240'),'new meter isolated');
    $('rename-chat').click();$('chat-name-input').value='<img src=x> Review';$('chat-name-save').click();
    await until(()=>$('chat-manager-summary').textContent.includes('<img src=x> Review')&&!$('chat-name-dialog').open,'rename displayed as text');
    check(!$('chat-manager').querySelector('img'),'chat name cannot inject image markup');
    $('chat-select').value=old;$('chat-select').dispatchEvent(new Event('change'));
    await until(()=>FilmEditorChatManager.activeId()===old&&$('messages').textContent.includes('Preserved legacy response'),'switch restores history');
    check($('token-meter').textContent.includes('1,240'),'switch restores meter');
    $('chat-select').value=second;$('chat-select').dispatchEvent(new Event('change'));
    await until(()=>FilmEditorChatManager.activeId()===second&&$('messages').textContent==='','return to isolated second chat');
    $('archive-chat').click();await until(()=>$('chat-archive-dialog').open,'archive dialog');
    $('chat-archive-confirm').click();
    await until(()=>FilmEditorChatManager.activeId()===old&&!$('chat-archive-dialog').open&&$('messages').textContent.includes('Preserved legacy response'),'archive restores retained chat');
    check($('archive-chat').disabled,'last chat protected');
    const catalog=await api('/api/codex/chats');
    check(catalog.chats.length===2&&catalog.chats.find(c=>c.id===second).archived,'archive retains catalog entry');
    check(!document.querySelector('dialog[open]'),'chat manager unobstructed');
    check(report.errors.length===0,'no frontend errors');report.passed=true;
  }catch(e){report.error=e.message;}
  window.webkit.messageHandlers.film.postMessage({id:'smoke',action:'smokeComplete',body:report});
})();
