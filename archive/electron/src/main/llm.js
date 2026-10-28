'use strict';
/**
 * LLM 接入层：统一 OpenAI 兼容协议（覆盖 OpenAI / DeepSeek / 通义 / 智谱 / Ollama / vLLM / LM Studio）。
 * 使用 Node 内置 fetch（Electron 33 内置 Node 20+）。
 */
const store = require('./store');
const { answerContract } = require('./templates');

function buildMessages(template, question, history, context) {
  let sys;
  let userText;
  if (template) {
    sys = template.system_prompt || '你是一个有用的中文 AI 助手。';
    if (template.output_schema_hint) sys += '\n\n' + template.output_schema_hint;
    sys += '\n\n' + answerContract;
    const tpl = template.user_template || '{{input}}';
    userText = tpl.replace(/\{\{input\}\}/g, question);
    if (tpl.includes('{{context}}')) userText = userText.replace(/\{\{context\}\}/g, context || '');
  } else {
    sys = '你是一个有用的中文 AI 助手。\n\n' + answerContract;
    userText = question;
  }
  const msgs = [{ role: 'system', content: sys }];
  if (Array.isArray(history)) {
    for (const r of history) {
      if (r.question) msgs.push({ role: 'user', content: r.question });
      if (r.answer_md) msgs.push({ role: 'assistant', content: r.answer_md });
    }
  }
  msgs.push({ role: 'user', content: userText });
  return msgs;
}

/**
 * 流式对话。返回 AsyncGenerator<{delta, done}>，最后一段 done=true 携带完整 text。
 * 具备两级超时：连接 45s 无响应、流式 60s 无新增数据 —— 避免网关排队时界面一直「生成中」。
 */
const CONNECT_TIMEOUT_MS = 45000;
const IDLE_TIMEOUT_MS = 60000;

async function* chatStream(provider, modelName, template, question, history, context, signal) {
  const base = (provider.base_url || '').replace(/\/$/, '');
  const url = `${base}/chat/completions`;
  const payload = {
    model: modelName,
    messages: buildMessages(template, question, history, context),
    stream: true,
    temperature: 0.7
  };
  const headers = { 'Content-Type': 'application/json' };
  if (provider.api_key) headers['Authorization'] = `Bearer ${provider.api_key}`;

  const ctrl = new AbortController();
  const merged = signal && AbortSignal.any ? AbortSignal.any([signal, ctrl.signal]) : ctrl.signal;
  let connectTimer = setTimeout(() => ctrl.abort(), CONNECT_TIMEOUT_MS);
  let resp;
  try {
    resp = await fetch(url, { method: 'POST', headers, body: JSON.stringify(payload), signal: merged });
  } catch (e) {
    if (signal && signal.aborted) return;                 // 用户主动停止
    if (e.name === 'AbortError') { yield { delta: '', error: `连接超时（${CONNECT_TIMEOUT_MS / 1000}s 无响应），请重试或更换模型。` }; return; }
    yield { delta: '', error: `网络错误：${e.message}` };
    return;
  } finally {
    clearTimeout(connectTimer);
  }
  if (!resp.ok) {
    const t = await resp.text().catch(() => '');
    // 优先展示网关返回的可读原因（如 503 model_too_busy），避免把整段 JSON 抛给用户
    let msg = '';
    try {
      const j = JSON.parse(t);
      msg = (j.error && (j.error.message || j.error)) || j.message || '';
      if (typeof msg !== 'string') msg = '';
    } catch (_) {}
    yield { delta: '', error: `HTTP ${resp.status}${msg ? '：' + msg : '：' + t.slice(0, 200)}` };
    return;
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  let full = '';
  while (true) {
    // 空闲超时：网关偶发「已建立连接但长时间不吐字」
    let idleTimer;
    const idle = new Promise((_, rej) => {
      idleTimer = setTimeout(() => rej(Object.assign(new Error('idle'), { __idle: true })), IDLE_TIMEOUT_MS);
    });
    let step;
    try { step = await Promise.race([reader.read(), idle]); }
    catch (e) {
      if (e.__idle) {
        try { await reader.cancel(); } catch (_) {}
        yield { delta: '', error: `响应超时（${IDLE_TIMEOUT_MS / 1000}s 未收到新内容），请重试或更换模型。` };
        return;
      }
      throw e;
    } finally { clearTimeout(idleTimer); }
    if (step.done) break;
    buffer += decoder.decode(step.value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop();
    for (const line of lines) {
      const s = line.trim();
      if (!s || !s.startsWith('data:')) continue;
      const data = s.slice(5).trim();
      if (data === '[DONE]') { yield { delta: '', done: true, text: full }; return; }
      try {
        const json = JSON.parse(data);
        const delta = json.choices?.[0]?.delta?.content || '';
        if (delta) { full += delta; yield { delta }; }
      } catch (_) { /* 忽略心跳/不完整 */ }
    }
  }
  yield { delta: '', done: true, text: full };
}

/** 探测模型列表 */
async function listModels(provider) {
  const base = (provider.base_url || '').replace(/\/$/, '');
  const url = `${base}/models`;
  const headers = {};
  if (provider.api_key) headers['Authorization'] = `Bearer ${provider.api_key}`;
  const res = await fetch(url, { headers });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const json = await res.json();
  const arr = json.data || [];
  return arr.map(m => ({
    model_name: m.id || m.name,
    context_length: m.context_length || m.max_model_len || null
  }));
}

/** 探测服务能力（基于模型字段 + 轻量探测）。返回 capabilities 对象。 */
async function probeCapabilities(provider, modelName) {
  const caps = { chat: true, streaming: true, vision: false, context_window: null, function_call: false };
  try {
    const base = (provider.base_url || '').replace(/\/$/, '');
    const mres = await fetch(`${base}/models`, { headers: provider.api_key ? { Authorization: `Bearer ${provider.api_key}` } : {} });
    if (mres.ok) {
      const j = await mres.json();
      const m = (j.data || []).find(x => (x.id || x.name) === modelName);
      if (m) {
        caps.context_window = m.context_length || m.max_model_len || null;
        caps.vision = /vision|vl|image/i.test(modelName) || !!(m.modalities && m.modalities.includes('image'));
        caps.function_call = !!(m.capabilities && m.capabilities.includes('function'));
      }
    }
  } catch (_) {}
  return caps;
}

/** 一次性探测全部模型：/models 只请求一次，能力由模型元数据推导（避免逐模型重复请求）。 */
async function probeAll(provider) {
  const models = await listModels(provider);
  const NON_CHAT = /bge|embed|rerank|jina|image|tts|whisper|clip|speech/i;
  return models.map(m => {
    const name = m.model_name || '';
    return {
      model_name: name,
      context_length: m.context_length || null,
      vision: /vision|vl|image|multimodal|omni/i.test(name),
      streaming: true,
      function_call: /function|tool/i.test(name),
      chat: !NON_CHAT.test(name)
    };
  });
}

/** 连通性测试 */
async function testConnection(provider) {
  const t0 = Date.now();
  const models = await listModels(provider);
  return { ok: true, latency: Date.now() - t0, count: models.length };
}

module.exports = { chatStream, listModels, probeAll, probeCapabilities, testConnection, buildMessages };
