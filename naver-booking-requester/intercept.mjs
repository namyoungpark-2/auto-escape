// 실제 화면이 만드는 submitBooking 요청 본문을 가로채 저장하고, 서버로는 보내지 않는다 (예약이 만들어지지 않는다).
// 사용: node intercept.mjs --biz= --item= --date=2026-12-17 --time="3:00" [--submit]
//  --submit 이 없으면 신청서 화면 구조만 찍고 끝낸다.
import { writeFileSync } from 'node:fs';
import { connect } from './cdp.mjs';
const arg = (k, d) => process.argv.find((a) => a.startsWith(`--${k}=`))?.slice(k.length + 3) ?? d;
const biz = arg('biz'), item = arg('item'), date = arg('date'), time = arg('time');
const doSubmit = process.argv.includes('--submit');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const url = `https://m.booking.naver.com/booking/12/bizes/${biz}/items/${item}?startDateTime=${encodeURIComponent(`${date}T00:00:00+09:00`)}`;
const c = await connect({ newTab: 'about:blank' });
let paused = 0, caught = null;
c.on(async (m) => {
  if (m.method !== 'Fetch.requestPaused') return;
  const p = m.params; paused++;
  const isSubmit = /submitBooking/.test(p.request.url) || /submitBooking/.test(p.request.postData ?? '');
  if (isSubmit) {
    caught = p.request;
    writeFileSync(`submit-captured-${item}.json`, JSON.stringify({ url: p.request.url, headers: p.request.headers, body: JSON.parse(p.request.postData) }, null, 1));
    await c.send('Fetch.failRequest', { requestId: p.requestId, errorReason: 'Aborted' });
    console.log('>> submitBooking 가로챔 — 서버로 보내지 않고 중단시킴');
  } else await c.send('Fetch.continueRequest', { requestId: p.requestId });
});
await c.send('Fetch.enable', { patterns: [{ urlPattern: '*graphql*', requestStage: 'Request' }] });
await c.send('Page.navigate', { url });
await sleep(4000);
console.log('가로채기 동작 확인: 지나간 graphql 요청', paused, '건');
if (!paused) { console.log('가로채기가 안 걸렸습니다. 중단.'); process.exit(1); }
const click = (sel, re) => c.evaluate(`(() => { const e = [...document.querySelectorAll(${JSON.stringify(sel)})].find((x) => new RegExp(${JSON.stringify(re)}).test(x.innerText.replace(/\\s+/g, ' ').trim())); if (!e) return 'X 없음'; e.click(); return String(e.className).slice(0, 60) + ' | ' + e.innerText.replace(/\\s+/g, ' ').trim(); })()`);
console.log('날짜:', await click('[class*="calendar_date"]', `^${Number(date.slice(8))}( |$)`)); await sleep(1500);
console.log('시간:', await click('[class*="btn_time"]', `${time}`)); await sleep(1200);
console.log('다음:', await click('[class*="NextButton__btn_next"]', '.')); await sleep(4500);
console.log(await c.evaluate(`location.href + '\\n' + [...document.querySelectorAll('input, select, textarea, button, label')].filter((e) => e.offsetParent).map((e) => e.tagName + '.' + String(e.className).slice(0, 50) + '|' + (e.type ?? '') + '|' + (e.name ?? '') + '|' + (e.checked ?? '') + '|' + (e.disabled ? 'D' : '') + '|' + (e.value ?? '').toString().slice(0, 20).replace(/\\d{4}$/, '****') + '|' + (e.innerText ?? '').replace(/\\s+/g, ' ').slice(0, 60)).join('\\n')`));
if (doSubmit) {
  // 필수 선택 항목 채우기: select 는 첫 실제 값, 약관 체크는 켜기
  console.log('채움:', await c.evaluate(`(() => { const out = []; const set = (el, v) => { const d = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value'); d.set.call(el, v); el.dispatchEvent(new Event('input', { bubbles: true })); el.dispatchEvent(new Event('change', { bubbles: true })); };
    for (const s of document.querySelectorAll('select')) { const o = [...s.options].find((o) => o.value && !o.disabled); if (o && !s.value) { set(s, o.value); out.push('select=' + o.text.slice(0, 20)); } }
    for (const cb of document.querySelectorAll('input[type=checkbox]')) if (!cb.checked && cb.offsetParent) { cb.click(); out.push('check'); }
    return out.join(', '); })()`));
  await sleep(800);
  console.log('제출 버튼:', await c.evaluate(`(() => { const b = [...document.querySelectorAll('button')].filter((e) => e.offsetParent && /(동의하고|예약 신청|예약하기|결제하기|신청하기)/.test(e.innerText)); return b.map((e) => String(e.className).slice(0, 50) + '|' + (e.disabled ? 'D' : '') + '|' + e.innerText.replace(/\\s+/g, ' ').slice(0, 40)).join(' ;; '); })()`));
  const n0 = paused;
  console.log('클릭:', await c.evaluate(`(() => { const b = [...document.querySelectorAll('button')].filter((e) => e.offsetParent && !e.disabled && /(동의하고|예약 신청|예약하기|결제하기|신청하기)/.test(e.innerText)).pop(); if (!b) return 'X'; b.click(); return b.innerText.replace(/\\s+/g, ' ').slice(0, 40); })()`));
  await sleep(3000);
  console.log(caught ? `저장: submit-captured-${item}.json` : `submitBooking 이 나가지 않음 (그 사이 요청 ${paused - n0}건). 화면: ` + await c.evaluate(`[...document.querySelectorAll('[class*=rror],[class*=alert],[role=alert],[class*=opup],[class*=odal]')].filter(e=>e.offsetParent).map(e=>e.innerText.replace(/\\s+/g,' ').slice(0,100)).join(' / ')`));
}
await c.send('Fetch.disable'); c.close(); process.exit(0);
