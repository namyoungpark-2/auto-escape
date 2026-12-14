// 떠 있는 Chrome for Testing 의 예약 탭 안에서 request.json 의 요청을 보낸다.
// 탭 안에서 fetch 하므로 쿠키·origin·referer·user-agent 는 브라우저가 붙인다 (쿠키를 파일에 두지 않는다).
// 사용: node send.mjs [request.json] [--dry]   (Node 22 이상: 내장 WebSocket 사용)
import { readFileSync } from 'node:fs';
import { randomUUID } from 'node:crypto';

const args = process.argv.slice(2);
const dry = args.includes('--dry');
const file = args.find((a) => !a.startsWith('--')) ?? new URL('./request.json', import.meta.url);
const port = process.env.PORT ?? 9335;
const req = JSON.parse(readFileSync(file, 'utf8'));

// 자리표시자: {{now}} {{now-9}} = 지금 시각(ms, 숫자), {{uuid}} = 매번 새 값, {{uuid:이름}} = 같은 이름끼리 같은 값, {{page}} = page
const now = Date.now();
const named = {};
function fill(v) {
  if (Array.isArray(v)) return v.map(fill);
  if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, fill(x)]));
  if (typeof v !== 'string') return v;
  const t = v.match(/^\{\{now(?:([+-]\d+))?\}\}$/);
  if (t) return now + Number(t[1] ?? 0);
  return v
    .replace(/\{\{uuid(?::(\w+))?\}\}/g, (_, n) => (n ? (named[n] ??= randomUUID()) : randomUUID()))
    .replaceAll('{{page}}', req.page);
}
const body = typeof req.body === 'string' ? fill(req.body) : JSON.stringify(fill(req.body));

if (dry) {
  console.log(`${req.method} ${req.url}\n${JSON.stringify(req.headers)}\n${body}`);
  process.exit(0);
}

// --- CDP 연결 ---
const fail = (msg) => { console.error(`실패: ${msg}`); process.exit(1); };
const tabs = await fetch(`http://127.0.0.1:${port}/json`).then((r) => r.json())
  .catch(() => fail(`브라우저에 연결하지 못했습니다 (포트 ${port}). 먼저 ./start.sh 를 실행하세요.`));
const origin = new URL(req.page).origin;
const tab = tabs.find((t) => t.type === 'page' && t.url.startsWith(origin));
if (!tab) fail(`${origin} 탭이 없습니다. ./start.sh 로 페이지를 여세요.`);

const ws = new WebSocket(tab.webSocketDebuggerUrl);
await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = () => no(new Error('CDP 웹소켓 연결 실패')); });
let seq = 0;
const waiting = new Map();
const listeners = [];
ws.onmessage = ({ data }) => {
  const m = JSON.parse(data);
  if (m.id) { waiting.get(m.id)?.(m); waiting.delete(m.id); } else listeners.forEach((f) => f(m));
};
const cdp = (method, params = {}) => new Promise((ok, no) => {
  const id = ++seq;
  waiting.set(id, (m) => (m.error ? no(new Error(`${method}: ${m.error.message}`)) : ok(m.result)));
  ws.send(JSON.stringify({ id, method, params }));
});

// 로그인 확인: 네이버 로그인 쿠키(NID_SES)가 있어야 한다. 값은 읽지도 찍지도 않는다.
const { cookies } = await cdp('Network.getCookies', { urls: [req.page, req.url] });
if (!cookies.some((c) => c.name === 'NID_SES')) {
  ws.close();
  fail('네이버 로그인이 안 되어 있습니다. 띄운 브라우저에서 로그인한 뒤 다시 실행하세요.');
}

// 응답 상태는 네트워크 이벤트로 본다 (no-cors fetch 는 페이지 쪽에서 상태를 읽을 수 없다).
await cdp('Network.enable');
const result = new Promise((ok) => {
  let id;
  listeners.push((m) => {
    const p = m.params;
    if (m.method === 'Network.requestWillBeSent' && p.request.url === req.url && p.request.method === req.method) id ??= p.requestId;
    else if (m.method === 'Network.responseReceived' && p.requestId === id) ok(`HTTP ${p.response.status}`);
    else if (m.method === 'Network.loadingFailed' && p.requestId === id) ok(`전송 실패: ${p.errorText}`);
  });
  setTimeout(() => ok('응답 없음 (10초 초과)'), 10000);
});

const init = { method: req.method, mode: req.mode ?? 'cors', credentials: 'include', headers: req.headers, body };
const ev = await cdp('Runtime.evaluate', {
  expression: `fetch(${JSON.stringify(req.url)}, ${JSON.stringify(init)}).then(r => r.type + ' ' + r.status, e => 'ERR ' + e.message)`,
  awaitPromise: true,
  returnByValue: true,
});
const status = await result;
ws.close();
console.log(`${req.method} ${req.url} → ${status}  (fetch: ${ev.result.value}, 본문 ${body.length}자)`);
process.exit(status.startsWith('HTTP 2') ? 0 : 1);
