// 조립기 검증: 12/6 에 실제 화면이 보낸 또도와 12/12 09:50 요청(submit-sample-5399654.json)과 같은 본문이 나오는지 본다.
import { readFileSync } from 'node:fs';
import { connect } from './cdp.mjs';
import { loadState } from './state.mjs';
import { buildInput, hourly, account, supply } from './submit-lib.mjs';
const sample = JSON.parse(readFileSync(new URL('./submit-sample-5399654.json', import.meta.url), 'utf8'));
const c = await connect({ newTab: 'about:blank' });
const st = await loadState(c, '999864', '5399654');
const slot = (await hourly(c, '999864', '5399654', '2026-12-12')).find((s) => s.slotId === sample.slotId);
const built = JSON.parse(JSON.stringify(buildInput({ business: st.business, bizItem: st.bizItem, slot, account: await account(c), supply: await supply(c, '999864', '5399654'), ua: sample.userAgentJson.raw, href: sample.naverPayBackUrl })));
await c.send('Page.close').catch(() => {}); c.close();
const secret = new Set(['csrfToken', 'name', 'contactSupplyReuseRequest']);
let diff = 0;
for (const k of new Set([...Object.keys(sample), ...Object.keys(built)])) {
  const A = JSON.stringify(sample[k]), B = JSON.stringify(built[k]);
  if (A === B) continue;
  if (k === 'csrfToken') { console.log(`  csrfToken: 값은 매번 다름 (길이 ${sample[k].length} / ${built[k]?.length})`); continue; }
  diff++;
  console.log(secret.has(k) ? `  ✗ ${k}: 다름 (개인정보라 값은 숨김)` : `  ✗ ${k}:\n      화면: ${A?.slice(0, 300)}\n      조립: ${B?.slice(0, 300)}`);
}
console.log(diff ? `다른 필드 ${diff}개` : `✔ ${Object.keys(sample).length}개 필드 전부 일치 (csrfToken 제외)`);
