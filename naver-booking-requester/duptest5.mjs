// 락이 계정 단위인지 본다(여러 계정): node duptest5.mjs 9335,9336,9337 — 각 브라우저에서 미오픈 상품에 확정 요청 1건씩.
import { appendFileSync } from 'node:fs';
import { connect } from './cdp.mjs';
import { loadState } from './state.mjs';
import { buildInput, hourly, account, supply, submit } from './submit-lib.mjs';
const biz = '1498729', item = '7531350', date = '2026-12-20';
const ports = (process.argv[2] ?? '9335,9336,9337').split(',').map(Number);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (s) => { console.log(s); appendFileSync(new URL('./duptest.log', import.meta.url), s + '\n'); };
const code = (r) => r.json?.errors?.map((e) => e.extensions?.code ?? e.message).join('/') ?? `HTTP ${r.status}`;
const mk = async (port) => { const c = await connect({ port, newTab: 'about:blank' }); const st = await loadState(c, biz, item);
  if (st.bizItem.bookableSettingJson?.isOpened !== false) { log('중단: 열려 있음'); process.exit(1); }
  const sup = await supply(c, biz, item);
  const input = buildInput({ business: st.business, bizItem: st.bizItem, slot: (await hourly(c, biz, item, date))[0], account: await account(c), supply: sup, ua: st.ua, href: '', formAnswers: { 참여인원: '3인' } });
  return { c, input, port, phone: sup.contact.requesterPhoneNumberItem.unmaskedSha512Hex }; };
const xs = []; for (const p of ports) xs.push(await mk(p));
log(`I) 계정 ${ports.join('/')} (${new Date().toLocaleTimeString('ko-KR')}) 연락처 같음 여부: ${xs.map((x) => xs.findIndex((y) => y.phone === x.phone)).join(',')}`);
for (const gap of [0, 300]) {
  const t = Date.now(); const ps = [];
  for (const x of xs) { ps.push(submit(x.c, x.input).then((r) => `${x.port} +${Date.now() - t}ms ${code(r)}`)); await sleep(gap); }
  log(`  간격 ${gap}ms: ` + (await Promise.all(ps)).join(' | '));
  await sleep(4500);
}
for (const x of xs) { await x.c.send('Page.close').catch(() => {}); x.c.close(); }
process.exit(0);
