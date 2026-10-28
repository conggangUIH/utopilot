const { connect, evalJS } = require('./_cdp');
(async () => {
  const m = await connect('main/index.html');
  await evalJS(m, `window.api.invoke('data:deleteProvider','mock-lan')`);
  const provs = JSON.parse(await evalJS(m, `window.api.invoke('data:getProviders').then(x=>JSON.stringify(x))`));
  console.log('providers:', provs.map(p => p.name + '/' + p.base_url));
  const p = provs[0];
  const all = JSON.parse(await evalJS(m, `window.api.invoke('llm:probeAll', ${JSON.stringify(p)}).then(x=>JSON.stringify(x))`));
  console.log('probed:', all.length);
  const chat = all.filter(x => x.chat);
  const pick = (chat.length ? chat : all).slice(0, 60);
  const enriched = pick.map((x, i) => ({
    id: p.id + ':' + x.model_name, provider_id: p.id, model_name: x.model_name,
    context_window: x.context_length || null, vision: !!x.vision, streaming: true,
    function_call: !!x.function_call, is_default: i === 0, probed_at: Date.now()
  }));
  await evalJS(m, `window.api.invoke('llm:saveModels', ${JSON.stringify(enriched)})`);
  const now = JSON.parse(await evalJS(m, `window.api.invoke('data:getModels').then(x=>JSON.stringify(x))`));
  console.log('restored models:', now.length, 'default:', (now.find(x => x.is_default) || {}).model_name);
  process.exit(0);
})().catch(e => { console.log('ERR', e.message); process.exit(1); });
