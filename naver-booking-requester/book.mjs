// 오픈 시각에 회차가 보이는 즉시 submitBooking 을 보낸다 (실제 예약이 만들어진다).
//  node book.mjs --biz=1498729 --item=7193259 --date=2026-12-18 --time=19:20 --open=2026-12-12T00:00:00+09:00 --answer="참여인원=2인"
//  --lead=30000  오픈 몇 ms 전부터 조회할지 (1초 간격, 조회만)   --aim=20  확정 요청을 서버 기준 오픈 몇 ms 뒤에 도착시킬지 (--safe 를 붙이면 시계 오차+10ms 이상으로 늦춤)
//  --retries=2   거절(오픈 전·Duplicated) 시 3.3초 뒤 다시 보낼 횟수. 확정 요청은 항상 한 번에 1건, 응답을 받은 뒤에만 다음.
//  --extra=2 --gap=100  겨냥한 1건 뒤 0.1초 간격으로 2건 더 (도착 순서가 뒤바뀔 때 대비, 첫 차례에만)
//  --then=7094790@19:00  첫 예약이 성공한 직후 같은 업체·날짜의 이 상품·시간도 1건 보낸다 (Duplicated 면 3.3초 뒤 재시도)
//  --dry         submitBooking 을 보내지 않고 본문만 만든다 (예행연습)
import { appendFileSync, writeFileSync } from 'node:fs';
import { connect } from './cdp.mjs';
import { loadState } from './state.mjs';
import { buildInput, hourly, account, supply, submit } from './submit-lib.mjs';

const arg = (k, d) => process.argv.find((a) => a.startsWith(`--${k}=`))?.slice(k.length + 3) ?? d;
const biz = arg('biz'), item = arg('item'), date = arg('date'), time = arg('time');
const openAt = Date.parse(arg('open'));
const lead = Number(arg('lead', 30000)), aim = Number(arg('aim', 20)), safe = process.argv.includes('--safe'), retries = Number(arg('retries', 2));
const extra = Number(arg('extra', 0)), gap = Number(arg('gap', 100)); // 겨냥한 1건 뒤에 gap ms 간격으로 extra 건을 더 보낸다 (응답을 기다리지 않음)
const dry = process.argv.includes('--dry');
const [item2, time2] = (arg('then') ?? '').split('@'); // --then=상품@HH:MM : 첫 예약이 성공하면 바로 이어서 잡을 같은 업체·같은 날짜의 두 번째 상품
const formAnswers = Object.fromEntries(process.argv.filter((a) => a.startsWith('--answer=')).map((a) => a.slice(9).split('=')));
if (!biz || !item || !date || !/^\d\d:\d\d$/.test(time ?? '') || !openAt) { console.error('--biz --item --date --time(HH:MM) --open 이 필요합니다'); process.exit(1); }

const dir = new URL('.', import.meta.url);
const logFile = new URL(`./book-${item}-${date}${dry ? '-dry' : ''}.log`, dir);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let offset = 0, oneWay = 30, syncErr = 999; // 서버-PC 시계 차, 서버까지 편도 추정(ms), 시계 오차
const srvNow = () => Date.now() + offset;
const stamp = () => new Date(srvNow() + 9 * 3600e3).toISOString().slice(11, 23);
const log = (...a) => { const s = `[${stamp()}] ${a.join(' ')}`; console.log(s); appendFileSync(logFile, s + '\n'); };
const hide = (input) => ({ ...input, csrfToken: `<${input.csrfToken?.length}자>`, name: '<가림>', contactSupplyReuseRequest: '<가림>' });

async function sync(ms = 4000) { // Date 헤더의 초가 바뀌는 순간을 여러 번 찍어 서버-PC 시계 차이를 잰다
  let lo = -Infinity, hi = Infinity, n = 0, rtt = Infinity;
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    const a = Date.now();
    const res = await fetch(`https://booking.naver.com/favicon.ico?t=${a}`, { method: 'HEAD', cache: 'no-store' }).catch(() => null);
    const b = Date.now();
    const S = Date.parse(res?.headers.get('date') ?? '');
    if (S) { lo = Math.max(lo, S - b); hi = Math.min(hi, S + 1000 - a); n++; rtt = Math.min(rtt, b - a); }
    await sleep(15);
  }
  if (!n || lo > hi) { log(`서버 시계 측정 실패 (표본 ${n}) — 이전 값 ${offset}ms 유지`); return; }
  offset = Math.round((lo + hi) / 2); oneWay = Math.round(rtt / 2); syncErr = Math.round((hi - lo) / 2);
  log(`서버 시계: PC보다 ${offset}ms ${offset >= 0 ? '빠름' : '느림'} (±${syncErr}ms, 표본 ${n}, 최소 왕복 ${rtt}ms)`);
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
let st2 = item2 ? await loadState(c, biz, item2) : null, sup2 = item2 ? await supply(c, biz, item2) : null;
let st = await loadState(c, biz, item);
let acc = await account(c);
let sup = await supply(c, biz, item);
if (!acc?.isLoggedIn || !acc.csrfToken) { log('실패: 네이버 로그인이 안 되어 있습니다.'); process.exit(1); }
if (!sup?.contact?.requesterPhoneNumberItem?.unmaskedSha512Hex) { log('실패: 저장된 연락처가 없어 신청서를 자동으로 채울 수 없습니다.'); process.exit(1); }
const build = (slot) => buildInput({ business: st.business, bizItem: st.bizItem, slot, account: acc, supply: sup, ua: st.ua, href: '', formAnswers });
const build2 = (slot) => buildInput({ business: st2.business, bizItem: st2.bizItem, slot, account: acc, supply: sup2, ua: st2.ua, href: '', formAnswers });
if (item2) log(`이어서: ${st2.bizItem.name} / ${date} ${time2} (첫 예약이 성공했을 때만)`);
log(`대상: ${st.business.rawNames.serviceName} / ${st.bizItem.name} / ${date} ${time}${dry ? '  [예행연습: 확정 요청은 보내지 않음]' : ''}`);
log(`오픈 ${new Date(openAt).toLocaleString('ko-KR')} — ${lead}ms 전부터 1초 간격 조회만, 확정은 오픈 +${aim}ms 도착 겨냥 1건${extra ? ` + ${gap}ms 간격 ${extra}건` : ''} (재시도 ${retries}). 상품 오픈 설정: ${JSON.stringify(st.bizItem.bookableSettingJson)}`);
{ // 지금 있는 아무 회차로 본문을 미리 만들어 본다 (문항 답 누락 같은 문제를 지금 드러내려고)
  let probe = null;
  for (let i = 0; i < 8 && !probe; i++) probe = (await hourly(c, biz, item, new Date(Date.now() + (9 + 24 * i) * 3600e3).toISOString().slice(0, 10)))?.[0];
  if (probe) { const b = build(probe); log(`본문 미리 만들기 성공 (${Object.keys(b).length}개 필드). 문항 답: ${JSON.stringify(b.customFormInputJson.map((f) => [f.title, f.value]))} 가격 ${b.price}`); }
  else log('미리 만들어 볼 회차가 없습니다 (오픈 때 처음 만듭니다)');
}

// --- 대기: 오픈 80초 전부터 30초 동안 시계를 재고 시계·토큰·업체 정보를 새로 받는다 ---
while (openAt - srvNow() > 80000) {
  const left = openAt - srvNow();
  await sleep(Math.min(left - 80000, 600000));
  if (openAt - srvNow() > 100000) { await ensureTab().catch(() => {}); const a = await account(c).catch(() => null); if (!a?.isLoggedIn) log('경고: 로그인이 풀렸습니다. 브라우저에서 다시 로그인하세요.'); }
}
await sync(30000);
await ensureTab().catch((e) => log(`탭 복구 실패: ${e.message}`));
try { if (item2) { st2 = await loadState(c, biz, item2); sup2 = (await supply(c, biz, item2)) ?? sup2; } st = await loadState(c, biz, item); acc = (await account(c)) ?? acc; sup = (await supply(c, biz, item)) ?? sup; log(`직전 갱신 완료 (로그인 ${acc.isLoggedIn}, 토큰 ${acc.csrfToken.length}자)`); } catch (e) { log(`직전 갱신 실패, 이전 값 사용: ${e.message}`); }
while (srvNow() < openAt - lead) await sleep(5);

// --- 조회와 확정 요청 (단발 방식, 2026-12-12 실측 반영) ---
//  서버는 확정 요청이 한 번 심사받으면(거절 포함) 그 계정의 다음 요청을 약 3초 동안 전부 Duplicated 로 돌려보낸다.
//  그래서: 오픈 전에는 조회만 (lead ms 전부터 1초마다, 오픈 0.4초 전이 마지막 = 연결 데우기).
//         확정 요청은 서버 기준 오픈 +aim ms 에 "도착"하도록 딱 1건. 응답을 받은 뒤에만 다음 행동을 정한다.
//         아직 오픈 전 / Duplicated / 알 수 없는 오류 → 그 발송 3.3초 뒤에 다시 1건 (최대 retries 번).
//         성공 / 마감(RT47 등) / 429 → 멈춤.
const LOCK = 3300;
let slot = null, input = null, booked = null, polls = 0, sent = 0, lastAt = -Infinity;
const send = dry // 예행연습: 서버 규칙(오픈 전 거절, 3초 락)을 흉내 낸 가짜 응답. 실제 전송 없음.
  ? async () => { const at = srvNow(); await sleep(150); if (at - lastAt < 3000) return { json: { errors: [{ message: 'Duplicated', extensions: { code: 'Duplicated' } }] } }; lastAt = at; return at + oneWay >= openAt ? { json: { data: { submitBooking: { bookingId: 'DRY-RUN' } } } } : { json: { errors: [{ message: 'BizItem is not opened.', extensions: { code: 'BizItem is not opened.' } }] } }; }
  : (body) => submit(c, body);
const poll = async () => {
  const n = ++polls, t = Date.now(), at = stamp();
  const hs = await hourly(c, biz, item, date).catch(() => null);
  log(`조회 #${n} (${at} 발송, ${Date.now() - t}ms): ${hs ? hs.map((h) => `${h.unitStartTime.slice(11, 16)}(${h.unitBookingCount}/${h.unitStock})`).join(' ') : 'null'}`);
  const s = hs?.find((h) => h.unitStartTime.slice(11, 16) === time);
  if (s && !slot) {
    slot = s; input = build(s);
    writeFileSync(new URL(`./book-${item}-${date}-input.json`, dir), JSON.stringify(hide(input), null, 1));
    log(`회차 발견·본문 조립 완료: ${s.unitStartTime} slotId=${s.slotId} scheduleId=${s.scheduleId} 예약 ${s.unitBookingCount}/${s.unitStock} (조회 #${n})`);
  }
  return hs;
};
let slot2 = null, input2 = null;
const poll2 = async () => {
  if (!item2 || slot2) return;
  const t = Date.now(), at = stamp();
  const hs = await hourly(c, biz, item2, date).catch(() => null);
  const s = hs?.find((h) => h.unitStartTime.slice(11, 16) === time2);
  log(`조회[이어서] (${at} 발송, ${Date.now() - t}ms): ${hs ? (s ? `${time2}(${s.unitBookingCount}/${s.unitStock})` : `${time2} 없음`) : 'null'}`);
  if (s && !slot2) { slot2 = s; input2 = build2(s); log(`[이어서] 회차 발견·본문 조립 완료: ${s.unitStartTime} slotId=${s.slotId}`); }
};
const until = async (t) => { while (t - srvNow() > 25) await sleep(Math.min(t - srvNow() - 20, 200)); while (srvNow() < t) { /* 마지막 20ms 는 돌면서 기다린다 (타이머 오차 제거) */ } };
// 1) 오픈 전: 조회만. 응답을 기다리지 않고 1초마다 보낸다.
for (let t = openAt - lead; t <= openAt - 2000; t += 1000) { if (srvNow() > t + 500) continue; await until(t); poll(); poll2(); }
await until(openAt - 400); poll(); // 연결 데우기 겸 마지막 조회
// 2) 겨냥 발송
const aimMs = safe ? Math.max(aim, Math.min(syncErr, 150) + 10) : aim; // --safe: 시계 오차만큼 늦게 겨냥 (일찍 닿으면 3초 락)
const sendOff = arg('send'); // --send=-100 : 도착 겨냥 대신 서버 기준 오픈 몇 ms 전/후에 '발송'할지 직접 지정 (사용자 지정, 일찍 닿으면 3초 락)
const fireAt = sendOff != null ? openAt + Number(sendOff) : openAt + aimMs - oneWay;
if (sendOff != null) log(`발송 시각 직접 지정: 오픈 ${Number(sendOff)}ms (도착 예상 오픈 ${Number(sendOff) + oneWay}ms)`);
log(`겨냥: 서버 ${new Date(openAt + aimMs + 9 * 3600e3).toISOString().slice(11, 23)} 도착 목표 (오픈 +${aimMs}ms), 편도 ${oneWay}ms 추정 → ${new Date(fireAt + 9 * 3600e3).toISOString().slice(11, 23)} 발송. 시계 오차 ±${syncErr}ms`);
await until(fireAt);
while (!input) { // 회차가 아직 안 보이면 0.2초마다 조회하다가 보이는 즉시 보낸다
  if (srvNow() > openAt + 60000) { log(`실패: 오픈 60초가 지나도록 ${time} 회차가 없습니다 (조회 ${polls}회).`); break; }
  const hs = await poll();
  if (!input && hs?.length && srvNow() > openAt + 3000) { log(`회차는 열렸지만 ${time} 이 없습니다.`); break; }
  if (!input) await sleep(200);
}
// 확정 요청 1건을 보내고 결과를 돌려준다: { data(성공 시), stop(다시 보내도 소용없는 거절), sentSrv }
const one = async (body, label) => {
  const i = ++sent, t = Date.now(), sentSrv = srvNow(), at = stamp();
  const r = await send(body).catch((e) => ({ status: 0, text: e.message }));
  const data = r.json?.data?.submitBooking;
  if (data?.bookingId) { log(`✔ ${label} 예약 성공 (확정 #${i}, ${at} 발송, ${Date.now() - t}ms): bookingId=${data.bookingId} ${JSON.stringify(data)}`); return { data, sentSrv }; }
  const code = r.json?.errors?.map((e) => e.extensions?.code ?? e.message).join(' / ') ?? `HTTP ${r.status}`;
  log(`✗ ${label} 확정 #${i} 거절 (${at} 발송, ${Date.now() - t}ms): ${code} :: ${(r.text ?? JSON.stringify(r.json)).slice(0, 400)}`);
  return { sentSrv, stop: /RT\d+|SlotNotFound|UNAUTHENTICATED|STALE_DATA/.test(code) || r.status === 429 || /"status":429/.test(r.text ?? '') };
};
// 한 차례 발송: 겨냥한 1건 + (첫 차례에만) gap ms 간격으로 extraN 건을 응답을 기다리지 않고 더 보낸다.
//  서버가 밀려 도착 순서가 뒤바뀌어도 오픈 뒤에 닿은 것 중 가장 빠른 1건이 심사받게 하려는 것. 나머지는 Duplicated 로 튕기며 락을 늘리지 않는다(실측).
//  하나라도 성공하면 나머지 응답을 기다리지 않고 바로 돌려준다.
const shoot = async (body, label, extraN = 0) => {
  for (let tries = 0; body && tries <= retries; tries++) {
    const n = tries === 0 ? extraN : 0, first = srvNow(), all = [];
    const res = await new Promise((ok) => {
      let left = 1 + n, won = false;
      const fire = () => one(body, label).then((r) => { all.push(r); if (r.data) { won = true; ok(r); } else if (!--left) ok({ all }); });
      fire();
      (async () => { for (let k = 1; k <= n; k++) { await until(first + k * gap); if (won) return; fire(); } })(); // 성공 응답이 이미 왔으면 남은 추가 발은 보내지 않는다
    });
    if (res.data) return res;
    if (res.all.some((r) => r.stop)) { log('다시 보내도 소용없는 거절이라 멈춥니다.'); return null; }
    if (tries === retries) { log(`재시도 ${retries}번을 다 써서 멈춥니다.`); return null; }
    log(`락이 풀리는 ${LOCK}ms 뒤에 다시 1건 보냅니다 (${tries + 1}/${retries}).`);
    await until(Math.max(...res.all.map((r) => r.sentSrv)) + LOCK);
  }
  return null;
};
let booked2 = null;
booked = (await shoot(input, st.bizItem.name, extra))?.data ?? null;
if (booked && item2) { // 첫 예약이 성공한 직후 두 번째 상품. 성공 뒤에도 락이 걸리면 Duplicated → 3.3초 뒤 재시도로 이어진다.
  if (!input2) { await poll2(); }
  if (input2) booked2 = (await shoot(input2, st2.bizItem.name))?.data ?? null;
  else log(`[이어서] ${time2} 회차를 찾지 못해 보내지 않았습니다.`);
}
await sleep(1500); // 날아가 있는 조회 응답을 받아 로그에 남긴다
if (item2) log(`결과: ${st.bizItem.name} ${booked ? `성공 ${booked.bookingId}` : '실패'} / ${st2.bizItem.name} ${booked2 ? `성공 ${booked2.bookingId}` : booked ? '실패' : '보내지 않음'}`);
if (dry) { log(`[예행연습] 실제 submitBooking 은 보내지 않았습니다 (가짜 응답, 조회 ${polls}회·확정 ${sent}건).`); c.close(); process.exit(0); }
if (!slot) { c.close(); process.exit(1); }
if (booked) await c.send('Page.navigate', { url: `https://booking.naver.com/my/bookings/${booked.bookingId}` }).catch(() => {});
else { const hs = await hourly(c, biz, item, date).catch(() => null); log(`현재 ${date}: ${hs?.map((h) => `${h.unitStartTime.slice(11, 16)}(${h.unitBookingCount}/${h.unitStock})`).join(' ')}`); }
c.close();
process.exit(booked ? 0 : 1);
