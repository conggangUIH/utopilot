const { connect, evalJS, shot } = require('./_cdp');
(async () => {
  const m = await connect('main/index.html');
  // 从主界面「新建会话」打开会话窗
  await evalJS(m, `document.querySelector('#newChatBtn').click()`);
  await new Promise(r => setTimeout(r, 1800));
  const c = await connect('conv/conv.html');
  await c.send('Runtime.enable');
  await new Promise(r => setTimeout(r, 800));
  // 选 DSA 模板后提问
  console.log('PRE:', await evalJS(c, `(function(){
    const s=document.querySelector('#cTpl');
    const opt=[...s.options].find(o=>o.textContent.includes('DSA'));
    if(opt) s.value=opt.value;
    return JSON.stringify({tpl:s.value, opts:s.options.length});
  })()`));
  await evalJS(c, `(function(){
    const i=document.querySelector('#cInput');
    i.value='DSA 与 CTA 在脑血管评估中的主要区别是什么';
    i.dispatchEvent(new Event('input'));
    document.querySelector('#cSend').click();
    return 1;
  })()`);
  await new Promise(r => setTimeout(r, 3000));
  console.log('MID:', await evalJS(c, `JSON.stringify({btn:document.querySelector('#cSend').textContent, len:(document.querySelector('.rc-body')||{}).textContent?.length||0})`));
  await shot(c, 'screenshots/w3-conv-streaming.png');
  await new Promise(r => setTimeout(r, 14000));
  console.log('DONE:', await evalJS(c, `JSON.stringify({
    sub: document.querySelector('#tbSub').textContent,
    title: document.title,
    btn: document.querySelector('#cSend').textContent,
    len: (document.querySelector('.rc-body')||{}).textContent?.length||0,
    tables: document.querySelectorAll('.rc-body table').length,
    callouts: document.querySelectorAll('.callout').length
  })`));
  await shot(c, 'screenshots/w3-conv-doc.png');
  // 结构化视图
  await evalJS(c, `document.querySelector('#viewSeg button[data-view=card]').click()`);
  await new Promise(r => setTimeout(r, 600));
  console.log('CARDVIEW:', await evalJS(c, `JSON.stringify({kv: document.querySelectorAll('.kv-card').length, txt:(document.querySelector('.rc-body')||{}).textContent?.slice(0,40)})`));
  await shot(c, 'screenshots/w3-conv-card.png');
  console.log('EXC:', c.events.filter(e => e.method === 'Runtime.exceptionThrown').length);
  process.exit(0);
})().catch(e => { console.log('ERR', e.message); process.exit(1); });
