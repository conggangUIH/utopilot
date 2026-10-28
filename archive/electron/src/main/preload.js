'use strict';
/**
 * 预加载：在 contextIsolation 下，向渲染进程暴露最小安全 API。
 */
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('api', {
  // 通用调用
  invoke: (channel, ...args) => ipcRenderer.invoke(channel, ...args),
  // 事件监听（主进程 -> 渲染）
  on: (channel, cb) => {
    const fn = (e, ...args) => cb(...args);
    ipcRenderer.on(channel, fn);
    return () => ipcRenderer.removeListener(channel, fn);
  }
});
