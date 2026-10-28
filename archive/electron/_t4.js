const { connect, evalJS, shot } = require('./_cdp');
(async () => {
  const c = await connect('conv/conv.html');
  await new Promise(r => setTimeout(r, 1000));
  console.log(await evalJS(c, `JSON.stringify({
    btn: document.querySelector('#cSend').textContent,
    cards: document.querySelectorAll('.result-card').length,
    body: (document.querySelector('.rc-body')||{}).textContent,
    sub: document.querySelector('#tbSub').textContent
  })`));
  await shot(c, 'screenshots/_state.png');
  process.exit(0);
})().catch(e => { console.log('ERR', e.message); process.exit(1); });
