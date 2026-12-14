// 열려 있는 날짜들의 회차 정보 전체(hourlySchedule 원문)를 상품별 JSON 으로 저장한다. 나중 주와 비교용.
// 사용: node snapshot.mjs --biz=1498729 --items=7193259,7094790 [--from=YYYY-MM-DD] [--days=7]
import { writeFileSync, mkdirSync } from 'node:fs';
import { connect } from './cdp.mjs';
import { hourly } from './submit-lib.mjs';
const arg = (k, d) => process.argv.find((a) => a.startsWith(`--${k}=`))?.slice(k.length + 3) ?? d;
const biz = arg('biz'), items = arg('items').split(','), days = Number(arg('days', 7));
const kst = new Date(Date.now() + 9 * 3600e3);
const from = arg('from', kst.toISOString().slice(0, 10));
const tag = kst.toISOString().slice(0, 16).replace(/[-:T]/g, '');
const WD = '일월화수목금토';
mkdirSync('snapshots', { recursive: true });
const c = await connect();
for (const item of items) {
  const out = { biz, item, takenAt: kst.toISOString().replace('Z', '+09:00'), days: {} };
  for (let i = 0; i < days; i++) {
    const d = new Date(Date.parse(`${from}T00:00:00Z`) + i * 864e5).toISOString().slice(0, 10);
    const hs = await hourly(c, biz, item, d);
    out.days[d] = hs;
    const wd = WD[new Date(`${d}T00:00:00Z`).getUTCDay()];
    console.log(item, d, wd, hs ? `${hs.length}회차 scheduleId=${[...new Set(hs.map((h) => h.scheduleId))].join('/')} priceId=${[...new Set(hs.flatMap((h) => h.prices.map((p) => p.priceId)))].join('/')} 가격=${[...new Set(hs.flatMap((h) => h.prices.map((p) => p.price)))].join('/')} 시간=${hs.map((h) => h.unitStartTime.slice(11, 16)).join(',')}` : 'null');
  }
  const f = `snapshots/${item}-week-${tag}.json`; writeFileSync(f, JSON.stringify(out, null, 1)); console.log('→', f);
}
c.close();
