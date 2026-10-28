'use strict';
/**
 * 本地数据存储层（P1 用 JSON 文件，零 native 依赖；P2 可平滑切换 SQLite）。
 * 数据目录：app.getPath('userData')/data
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const os = require('os');

// ---- API Key 加密（机器绑定，透明加解密）----
function _machineSecret() {
  const seed = (os.hostname() || 'uih') + '|uih-topilot|' + (process.platform || 'win');
  return crypto.createHash('sha256').update(seed).digest(); // 32 bytes -> AES-256
}
function encryptSecret(plain) {
  if (plain == null || plain === '') return plain;
  const iv = crypto.randomBytes(12);
  const cipher = crypto.createCipheriv('aes-256-gcm', _machineSecret(), iv);
  const enc = Buffer.concat([cipher.update(String(plain), 'utf8'), cipher.final()]);
  const tag = cipher.getAuthTag();
  return 'enc::' + Buffer.concat([iv, tag, enc]).toString('base64');
}
function decryptSecret(val) {
  if (typeof val !== 'string' || !val.startsWith('enc::')) return val; // 兼容明文（旧数据）
  try {
    const buf = Buffer.from(val.slice(5), 'base64');
    const iv = buf.slice(0, 12), tag = buf.slice(12, 28), enc = buf.slice(28);
    const decipher = crypto.createDecipheriv('aes-256-gcm', _machineSecret(), iv);
    decipher.setAuthTag(tag);
    return Buffer.concat([decipher.update(enc), decipher.final()]).toString('utf-8');
  } catch (_) { return ''; }
}

// Electron 主进程里 app 不是全局变量，必须显式 require；纯 Node 测试环境用 global.app 兜底。
let _app;
try { _app = require('electron').app; } catch (_) { /* 非 electron 环境 */ }
if (!_app) _app = global.app;
if (!_app) throw new Error('[store] 无法获取 electron app 实例（请通过 Electron 运行或在测试中注入 global.app）');

const DATA_SUB = 'data';
const FILES = {
  sessions: 'sessions.json',
  favorites: 'favorites.json',
  folders: 'favorite_folders.json',
  templates: 'prompt_templates.json',
  providers: 'llm_providers.json',
  models: 'llm_models.json',
  settings: 'settings.json'
};

// 惰性计算数据目录：避免在 app ready 之前调用 app.getPath（部分 Electron 环境下会抛错）。
let _dataDir = null;
function dataDir() {
  if (!_dataDir) _dataDir = path.join(_app.getPath('userData'), DATA_SUB);
  return _dataDir;
}

function ensureDir() {
  const d = dataDir();
  if (!fs.existsSync(d)) fs.mkdirSync(d, { recursive: true });
}
function readFile(key, fallback) {
  try {
    const p = path.join(dataDir(), FILES[key]);
    if (!fs.existsSync(p)) return fallback;
    return JSON.parse(fs.readFileSync(p, 'utf-8'));
  } catch (e) {
    return fallback;
  }
}
function writeFile(key, data) {
  ensureDir();
  const p = path.join(dataDir(), FILES[key]);
  fs.writeFileSync(p, JSON.stringify(data, null, 2), 'utf-8');
}

// 简单 ID
function uid() {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
}

// ---------- 会话 / 轮次 ----------
function getSessions() { return readFile('sessions', []); }
function saveSessions(list) { writeFile('sessions', list); }
function addSession(meta) {
  const s = { id: uid(), created_at: Date.now(), title: '', rounds: [], ...meta };
  const list = getSessions();
  list.unshift(s);
  saveSessions(list);
  return s;
}
function addRound(sessionId, round) {
  const list = getSessions();
  const s = list.find(x => x.id === sessionId);
  if (!s) return null;
  const r = { id: uid(), seq: s.rounds.length + 1, created_at: Date.now(), ...round };
  s.rounds.push(r);
  if (!s.title && round.question) s.title = String(round.question).slice(0, 40);
  saveSessions(list);
  return r;
}
function deleteSession(id) {
  saveSessions(getSessions().filter(x => x.id !== id));
}
function updateSession(id, patch) {
  const list = getSessions();
  const s = list.find(x => x.id === id);
  if (s) { Object.assign(s, patch); saveSessions(list); }
  return s;
}

// ---------- 收藏夹 ----------
function getFolders() {
  let f = readFile('folders', null);
  if (!f) { f = [{ id: 'default', name: '默认收藏夹', sort: 0 }]; writeFile('folders', f); }
  return f;
}
function addFolder(name) { const f = getFolders(); const item = { id: uid(), name, sort: f.length }; f.push(item); writeFile('folders', f); return item; }
function getFavorites() { return readFile('favorites', []); }
function addFavorite(fav) { const list = getFavorites(); const item = { id: uid(), created_at: Date.now(), ...fav }; list.unshift(item); writeFile('favorites', list); return item; }
function deleteFavorite(id) { writeFile('favorites', getFavorites().filter(x => x.id !== id)); }

// ---------- 提示词模板 ----------
function getTemplates() {
  const builtins = require('./templates').builtins();
  let t = readFile('templates', null);
  if (!t) { t = builtins; writeFile('templates', t); return t; }
  // 升级迁移：补齐新增的内置模板（按 id），不影响用户自定义模板与顺序
  const ids = new Set(t.map(x => x.id));
  const missing = builtins.filter(b => !ids.has(b.id));
  if (missing.length) { t = t.concat(missing); writeFile('templates', t); }
  return t;
}
function saveTemplates(list) { writeFile('templates', list); }
function upsertTemplate(tpl) {
  const list = getTemplates();
  const i = tpl.id ? list.findIndex(x => x.id === tpl.id) : -1;
  if (i >= 0) list[i] = { ...list[i], ...tpl };
  else list.push({ isBuiltin: false, icon: '✏️', ...tpl, id: tpl.id || uid() });
  saveTemplates(list); return list;
}
function deleteTemplate(id) { saveTemplates(getTemplates().filter(x => x.id !== id || x.isBuiltin)); }

// ---------- 模型 Provider / Model ----------
function getProviders() {
  const list = readFile('providers', []);
  return list.map(p => ({ ...p, api_key: decryptSecret(p.api_key) }));
}
function saveProviders(list) { writeFile('providers', list); }
function upsertProvider(p) {
  const list = getProviders();
  const safe = { ...p, api_key: encryptSecret(p.api_key) };
  const i = safe.id ? list.findIndex(x => x.id === safe.id) : -1;
  if (i >= 0) list[i] = { ...list[i], ...safe };
  // 注意：带 id 但不存在时也必须插入（早期实现会静默丢弃）
  else list.push({ enabled: true, protocol: 'openai', ...safe, id: safe.id || uid() });
  saveProviders(list); return list;
}
function deleteProvider(id) { saveProviders(getProviders().filter(x => x.id !== id)); }
function getModels() { return readFile('models', []); }
function saveModels(list) { writeFile('models', list); }

// ---------- 设置 ----------
function getSettings() { return readFile('settings', {}); }
function saveSettings(patch) { const s = { ...getSettings(), ...patch }; writeFile('settings', s); return s; }

module.exports = {
  uid, getSessions, saveSessions, addSession, addRound, deleteSession, updateSession,
  getFolders, addFolder, getFavorites, addFavorite, deleteFavorite,
  getTemplates, upsertTemplate, deleteTemplate,
  getProviders, upsertProvider, deleteProvider, getModels, saveModels,
  getSettings, saveSettings
};
