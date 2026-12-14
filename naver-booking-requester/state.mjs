// 상품 페이지를 열어 화면이 쓰는 업체·상품 정보(window.__APOLLO_STATE__)를 읽는다.
import { connect } from './cdp.mjs';
export async function loadState(c, biz, item, host = 'booking.naver.com') {
  await c.send('Page.navigate', { url: `https://${host}/booking/12/bizes/${biz}/items/${item}` });
  for (let i = 0; i < 40; i++) {
    await new Promise((r) => setTimeout(r, 250));
    const r = await c.evaluate(`(() => { const s = window.__APOLLO_STATE__; if (!s || !s['Business:${biz}']) return null;
      const k = Object.keys(s).filter((x) => x.startsWith('BizItem:${item}_')).sort((a, b) => JSON.stringify(s[b]).length - JSON.stringify(s[a]).length)[0];
      return k ? JSON.stringify({ business: s['Business:${biz}'], bizItem: s[k], ua: navigator.userAgent }) : null; })()`).catch(() => null);
    if (r) return JSON.parse(r);
  }
  throw new Error('페이지 초기 상태를 읽지 못했습니다');
}
if (process.argv[1].endsWith('state.mjs')) {
  const [biz, item] = process.argv.slice(2);
  const c = await connect({ newTab: 'about:blank' });
  const s = await loadState(c, biz, item);
  const fs = await import('node:fs'); fs.writeFileSync(`state-${item}.json`, JSON.stringify(s, null, 1));
  await c.send('Page.close').catch(() => {}); c.close();
  const pick = (o, ks) => Object.fromEntries(ks.map((k) => [k, o[k]]));
  console.log('업체:', JSON.stringify(pick(s.business, ['businessId', 'businessTypeId', 'rawNames', 'bookingTimeUnitCode', 'translationStatusJson', 'agencies', 'bookingConfirmCode', 'nPayErrorStatus', 'nPayRegStatusCode', 'uncompletedBookingProcessCode', 'uncompletedBookingRefundRate', 'refundPolicy']), null, 0).slice(0, 900));
  console.log('업체 자원:', JSON.stringify(s.business.businessResources ?? null).slice(0, 300));
  console.log('상품:', JSON.stringify(pick(s.bizItem, ['bizItemId', 'name', 'isNPayUsed', 'isPeriodFixed', 'isSeatUsed', 'bookingConfirmCode', 'paymentSettingJson', 'bookableSettingJson', 'bookingCountSettingJson', 'startDate', 'endDate', 'price'])).slice(0, 900));
  console.log('상품 자원:', JSON.stringify(s.bizItem.resources ?? null).slice(0, 300));
  console.log('신청서 문항:', JSON.stringify(s.bizItem.customFormJson ?? null).slice(0, 1500));
  console.log('키(업체):', Object.keys(s.business).join(','));
}
