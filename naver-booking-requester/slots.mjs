// 날짜별·시간별 slotId 를 뽑는다 (마감·판매 전 회차 포함, 서버가 내려주는 범위 안에서).
// 사용: node slots.mjs --biz=843881 --item=4977602 [--from=2026-12-06] [--days=14] [--range]
import { readFileSync } from 'node:fs';
import { connect } from './cdp.mjs';
const arg = (k, d) => process.argv.find((a) => a.startsWith(`--${k}=`))?.slice(k.length + 3) ?? d;
const biz = arg('biz'), item = arg('item'), days = Number(arg('days', 14));
const from = arg('from', new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 10));
const dir = new URL('.', import.meta.url);
const q = JSON.parse(readFileSync(new URL('./hourly.json', dir), 'utf8'));
const h = JSON.parse(readFileSync(new URL('./headers.json', dir), 'utf8'));
delete h.baggage; delete h['sentry-trace'];
const c = await connect();
const day = (i) => new Date(Date.parse(`${from}T00:00:00Z`) + i * 864e5).toISOString().slice(0, 10);
const call = async (s, e) => {
  Object.assign(q.variables.scheduleParams, { businessId: biz, bizItemId: item, startDateTime: `${s}T00:00:00+09:00`, endDateTime: `${e}T00:00:00+09:00` });
  const r = await c.evaluate(`fetch('/graphql?opName=hourlySchedule',{method:'POST',credentials:'include',headers:${JSON.stringify(h)},body:${JSON.stringify(JSON.stringify(q))}}).then(r=>r.text())`);
  try { return JSON.parse(r).data.schedule.bizItemSchedule.hourly; } catch { return r.slice(0, 200); }
};
const show = (hs) => hs.map((x) => `${x.unitStartTime.slice(11, 16)}=${x.slotId}(${x.unitBookingCount}/${x.unitStock}${x.isUnitSaleDay ? '' : ',판매X'}${x.saleStartDateTime ? ',오픈 ' + x.saleStartDateTime : ''})`).join('  ');
if (process.argv.includes('--range')) {
  const hs = await call(from, day(days - 1));
  if (!Array.isArray(hs)) console.log('범위 조회:', hs);
  else { const by = {}; for (const x of hs) (by[x.unitStartTime.slice(0, 10)] ??= []).push(x); for (const d in by) console.log(d, show(by[d])); console.log(`(한 번의 요청으로 ${hs.length}개)`); }
} else {
  for (let i = 0; i < days; i++) { const hs = await call(day(i), day(i)); console.log(day(i), Array.isArray(hs) ? show(hs) : hs === null ? 'null (회차 없음/미공개)' : hs); }
}
c.close();
