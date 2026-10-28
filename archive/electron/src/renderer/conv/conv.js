'use strict';
(function () {
const api = window.api;
const U = window.U;
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const params = new URLSearchParams(location.search);
const presets = {
  sid: params.get('sid') || '',
  q: params.get('q') || '',
  tpl: params.get('tpl') || ''
};

const state = {
  sid: presets.sid || '',
  title: '',
  rounds: [],
  templates: [],
  models: [],
  view: 'doc'
};
const stream = { active: false, text: '', args: null, el: null, timer: 0, idx: -1 };

/* ================= Toast ================= */
const toastHost = document.createElement('div');
toastHost.id = 'toastHost';
document.body.appendChild(toastHost);
function toast(msg, type = '', ms = 2200) {
  const el = document.createElement('div');
  el.className = 'toast' + (type ? ' ' + type : '');
  el.textContent = msg;
  toastHost.appendChild(el);
  if (ms > 0) setTimeout(() => el.remove(), ms);
  return el;
}

function fmtTime(ts) {
  if (!ts) return '';
  const d = new Date(ts);
  return `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}
const tplName = id => (state.templates.find(t => t.id === id) || {}).name || '通用';

function setTitle(t) {
  state.title = t || '';
  const sub = $('#tbSub');
  if (sub) sub.textContent = t ? '· ' + t : '· 新会话';
  document.title = t ? `uTopilot · ${t}` : 'uTopilot · 会话';
}

/* ================= 渲染 ================= */
const skeletonHTML = () => `<span class="dots"><i></i><i></i><i></i></span> <span class="muted">正在生成…</span>`;

function emptyHTML() {
  return `<div class="empty-state" style="min-height:220px">
    <div class="ico">💬</div>
    <div class="t">新建一次会话</div>
    <div class="d">在上方输入问题并回车开始。结果会以卡片形式展示，可在「文档 / 结构化」之间切换查看。</div>
  </div>`;
}

function roundBody(r, streamingNow) {
  if (streamingNow && !r.answer_md) return skeletonHTML();
  const md = r.answer_md || '';
  if (state.view === 'card') {
    const cards = U.structCards(md);
    return cards
      ? `<div class="rc-body">${cards}</div>`
      : `<div class="muted">本次答案没有可抽取的表格或 JSON。切换到「文档」查看全文。</div>`;
  }
  const html = U.renderAnswer(md);
  return `<div class="rc-body">${html || '<span class="muted">（空）</span>'}</div>` +
    (streamingNow ? '<div class="muted" style="margin-top:8px">生成中…</div>' : '');
}

function render() {
  const box = $('#cBody');
  if (!state.rounds.length) {
    box.innerHTML = emptyHTML();
    $('#convMeta').textContent = '';
    return;
  }
  box.innerHTML = state.rounds.map((r, i) => {
    const isStreaming = stream.active && i === state.rounds.length - 1 && stream.idx === i;
    const badge = isStreaming ? '<span class="round-badge">生成中</span>' : '';
    return `<div class="result-card" data-round="${i}">
      <div class="rc-head">
        <span class="rc-idx">第 ${i + 1} 次</span>
        <span>${U.escapeHTML(tplName(r.template_id))}</span>
        ${r.created_at ? `<span>· ${fmtTime(r.created_at)}</span>` : ''}
        ${badge}
      </div>
      ${r.question ? `<div class="rc-q">${U.escapeHTML(r.question)}</div>` : ''}
      ${roundBody(r, isStreaming)}
      <div class="rc-foot">
        <span data-copy="${i}">📋 复制</span>
        <span data-fav="${i}">★ 收藏</span>
        <span data-card="${i}">${state.view === 'card' ? '📄 文档视图' : '🧩 结构化视图'}</span>
      </div>
    </div>`;
  }).join('');
  bindActions(box);
  $('#convMeta').textContent = `${state.rounds.length} 轮对话`;
}

function bindActions(box) {
  $$('[data-copy]', box).forEach(el => {
    el.onclick = async () => {
      const r = state.rounds[Number(el.dataset.copy)];
      if (!r) return;
      const ok = await U.copyText(r.answer_md || '');
      el.textContent = ok ? '✓ 已复制' : '复制失败';
      el.classList.toggle('ok', ok);
      setTimeout(() => { el.textContent = '📋 复制'; el.classList.remove('ok'); }, 1600);
    };
  });
  $$('[data-fav]', box).forEach(el => {
    el.onclick = async () => {
      const i = Number(el.dataset.fav);
      const r = state.rounds[i];
      if (!r) return;
      if (!state.sid) { toast('还没有可收藏的内容', 'warn'); return; }
      const folders = await api.invoke('data:getFolders');
      await api.invoke('data:addFavorite', {
        folder_id: (folders[0] && folders[0].id) || 'default',
        session_id: state.sid,
        round_id: r.id || '',
        note: (r.question || '').slice(0, 60) + (r.answer_md ? '：' + r.answer_md.slice(0, 140) : '')
      });
      el.textContent = '✓ 已收藏';
      el.classList.add('ok');
      toast('已收藏，可在主界面「收藏」查看', 'ok');
    };
  });
  $$('[data-card]', box).forEach(el => {
    el.onclick = () => { setView(state.view === 'card' ? 'doc' : 'card'); };
  });
}

function setView(v) {
  state.view = v;
  $$('#viewSeg button').forEach(b => b.classList.toggle('on', b.dataset.view === v));
  render();
}

/* ================= 输入区 ================= */
function autoGrow(el) {
  el.style.height = '40px';
  if (!el.value) return;
  el.style.height = Math.min(Math.max(el.scrollHeight, 40), 120) + 'px';
}
const input = $('#cInput');
input.addEventListener('input', () => autoGrow(input));
input.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
  if (e.key === 'Escape') { e.preventDefault(); if (stream.active) stopStream(); }
});
$('#cSend').onclick = () => { if (stream.active) stopStream(); else send(); };
$('#viewSeg').onclick = e => {
  const b = e.target.closest('button[data-view]');
  if (b) setView(b.dataset.view);
};

function setStreaming(on) {
  stream.active = on;
  const btn = $('#cSend');
  btn.textContent = on ? '停止' : '发送';
  btn.classList.toggle('danger', on);
  btn.title = on ? '停止生成（Esc）' : '发送（Enter）';
}

async function activeModelId() {
  const models = state.models.length ? state.models : await api.invoke('data:getModels');
  state.models = models;
  const d = models.find(m => m.is_default) || models[0];
  return d ? d.id : null;
}

async function send() {
  if (stream.active) return;
  const q = input.value.trim();
  if (!q) { input.focus(); return; }
  const modelId = await activeModelId();
  if (!modelId) { toast('未配置可用模型，请到主界面「模型管理」添加并设为默认', 'warn', 3600); return; }

  const args = {
    question: q,
    templateId: $('#cTpl').value,
    modelId,
    source: presets.q && !state.rounds.length ? 'quick' : 'main',
    sessionId: state.sid || null,
    history: state.rounds.map(r => ({ question: r.question, answer_md: r.answer_md }))
  };
  input.value = '';
  autoGrow(input);

  state.rounds.push({ question: q, answer_md: '', template_id: args.templateId, created_at: Date.now() });
  stream.idx = state.rounds.length - 1;
  render();
  scrollToEnd();

  stream.text = '';
  stream.args = args;
  setStreaming(true);
  try { await api.invoke('llm:chat', args); }
  catch (e) { finish('error', { error: e.message || String(e) }); }
}

function stopStream() {
  if (!stream.active) return;
  api.invoke('llm:abort');
}

function scrollToEnd() {
  const box = $('#cBody');
  box.scrollTop = box.scrollHeight;
}

api.on('llm:chunk', c => {
  if (c.type === 'session') {
    state.sid = c.sessionId;
    api.invoke('conv:bindSession', c.sessionId);
    return;
  }
  if (c.type === 'delta') {
    stream.text += c.delta;
    const r = state.rounds[stream.idx];
    if (r) r.answer_md = stream.text;
    if (stream.timer) return;
    stream.timer = setTimeout(() => {
      stream.timer = 0;
      render();
      scrollToEnd();
    }, 90);
    return;
  }
  if (c.type === 'done') { finish('done', c); return; }
  if (c.type === 'aborted') { finish('aborted', c); return; }
  if (c.type === 'error') { finish('error', c); return; }
});

async function finish(kind, payload) {
  payload = payload || {};
  if (stream.timer) { clearTimeout(stream.timer); stream.timer = 0; }
  setStreaming(false);
  const args = stream.args;
  const i = stream.idx;

  if (kind === 'error') {
    const r = state.rounds[i];
    if (r) r.answer_md = `⚠️ 请求失败：${payload.error || '未知错误'}`;
    if (payload.dropped) { state.sid = ''; if (args) args.sessionId = null; }
    render();
    toast((payload.error || '请求失败').slice(0, 90), 'err', 3600);
    if (r && args) {
      const card = $(`[data-round="${i}"] [data-copy]`);
      if (card) {
        card.textContent = '↻ 重试';
        card.onclick = () => {
          state.rounds.splice(i, 1);
          input.value = args.question;
          autoGrow(input);
          render();
          send();
        };
      }
    }
    return;
  }

  if (kind === 'aborted' && !payload.text) {
    const r = state.rounds[i];
    if (payload.dropped) { state.sid = ''; if (args) args.sessionId = null; }
    if (r) { state.rounds.splice(i, 1); input.value = args ? args.question : ''; autoGrow(input); }
    render();
    toast('已停止生成，问题已放回输入框', 'warn', 2600);
    return;
  }

  if (kind === 'done') {
    const r = state.rounds[i];
    if (r) {
      r.answer_md = payload.text || r.answer_md || '';
      r.created_at = Date.now();
    }
  }
  if (state.sid) await refreshSession();
  render();
  scrollToEnd();
  if (kind === 'aborted') toast('已停止生成，已保留部分内容', 'warn');
}

async function refreshSession() {
  const list = await api.invoke('data:getSessions');
  const s = list.find(x => x.id === state.sid);
  if (!s) return;
  setTitle(s.title || '');
  if ((s.rounds || []).length) {
    state.rounds = s.rounds.map(r => ({ ...r }));
  }
}

/* ================= 启动 ================= */
(async function boot() {
  U.applyTheme();
  $('#chromeHost').outerHTML = U.chrome({
    title: '单次会话',
    sub: '新会话',
    extra: '<button class="btn ghost mini" id="toMain">主界面</button>'
  });
  U.bindChrome();
  $('#toMain').onclick = () => api.invoke('ui:openMain');

  state.templates = await api.invoke('data:getTemplates');
  state.models = await api.invoke('data:getModels');
  const sel = $('#cTpl');
  sel.innerHTML = state.templates.map(t => `<option value="${t.id}">${t.icon || '✏️'} ${U.escapeHTML(t.name)}</option>`).join('');

  if (state.sid) {
    await refreshSession();
    const s = (await api.invoke('data:getSessions')).find(x => x.id === state.sid);
    if (s && s.template_id && [...sel.options].some(o => o.value === s.template_id)) sel.value = s.template_id;
    setTitle(state.title || '');
  }
  if (presets.tpl && [...sel.options].some(o => o.value === presets.tpl)) sel.value = presets.tpl;

  const def = state.models.find(m => m.is_default) || state.models[0];
  $('#convModel').textContent = def ? '模型：' + def.model_name : '未配置模型';

  render();
  if (presets.q) { input.value = presets.q; autoGrow(input); send(); }
  else input.focus();
})();
})();
