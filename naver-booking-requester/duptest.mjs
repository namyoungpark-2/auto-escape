// 아직 안 열린 상품(오픈 전이라 예약이 만들어질 수 없음)에 submitBooking 을 여러 방식으로 보내 거절 응답의 규칙을 본다.
import { appendFileSync } from 'node:fs';
import { connect } from './cdp.mjs';
import { loadState } from './state.mjs';
import { buildInput, hourly, account, supply, submit } from './submit-lib.mjs';
const biz = '1498729', item = '7531350', date = '2026-12-20';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const t0 = Date.now();
const log = (s) => { console.log(s); appendFileSync(new URL('./duptest.log', import.meta.url), s + '\n'); };
const c = await connect({ newTab: 'about:blank' });
const st = await loadState(c, biz, item);
if (st.bizItem.bookableSettingJson?.isOpened !== false) { log('중단: 이 상품은 열려 있습니다'); process.exit(1); }
const acc = await account(c), sup = await supply(c, biz, item);
const slot = (await hourly(c, biz, item, date))?.[0];
const input = buildInput({ business: st.business, bizItem: st.bizItem, slot, account: acc, supply: sup, ua: st.ua, href: '', formAnswers: { 참여인원: '3인' } });
log(`대상 ${st.bizItem.name} ${date} ${slot.unitStartTime.slice(11, 16)} slotId=${slot.slotId} (isOpened=false)`);
let n = 0;
const fire = (tag) => { const i = ++n, at = Date.now() - t0; return submit(c, input).then((r) => { const code = r.json?.errors?.map((e) => e.extensions?.code ?? e.message).join('/') ?? (r.json?.data?.submitBooking?.bookingId ? `성공?! ${r.json.data.submitBooking.bookingId}` : `HTTP ${r.status}`); log(`  ${tag} #${i} 발송 +${at}ms → 응답 +${Date.now() - t0}ms (${Date.now() - t0 - at}ms): ${code}`); return code; }); };
log('A) 직렬: 응답 받고 바로 다음 (5건)');
for (let i = 0; i < 5; i++) await fire('A');
await sleep(3000);
for (const gap of [1000, 500, 300]) { log(`B) 응답 받고 ${gap}ms 쉬고 다음 (3건)`); for (let i = 0; i < 3; i++) { await fire('B'); await sleep(gap); } await sleep(3000); }
log('C) 겹침: 2건 동시에');
await Promise.all([fire('C'), fire('C')]);
await sleep(3000);
log('D) 겹침: 100ms 간격 5건 (응답 안 기다림)');
{ const ps = []; for (let i = 0; i < 5; i++) { ps.push(fire('D')); await sleep(100); } await Promise.all(ps); }
await sleep(3000);
log('E) 겹침 직후: 마지막 응답 받고 바로 1건, 1초 뒤 1건');
await fire('E'); await sleep(1000); await fire('E');
await c.send('Page.close').catch(() => {}); c.close(); process.exit(0);
