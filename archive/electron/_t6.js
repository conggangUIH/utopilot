const { connect, evalJS } = require('./_cdp');
(async () => {
  const c = await connect('conv/conv.html');
  console.log('DOM:', await evalJS(c, `document.querySelector('.rc-body').innerHTML.slice(0,600)`));
  console.log('---');
  const s = await evalJS(c, `window.api.invoke('data:getSessions').then(list=>{const x=list[0];return JSON.stringify({id:x.id,title:x.title,rounds:(x.rounds||[]).map(r=>({q:r.question,len:(r.answer_md||'').length,head:(r.answer_md||'').slice(0,80)}))})})`);
  console.log('STORE:', s);
  process.exit(0);
})().catch(e => { console.log('ERR', e.message); process.exit(1); });
