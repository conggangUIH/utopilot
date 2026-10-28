const { connect, evalJS } = require('./_cdp');
(async () => {
  const m = await connect('main/index.html');
  const list = JSON.parse(await evalJS(m, `window.api.invoke('data:getSessions').then(x=>JSON.stringify(x))`));
  const bad = list.filter(s => (s.rounds || []).some(r => (r.answer_md || '').includes('DSA 为有创血管造影')));
  for (const s of bad) await evalJS(m, `window.api.invoke('data:deleteSession', ${JSON.stringify(s.id)})`);
  console.log('deleted test sessions:', bad.length, 'remain:', list.length - bad.length);
  process.exit(0);
})().catch(e => { console.log('ERR', e.message); process.exit(1); });
