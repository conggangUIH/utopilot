const http = require('http');
const parts = [
  '## 结论\n', 'DSA 为有创血管造影，CTA 为无创 CT 血管成像。\n\n',
  '| 维度 | DSA | CTA |\n|---|---|---|\n| 创伤 | 有创 | 无创 |\n| 分辨率 | 0.2mm | 0.5mm |\n| 适用 | 介入治疗 | 初筛 |\n\n',
  '⚠️ 注意：具体选择需结合肾功能与临床指征。\n'
];
http.createServer((req, res) => {
  if (req.url.endsWith('/models')) {
    res.setHeader('Content-Type', 'application/json');
    return res.end(JSON.stringify({ data: [{ id: 'mock-chat', context_length: 32768 }, { id: 'bge-embed' }] }));
  }
  res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' });
  let i = 0;
  const t = setInterval(() => {
    if (i >= parts.length) { clearInterval(t); res.write('data: [DONE]\n\n'); return res.end(); }
    res.write('data: ' + JSON.stringify({ choices: [{ delta: { content: parts[i++] } }] }) + '\n\n');
  }, 260);
  res.on('close', () => clearInterval(t));
}).listen(8899, () => console.log('mock ready'));
