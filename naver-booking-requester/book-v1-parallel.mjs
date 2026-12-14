// 오픈 시각에 회차가 보이는 즉시 submitBooking 을 보낸다 (실제 예약이 만들어진다).
//  node book.mjs --biz=1498729 --item=7193259 --date=2026-12-18 --time=19:20 --open=2026-12-12T00:00:00+09:00 --answer="참여인원=2인"
//  --lead=10000  오픈 몇 ms 전부터 조회할지 (1초 전까지는 1초 간격)   --every=100  1초 전부터의 조회·확정 간격(ms)
//  --dry         submitBooking 을 보내지 않고 본문만 만든다 (예행연습)
import { appendFileSync, writeFileSync } from 'node:fs';
import { connect } from './cdp.mjs';
import { loadState } from './state.mjs';
import { buildInput, hourly, account, supply, submit } from './submit-lib.mjs';

const arg = (k, d) => process.argv.find((a) => a.startsWith(`--${k}=`))?.slice(k.length + 3) ?? d;
const biz = arg('biz'), item = arg('item'), date = arg('date'), time = arg('time');
const openAt = Date.parse(arg('open'));
const lead = Number(arg('lead', 10000)), every = Number(arg('every', 100));
const dry = process.argv.includes('--dry');
const formAnswers = Object.fromEntries(process.argv.filter((a) => a.startsWith('--answer=')).map((a) => a.slice(9).split('=')));
if (!biz || !item || !date || !/^\d\d:\d\d$/.test(time ?? '') || !openAt) { console.error('--biz --item --date --time(HH:MM) --open 이 필요합니다'); process.exit(1); }

const dir = new URL('.', import.meta.url);
const logFile = new URL(`./book-${item}-${date}${dry ? '-dry' : ''}.log`, dir);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let offset = 0;
const srvNow = () => Date.now() + offset;
const stamp = () => new Date(srvNow() + 9 * 3600e3).toISOString().slice(11, 23);
const log = (...a) => { const s = `[${stamp()}] ${a.join(' ')}`; console.log(s); appendFileSync(logFile, s + '\n'); };
const hide = (input) => ({ ...input, csrfToken: `<${input.csrfToken?.length}자>`, name: '<가림>', contactSupplyReuseRequest: '<가림>' });

async function sync(ms = 4000) { // Date 헤더의 초가 바뀌는 순간을 여러 번 찍어 서버-PC 시계 차이를 잰다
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
  if (!n || lo > hi) { log(`서버 시계 측정 실패 (표본 ${n}) — 이전 값 ${offset}ms 유지`); return; }
  offset = Math.round((lo + hi) / 2);
  log(`서버 시계: PC보다 ${offset}ms ${offset >= 0 ? '빠름' : '느림'} (±${Math.round((hi - lo) / 2)}ms, 표본 ${n})`);
}

// --- 준비 ---
await sync();
let c = await connect({ newTab: 'about:blank' });
// 전용 탭이 닫혔거나 다른 사이트로 가 있으면 새 탭을 열어 다시 붙는다 (사람이 탭을 건드려도 버티게)
async function ensureTab() {
  const ok = await Promise.race([c.evaluate('location.hostname').then((h) => /(^|\.)booking\.naver\.com$/.test(h), () => false), sleep(3000).then(() => false)]);
  if (ok) return;
  log('전용 탭이 닫혔거나 다른 곳으로 이동해 새 탭을 엽니다.');
  try { c.close(); } catch { /* 이미 끊김 */ }
  c = await connect({ newTab: 'about:blank' });
}
let st = await loadState(c, biz, item);
let acc = await account(c);
let sup = await supply(c, biz, item);
if (!acc?.isLoggedIn || !acc.csrfToken) { log('실패: 네이버 로그인이 안 되어 있습니다.'); process.exit(1); }
if (!sup?.contact?.requesterPhoneNumberItem?.unmaskedSha512Hex) { log('실패: 저장된 연락처가 없어 신청서를 자동으로 채울 수 없습니다.'); process.exit(1); }
const build = (slot) => buildInput({ business: st.business, bizItem: st.bizItem, slot, account: acc, supply: sup, ua: st.ua, href: '', formAnswers });
log(`대상: ${st.business.rawNames.serviceName} / ${st.bizItem.name} / ${date} ${time}${dry ? '  [예행연습: 확정 요청은 보내지 않음]' : ''}`);
log(`오픈 ${new Date(openAt).toLocaleString('ko-KR')} — ${lead}ms 전부터 ${every}ms 간격 조회. 상품 오픈 설정: ${JSON.stringify(st.bizItem.bookableSettingJson)}`);
{ // 지금 있는 아무 회차로 본문을 미리 만들어 본다 (문항 답 누락 같은 문제를 지금 드러내려고)
  let probe = null;
  for (let i = 0; i < 8 && !probe; i++) probe = (await hourly(c, biz, item, new Date(Date.now() + (9 + 24 * i) * 3600e3).toISOString().slice(0, 10)))?.[0];
  if (probe) { const b = build(probe); log(`본문 미리 만들기 성공 (${Object.keys(b).length}개 필드). 문항 답: ${JSON.stringify(b.customFormInputJson.map((f) => [f.title, f.value]))} 가격 ${b.price}`); }
  else log('미리 만들어 볼 회차가 없습니다 (오픈 때 처음 만듭니다)');
}

// --- 대기: 오픈 40초 전에 시계·토큰·업체 정보를 새로 받는다 ---
while (openAt - srvNow() > 45000) {
  const left = openAt - srvNow();
  await sleep(Math.min(left - 45000, 600000));
  if (openAt - srvNow() > 60000) { await ensureTab().catch(() => {}); const a = await account(c).catch(() => null); if (!a?.isLoggedIn) log('경고: 로그인이 풀렸습니다. 브라우저에서 다시 로그인하세요.'); }
}
await sync(3000);
await ensureTab().catch((e) => log(`탭 복구 실패: ${e.message}`));
try { st = await loadState(c, biz, item); acc = (await account(c)) ?? acc; sup = (await supply(c, biz, item)) ?? sup; log(`직전 갱신 완료 (로그인 ${acc.isLoggedIn}, 토큰 ${acc.csrfToken.length}자)`); } catch (e) { log(`직전 갱신 실패, 이전 값 사용: ${e.message}`); }
while (srvNow() < openAt - lead) await sleep(5);

// --- 조회와 확정 요청 ---
//  느린 구간 (오픈 lead ms 전 ~ 1초 전): 1초마다 조회. 조회 응답에 원하는 회차가 있으면 그 응답마다 확정 요청을 1번 보낸다.
//  빠른 구간 (오픈 1초 전 ~): 회차를 아직 모르면 every ms 마다 조회, 알게 되면(본문 조립 완료) every ms 마다 확정 요청.
//  어느 요청도 앞 요청의 응답을 기다리지 않는다. 모든 조회·확정 응답을 로그에 남긴다.
//  멈춤: 성공 / 오픈 0.3초 뒤의 확정적 거절(매진 등) / 오픈(또는 회차 발견) 8초 뒤 / 오픈 60초 뒤까지 회차 없음.
const fastAt = openAt - 1000;
let slot = null, input = null, foundAt = 0, booked = null, stop = false, polls = 0, sent = 0, finish = () => {};
// 예행연습: 실제 전송 대신, 오픈 전에는 거절·오픈 뒤에는 성공을 150ms 뒤에 돌려주는 가짜로 반복 로직만 시험한다.
const send = dry
  ? async () => { const at = srvNow(); await sleep(150); return at >= openAt ? { json: { data: { submitBooking: { bookingId: 'DRY-RUN' } } } } : { json: { errors: [{ message: '(가짜) 아직 오픈 전' }] } }; }
  : (body) => submit(c, body);
const fireSubmit = async () => {
  if (stop || !input) return;
  const i = ++sent, t = Date.now(), at = stamp();
  const r = await send(input).catch((e) => ({ status: 0, text: e.message }));
  const data = r.json?.data?.submitBooking;
  if (data?.bookingId) {
    if (!booked) { booked = data; log(`✔ 예약 성공 (확정 #${i}, ${at} 발송, ${Date.now() - t}ms): bookingId=${data.bookingId} ${JSON.stringify(data)}`); finish(); }
    else log(`주의: 확정 #${i} 도 성공 응답 (중복 가능, ${at} 발송): ${JSON.stringify(data)}`);
    return;
  }
  const msg = r.json?.errors?.map((e) => `${e.message} ${JSON.stringify(e.extensions ?? {})}`).join(' / ') ?? `HTTP ${r.status} ${r.text?.slice(0, 300)}`;
  log(`✗ 확정 #${i} 거절 (${at} 발송, ${Date.now() - t}ms): ${msg.slice(0, 500)}`);
  if (!stop && /매진|마감|sold|이미|중복|초과|불가능|로그인|권한|csrf/i.test(msg) && srvNow() > openAt + 300) { log(`다시 보내도 소용없는 거절로 보고 멈춥니다 (확정 요청 ${sent}건).`); finish(); }
};
const poll = async () => {
  const n = ++polls, t = Date.now(), at = stamp();
  const hs = await hourly(c, biz, item, date).catch(() => null);
  log(`조회 #${n} (${at} 발송, ${Date.now() - t}ms): ${hs ? hs.map((h) => `${h.unitStartTime.slice(11, 16)}(${h.unitBookingCount}/${h.unitStock})`).join(' ') : 'null'}`);
  if (stop) return;
  const s = hs?.find((h) => h.unitStartTime.slice(11, 16) === time);
  if (s) {
    if (!slot) {
      slot = s; input = build(s); foundAt = srvNow();
      writeFileSync(new URL(`./book-${item}-${date}-input.json`, dir), JSON.stringify(hide(input), null, 1));
      log(`회차 발견·본문 조립 완료: ${s.unitStartTime} slotId=${s.slotId} scheduleId=${s.scheduleId} 예약 ${s.unitBookingCount}/${s.unitStock} (조회 #${n})`);
    }
    if (srvNow() < fastAt) fireSubmit(); // 느린 구간: 이 조회 응답에 맞춰 1번
  } else if (hs?.length && srvNow() > openAt + 3000) { log(`회차는 열렸지만 ${time} 이 없습니다.`); finish(); }
};
await new Promise((done) => {
  let timer = null, nextAt = srvNow();
  finish = () => { if (stop) return; stop = true; clearTimeout(timer); done(); };
  const tick = () => {
    if (stop) return;
    const now = srvNow();
    if (!slot && now > openAt + 60000) { log(`실패: 오픈 60초가 지나도록 ${time} 회차가 없습니다 (조회 ${polls}회).`); return finish(); }
    if (slot && now > Math.max(openAt, foundAt) + 8000) { log(`8초가 지나 멈춥니다 (확정 요청 ${sent}건).`); return finish(); }
    if (now < fastAt) { poll(); nextAt = Math.min(fastAt, nextAt + 1000); }
    else { if (slot) fireSubmit(); else poll(); nextAt = Math.max(nextAt + every, now); }
    timer = setTimeout(tick, Math.max(0, nextAt - srvNow()));
  };
  tick();
});
await sleep(1500); // 이미 날아간 요청들의 응답을 받아 로그에 남긴다
if (dry) { log(`[예행연습] 실제 submitBooking 은 보내지 않았습니다 (가짜 응답, 조회 ${polls}회·확정 ${sent}건).`); c.close(); process.exit(0); }
if (!slot) { c.close(); process.exit(1); }
if (booked) await c.send('Page.navigate', { url: `https://booking.naver.com/my/bookings/${booked.bookingId}` }).catch(() => {});
else { const hs = await hourly(c, biz, item, date).catch(() => null); log(`현재 ${date}: ${hs?.map((h) => `${h.unitStartTime.slice(11, 16)}(${h.unitBookingCount}/${h.unitStock})`).join(' ')}`); }
c.close();
process.exit(booked ? 0 : 1);
