// 탭을 새로고침(또는 지정 URL 로 이동)하면서 booking.naver.com 으로 가는 API 요청·응답을 찍는다.
// 사용: node sniff.mjs [url] [--secs=8] [--full]
import { connect } from './cdp.mjs';

const args = process.argv.slice(2);
const url = args.find((a) => !a.startsWith('--'));
const secs = Number(args.find((a) => a.startsWith('--secs='))?.slice(7) ?? 8);
const full = args.includes('--full');
const c = await connect();
await c.send('Network.enable');
const reqs = new Map();
c.on(async (m) => {
  const p = m.params;
  if (m.method === 'Network.requestWillBeSent' && /booking\.naver\.com\/(graphql|api)|\/graphql/.test(p.request.url)) {
    reqs.set(p.requestId, { url: p.request.url, method: p.request.method, body: p.request.postData, headers: p.request.headers });
  } else if (m.method === 'Network.loadingFinished' && reqs.has(p.requestId)) {
    const r = reqs.get(p.requestId);
    const b = await c.send('Network.getResponseBody', { requestId: p.requestId }).catch(() => ({ body: '' }));
    const cut = (s) => (full ? s : (s ?? '').slice(0, 1500));
    console.log(`\n=== ${r.method} ${r.url}`);
    console.log('헤더:', JSON.stringify(Object.fromEntries(Object.entries(r.headers).filter(([k]) => !/^(user-agent|sec-|accept|referer|origin)/i.test(k)))));
    if (r.body) console.log('요청:', cut(r.body));
    console.log('응답:', cut(b.body));
  }
});
if (url) await c.send('Page.navigate', { url }); else await c.send('Page.reload');
setTimeout(() => { c.close(); process.exit(0); }, secs * 1000);
