// 업체의 상품별 오픈 설정·가격·문항과 날짜별 회차를 본다 (조회만).  node inspect.mjs --biz=… --items=a,b,c --dates=2026-12-18,2026-12-19
import { connect } from './cdp.mjs';
import { loadState } from './state.mjs';
import { hourly } from './submit-lib.mjs';
const arg = (k, d) => process.argv.find((a) => a.startsWith(`--${k}=`))?.slice(k.length + 3) ?? d;
const biz = arg('biz'), items = arg('items').split(','), dates = arg('dates').split(',');
const c = await connect({ newTab: 'about:blank' });
for (const item of items) {
  try {
    const st = await loadState(c, biz, item);
    const b = st.bizItem;
    console.log(`\n== ${item} ${st.business.rawNames?.serviceName} / ${b.name} | 가격 ${JSON.stringify(b.prices ?? b.price ?? b.minPrice)?.slice(0, 200)} | ${JSON.stringify(b.bookableSettingJson)} | 결제 ${JSON.stringify(st.business.paymentMethods ?? st.business.payment ?? null)?.slice(0, 120)}`);
    console.log('  문항:', JSON.stringify((b.customFormJson ?? b.extraDescJson ?? []))?.slice(0, 500));
    console.log('  키:', Object.keys(b).join(',').slice(0, 600));
    for (const d of dates) { const hs = await hourly(c, biz, item, d).catch((e) => e.message); console.log(`  ${d}:`, Array.isArray(hs) ? hs.map((h) => `${h.unitStartTime.slice(11, 16)}(${h.unitBookingCount}/${h.unitStock})`).join(' ') || '없음' : hs); }
  } catch (e) { console.log(item, '오류', e.message); }
}
await c.send('Page.navigate', { url: 'about:blank' }).catch(() => {});
c.close(); process.exit(0);
