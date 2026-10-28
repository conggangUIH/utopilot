const { connect, evalJS, shot } = require('./_cdp');
(async () => {
  const c = await connect('main/index.html');
  await c.send('Runtime.enable');
  await new Promise(r => setTimeout(r, 700));
  console.log(await evalJS(c, `JSON.stringify({
    chrome: !!document.querySelector('.titlebar'),
    btns: [...document.querySelectorAll('.win-btn')].map(b=>b.dataset.win).join(','),
    drag: getComputedStyle(document.querySelector('.titlebar')).webkitAppRegion,
    nav: [...document.querySelectorAll('.nav-item')].map(n=>n.dataset.tab).join(','),
    active: document.querySelector('.section.active').id,
    recs: document.querySelectorAll('.rec-item').length,
    overflowX: document.body.scrollWidth > window.innerWidth + 1,
    bodyH: Math.round(document.body.getBoundingClientRect().height),
    winH: window.innerHeight
  })`));
  console.log('EXC:', c.events.filter(e => e.method === 'Runtime.exceptionThrown').length);
  await shot(c, 'screenshots/w1-main.png');
  process.exit(0);
})().catch(e => { console.log('ERR', e.message); process.exit(1); });
