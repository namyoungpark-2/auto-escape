// 조회(hourlySchedule)가 날아가는 중에 확정 요청을 보내면 락에 걸리는지 본다. 대상은 미오픈 상품(예약 불가).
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
const input = buildInput({ business: st.business, bizItem: st.bizItem, slot: (await hourly(c, biz, item, date))[0], account: acc, supply: sup, ua: st.ua, href: '', formAnswers: { 참여인원: '3인' } });
const code = (r) => r.json?.errors?.map((e) => e.extensions?.code ?? e.message).join('/') ?? `HTTP ${r.status}`;
await sleep(4000);
log('G) 조회가 날아가는 중에 확정 요청');
for (const [name, nPoll, gap] of [['조회 1건 보내고 0ms 뒤', 1, 0], ['조회 1건 보내고 30ms 뒤', 1, 30], ['조회 5건 연달아 보내고 0ms 뒤', 5, 0], ['다른 상품(세이코·붐붐) 조회 2건 보내고 0ms 뒤', -1, 0]]) {
  const t = Date.now(); const done = [];
  const ps = nPoll > 0 ? Array.from({ length: nPoll }, () => hourly(c, biz, item, date).then(() => done.push(Date.now() - t)))
    : ['7094790', '7193259'].map((it) => hourly(c, biz, it, '2026-12-18').then(() => done.push(Date.now() - t)));
  await sleep(gap);
  const s0 = Date.now() - t; const r = await submit(c, input); const s1 = Date.now() - t;
  await Promise.all(ps);
  log(`  ${name}: 확정 +${s0}ms 발송 → +${s1}ms 응답 = ${code(r)} / 조회 응답 +${done.join(', +')}ms`);
  await sleep(4500);
}
await c.send('Page.close').catch(() => {}); c.close(); process.exit(0);
