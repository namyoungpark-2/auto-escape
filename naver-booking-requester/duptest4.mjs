// 락이 계정 단위인지 본다: 두 브라우저(9335=계정1, 9336=계정2)에서 미오픈 상품에 거의 동시에 확정 요청 1건씩.
import { appendFileSync } from 'node:fs';
import { connect } from './cdp.mjs';
import { loadState } from './state.mjs';
import { buildInput, hourly, account, supply, submit } from './submit-lib.mjs';
const biz = '1498729', item = '7531350', date = '2026-12-20';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (s) => { console.log(s); appendFileSync(new URL('./duptest.log', import.meta.url), s + '\n'); };
const code = (r) => r.json?.errors?.map((e) => e.extensions?.code ?? e.message).join('/') ?? `HTTP ${r.status}`;
const mk = async (port) => { const c = await connect({ port, newTab: 'about:blank' }); const st = await loadState(c, biz, item);
  if (st.bizItem.bookableSettingJson?.isOpened !== false) { log('중단: 열려 있음'); process.exit(1); }
  const input = buildInput({ business: st.business, bizItem: st.bizItem, slot: (await hourly(c, biz, item, date))[0], account: await account(c), supply: await supply(c, biz, item), ua: st.ua, href: '', formAnswers: { 참여인원: '3인' } });
  return { c, input }; };
const a = await mk(9335), b = await mk(9336);
log(`H) 두 계정 동시 (${new Date().toLocaleTimeString('ko-KR')})`);
for (const gap of [0, 300]) {
  const t = Date.now();
  const pa = submit(a.c, a.input).then((r) => `계정1 +${Date.now() - t}ms ${code(r)}`);
  await sleep(gap);
  const pb = submit(b.c, b.input).then((r) => `계정2(${gap}ms 뒤 발송) +${Date.now() - t}ms ${code(r)}`);
  log('  ' + (await Promise.all([pa, pb])).join(' | '));
  await sleep(4500);
}
for (const x of [a, b]) { await x.c.send('Page.close').catch(() => {}); x.c.close(); }
process.exit(0);
