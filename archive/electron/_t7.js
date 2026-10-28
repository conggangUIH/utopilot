const { connect, evalJS, shot } = require('./_cdp');
(async () => {
  const m = await connect('main/index.html');
  await evalJS(m, `document.querySelector('.nav-item[data-tab=records]').click()`);
  await new Promise(r => setTimeout(r, 600));
  // 点第一条记录 → 打开会话窗
  await evalJS(m, `document.querySelector('.rec-item').click()`);
  await new Promise(r => setTimeout(r, 2000));
  const c = await connect('conv/conv.html', 20);
  await c.send('Runtime.enable');
  await new Promise(r => setTimeout(r, 900));
  console.log('STATE:', await evalJS(c, `JSON.stringify({
    sub: document.querySelector('#tbSub').textContent,
    cards: document.querySelectorAll('.result-card').length,
    view: [...document.querySelectorAll('#viewSeg button')].find(b=>b.classList.contains('on')).dataset.view,
    table: document.querySelectorAll('.rc-body table').length,
    callout: document.querySelectorAll('.rc-body .callout').length,
    h2: document.querySelectorAll('.rc-body h2').length,
    meta: document.querySelector('#convMeta').textContent
  })`));
  await shot(c, 'screenshots/w3-conv-doc.png');
  process.exit(0);
})().catch(e => { console.log('ERR', e.message); process.exit(1); });
