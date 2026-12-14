// 예약 오픈 시각에 맞춰 원하는 날짜·시간 회차를 잡는다.
//  1) 서버 시계와 이 PC 시계의 차이를 잰다
//  2) 오픈 5초 전(서버 기준)부터 hourlySchedule API 를 계속 쏴서 회차가 열리는 순간을 잡는다
//  3) 열리면 전용 탭을 새로고침하고 날짜 → 시간 → 다음 버튼을 누른다 (예약 신청서·결제는 사람이 한다)
// 사용: node fire.mjs --open=2026-12-06T00:00:00+09:00 --date=2026-12-12 --time=11:35 [--item=5399654] [--biz=999864]
import { appendFileSync, readFileSync } from 'node:fs';
import { connect } from './cdp.mjs';

const arg = (k, d) => process.argv.find((a) => a.startsWith(`--${k}=`))?.slice(k.length + 3) ?? d;
const openAt = Date.parse(arg('open'));
const date = arg('date');
const time = arg('time');
const biz = arg('biz', '999864');
const item = arg('item', '5399654');
const lead = Number(arg('lead', 5000));
const every = Number(arg('every', 250));
if (!openAt || !date || !time) { console.error('--open, --date, --time 이 필요합니다'); process.exit(1); }

const dir = new URL('.', import.meta.url);
const logFile = new URL(`./fire-${date}.log`, dir);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let offset = 0; // 서버 - 로컬 (ms)
const srvNow = () => Date.now() + offset;
const stamp = () => new Date(srvNow() + 9 * 3600e3).toISOString().slice(11, 23);
const log = (...a) => { const s = `[${stamp()}] ${a.join(' ')}`; console.log(s); appendFileSync(logFile, s + '\n'); };

// --- 1) 서버 시계: Date 헤더(초 단위)의 초가 바뀌는 순간을 여러 번 찍어 구간을 좁힌다 ---
async function sync(ms = 4000) {
  let lo = -Infinity, hi = Infinity, n = 0;
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    const a = Date.now();
    const res = await fetch(`https://booking.naver.com/favicon.ico?t=${a}`, { method: 'HEAD', cache: 'no-store' }).catch(() => null);
    const b = Date.now();
    const S = Date.parse(res?.headers.get('date') ?? '');
    if (S) { lo = Math.max(lo, S - b); hi = Math.min(hi, S + 1000 - a); n++; }
    await sleep(43);
  }
  if (!n || lo > hi) { log(`서버 시계 측정 실패 (표본 ${n}) — PC 시계를 그대로 씁니다`); return; }
  offset = Math.round((lo + hi) / 2);
  log(`서버 시계: PC보다 ${offset}ms ${offset >= 0 ? '빠름' : '느림'} (±${Math.round((hi - lo) / 2)}ms, 표본 ${n})`);
}

const itemUrl = `https://booking.naver.com/booking/12/bizes/${biz}/items/${item}?area=pll&startDateTime=${encodeURIComponent(`${date}T${time}:00+09:00`)}&theme=place`;
const q = JSON.parse(readFileSync(new URL('./hourly.json', dir), 'utf8'));
const headers = JSON.parse(readFileSync(new URL('./headers.json', dir), 'utf8'));
delete headers.baggage; delete headers['sentry-trace'];
Object.assign(q.variables.scheduleParams, { businessId: biz, bizItemId: item, startDateTime: `${date}T00:00:00+09:00`, endDateTime: `${date}T00:00:00+09:00` });

await sync();
const c = await connect({ newTab: itemUrl });
await sleep(3000);
await c.send('Network.enable');
// 오픈 뒤 화면이 보내는 예약 API 를 기록해 둔다 (다음에 직접 호출할 때 쓸 자료)
c.on((m) => {
  const r = m.params?.request;
  if (m.method === 'Network.requestWillBeSent' && r.method === 'POST' && r.url.includes('booking.naver.com/graphql') && !/hourlySchedule/.test(r.url)) {
    appendFileSync(new URL(`./graphql-${date}.log`, dir), `[${stamp()}] ${r.url}\n${r.postData ?? ''}\n\n`);
  }
});
const cookies = (await c.send('Network.getCookies', { urls: [itemUrl] })).cookies;
if (!cookies.some((k) => k.name === 'NID_SES')) log('경고: 네이버 로그인이 안 되어 있습니다. 지금 띄운 브라우저에서 로그인하세요.');

const poll = () => c.evaluate(`fetch('/graphql?opName=hourlySchedule',{method:'POST',credentials:'include',headers:${JSON.stringify(headers)},body:${JSON.stringify(JSON.stringify(q))}}).then(async r=>({s:r.status,b:await r.text()}),e=>({s:0,b:String(e)}))`);

// --- 2) 오픈 직전부터 API 를 쏜다 ---
const wait = openAt - lead - srvNow();
log(`대상 ${date} ${time} / 오픈 ${new Date(openAt).toLocaleString('ko-KR')} / ${Math.round(wait / 1000)}초 뒤부터 ${every}ms 간격으로 조회`);
if (wait > 20000) { await sleep(wait - 15000); await sync(3000); }
while (srvNow() < openAt - lead) await sleep(20);

let slot = null, last = '', n = 0;
while (srvNow() < openAt + 60000) {
  const t = Date.now();
  const r = await poll().catch((e) => ({ s: 0, b: e.message }));
  n++;
  let hourly = null;
  try { hourly = JSON.parse(r.b).data.schedule.bizItemSchedule.hourly; } catch { /* 아래에서 원문을 찍는다 */ }
  const sum = hourly ? hourly.map((h) => `${h.unitStartTime.slice(11, 16)}(${h.unitBookingCount}/${h.unitStock}${h.isUnitSaleDay ? '' : ' 판매X'})`).join(' ') : `HTTP ${r.s} ${r.b.slice(0, 200)}`;
  if (sum !== last) { log(`조회 #${n} (${Date.now() - t}ms): ${sum}`); last = sum; }
  slot = hourly?.find((h) => h.unitStartTime.slice(11, 16) === time) ?? null;
  if (slot && srvNow() >= openAt - 300) break;
  if (hourly?.length && !slot && srvNow() >= openAt + 3000) break; // 열렸는데 그 시간이 없다
  if (!hourly && srvNow() >= openAt + 5000) break; // API 로는 안 보여도 화면은 열렸을 수 있다
  await sleep(Math.max(0, every - (Date.now() - t)));
}
if (slot) log(`회차 열림: ${slot.unitStartTime} slotId=${slot.slotId} scheduleId=${slot.scheduleId} 예약 ${slot.unitBookingCount}/${slot.unitStock} 가격 ${slot.prices?.[0]?.price ?? '?'}`);
else log(`API 에서 ${time} 회차를 찾지 못했습니다 — 화면에서 계속 시도합니다`);

// --- 3) 화면에서 날짜 → 시간 → 다음 ---
await c.send('Page.navigate', { url: itemUrl });
const day = String(Number(date.slice(8)));
const step = `(() => {
  const vis = (e) => e.offsetParent !== null;
  const leafs = [...document.querySelectorAll('button, a, td, li, label, span, em, strong, div')].filter((e) => vis(e) && e.children.length === 0);
  const text = (e) => (e.innerText || '').replace(/\\s+/g, ' ').trim();
  const host = (e) => e.closest('button, a, label, li, td') ?? e;
  const off = (e) => { const h = host(e); return h.disabled || h.getAttribute('aria-disabled') === 'true' || /disabled|sold|closed|unavailable/i.test(String(h.className)); };
  const on = (e) => { const h = host(e); return /active|selected|checked|\\bon\\b/i.test(String(h.className) + ' ' + String(e.className)) || h.getAttribute('aria-pressed') === 'true' || h.getAttribute('aria-selected') === 'true' || h.getAttribute('aria-checked') === 'true'; };
  const next = document.querySelector('[class*="NextButton__btn_next"]');
  const nextText = next ? text(next) : '(다음 버튼 없음)';
  const t = leafs.find((e) => /(^|\\D)${time}(\\D|$)/.test(text(e)) && text(e).length < 20);
  if (t && on(t) && next && !next.disabled && !/disabled/i.test(next.className)) { next.click(); return 'NEXT|' + nextText; }
  if (t) { if (off(t)) return 'TIME_OFF|' + String(host(t).className); if (!on(t)) { host(t).click(); return 'TIME|' + text(t) + '|' + String(host(t).className); } return 'WAIT_NEXT|' + nextText; }
  const d = leafs.find((e) => text(e) === '${day}' && e.closest('[class*="alendar"], [class*="ate"], table'));
  if (d) { if (off(d)) return 'DATE_OFF|' + String(host(d).className); host(d).click(); return 'DATE|' + String(host(d).className); }
  return 'NONE|' + nextText;
})()`;
let prev = '', done = false, reloads = 0, lastReload = Date.now();
const until = Date.now() + 90000;
while (Date.now() < until) {
  await sleep(120);
  const r = await c.evaluate(step).catch((e) => `ERR|${e.message.slice(0, 80)}`);
  if (r !== prev) { log(`화면: ${r}`); prev = r; }
  if (r.startsWith('NEXT|')) { done = true; break; }
  // 아직 '예약오픈' 안내만 보이면 새로고침 (최대 8회, 1.5초 간격)
  if (r.startsWith('NONE|') && /예약오픈|없음/.test(r) && Date.now() - lastReload > 1500 && reloads < 8) {
    reloads++; lastReload = Date.now(); log(`새로고침 ${reloads}`); await c.send('Page.navigate', { url: itemUrl });
  }
}
await sleep(2500);
log(done ? `다음 단계로 넘어갔습니다 → ${await c.evaluate('location.href')}` : `자동 선택을 끝내지 못했습니다 (마지막 상태: ${prev}) — 화면에서 직접 고르세요`);
log('이후 예약 신청서 작성·결제는 브라우저에서 직접 진행하세요.');
c.close();
process.exit(done ? 0 : 1);
