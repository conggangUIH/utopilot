const { connect, evalJS, shot, listTargets } = require('./_cdp');
(async () => {
  const list = await listTargets();
  console.log('TARGETS:', list.filter(t=>t.type==='page').map(t=>t.url.split('/renderer/')[1]).join(' | '));

  const m = await connect('main/index.html');
  await m.send('Page.reload', { ignoreCache: true });
  await new Promise(r => setTimeout(r, 1500));
  console.log('MAIN:', await evalJS(m, `JSON.stringify({
    hasNavLogo: !!document.querySelector('.nav .logo'),
    nav: [...document.querySelectorAll('.nav-item')].map(n=>n.dataset.tab).join(','),
    drag: getComputedStyle(document.querySelector('.titlebar')).webkitAppRegion,
    noDrag: getComputedStyle(document.querySelector('.win-btns')).webkitAppRegion,
    recs: document.querySelectorAll('.rec-item').length
  })`));
  // 最大化/还原/最小化
  await evalJS(m, `window.api.invoke('win:toggleMax')`);
  await new Promise(r => setTimeout(r, 700));
  console.log('MAX:', await evalJS(m, `JSON.stringify({w: window.innerWidth, h: window.innerHeight, icon: document.querySelector('[data-win=max]').title})`));
  await shot(m, 'screenshots/w1-main-max.png');
  await evalJS(m, `window.api.invoke('win:toggleMax')`);
  await new Promise(r => setTimeout(r, 700));
  console.log('RESTORE:', await evalJS(m, `JSON.stringify({w: window.innerWidth, icon: document.querySelector('[data-win=max]').title})`));

  // 暗色主题全局同步
  await evalJS(m, `window.api.invoke('ui:setTheme','dark')`);
  await new Promise(r => setTimeout(r, 800));
  await evalJS(m, `document.querySelector('.nav-item[data-tab=model]').click()`);
  await new Promise(r => setTimeout(r, 600));
  await shot(m, 'screenshots/w1-main-dark.png');
  console.log('DARK:', await evalJS(m, `document.documentElement.getAttribute('data-theme')`));
  await evalJS(m, `window.api.invoke('ui:setTheme','light')`);
  process.exit(0);
})().catch(e => { console.log('ERR', e.message); process.exit(1); });
