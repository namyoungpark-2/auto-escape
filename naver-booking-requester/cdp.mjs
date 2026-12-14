// 떠 있는 브라우저의 예약 탭에 붙는 작은 CDP 클라이언트 (Node 22 이상).
export async function connect({ port = process.env.PORT ?? 9335, origin = 'https://booking.naver.com', newTab } = {}) {
  const tabs = await fetch(`http://127.0.0.1:${port}/json`).then((r) => r.json()).catch(() => {
    throw new Error(`브라우저에 연결하지 못했습니다 (포트 ${port}). 먼저 ./start.sh 를 실행하세요.`);
  });
  // newTab 을 주면 전용 탭을 새로 연다 (사람이 쓰는 탭을 건드리지 않는다). 아니면 예약 탭 → 아무 네이버 탭 순으로 고른다.
  const tab = newTab
    ? await fetch(`http://127.0.0.1:${port}/json/new?${encodeURIComponent(newTab)}`, { method: 'PUT' }).then((r) => r.json())
    : tabs.find((t) => t.type === 'page' && t.url.startsWith(origin))
      ?? tabs.find((t) => t.type === 'page' && /^https:\/\/[^/]*naver\.com/.test(t.url));
  if (!tab) throw new Error(`${origin} 탭이 없습니다. ./start.sh 로 페이지를 여세요.`);
  const ws = new WebSocket(tab.webSocketDebuggerUrl);
  await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = () => no(new Error('CDP 웹소켓 연결 실패')); });
  let seq = 0;
  const waiting = new Map();
  const listeners = [];
  ws.onmessage = ({ data }) => {
    const m = JSON.parse(data);
    if (m.id) { waiting.get(m.id)?.(m); waiting.delete(m.id); } else listeners.forEach((f) => f(m));
  };
  const send = (method, params = {}) => new Promise((ok, no) => {
    const id = ++seq;
    waiting.set(id, (m) => (m.error ? no(new Error(`${method}: ${m.error.message}`)) : ok(m.result)));
    ws.send(JSON.stringify({ id, method, params }));
  });
  // 탭 안에서 식을 실행하고 값을 돌려받는다 (Promise 는 기다린다).
  const evaluate = async (expression) => {
    const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
    return r.result.value;
  };
  return { tab, send, evaluate, on: (f) => listeners.push(f), close: () => ws.close() };
}
