'use strict';
(function () {
const api = window.api;
const U = window.U;
const $ = (s) => document.querySelector(s);

let templates = [];
let sending = false;

async function boot() {
  U.applyTheme();
  $('#chromeHost').outerHTML = U.chrome({ title: '快速搜索', controls: ['min', 'close'] });
  U.bindChrome();

  templates = await api.invoke('data:getTemplates');
  const sel = $('#qTpl');
  sel.innerHTML = templates.map(t => `<option value="${t.id}">${t.icon || '✏️'} ${U.escapeHTML(t.name)}</option>`).join('');
  // 记住上次使用的模板
  try {
    const s = await api.invoke('data:getSettings');
    const prev = s && s.lastTemplateId;
    if (prev && [...sel.options].some(o => o.value === prev)) sel.value = prev;
  } catch (_) {}
  $('#qInput').focus();
}

async function submit() {
  const input = $('#qInput');
  const q = input.value.trim();
  if (!q || sending) return;
  sending = true;
  const tplId = $('#qTpl').value;
  try { await api.invoke('data:saveSettings', { lastTemplateId: tplId }); } catch (_) {}
  await api.invoke('ui:openConv', { question: q, templateId: tplId });
  input.value = '';
  api.invoke('ui:closeQuick');
  sending = false;
}

$('#qGo').onclick = submit;

$('#qInput').addEventListener('keydown', e => {
  if (e.key === 'Enter') { e.preventDefault(); submit(); return; }
  if (e.key === 'Escape') { e.preventDefault(); api.invoke('ui:closeQuick'); return; }
  if (e.key === 'Tab') {
    e.preventDefault();
    const sel = $('#qTpl');
    const i = sel.selectedIndex;
    sel.selectedIndex = (i + (e.shiftKey ? -1 : 1) + sel.options.length) % sel.options.length;
  }
});

// 划词/热键带入的预填文本
api.on('quick:prefill', (p) => {
  if (!p || !p.text) return;
  const input = $('#qInput');
  input.value = p.text;
  input.focus();
  input.setSelectionRange(p.text.length, p.text.length);
});

// 全局 Esc 兜底：焦点不在输入框时也能关闭
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') api.invoke('ui:closeQuick');
});

boot();
})();
