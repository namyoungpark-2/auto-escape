// 브라우저의 모든 네이버 탭(나중에 열리는 탭·결제 창 포함)에 붙어 API 요청과 응답을 파일에 남긴다.
// 예약 확정 요청의 형식을 알아내기 위한 기록기. Ctrl+C 또는 --mins 분 뒤 끝난다.
// 쿠키는 남기지 않는다. 다만 요청 본문(이름·전화번호 등 신청서 내용)은 그대로 남으니 파일을 밖에 내보내지 말 것.
// 사용: node record.mjs [--out=capture.log] [--mins=30]
import { appendFileSync } from 'node:fs';

const arg = (k, d) => process.argv.find((a) => a.startsWith(`--${k}=`))?.slice(k.length + 3) ?? d;
const port = process.env.PORT ?? 9335;
const out = arg('out', `capture-${new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 16).replace(/[:T]/g, '')}.log`);
const mins = Number(arg('mins', 30));
const stamp = () => new Date(Date.now() + 9 * 3600e3).toISOString().slice(11, 23);
const write = (s) => appendFileSync(out, s + '\n');
const attached = new Set();
let count = 0;

function attach(t) {
  attached.add(t.id);
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  let seq = 0;
  const waiting = new Map();
  const reqs = new Map();
  const send = (method, params = {}) => new Promise((ok) => { const id = ++seq; waiting.set(id, ok); ws.send(JSON.stringify({ id, method, params })); });
  ws.onopen = () => { send('Network.enable', { maxPostDataSize: 1 << 20 }); write(`[${stamp()}] 탭 연결: ${t.url.slice(0, 160)}`); };
  ws.onclose = () => attached.delete(t.id);
  ws.onerror = () => attached.delete(t.id);
  ws.onmessage = async ({ data }) => {
    const m = JSON.parse(data);
    if (m.id) { waiting.get(m.id)?.(m.result ?? {}); waiting.delete(m.id); return; }
    const p = m.params;
    if (m.method === 'Network.requestWillBeSent') {
      const r = p.request;
      if (p.type === 'Document') { write(`[${stamp()}] 화면 이동: ${r.method} ${r.url}${r.postData ? `\n  본문: ${r.postData}` : ''}`); return; }
      if (!['XHR', 'Fetch'].includes(p.type)) return;
      if (/nlog\.naver\.com|sentry\.|\/envelope\/|wcs\.naver|lcs\.naver|veta\.naver|siape\./.test(r.url)) return; // 통계·오류 수집은 뺀다
      const { cookie, Cookie, ...headers } = r.headers; // eslint-disable-line no-unused-vars
      reqs.set(p.requestId, { t: stamp(), method: r.method, url: r.url, headers, body: r.postData });
    } else if (m.method === 'Network.responseReceived' && reqs.has(p.requestId)) {
      reqs.get(p.requestId).status = p.response.status;
    } else if ((m.method === 'Network.loadingFinished' || m.method === 'Network.loadingFailed') && reqs.has(p.requestId)) {
      const r = reqs.get(p.requestId);
      reqs.delete(p.requestId);
      const res = m.method === 'Network.loadingFinished' ? (await send('Network.getResponseBody', { requestId: p.requestId })).body ?? '' : `실패: ${p.errorText}`;
      count++;
      write(`\n===== [${r.t}] ${r.method} ${r.url} → ${r.status ?? '-'}\n헤더: ${JSON.stringify(r.headers)}\n요청: ${r.body ?? ''}\n응답: ${res.slice(0, 20000)}`);
      if (r.method !== 'GET' && !/opName=(hourlySchedule|schedule)\b/.test(r.url)) console.log(`[${r.t}] ${r.method} ${r.url.slice(0, 110)} → ${r.status ?? '-'}`);
    }
  };
}

async function scan() {
  const tabs = await fetch(`http://127.0.0.1:${port}/json`).then((r) => r.json()).catch(() => []);
  for (const t of tabs) if (t.type === 'page' && !attached.has(t.id) && /naver\.com|about:blank/.test(t.url)) attach(t);
}
console.log(`기록 시작 → ${out} (${mins}분 뒤 자동 종료)`);
await scan();
setInterval(scan, 500);
setTimeout(() => { console.log(`기록 끝: 요청 ${count}건 → ${out}`); process.exit(0); }, mins * 60000);
