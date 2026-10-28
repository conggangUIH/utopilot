'use strict';
(function () {
const api = window.api;
const U = window.U;
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

/* ================= 基础设施：Toast / Modal ================= */
const toastHost = document.createElement('div');
toastHost.id = 'toastHost';
document.body.appendChild(toastHost);

function toast(msg, type = '', ms = 2200) {
  const el = document.createElement('div');
  el.className = 'toast' + (type ? ' ' + type : '');
  el.textContent = msg;
  toastHost.appendChild(el);
  if (ms > 0) setTimeout(() => closeToast(el), ms);
  return el;
}
function closeToast(el) {
  if (!el || !el.parentNode) return;
  el.style.transition = 'opacity .18s';
  el.style.opacity = '0';
  setTimeout(() => el.remove(), 200);
}

let modalEl = null;
function modal(html) {
  closeModal();
  modalEl = document.createElement('div');
  modalEl.className = 'modal-mask';
  const box = document.createElement('div');
  box.className = 'modal-box';
  box.innerHTML = html;
  modalEl.appendChild(box);
  document.body.appendChild(modalEl);
  modalEl.addEventListener('mousedown', e => { if (e.target === modalEl) closeModal(); });
  return box;
}
function closeModal() { if (modalEl) { modalEl.remove(); modalEl = null; } }

function confirmDialog({ title, desc = '', ok = '确定', danger = false }) {
  return new Promise(resolve => {
    const box = modal(
      `<div class="modal-title">${U.escapeHTML(title)}</div>` +
      (desc ? `<div class="modal-desc">${U.escapeHTML(desc)}</div>` : '<div style="height:8px"></div>') +
      `<div class="modal-actions"><button class="btn ghost" data-a="cancel">取消</button>` +
      `<button class="btn ${danger ? 'danger' : ''}" data-a="ok">${U.escapeHTML(ok)}</button></div>`);
    box.querySelector('[data-a=cancel]').onclick = () => { closeModal(); resolve(false); };
    box.querySelector('[data-a=ok]').onclick = () => { closeModal(); resolve(true); };
    setTimeout(() => box.querySelector('[data-a=ok]').focus(), 30);
  });
}
function promptDialog({ title, placeholder = '', value = '', ok = '确定' }) {
  return new Promise(resolve => {
    const box = modal(
      `<div class="modal-title">${U.escapeHTML(title)}</div>` +
      `<input class="input" id="mdInput" placeholder="${U.escapeHTML(placeholder)}" value="${U.escapeHTML(value)}">` +
      `<div class="modal-actions" style="margin-top:18px"><button class="btn ghost" data-a="cancel">取消</button>` +
      `<button class="btn" data-a="ok">${U.escapeHTML(ok)}</button></div>`);
    const inp = box.querySelector('#mdInput');
    const done = yes => { const v = inp.value.trim(); closeModal(); resolve(yes ? v : null); };
    box.querySelector('[data-a=cancel]').onclick = () => done(false);
    box.querySelector('[data-a=ok]').onclick = () => done(true);
    inp.onkeydown = e => { if (e.key === 'Enter') done(true); };
    setTimeout(() => { inp.focus(); inp.select(); }, 30);
  });
}

/* ================= 状态 ================= */
const state = {
  tab: 'records',
  query: '',
  sessions: [],
  templates: [],
  folders: [],
  favorites: [],
  providers: [],
  models: [],
  hk: { quick: 'Alt+Space', selection: 'Alt+Q', main: 'Alt+Shift+U' }
};

function fmtTime(ts) {
  const d = new Date(ts);
  return `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}
function fmtDate(ts) {
  const d = new Date(ts); const now = new Date();
  const sameDay = (a, b) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
  if (sameDay(d, now)) return '今天';
  if (sameDay(d, new Date(now.getTime() - 86400000))) return '昨天';
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}
const hit = (...fields) => !state.query || fields.some(f => String(f || '').toLowerCase().includes(state.query));

/* ================= 导航 ================= */
const TITLES = { records: '记录', fav: '收藏', model: '模型管理', tpl: '提示词模板', setting: '设置' };
$$('.nav-item').forEach(n => n.onclick = () => switchTab(n.dataset.tab));

function switchTab(tab) {
  state.tab = tab;
  $$('.nav-item').forEach(n => n.classList.toggle('active', n.dataset.tab === tab));
  $$('.section').forEach(s => s.classList.remove('active'));
  const sec = $('#sec-' + tab);
  if (sec) sec.classList.add('active');
  $('#pageTitle').textContent = TITLES[tab] || '';
  $('.search-wrap').style.display = tab === 'setting' ? 'none' : 'flex';
  $('#globalSearch').placeholder = ({
    records: '搜索问题或答案内容', fav: '搜索收藏', model: '搜索 Provider / 模型', tpl: '搜索模板'
  })[tab] || '搜索';
  const sub = $('#tbSub');
  if (sub) sub.textContent = '· ' + (TITLES[tab] || '');
  if (tab === 'records') loadSessions();
  else if (tab === 'fav') loadFavorites();
  else if (tab === 'model') loadModelData();
  else if (tab === 'tpl') loadTemplates();
  else if (tab === 'setting') loadSettings();
  refreshView();
}

function refreshView() {
  if (state.tab === 'records') renderSessions();
  else if (state.tab === 'fav') renderFavorites();
  else if (state.tab === 'tpl') renderTemplates();
  else if (state.tab === 'model') { renderProviders(); renderModels(); }
  updateSearchCount();
}
function updateSearchCount() {
  const badge = $('#searchCount');
  if (!state.query) { badge.textContent = ''; return; }
  let n = 0;
  if (state.tab === 'records') n = filteredSessions().length;
  else if (state.tab === 'fav') n = filteredFavorites().length;
  else if (state.tab === 'tpl') n = state.templates.filter(t => hit(t.name, t.system_prompt)).length;
  else if (state.tab === 'model') n = state.providers.filter(p => hit(p.name, p.base_url)).length + filteredModels().length;
  badge.textContent = n ? `${n} 项` : '无匹配';
}

$('#globalSearch').addEventListener('input', () => {
  state.query = $('#globalSearch').value.trim().toLowerCase();
  refreshView();
});
$('#globalSearch').addEventListener('keydown', e => {
  if (e.key === 'Escape') { e.target.value = ''; state.query = ''; refreshView(); e.target.blur(); }
});

/* ================= 记录 ================= */
async function loadSessions() {
  state.sessions = await api.invoke('data:getSessions');
  renderSessions();
  updateSearchCount();
}

function filteredSessions() {
  return state.sessions.filter(s =>
    hit(s.title, ...(s.rounds || []).map(r => r.question), ...(s.rounds || []).map(r => r.answer_md)));
}

function renderSessions() {
  const box = $('#recList');
  const list = filteredSessions();
  $('#recCount').textContent = state.sessions.length ? `共 ${state.sessions.length} 次会话` : '';
  if (!list.length) {
    box.innerHTML = `<div class="empty-state" style="min-height:260px"><div class="ico">🗂</div>
      <div class="t">${state.query ? '没有匹配的记录' : '还没有问答记录'}</div>
      <div class="d">${state.query ? '换个关键词试试，或清空搜索框。' : '按 <span class="kbd">Alt+Space</span> 唤起快速搜索，或点击「＋ 新建会话」开始。'}</div></div>`;
    return;
  }
  const groups = {};
  list.forEach(s => { const k = fmtDate(s.created_at); (groups[k] = groups[k] || []).push(s); });
  box.innerHTML = Object.entries(groups).map(([k, arr]) =>
    `<div class="date-group" style="padding:6px 2px 0">${k}</div>` +
    arr.map(s => {
      const src = s.source === 'selection' ? '<span class="tag scissor">✂ 划词</span>'
        : s.source === 'quick' ? '<span class="tag">快速搜索</span>' : '<span class="tag">会话窗</span>';
      const rounds = (s.rounds || []).length;
      return `<div class="rec-item" data-id="${s.id}">
        <div class="rec-main">
          <div class="rec-t">${U.escapeHTML(s.title || '未命名会话')}</div>
          <div class="rec-m">${src}<span>${rounds} 轮</span><span>${fmtTime(s.created_at)}</span></div>
        </div>
        <div class="rec-acts">
          <button class="btn ghost mini" data-open="${s.id}">打开</button>
          <button class="btn danger mini" data-del="${s.id}">删除</button>
        </div>
      </div>`;
    }).join('')).join('');

  $$('.rec-item', box).forEach(el => {
    el.onclick = e => { if (e.target.closest('button')) return; api.invoke('ui:openSession', el.dataset.id); };
  });
  $$('[data-open]', box).forEach(btn => {
    btn.onclick = e => { e.stopPropagation(); api.invoke('ui:openSession', btn.dataset.open); };
  });
  $$('[data-del]', box).forEach(btn => {
    btn.onclick = async e => {
      e.stopPropagation();
      const ok = await confirmDialog({ title: '删除这次会话？', desc: '删除后不可恢复，已收藏的内容不受影响。', ok: '删除', danger: true });
      if (!ok) return;
      await api.invoke('data:deleteSession', btn.dataset.del);
      await loadSessions();
      toast('已删除', 'ok');
    };
  });
}

function newSession() {
  const tplId = (state.templates.find(t => t.isBuiltin) || {}).id || '';
  api.invoke('ui:openConv', { templateId: tplId });
}
$('#newChatBtn').onclick = newSession;

/* ================= 收藏 ================= */
function filteredFavorites() {
  const fid = $('#favFolder') ? $('#favFolder').value : 'all';
  return state.favorites.filter(f => (fid === 'all' || !fid || f.folder_id === fid) && hit(f.note));
}

async function loadFavorites() {
  state.folders = await api.invoke('data:getFolders');
  state.favorites = await api.invoke('data:getFavorites');
  const sel = $('#favFolder');
  const prev = sel.value || 'all';
  sel.innerHTML = `<option value="all">全部收藏（${state.favorites.length}）</option>` +
    state.folders.map(f => {
      const n = state.favorites.filter(x => x.folder_id === f.id).length;
      return `<option value="${f.id}">${U.escapeHTML(f.name)}${n ? '（' + n + '）' : ''}</option>`;
    }).join('');
  sel.value = [...sel.options].some(o => o.value === prev) ? prev : 'all';
  renderFavorites();
}

function renderFavorites() {
  const box = $('#favGrid');
  const list = filteredFavorites();
  $('#favCount').textContent = list.length ? `${list.length} 条` : '';
  if (!list.length) {
    box.innerHTML = `<div class="empty-state" style="grid-column:1/-1"><div class="ico">⭐</div><div class="t">${state.query ? '没有匹配的收藏' : '还没有收藏'}</div>
      <div class="d">在会话窗的答案卡片底部点击「★ 收藏」，即可把这一段答案保存到这里。</div></div>`;
    return;
  }
  const folderName = id => (state.folders.find(f => f.id === id) || {}).name || '默认收藏夹';
  box.innerHTML = list.map(f => `<div class="tpl-card">
    <div class="ticon">⭐</div>
    <div class="tname">${U.escapeHTML((f.note || '收藏片段').slice(0, 26))}</div>
    <div class="tdesc">${U.escapeHTML((f.note || '').slice(0, 90))}</div>
    <div class="muted" style="margin-top:8px">${U.escapeHTML(folderName(f.folder_id))} · ${f.created_at ? fmtTime(f.created_at) : ''}</div>
    <div class="row" style="margin-top:10px">
      <button class="btn ghost mini" data-copy-fav="${f.id}">复制</button>
      <button class="btn danger mini" data-del-fav="${f.id}">删除</button>
    </div></div>`).join('');

  $$('[data-copy-fav]', box).forEach(b => b.onclick = async () => {
    const f = state.favorites.find(x => x.id === b.dataset.copyFav);
    const ok = await U.copyText(f ? f.note : '');
    toast(ok ? '已复制到剪贴板' : '复制失败', ok ? 'ok' : 'err');
  });
  $$('[data-del-fav]', box).forEach(b => b.onclick = async () => {
    const ok = await confirmDialog({ title: '删除这条收藏？', desc: '删除后不可恢复。', ok: '删除', danger: true });
    if (!ok) return;
    await api.invoke('data:deleteFavorite', b.dataset.delFav);
    await loadFavorites();
    toast('已删除', 'ok');
  });
}

$('#favFolder').onchange = () => { renderFavorites(); updateSearchCount(); };
$('#addFolderBtn').onclick = async () => {
  const name = await promptDialog({ title: '新建收藏夹', placeholder: '例如：影像报告模板', ok: '创建' });
  if (!name) return;
  await api.invoke('data:addFolder', name);
  await loadFavorites();
  toast('收藏夹已创建', 'ok');
};

/* ================= 模型管理 ================= */
function filteredModels() {
  return state.models.filter(m => hit(m.model_name, m.provider_id));
}

async function loadModelData() {
  state.providers = await api.invoke('data:getProviders');
  state.models = await api.invoke('data:getModels');
  renderProviders();
  renderModels();
  updateSearchCount();
}

function renderProviders() {
  const grid = $('#providerGrid');
  const list = state.providers.filter(p => hit(p.name, p.base_url));
  if (!list.length) {
    grid.innerHTML = `<div class="empty-state" style="grid-column:1/-1;min-height:160px"><div class="ico">🔌</div>
      <div class="t">${state.query ? '没有匹配的 Provider' : '尚未添加 Provider'}</div>
      <div class="d">${state.query ? '' : '点击右上角「＋ 添加 Provider」，填写 OpenAI 兼容的 Base URL 与 API Key。'}</div></div>`;
    return;
  }
  grid.innerHTML = list.map(p => `<div class="tpl-card">
    <div class="ticon">🔌</div>
    <div class="tname">${U.escapeHTML(p.name)} ${p.enabled ? '<span class="tag">已启用</span>' : '<span class="tag scissor">未启用</span>'}</div>
    <div class="tdesc">${U.escapeHTML(p.base_url)}</div>
    <div class="row" style="margin-top:10px">
      <button class="btn ghost mini" data-probe="${p.id}">探测</button>
      <button class="btn ghost mini" data-edit="${p.id}">编辑</button>
      <button class="btn danger mini" data-delp="${p.id}">删除</button>
    </div></div>`).join('');

  $$('[data-probe]', grid).forEach(b => b.onclick = () => probeProvider(b.dataset.probe));
  $$('[data-edit]', grid).forEach(b => b.onclick = () => editProvider(b.dataset.edit));
  $$('[data-delp]', grid).forEach(b => b.onclick = async () => {
    const p = state.providers.find(x => x.id === b.dataset.delp) || {};
    const ok = await confirmDialog({ title: `删除 Provider「${p.name || ''}」？`, desc: '该 Provider 下的模型配置也会同时失效。', ok: '删除', danger: true });
    if (!ok) return;
    await api.invoke('data:deleteProvider', b.dataset.delp);
    await loadModelData();
    toast('已删除', 'ok');
  });
}

function renderModels() {
  const box = $('#modelList');
  const list = filteredModels();
  $('#modelCount').textContent = state.models.length ? `共 ${state.models.length} 个，默认：${(state.models.find(m => m.is_default) || {}).model_name || '未设置'}` : '';
  if (!list.length) {
    box.innerHTML = `<div class="muted" style="padding:8px 0">${state.query ? '没有匹配的模型。' : '尚未探测到模型。添加 Provider 后点击「探测」自动拉取模型列表与能力。'}</div>`;
    return;
  }
  box.innerHTML = '<table class="render-table"><thead><tr><th>模型</th><th>上下文</th><th>能力</th><th>默认</th></tr></thead><tbody>' +
    list.map(m => `<tr>
      <td>${U.escapeHTML(m.model_name)}</td>
      <td>${m.context_window || '—'}</td>
      <td>${[m.vision ? '视觉' : '', m.streaming ? '流式' : '', m.function_call ? '工具' : ''].filter(Boolean).join('/') || '基础'}</td>
      <td>${m.is_default ? '<span class="tag">默认</span>' : `<button class="btn ghost mini" data-def="${m.id}">设为默认</button>`}</td>
    </tr>`).join('') + '</tbody></table>';

  $$('[data-def]', box).forEach(b => b.onclick = async () => {
    const all = await api.invoke('data:getModels');
    all.forEach(m => { m.is_default = m.id === b.dataset.def; });
    await api.invoke('llm:saveModels', all);
    state.models = all;
    renderModels();
    const m = all.find(x => x.is_default);
    toast('默认模型已切换为 ' + (m ? m.model_name : ''), 'ok');
  });
}

function providerForm(p = {}) {
  return `<div class="modal-title">${p.id ? '编辑' : '添加'} Provider</div>
    <label class="label">名称</label><input class="input" id="pName" placeholder="例如：联影 AI 网关" value="${U.escapeHTML(p.name || '')}">
    <label class="label" style="margin-top:12px">Base URL</label><input class="input" id="pUrl" placeholder="https://api.example.com/v1" value="${U.escapeHTML(p.base_url || '')}">
    <label class="label" style="margin-top:12px">API Key（本地加密存储）</label><input class="input" id="pKey" type="password" placeholder="sk-…" value="${U.escapeHTML(p.api_key || '')}">
    <label class="label" style="margin-top:12px">协议</label>
    <select class="select" id="pProto">
      <option value="openai" ${p.protocol !== 'ollama' ? 'selected' : ''}>OpenAI 兼容</option>
      <option value="ollama" ${p.protocol === 'ollama' ? 'selected' : ''}>Ollama</option>
    </select>
    <div class="modal-actions" style="margin-top:20px">
      <button class="btn ghost" data-a="cancel">取消</button>
      <button class="btn" data-a="ok">保存</button>
    </div>`;
}

async function editProvider(id) {
  const p = id ? (state.providers.find(x => x.id === id) || {}) : {};
  const box = modal(providerForm(p));
  const nameEl = box.querySelector('#pName'), urlEl = box.querySelector('#pUrl'), keyEl = box.querySelector('#pKey'), protoEl = box.querySelector('#pProto');
  box.querySelector('[data-a=cancel]').onclick = closeModal;
  box.querySelector('[data-a=ok]').onclick = async () => {
    const name = nameEl.value.trim(), baseUrl = urlEl.value.trim();
    if (!name) { toast('请填写名称', 'warn'); nameEl.focus(); return; }
    if (!/^https?:\/\//i.test(baseUrl)) { toast('Base URL 需以 http:// 或 https:// 开头', 'warn'); urlEl.focus(); return; }
    await api.invoke('data:upsertProvider', { id, name, base_url: baseUrl, api_key: keyEl.value, protocol: protoEl.value, enabled: true });
    closeModal();
    await loadModelData();
    toast('Provider 已保存', 'ok');
  };
  setTimeout(() => nameEl.focus(), 30);
}

async function probeProvider(id) {
  const p = state.providers.find(x => x.id === id);
  if (!p) return;
  const tip = toast('正在探测模型列表…', '', 0);
  try {
    const all = await api.invoke('llm:probeAll', p);
    const chat = all.filter(m => m.chat);
    const pick = (chat.length ? chat : all).slice(0, 60);
    const prevDefault = (state.models.find(m => m.is_default) || {}).model_name;
    const enriched = pick.map(m => ({
      id: id + ':' + m.model_name, provider_id: id, model_name: m.model_name,
      context_window: m.context_length, vision: !!m.vision, streaming: true,
      function_call: !!m.function_call, is_default: false, probed_at: Date.now()
    }));
    if (enriched.length) {
      const keep = enriched.find(m => m.model_name === prevDefault);
      if (keep) keep.is_default = true; else enriched[0].is_default = true;
    }
    await api.invoke('llm:saveModels', enriched);
    closeToast(tip);
    toast(`探测完成：${enriched.length} 个对话模型`, 'ok');
    await loadModelData();
  } catch (e) {
    closeToast(tip);
    toast('探测失败：' + (e.message || e), 'err', 4000);
  }
}

$('#addProviderBtn').onclick = () => editProvider(null);

/* ================= 提示词模板 ================= */
async function loadTemplates() {
  state.templates = await api.invoke('data:getTemplates');
  renderTemplates();
  updateSearchCount();
}

function renderTemplates() {
  const grid = $('#tplGrid');
  const list = state.templates.filter(t => hit(t.name, t.system_prompt));
  if (!list.length) {
    grid.innerHTML = `<div class="empty-state" style="grid-column:1/-1"><div class="ico">✏️</div>
      <div class="t">${state.query ? '没有匹配的模板' : '还没有模板'}</div>
      <div class="d">${state.query ? '' : '点击「＋ 新建模板」自定义系统提示词与输出规范。'}</div></div>`;
    return;
  }
  grid.innerHTML = list.map(t => `<div class="tpl-card">
    <div class="ticon">${t.icon || '✏️'}</div>
    <div class="tname">${U.escapeHTML(t.name)} ${t.isBuiltin ? '<span class="tag">内置</span>' : ''}</div>
    <div class="tdesc">${U.escapeHTML((t.system_prompt || '').slice(0, 72))}…</div>
    <div class="row" style="margin-top:10px">
      <button class="btn ghost mini" data-use="${t.id}">用此模板新建会话</button>
      ${t.isBuiltin
        ? `<button class="btn ghost mini" data-copy-tpl="${t.id}">复制</button>`
        : `<button class="btn ghost mini" data-edit-tpl="${t.id}">编辑</button><button class="btn danger mini" data-del-tpl="${t.id}">删除</button>`}
    </div></div>`).join('');

  $$('[data-use]', grid).forEach(b => b.onclick = () => {
    api.invoke('ui:openConv', { templateId: b.dataset.use });
    toast('已在会话窗中选择该模板', 'ok');
  });
  $$('[data-edit-tpl]', grid).forEach(b => b.onclick = () => editTemplate(b.dataset.editTpl));
  $$('[data-copy-tpl]', grid).forEach(b => b.onclick = async () => {
    const t = state.templates.find(x => x.id === b.dataset.copyTpl);
    if (!t) return;
    await api.invoke('data:upsertTemplate', {
      name: t.name + ' 副本', icon: t.icon, system_prompt: t.system_prompt,
      user_template: t.user_template, output_schema_hint: t.output_schema_hint
    });
    await loadTemplates();
    toast('已创建副本', 'ok');
  });
  $$('[data-del-tpl]', grid).forEach(b => b.onclick = async () => {
    const t = state.templates.find(x => x.id === b.dataset.delTpl) || {};
    const ok = await confirmDialog({ title: `删除模板「${t.name || ''}」？`, desc: '删除后不可恢复。', ok: '删除', danger: true });
    if (!ok) return;
    await api.invoke('data:deleteTemplate', b.dataset.delTpl);
    await loadTemplates();
    toast('已删除', 'ok');
  });
}

function templateForm(t = {}) {
  return `<div class="modal-title">${t.id ? '编辑' : '新建'}模板</div>
    <div class="row" style="gap:12px">
      <div style="flex:1"><label class="label">名称</label><input class="input" id="tName" value="${U.escapeHTML(t.name || '')}" placeholder="例如：影像报告润色"></div>
      <div style="width:96px"><label class="label">图标</label><input class="input" id="tIcon" value="${U.escapeHTML(t.icon || '✏️')}"></div>
    </div>
    <label class="label" style="margin-top:12px">系统提示词</label><textarea class="textarea" id="tSys" placeholder="角色、目标、回答方式…">${U.escapeHTML(t.system_prompt || '')}</textarea>
    <label class="label" style="margin-top:12px">用户输入模板（用 {{input}} 占位，可选用 {{context}}）</label><textarea class="textarea" id="tUser" style="min-height:64px">${U.escapeHTML(t.user_template || '{{input}}')}</textarea>
    <label class="label" style="margin-top:12px">输出规范提示</label><textarea class="textarea" id="tOut" style="min-height:64px">${U.escapeHTML(t.output_schema_hint || '')}</textarea>
    <div class="modal-actions" style="margin-top:18px"><button class="btn ghost" data-a="cancel">取消</button><button class="btn" data-a="ok">保存</button></div>`;
}

async function editTemplate(id) {
  const t = id ? (state.templates.find(x => x.id === id) || {}) : {};
  const box = modal(templateForm(t));
  box.querySelector('[data-a=cancel]').onclick = closeModal;
  box.querySelector('[data-a=ok]').onclick = async () => {
    const name = box.querySelector('#tName').value.trim();
    if (!name) { toast('请填写模板名称', 'warn'); box.querySelector('#tName').focus(); return; }
    await api.invoke('data:upsertTemplate', {
      id, name,
      icon: box.querySelector('#tIcon').value.trim() || '✏️',
      system_prompt: box.querySelector('#tSys').value,
      user_template: box.querySelector('#tUser').value || '{{input}}',
      output_schema_hint: box.querySelector('#tOut').value
    });
    closeModal();
    await loadTemplates();
    toast('模板已保存', 'ok');
  };
  setTimeout(() => box.querySelector('#tName').focus(), 30);
}

$('#addTplBtn').onclick = () => editTemplate(null);

/* ================= 设置 ================= */
async function loadSettings() {
  const s = await api.invoke('data:getSettings');
  $('#setTheme').value = s.theme || 'light';
  $('#setAutoStart').checked = !!s.autoStart;
  state.hk = Object.assign({ quick: 'Alt+Space', selection: 'Alt+Q', main: 'Alt+Shift+U' }, s.hotkeys || {});
  $('#hk-quick').textContent = state.hk.quick;
  $('#hk-selection').textContent = state.hk.selection;
  $('#hk-main').textContent = state.hk.main;
}

$('#setTheme').onchange = async () => {
  const t = $('#setTheme').value;
  await api.invoke('ui:setTheme', t);
  document.documentElement.setAttribute('data-theme', t);
  toast(t === 'dark' ? '已切换到暗色主题' : '已切换到亮色主题', 'ok');
};
$('#setAutoStart').onchange = () => {
  const v = $('#setAutoStart').checked;
  api.invoke('app:setAutoStart', v);
  toast(v ? '已开启开机自启' : '已关闭开机自启', 'ok');
};
['quick', 'selection', 'main'].forEach(k => { $('#hk-' + k).onclick = () => recordHotkey(k); });

function recordHotkey(key) {
  const btn = $('#hk-' + key);
  if (btn.dataset.rec === '1') return;
  const old = state.hk[key];
  btn.dataset.rec = '1';
  btn.classList.add('recording');
  btn.textContent = '按下组合键…';

  const done = (acc, warn) => {
    document.removeEventListener('keydown', handler, true);
    btn.dataset.rec = '0';
    btn.classList.remove('recording');
    btn.textContent = acc || old;
    if (warn) toast(warn, 'warn');
  };
  const handler = e => {
    e.preventDefault(); e.stopPropagation();
    if (e.key === 'Escape') { done(old); return; }
    const mods = [];
    if (e.ctrlKey) mods.push('Ctrl');
    if (e.altKey) mods.push('Alt');
    if (e.shiftKey) mods.push('Shift');
    if (e.metaKey) mods.push('Meta');
    let main = e.key === ' ' ? 'Space' : e.key;
    if (['Alt', 'Control', 'Shift', 'Meta', 'AltGraph'].includes(main)) return;
    if (main.length === 1) main = main.toUpperCase();
    if (!mods.length) { done(old, '热键需包含至少一个修饰键（Ctrl / Alt / Shift）'); return; }
    const acc = mods.concat(main).join('+');
    if (Object.entries(state.hk).some(([k, v]) => k !== key && v === acc)) { done(old, '该组合已被其他功能占用'); return; }
    state.hk[key] = acc;
    api.invoke('app:setHotkeys', state.hk);
    done(acc);
    toast('热键已更新：' + acc, 'ok');
  };
  document.addEventListener('keydown', handler, true);
}

/* ================= 全局快捷键 ================= */
document.addEventListener('keydown', e => {
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.key.toLowerCase() === 'k') { e.preventDefault(); const s = $('#globalSearch'); s.focus(); s.select(); return; }
  if (mod && e.key.toLowerCase() === 'n') { e.preventDefault(); newSession(); return; }
  if (e.key === 'Escape' && modalEl) closeModal();
});

/* ================= 启动 ================= */
(async function boot() {
  U.applyTheme();
  $('#chromeHost').outerHTML = U.chrome({ title: 'uTopilot', sub: '记录' });
  U.bindChrome();
  await loadTemplates();
  await loadSessions();
  await loadSettings();
})();
})();
