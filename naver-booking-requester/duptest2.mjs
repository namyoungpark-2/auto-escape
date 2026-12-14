// 락 유지 시간 측정: 한 번 심사(BizItem is not opened.)받은 뒤 d ms 후에 딱 1건만 더 보내 본다. 회차마다 5초 쉰다.
import { appendFileSync } from 'node:fs';
import { connect } from './cdp.mjs';
import { loadState } from './state.mjs';
import { buildInput, hourly, account, supply, submit } from './submit-lib.mjs';
const biz = '1498729', item = '7531350', date = '2026-12-20';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (s) => { console.log(s); appendFileSync(new URL('./duptest.log', import.meta.url), s + '\n'); };
const c = await connect({ newTab: 'about:blank' });
const st = await loadState(c, biz, item);
if (st.bizItem.bookableSettingJson?.isOpened !== false) { log('중단: 열려 있음'); process.exit(1); }
const acc = await account(c), sup = await supply(c, biz, item);
const slot = (await hourly(c, biz, item, date))?.[0];
const input = buildInput({ business: st.business, bizItem: st.bizItem, slot, account: acc, supply: sup, ua: st.ua, href: '', formAnswers: { 참여인원: '3인' } });
const one = async () => { const a = Date.now(); const r = await submit(c, input); return { sent: a, got: Date.now(), code: r.json?.errors?.map((e) => e.extensions?.code ?? e.message).join('/') ?? `HTTP ${r.status} ${JSON.stringify(r.json).slice(0, 100)}` }; };
log('F) 락 유지 시간 (첫 요청 발송 시점 기준 d ms 뒤 1건)');
for (const d of [1500, 2000, 2500, 3000, 3500]) {
  const a = await one();
  await sleep(Math.max(0, a.sent + d - Date.now()));
  const b = await one();
  log(`  d=${d}ms: 첫 요청 ${a.code} (${a.got - a.sent}ms) → ${b.sent - a.sent}ms 뒤 발송분: ${b.code}`);
  await sleep(5000);
}
await c.send('Page.close').catch(() => {}); c.close(); process.exit(0);
