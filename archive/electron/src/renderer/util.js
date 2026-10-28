'use strict';
// 轻量 Markdown / 结构化答案渲染（零依赖）
function escapeHTML(s) {
  return String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
}
function inline(s) {
  return escapeHTML(s).replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/`([^`]+?)`/g, '<code>$1</code>');
}
function tryStructCard(jsonText) {
  try {
    const obj = JSON.parse(jsonText);
    if (obj && typeof obj === 'object') {
      const rows = Array.isArray(obj)
        ? obj.map((o, i) => `<div class="field"><span class="k">#${i + 1}</span><span class="v">${inline(JSON.stringify(o))}</span></div>`)
        : Object.entries(obj).map(([k, v]) =>
            `<div class="field"><span class="k">${inline(k)}</span><span class="v">${inline(typeof v === 'object' ? JSON.stringify(v) : v)}</span></div>`);
      return `<div class="struct-card">${rows.join('')}</div>`;
    }
  } catch (_) {}
  return null;
}
function renderAnswer(md) {
  if (!md) return '';
  const lines = md.split('\n');
  let html = '', i = 0, para = [];
  const flushPara = () => {
    if (para.length) {
      const text = inline(para.join(' '));
      const raw = para.join(' ');
      // 警告/注意块：⚠️、注意、或 **注意** 开头 → 橙色 callout
      if (raw.startsWith('⚠️') || raw.startsWith('注意') || raw.startsWith('**注意')) {
        html += `<div class="callout">${text}</div>`;
      } else {
        html += `<p>${text}</p>`;
      }
      para = [];
    }
  };
  while (i < lines.length) {
    let line = lines[i];
    // 代码块
    const fenced = line.match(/^```(\w*)\s*$/);
    if (fenced) {
      flushPara();
      const lang = fenced[1]; const buf = [];
      i++;
      while (i < lines.length && !/^```\s*$/.test(lines[i])) { buf.push(lines[i]); i++; }
      i++; // skip closing
      const code = buf.join('\n');
      if (lang === 'json') { const card = tryStructCard(code); if (card) { html += card; continue; } }
      html += `<pre style="background:#0f172a;color:#e2e8f0;padding:12px;border-radius:10px;overflow:auto;font-size:12px">${escapeHTML(code)}</pre>`;
      continue;
    }
    // 表格
    if (line.includes('|') && lines[i + 1] && /^\s*\|?[-:\s|]+\|?\s*$/.test(lines[i + 1])) {
      flushPara();
      const head = line.split('|').map(s => s.trim()).filter((s, idx, arr) => !(idx === 0 && s === '') && !(idx === arr.length - 1 && s === ''));
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes('|')) {
        const cells = lines[i].split('|').map(s => s.trim()).filter((s, idx, arr) => !(idx === 0 && s === '') && !(idx === arr.length - 1 && s === ''));
        if (cells.length) rows.push(cells); i++;
      }
      let t = '<table class="render-table"><thead><tr>' + head.map(h => `<th>${inline(h)}</th>`).join('') + '</tr></thead><tbody>';
      t += rows.map(r => '<tr>' + r.map(c => `<td>${inline(c)}</td>`).join('') + '</tr>').join('');
      t += '</tbody></table>';
      html += t; continue;
    }
    if (/^#{1,4}\s+/.test(line)) {
      flushPara();
      const lvl = line.match(/^#+/)[0].length;
      html += `<h${lvl} style="font-size:${18 - lvl}px;margin:14px 0 8px;color:var(--primary);border-bottom:1px solid var(--border);padding-bottom:4px">${inline(line.replace(/^#+\s+/, ''))}</h${lvl}>`;
      i++; continue;
    }
    if (line.trim() === '') { flushPara(); i++; continue; }
    para.push(line.trim()); i++;
  }
  flushPara();
  return html;
}
/** 结构化卡片视图：把答案里的 Markdown 表格 / ```json 块抽成卡片（用于「查看结构化结果」） */
function structCards(md) {
  if (!md) return '';
  const lines = String(md).split('\n');
  const cards = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    // ```json
    const fence = line.match(/^```json\s*$/);
    if (fence) {
      const buf = [];
      i++;
      while (i < lines.length && !/^```\s*$/.test(lines[i])) { buf.push(lines[i]); i++; }
      try {
        const obj = JSON.parse(buf.join('\n'));
        const arr = Array.isArray(obj) ? obj : [obj];
        arr.forEach((o, idx) => {
          if (!o || typeof o !== 'object') return;
          const rows = Object.entries(o).map(([k, v]) =>
            `<div class="kv-r"><span class="kv-k">${inline(k)}</span><span class="kv-v">${inline(typeof v === 'object' ? JSON.stringify(v) : v)}</span></div>`).join('');
          cards.push(`<div class="kv-card"><div class="kv-h">🧩 结构化 ${arr.length > 1 ? '#' + (idx + 1) : ''}</div>${rows}</div>`);
        });
      } catch (_) {}
      continue;
    }
    // 表格：首列为卡片标题，其余列成为字段
    if (line.includes('|') && lines[i + 1] && /^\s*\|?[-:\s|]+\|?\s*$/.test(lines[i + 1])) {
      const cells = s => s.split('|').map(x => x.trim())
        .filter((x, idx, arr) => !(idx === 0 && x === '') && !(idx === arr.length - 1 && x === ''));
      const head = cells(line);
      i += 2;
      while (i < lines.length && lines[i].includes('|')) {
        const row = cells(lines[i]);
        if (row.length) {
          const body = row.slice(1).map((v, k) =>
            `<div class="kv-r"><span class="kv-k">${inline(head[k + 1] || '值')}</span><span class="kv-v">${inline(v)}</span></div>`).join('');
          cards.push(`<div class="kv-card"><div class="kv-h">${inline(row[0] || head[0] || '条目')}</div>${body}</div>`);
        }
        i++;
      }
      i--;
    }
  }
  if (!cards.length) return '';
  return `<div class="kv-grid">${cards.join('')}</div>`;
}

/* ================= 无边框窗口：自绘标题栏 ================= */
const ICON_MIN = '<svg viewBox="0 0 12 12"><path d="M2.5 6h7"/></svg>';
const ICON_MAX = '<svg viewBox="0 0 12 12"><rect x="2.5" y="2.5" width="7" height="7" rx="1.2"/></svg>';
const ICON_RESTORE = '<svg viewBox="0 0 12 12"><rect x="2" y="4" width="6" height="6" rx="1.1"/><path d="M4 4V2.4h5.6V8H8"/></svg>';
const ICON_CLOSE = '<svg viewBox="0 0 12 12"><path d="M3 3l6 6M9 3l-6 6"/></svg>';

/**
 * 自绘标题栏 HTML。拖拽区由 CSS 的 -webkit-app-region:drag 提供，
 * 交互元素必须放在 .tb-actions / .win-btns（no-drag）内。
 * @param {{title?:string, sub?:string, extra?:string, controls?:('min'|'max'|'close')[]}} o
 */
function chrome(o = {}) {
  const acts = o.controls || ['min', 'max', 'close'];
  const btn = (k) => k === 'min' ? `<button class="win-btn min" title="最小化" data-win="min">${ICON_MIN}</button>`
    : k === 'max' ? `<button class="win-btn max" title="最大化" data-win="max">${ICON_MAX}</button>`
      : `<button class="win-btn close" title="关闭" data-win="close">${ICON_CLOSE}</button>`;
  return `<div class="titlebar">
    <div class="tb-logo">U</div>
    <div class="tb-title">${escapeHTML(o.title || 'uTopilot')}</div>
    ${o.sub ? `<div class="tb-sub" id="tbSub">· ${escapeHTML(o.sub)}</div>` : '<div class="tb-sub" id="tbSub"></div>'}
    <div class="tb-spacer"></div>
    ${o.extra ? `<div class="tb-actions">${o.extra}</div>` : ''}
    <div class="win-btns">${acts.map(btn).join('')}</div>
  </div>`;
}

/** 绑定标题栏按钮：最小化 / 最大化（含双击）/ 关闭 */
function bindChrome() {
  const bar = document.querySelector('.titlebar');
  if (!bar) return;
  const hit = (k) => {
    const el = bar.querySelector(`[data-win="${k}"]`);
    if (!el) return;
    el.onclick = () => window.api.invoke(k === 'min' ? 'win:minimize' : k === 'max' ? 'win:toggleMax' : 'win:close');
  };
  ['min', 'max', 'close'].forEach(hit);
  bar.ondblclick = (e) => {
    if (e.target.closest('.tb-actions') || e.target.closest('.win-btns')) return;
    if (bar.querySelector('[data-win="max"]')) window.api.invoke('win:toggleMax');
  };
  try {
    window.api.on('win:state', (s) => {
      const max = bar.querySelector('[data-win="max"]');
      if (!max) return;
      const on = !!(s && s.maximized);
      max.innerHTML = on ? ICON_RESTORE : ICON_MAX;
      max.title = on ? '还原' : '最大化';
      bar.classList.toggle('maximized', on);
    });
  } catch (_) {}
}

async function applyTheme() {
  try {
    const s = await window.api.invoke('data:getSettings');
    const t = (s && s.theme) || 'light';
    document.documentElement.setAttribute('data-theme', t);
  } catch (_) {}
  // 主题变更广播：任一窗口切换后，其余窗口（快速面板 / 悬浮球）跟随
  if (!applyTheme._bound) {
    applyTheme._bound = true;
    try {
      window.api.on('ui:theme', (t) => document.documentElement.setAttribute('data-theme', t === 'dark' ? 'dark' : 'light'));
    } catch (_) {}
  }
}

/** 复制文本：优先 Clipboard API，降级 execCommand（Electron 无焦点窗口也可用）。 */
async function copyText(text) {
  if (!text) return false;
  try { await navigator.clipboard.writeText(text); return true; } catch (_) {}
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.cssText = 'position:fixed;left:-9999px;top:0';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    return ok;
  } catch (_) { return false; }
}

if (typeof window !== 'undefined') window.U = { renderAnswer, escapeHTML, inline, applyTheme, copyText, structCards, chrome, bindChrome };
