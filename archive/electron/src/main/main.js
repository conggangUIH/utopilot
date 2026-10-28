'use strict';
const { app, BrowserWindow, Tray, Menu, globalShortcut, clipboard, ipcMain, nativeImage, nativeTheme } = require('electron');
const path = require('path');
const fs = require('fs');
const zlib = require('zlib');
const { execFile } = require('child_process');
const store = require('./store');
const llm = require('./llm');
const seed = require('./seed');

let mainWin = null;
let floatWin = null;
let quickWin = null;
let tray = null;

const RENDER = path.join(__dirname, '..', 'renderer');

// ---------------- 资源：运行时生成纯色品牌 PNG（零依赖） ----------------
function crc32(buf) {
  let c, table = crc32.t || (crc32.t = (() => {
    const t = []; for (let n = 0; n < 256; n++) { c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; }
    return t;
  })());
  let crc = 0xFFFFFFFF;
  for (let i = 0; i < buf.length; i++) crc = (crc >>> 8) ^ table[(crc ^ buf[i]) & 0xFF];
  return (crc ^ 0xFFFFFFFF) >>> 0;
}
function makePNG(size, rgb) {
  const raw = Buffer.alloc((size * 4 + 1) * size);
  for (let y = 0; y < size; y++) {
    raw[y * (size * 4 + 1)] = 0;
    for (let x = 0; x < size; x++) {
      const o = y * (size * 4 + 1) + 1 + x * 4;
      raw[o] = rgb[0]; raw[o + 1] = rgb[1]; raw[o + 2] = rgb[2]; raw[o + 3] = 255;
    }
  }
  const idat = zlib.deflateSync(raw);
  const chunk = (type, data) => {
    const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
    const t = Buffer.from(type, 'ascii');
    const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(Buffer.concat([t, data])) >>> 0);
    return Buffer.concat([len, t, data, crc]);
  };
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(size, 0); ihdr.writeUInt32BE(size, 4); ihdr[8] = 8; ihdr[9] = 6;
  const sig = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  return Buffer.concat([sig, chunk('IHDR', ihdr), chunk('IDAT', idat), chunk('IEND', Buffer.alloc(0))]);
}
function ensureIcon() {
  const dir = path.join(app.getPath('userData'), 'data');
  if (!fs.existsSync(dir)) fs.mkdirSync(dir, { recursive: true });
  const p = path.join(dir, 'icon.png');
  if (!fs.existsSync(p)) fs.writeFileSync(p, makePNG(64, [79, 107, 255]));
  return p;
}

// ---------------- 窗口 ----------------
// 全部窗口均无边框（frame:false），由渲染层自绘标题栏提供 拖动 / 最小化 / 最大化 / 关闭。
const CHROME_WEBPREFS = () => ({
  preload: path.join(__dirname, 'preload.js'),
  contextIsolation: true,
  nodeIntegration: false
});
const BG = '#F5F7FB';

function bindWindowState(win) {
  const notify = () => {
    if (!win || win.isDestroyed()) return;
    try { win.webContents.send('win:state', { maximized: win.isMaximized(), fullScreen: win.isFullScreen() }); } catch (_) {}
  };
  win.on('maximize', notify);
  win.on('unmaximize', notify);
  win.on('enter-full-screen', notify);
  win.on('leave-full-screen', notify);
}

function createMainWindow() {
  if (mainWin && !mainWin.isDestroyed()) {
    if (mainWin.isMinimized()) mainWin.restore();
    mainWin.show(); mainWin.focus(); return mainWin;
  }
  mainWin = new BrowserWindow({
    width: 1120, height: 740, minWidth: 940, minHeight: 620,
    frame: false, show: false, backgroundColor: BG, icon: ensureIcon(),
    webPreferences: CHROME_WEBPREFS()
  });
  mainWin.loadFile(path.join(RENDER, 'main', 'index.html'));
  mainWin.once('ready-to-show', () => mainWin.show());
  bindWindowState(mainWin);
  mainWin.on('closed', () => { mainWin = null; });
  return mainWin;
}

// 单次会话窗：一个窗口对应一次会话；同一会话再次打开时复用并聚焦
let convWins = new Set();
function createConvWindow(opt = {}) {
  const { sessionId = '', question = '', templateId = '' } = opt;
  if (sessionId) {
    for (const w of convWins) {
      if (!w.isDestroyed() && w.__sid === sessionId) {
        if (w.isMinimized()) w.restore();
        w.show(); w.focus(); return w;
      }
    }
  }
  const win = new BrowserWindow({
    width: 900, height: 780, minWidth: 640, minHeight: 460,
    frame: false, show: false, backgroundColor: BG, icon: ensureIcon(),
    webPreferences: CHROME_WEBPREFS()
  });
  win.__sid = sessionId || '';
  win.loadFile(path.join(RENDER, 'conv', 'conv.html'), {
    query: { sid: sessionId || '', q: question || '', tpl: templateId || '' }
  });
  convWins.add(win);
  win.once('ready-to-show', () => win.show());
  bindWindowState(win);
  win.on('closed', () => { convWins.delete(win); });
  return win;
}

function createFloatingBall() {
  if (floatWin && !floatWin.isDestroyed()) return;
  floatWin = new BrowserWindow({
    width: 56, height: 56, frame: false, transparent: true,
    alwaysOnTop: true, skipTaskbar: true, resizable: false, hasShadow: false,
    webPreferences: CHROME_WEBPREFS()
  });
  floatWin.setAlwaysOnTop(true, 'screen-saver');
  floatWin.loadFile(path.join(RENDER, 'float', 'float.html'));
  floatWin.on('closed', () => { floatWin = null; });
}

// 快速搜索条：只有一条大搜索栏，回车调用 AI（结果在单次会话窗中展示），Esc 关闭
function toggleQuickPanel(prefill, source) {
  if (quickWin && !quickWin.isDestroyed()) { quickWin.close(); quickWin = null; return; }
  const { screen } = require('electron');
  const { width } = screen.getPrimaryDisplay().workAreaSize;
  const w = 720, h = 148;
  quickWin = new BrowserWindow({
    width: w, height: h, frame: false, resizable: false, movable: true,
    alwaysOnTop: true, minimizable: true, maximizable: false, fullscreenable: false,
    skipTaskbar: true, show: false, backgroundColor: BG, hasShadow: true,
    webPreferences: CHROME_WEBPREFS()
  });
  quickWin.loadFile(path.join(RENDER, 'quick', 'quick.html'));
  quickWin.once('ready-to-show', () => {
    const x = Math.round((width - w) / 2);
    quickWin.setPosition(x, 90);
    quickWin.show();
    quickWin.focus();
    if (prefill) quickWin.webContents.send('quick:prefill', { text: prefill, source });
  });
  quickWin.on('closed', () => { quickWin = null; });
}

function closeQuickPanel() {
  if (quickWin && !quickWin.isDestroyed()) { quickWin.close(); quickWin = null; }
}

// ---------------- 划词捕获（UIA 优先，剪贴板兜底） ----------------
function captureSelection() {
  return new Promise((resolve) => {
    const ps = [
      '$ErrorActionPreference="SilentlyContinue"',
      'Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes -ErrorAction SilentlyContinue',
      '$text=""',
      'try{',
      '  $fe=[System.Windows.Automation.AutomationElement]::FocusedElement',
      '  if($fe){$p=$null; if($fe.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern,[ref]$p)){$s=$p.GetSelection(); if($s -and $s.Count -gt 0){$text=$s[0].GetText(-1)}}}',
      '}catch{}',
      'if([string]::IsNullOrWhiteSpace($text)){',
      '  $prev=Get-Clipboard -Raw',
      '  $ws=New-Object -ComObject WScript.Shell; $ws.SendKeys("^c"); Start-Sleep -Milliseconds 220',
      '  $text=Get-Clipboard -Raw',
      '  if($text -eq $prev){$text=""}',
      '  if($prev){Set-Clipboard -Value $prev}',
      '}',
      '[Console]::OutputEncoding=[System.Text.Encoding]::UTF8',
      'Write-Output ($text -replace "\\r?\\n+$","")'
    ].join(';');
    execFile('powershell', ['-NoProfile', '-Command', ps], { windowsHide: true, encoding: 'buffer' }, (err, stdout) => {
      let sel = '';
      if (stdout) { try { sel = stdout.toString('utf8').trim(); } catch (_) {} }
      resolve(sel);
    });
  });
}

// ---------------- 托盘 ----------------
function createTray() {
  if (tray && !tray.isDestroyed()) return;
  tray = new Tray(ensureIcon());
  tray.setToolTip('uTopilot 桌面 AI 助手');
  const menu = Menu.buildFromTemplate([
    { label: '🔍 快速搜索', accelerator: undefined, click: () => toggleQuickPanel() },
    { label: '🗂 主界面', click: () => createMainWindow() },
    { type: 'separator' },
    { label: '⏻ 退出', click: () => app.quit() }
  ]);
  tray.setContextMenu(menu);
  tray.on('click', () => toggleQuickPanel());
  tray.on('double-click', () => createMainWindow());
}

// ---------------- 全局热键（可配置） ----------------
const DEFAULT_HOTKEYS = { quick: 'Alt+Space', selection: 'Alt+Q', main: 'Alt+Shift+U' };
function getHotkeys() {
  const s = store.getSettings();
  return Object.assign({}, DEFAULT_HOTKEYS, (s && s.hotkeys) || {});
}
function registerHotkeys() {
  try { globalShortcut.unregisterAll(); } catch (_) {}
  const hk = getHotkeys();
  const defs = [
    { acc: hk.quick, fn: () => toggleQuickPanel() },
    { acc: hk.selection, fn: async () => { const t = await captureSelection(); toggleQuickPanel(t, 'selection'); } },
    { acc: hk.main, fn: () => createMainWindow() }
  ];
  for (const d of defs) {
    if (!d.acc) continue;
    try { if (!globalShortcut.register(d.acc, d.fn)) console.warn('热键注册失败:', d.acc); }
    catch (e) { console.warn('热键异常:', d.acc, e.message); }
  }
}

// ---------------- 开机自启 / 主题 ----------------
function applyAutoStart() {
  const s = store.getSettings();
  try { app.setLoginItemSettings({ openAtLogin: !!(s && s.autoStart), path: app.getPath('exe') }); } catch (_) {}
}
function applyTheme() {
  const s = store.getSettings();
  const t = (s && s.theme) || 'light';
  try { nativeTheme.themeSource = (t === 'dark' ? 'dark' : 'light'); } catch (_) {}
}

// ---------------- IPC：数据 ----------------
function resolveModel(modelId) {
  const models = store.getModels();
  const m = models.find(x => x.id === modelId) || models.find(x => x.is_default);
  if (!m) return null;
  const provider = store.getProviders().find(p => p.id === m.provider_id);
  return provider ? { provider, modelName: m.model_name } : null;
}

function registerIPC() {
  // 通用数据读写
  const map = {
    'data:getSessions': () => store.getSessions(),
    'data:deleteSession': (e, id) => store.deleteSession(id),
    'data:updateSession': (e, { id, patch }) => store.updateSession(id, patch),
    'data:getFolders': () => store.getFolders(),
    'data:addFolder': (e, name) => store.addFolder(name),
    'data:getFavorites': () => store.getFavorites(),
    'data:addFavorite': (e, f) => store.addFavorite(f),
    'data:deleteFavorite': (e, id) => store.deleteFavorite(id),
    'data:getTemplates': () => store.getTemplates(),
    'data:upsertTemplate': (e, t) => store.upsertTemplate(t),
    'data:deleteTemplate': (e, id) => store.deleteTemplate(id),
    'data:getProviders': () => store.getProviders(),
    'data:upsertProvider': (e, p) => store.upsertProvider(p),
    'data:deleteProvider': (e, id) => store.deleteProvider(id),
    'data:getModels': () => store.getModels(),
    'data:getSettings': () => store.getSettings(),
    'data:saveSettings': (e, s) => store.saveSettings(s)
  };
  for (const [ch, fn] of Object.entries(map)) ipcMain.handle(ch, fn);

  // 模型探测（一次性拉取 + 批量推导能力，避免逐模型重复请求）
  ipcMain.handle('llm:listModels', async (e, provider) => llm.listModels(provider));
  ipcMain.handle('llm:probe', async (e, { provider, modelName }) => llm.probeCapabilities(provider, modelName));
  ipcMain.handle('llm:probeAll', async (e, provider) => llm.probeAll(provider));
  ipcMain.handle('llm:test', async (e, provider) => llm.testConnection(provider));
  ipcMain.handle('llm:saveModels', (e, list) => store.saveModels(list));

  // 流式对话（支持中途停止 / 部分结果落盘）；按窗口隔离，避免多窗口互相干扰
  const activeChats = new Map(); // senderId -> AbortController
  ipcMain.handle('llm:chat', async (event, args) => {
    const { question, templateId, modelId, source = 'quick', sessionId, history, context } = args;
    const resolved = resolveModel(modelId);
    if (!resolved) {
      event.sender.send('llm:chunk', { type: 'error', error: '未配置可用模型，请到「模型管理」添加并设为默认。', noModel: true });
      return;
    }
    const templates = store.getTemplates();
    const template = templates.find(t => t.id === templateId) || templates[0];
    const created = !sessionId;
    let sid = sessionId;
    if (created) {
      const s = store.addSession({ source, template_id: template ? template.id : null, model_id: modelId });
      sid = s.id;
      event.sender.send('llm:chunk', { type: 'session', sessionId: sid });
    }
    const key = event.sender.id;
    const controller = new AbortController();
    activeChats.set(key, controller);
    let full = '';
    const send = (payload) => { try { event.sender.send('llm:chunk', { sessionId: sid, ...payload }); } catch (_) {} };
    try {
      for await (const c of llm.chatStream(resolved.provider, resolved.modelName, template, question, history, context, controller.signal)) {
        if (c.error) {
          if (created && !full) store.deleteSession(sid);
          activeChats.delete(key); send({ type: 'error', error: c.error, dropped: created && !full }); return;
        }
        if (c.delta) { full += c.delta; send({ type: 'delta', delta: c.delta }); }
        if (c.done) {
          const text = c.text || full;
          store.addRound(sid, { question, answer_md: text, answer_json: null });
          activeChats.delete(key); send({ type: 'done', text }); return;
        }
      }
    } catch (err) {
      const aborted = controller.signal.aborted || err.name === 'AbortError';
      if (full.trim()) store.addRound(sid, { question, answer_md: full, answer_json: null });
      else if (created) store.deleteSession(sid);
      activeChats.delete(key);
      send(aborted
        ? { type: 'aborted', text: full, kept: !!full.trim() }
        : { type: 'error', error: err.message, dropped: created && !full.trim() });
    }
  });
  ipcMain.handle('llm:abort', (event) => {
    const c = activeChats.get(event.sender.id);
    if (!c) return false;
    try { c.abort(); } catch (_) {}
    return true;
  });

  // UI 控制
  ipcMain.handle('ui:openMain', () => createMainWindow());
  ipcMain.handle('ui:openQuick', (e, payload) => toggleQuickPanel(payload && payload.text, payload && payload.source));
  ipcMain.handle('ui:closeQuick', () => closeQuickPanel());
  ipcMain.handle('ui:openConv', (e, opt) => {
    const w = createConvWindow(opt || {});
    return w ? w.id : null;
  });
  ipcMain.handle('ui:openSession', (e, sessionId) => {
    const w = createConvWindow({ sessionId });
    return w ? w.id : null;
  });
  // 会话创建后回填窗口归属，便于「再点同一条记录」时复用窗口
  ipcMain.handle('conv:bindSession', (e, sid) => {
    const w = BrowserWindow.fromWebContents(e.sender);
    if (w && sid) w.__sid = sid;
    return true;
  });
  ipcMain.handle('ui:captureSelection', async () => { const t = await captureSelection(); toggleQuickPanel(t, 'selection'); });
  // 主题：落盘 + 通知全部窗口，避免只切换当前窗口
  ipcMain.handle('ui:setTheme', (e, theme) => {
    const t = theme === 'dark' ? 'dark' : 'light';
    store.saveSettings({ theme: t });
    applyTheme();
    for (const w of BrowserWindow.getAllWindows()) {
      try { w.webContents.send('ui:theme', t); } catch (_) {}
    }
    return t;
  });

  // 悬浮球：原生右键菜单（不受 56px 窗口尺寸限制）+ 自定义拖拽
  ipcMain.handle('ui:ballMenu', () => {
    const menu = Menu.buildFromTemplate([
      { label: '🔍 快速搜索', click: () => toggleQuickPanel() },
      { label: '🗂 主界面', click: () => createMainWindow() },
      { type: 'separator' },
      { label: '⏻ 退出 uTopilot', click: () => app.quit() }
    ]);
    menu.popup({ window: floatWin && !floatWin.isDestroyed() ? floatWin : undefined });
  });
  ipcMain.handle('ball:getPos', () => (floatWin && !floatWin.isDestroyed() ? floatWin.getPosition() : [0, 0]));
  ipcMain.handle('ball:setPos', (e, p) => {
    if (floatWin && !floatWin.isDestroyed() && p) floatWin.setPosition(Math.round(p.x), Math.round(p.y));
  });

  // 无边框窗口通用控制：作用于发起调用的窗口本身
  const winOf = (event) => BrowserWindow.fromWebContents(event.sender);
  ipcMain.handle('win:minimize', (event) => { const w = winOf(event); if (w) w.minimize(); return true; });
  ipcMain.handle('win:toggleMax', (event) => {
    const w = winOf(event);
    if (!w) return false;
    if (w.isMaximized()) w.unmaximize(); else w.maximize();
    return w.isMaximized();
  });
  ipcMain.handle('win:close', (event) => { const w = winOf(event); if (w) w.close(); return true; });
  ipcMain.handle('win:isMaximized', (event) => { const w = winOf(event); return !!(w && w.isMaximized()); });

  // 应用控制
  ipcMain.handle('app:quit', () => app.quit());
  ipcMain.handle('app:setAutoStart', (e, v) => {
    store.saveSettings({ autoStart: !!v });
    applyAutoStart();
  });
  ipcMain.handle('app:setHotkeys', (e, hk) => {
    store.saveSettings({ hotkeys: hk });
    registerHotkeys();
  });
}

// ---------------- 出厂默认供应商 ----------------
async function seedDefaultProvider() {
  if (store.getProviders().length > 0) return;
  const def = seed.DEFAULT_PROVIDER;
  store.upsertProvider(def);
  const p = store.getProviders().find(x => x.name === def.name);
  if (!p) return;
  try {
    const models = await llm.listModels(p);
    // 过滤掉嵌入/重排/图像/语音等非对话模型，优先选对话模型作为默认
    const NON_CHAT = /bge|embed|rerank|jina|image|tts|whisper|clip|speech/i;
    const chatModels = models.filter(m => !NON_CHAT.test(m.model_name));
    const pick = (chatModels.length ? chatModels : models).slice(0, 40);
    const enriched = pick.map((m, i) => ({
      id: p.id + ':' + m.model_name, provider_id: p.id, model_name: m.model_name,
      context_window: m.context_length || null, vision: /vision|vl|image/i.test(m.model_name),
      streaming: true, function_call: false, is_default: i === 0, probed_at: Date.now()
    }));
    if (enriched.length) store.saveModels(enriched);
  } catch (e) {
    console.warn('首次模型探测失败（可稍后在「模型管理」手动探测）：', e.message);
  }
}

// ---------------- 生命周期 ----------------
app.whenReady().then(async () => {
  ensureIcon();
  registerIPC(); // 注册全部 IPC 处理器（数据 / LLM / 窗口控制）
  store.getTemplates(); // 初始化默认模板
  await seedDefaultProvider();
  applyAutoStart();
  applyTheme();
  createMainWindow();
  createFloatingBall();
  createTray();
  registerHotkeys();

  app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createMainWindow(); });
});

app.on('will-quit', () => globalShortcut.unregisterAll());
app.on('window-all-closed', (e) => { e.preventDefault(); /* 后台常驻 */ });
