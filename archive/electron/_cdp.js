'use strict';
// CDP 测试辅助：连接指定 url 片段的目标页面并执行表达式 / 截图
const http = require('http');
const fs = require('fs');
const path = require('path');

function listTargets() {
  return new Promise((resolve, reject) => {
    http.get('http://127.0.0.1:9222/json/list', res => {
      let b = '';
      res.on('data', d => b += d);
      res.on('end', () => { try { resolve(JSON.parse(b)); } catch (e) { reject(e); } });
    }).on('error', reject);
  });
}

async function connect(match, tries = 30) {
  for (let i = 0; i < tries; i++) {
    let list = [];
    try { list = await listTargets(); } catch (_) {}
    const t = list.find(x => x.type === 'page' && x.url.includes(match));
    if (t) return open(t.webSocketDebuggerUrl);
    await new Promise(r => setTimeout(r, 400));
  }
  throw new Error('未找到目标页面: ' + match);
}

function open(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    const api = { ws, events: [], send };
    let id = 0;
    const pending = new Map();
    ws.addEventListener('message', ev => {
      const msg = JSON.parse(typeof ev.data === 'string' ? ev.data : ev.data.toString());
      if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); }
      else if (msg.method) api.events.push(msg);
    });
    ws.addEventListener('open', () => resolve(api));
    ws.addEventListener('error', e => reject(new Error('ws error')));
    function send(method, params) {
      return new Promise((res, rej) => {
        const mid = ++id;
        pending.set(mid, m => m.error ? rej(new Error(m.error.message)) : res(m.result));
        ws.send(JSON.stringify({ id: mid, method, params: params || {} }));
        setTimeout(() => { if (pending.has(mid)) { pending.delete(mid); rej(new Error('timeout ' + method)); } }, 15000);
      });
    }
  });
}

async function evalJS(cdp, expr) {
  const r = await cdp.send('Runtime.evaluate', {
    expression: expr, awaitPromise: true, returnByValue: true
  });
  if (r.exceptionDetails) throw new Error((r.exceptionDetails.exception || {}).description || 'eval error');
  return r.result.value;
}

async function shot(cdp, file) {
  const r = await cdp.send('Page.captureScreenshot', { format: 'png' });
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, Buffer.from(r.data, 'base64'));
  return file;
}

module.exports = { connect, evalJS, shot, listTargets };
