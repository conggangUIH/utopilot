const { connect, evalJS, shot } = require('./_cdp');
(async () => {
  const m = await connect('main/index.html');
  await m.send('Page.reload', { ignoreCache: true });
  await new Promise(r => setTimeout(r, 1200));

  const f = await connect('float/float.html');
  await evalJS(f, `window.api.invoke('ui:openQuick')`);
  await new Promise(r => setTimeout(r, 1500));

  const q = await connect('quick/quick.html');
  await q.send('Runtime.enable');
  await new Promise(r => setTimeout(r, 500));
  console.log('QUICK:', await evalJS(q, `JSON.stringify({
    h: Math.round(document.body.getBoundingClientRect().height),
    winH: window.innerHeight,
    btns: [...document.querySelectorAll('.win-btn')].map(b=>b.dataset.win).join(','),
    tpls: document.querySelectorAll('#qTpl option').length,
    inputH: Math.round(document.querySelector('#qInput').getBoundingClientRect().height),
    focused: document.activeElement.id,
    overflow: document.querySelector('.quick-body').scrollHeight > document.querySelector('.quick-body').clientHeight
  })`));
  await shot(q, 'screenshots/w2-quick.png');
  console.log('Q EXC:', q.events.filter(e => e.method === 'Runtime.exceptionThrown').length);

  // 输入并回车 → 打开会话窗
  await evalJS(q, `(function(){ const i=document.querySelector('#qInput'); i.value='用一句话说明 DSA 与 CTA 的区别'; i.dispatchEvent(new Event('input')); i.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true})); return 1; })()`);
  await new Promise(r => setTimeout(r, 2500));

  const c = await connect('conv/conv.html');
  await c.send('Runtime.enable');
  await new Promise(r => setTimeout(r, 1500));
  console.log('CONV:', await evalJS(c, `JSON.stringify({
    title: document.querySelector('.tb-title').textContent,
    sub: document.querySelector('#tbSub').textContent,
    cards: document.querySelectorAll('.result-card').length,
    bodyLen: (document.querySelector('.rc-body')||{}).textContent?.length||0,
    btn: document.querySelector('#cSend').textContent,
    meta: document.querySelector('#convMeta').textContent,
    model: document.querySelector('#convModel').textContent,
    overflow: document.body.scrollHeight > window.innerHeight + 1
  })`));
  await shot(c, 'screenshots/w3-conv-streaming.png');
  await new Promise(r => setTimeout(r, 9000));
  console.log('CONV DONE:', await evalJS(c, `JSON.stringify({
    cards: document.querySelectorAll('.result-card').length,
    len: (document.querySelector('.rc-body')||{}).textContent?.length||0,
    btn: document.querySelector('#cSend').textContent,
    foot: !!document.querySelector('.rc-foot')
  })`));
  await shot(c, 'screenshots/w3-conv-doc.png');
  console.log('C EXC:', c.events.filter(e => e.method === 'Runtime.exceptionThrown').length);
  process.exit(0);
})().catch(e => { console.log('ERR', e.message); process.exit(1); });
