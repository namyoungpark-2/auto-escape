// 계정별로 따로(5초 간격) 미오픈 상품에 확정 요청 1건씩 보내 응답 원문을 본다. 계정 식별값은 가려서 같음 여부만 본다.
import { appendFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { connect } from './cdp.mjs';
import { loadState } from './state.mjs';
import { buildInput, hourly, account, supply, submit } from './submit-lib.mjs';
const biz = '1498729', item = '7531350', date = '2026-12-20';
const ports = (process.argv[2] ?? '9335,9336,9337').split(',').map(Number);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (s) => { console.log(s); appendFileSync(new URL('./duptest.log', import.meta.url), s + '\n'); };
const h = (v) => createHash('sha256').update(String(v)).digest('hex').slice(0, 6);
log(`J) 계정별 단독 요청 (${new Date().toLocaleTimeString('ko-KR')})`);
for (const port of ports) {
  const c = await connect({ port, newTab: 'about:blank' }); const st = await loadState(c, biz, item);
  const acc = await account(c), sup = await supply(c, biz, item);
  log(`  ${port}: 로그인 ${acc.isLoggedIn} 계정#${h(JSON.stringify(sup.nid))} 전화#${h(sup.contact.requesterPhoneNumberItem.unmaskedSha512Hex)} 이름#${h(JSON.stringify(sup.contact.requesterNameItem))} account 키: ${Object.keys(acc).join(',')}`);
  const input = buildInput({ business: st.business, bizItem: st.bizItem, slot: (await hourly(c, biz, item, date))[0], account: acc, supply: sup, ua: st.ua, href: '', formAnswers: { 참여인원: '3인' } });
  const t = Date.now(); const r = await submit(c, input);
  log(`    → +${Date.now() - t}ms HTTP ${r.status} ${(r.text ?? JSON.stringify(r.json)).slice(0, 420)}`);
  await c.send('Page.close').catch(() => {}); c.close();
  await sleep(5000);
}
process.exit(0);
