const { connect, evalJS, shot } = require('./_cdp');
(async () => {
  const m = await connect('main/index.html');
  const backup = await evalJS(m, `window.api.invoke('data:getModels').then(x=>JSON.stringify(x))`);
  const provs = await evalJS(m, `window.api.invoke('data:getProviders').then(x=>JSON.stringify(x.map(p=>p.id)))`);
  console.log('backup models:', JSON.parse(backup).length, 'providers:', provs);
  await evalJS(m, `window.api.invoke('data:upsertProvider', {id:'mock-lan',name:'本地模拟',base_url:'http://127.0.0.1:8899/v1',api_key:'k',protocol:'openai',enabled:true})`);
  await evalJS(m, `window.api.invoke('llm:saveModels', [{id:'mock-lan:mock-chat',provider_id:'mock-lan',model_name:'mock-chat',context_window:32768,vision:false,streaming:true,function_call:false,is_default:true}])`);

  // 快速搜索 → 会话窗
  await evalJS(m, `window.api.invoke('ui:openQuick')`);
  await new Promise(r => setTimeout(r, 1500));
  const q = await connect('quick/quick.html');
  await evalJS(q, `(function(){ const i=document.querySelector('#qInput'); i.value='对比 DSA 与 CTA'; i.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true})); return 1; })()`);
  await new Promise(r => setTimeout(r, 1500));

  const c = await connect('conv/conv.html');
  await c.send('Runtime.enable');
  await new Promise(r => setTimeout(r, 2500));
  console.log('MID:', await evalJS(c, `JSON.stringify({btn:document.querySelector('#cSend').textContent, len:(document.querySelector('.rc-body')||{}).textContent?.length||0, sub:document.querySelector('#tbSub').textContent})`));
  await new Promise(r => setTimeout(r, 3500));
  console.log('DONE:', await evalJS(c, `JSON.stringify({
    sub: document.querySelector('#tbSub').textContent,
    btn: document.querySelector('#cSend').textContent,
    len: (document.querySelector('.rc-body')||{}).textContent?.length||0,
    table: document.querySelectorAll('.rc-body table').length,
    callout: document.querySelectorAll('.rc-body .callout').length,
    h2: document.querySelectorAll('.rc-body h2').length
  })`));
  await shot(c, 'screenshots/w3-conv-doc.png');
  await evalJS(c, `document.querySelector('#viewSeg button[data-view=card]').click()`);
  await new Promise(r => setTimeout(r, 500));
  console.log('CARD:', await evalJS(c, `JSON.stringify({kv:document.querySelectorAll('.kv-card').length})`));
  await shot(c, 'screenshots/w3-conv-card.png');

  // 停止生成测试
  await evalJS(c, `document.querySelector('#viewSeg button[data-view=doc]').click()`);
  await evalJS(c, `(function(){ const i=document.querySelector('#cInput'); i.value='再详细说明一次'; document.querySelector('#cSend').click(); return 1; })()`);
  await new Promise(r => setTimeout(r, 600));
  await evalJS(c, `document.querySelector('#cSend').click()`);
  await new Promise(r => setTimeout(r, 1500));
  console.log('STOP:', await evalJS(c, `JSON.stringify({btn:document.querySelector('#cSend').textContent, cards:document.querySelectorAll('.result-card').length, toast:(document.querySelector('.toast')||{}).textContent||''})`));
  await shot(c, 'screenshots/w3-conv-stop.png');
  console.log('EXC:', c.events.filter(e => e.method === 'Runtime.exceptionThrown').length);

  // 主界面查看记录
  const m2 = await connect('main/index.html');
  await evalJS(m2, `document.querySelector('.nav-item[data-tab=records]').click()`);
  await new Promise(r => setTimeout(r, 800));
  await shot(m2, 'screenshots/w1-main.png');
  console.log('REC:', await evalJS(m2, `document.querySelectorAll('.rec-item').length`));
  process.exit(0);
})().catch(e => { console.log('ERR', e.message); process.exit(1); });
