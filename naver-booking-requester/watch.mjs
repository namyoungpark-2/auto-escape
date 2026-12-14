// 취소 자리 감시: 지정한 회차를 주기적으로 조회하다가 자리가 나면 submitBooking 1건을 보낸다 (실제 예약).
//  PORT=9335 node watch.mjs --biz=1498729 --item=7193259 --date=2026-12-20 --time=16:05 --answer="참여인원=3인" [--every=5000] [--dry]
//  성공 → 알림 후 종료. RT47(남이 먼저 잡음) → 계속 감시. Duplicated·기타 → 3.5초 뒤 1번 더, 그래도 안 되면 계속 감시.
//  429·로그인 풀림 → 알림 후 5분 쉬고 계속. 회차 시작 시각이 지나면 종료.
import { appendFileSync } from 'node:fs';
import { execFile } from 'node:child_process';
import { connect } from './cdp.mjs';
import { loadState } from './state.mjs';
import { buildInput, hourly, account, supply, submit } from './submit-lib.mjs';
const arg = (k, d) => process.argv.find((a) => a.startsWith(`--${k}=`))?.slice(k.length + 3) ?? d;
const biz = arg('biz'), item = arg('item'), date = arg('date'), time = arg('time'), every = Number(arg('every', 5000)), dry = process.argv.includes('--dry');
const formAnswers = Object.fromEntries(process.argv.filter((a) => a.startsWith('--answer=')).map((a) => a.slice(9).split('=')));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const stamp = () => new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 23).replace('T', ' ');
const logFile = new URL(`./watch-${item}-${date}-${time.replace(':', '')}.log`, import.meta.url);
const log = (s) => { const l = `[${stamp()}] ${s}`; console.log(l); appendFileSync(logFile, l + '\n'); };
const notify = (msg) => { execFile('osascript', ['-e', `display notification "${msg}" with title "예약 스크립트" sound name "Glass"`], () => {}); execFile('say', ['-v', 'Yuna', msg], () => {}); };
const code = (r) => r.json?.errors?.map((e) => e.extensions?.code ?? e.message).join(' / ') ?? `HTTP ${r.status}`;
const endAt = Date.parse(`${date}T${time}:00+09:00`);

let c = await connect({ newTab: 'about:blank' });
let st = await loadState(c, biz, item), acc = await account(c), sup = await supply(c, biz, item);
if (!acc?.isLoggedIn || !sup?.contact?.requesterPhoneNumberItem?.unmaskedSha512Hex || !sup.contact.requesterNameItem?.supplyValue) { log('실패: 로그인 또는 저장된 예약자 정보가 없습니다.'); process.exit(1); }
log(`감시 시작: ${st.business.rawNames.serviceName} / ${st.bizItem.name} / ${date} ${time}, ${every}ms 간격${dry ? ' [예행연습: 확정 요청은 보내지 않음]' : ''}`);
let n = 0, fails = 0, last = '', tokenAt = Date.now(), beat = Date.now(), tries = 0;
while (Date.now() < endAt) {
  const t0 = Date.now();
  if (t0 - tokenAt > 5 * 60000) { // 토큰·로그인 5분마다 갱신
    tokenAt = t0;
    const a = await account(c).catch(() => null);
    if (a?.isLoggedIn && a.csrfToken) acc = a; else { log('경고: 로그인 확인 실패'); notify('네이버 로그인이 풀린 것 같습니다. 일번 창을 확인하세요.'); }
  }
  const hs = await Promise.race([hourly(c, biz, item, date).catch(() => null), sleep(8000).then(() => null)]);
  n++;
  const s = hs?.find((h) => h.unitStartTime.slice(11, 16) === time);
  if (!hs) { if (++fails % 12 === 1) log(`조회 실패 (연속 ${fails}회)`); if (fails === 24) notify('예약 조회가 계속 실패합니다.'); }
  else {
    fails = 0;
    const state = s ? `${s.unitBookingCount}/${s.unitStock}` : '회차 없음';
    if (state !== last) { log(`상태: ${time} ${state} (조회 ${n}회째)`); last = state; }
    if (s && s.unitBookingCount < s.unitStock) {
      for (let k = 0; k < 2; k++) {
        const input = buildInput({ business: st.business, bizItem: st.bizItem, slot: s, account: acc, supply: sup, ua: st.ua, href: '', formAnswers });
        tries++;
        const t = Date.now(); const r = dry ? { json: { data: { submitBooking: { bookingId: 'DRY-RUN' } } } } : await submit(c, input).catch((e) => ({ status: 0, text: e.message }));
        const data = r.json?.data?.submitBooking;
        if (data?.bookingId) {
          log(`✔ 예약 성공 (${Date.now() - t}ms): bookingId=${data.bookingId} ${JSON.stringify(data)}`);
          if (!dry) notify('붐붐박사 취소 자리 예약 성공. 십 분 안에 예약금을 입금하세요.');
          if (dry) { c.close(); process.exit(0); }
          await c.send('Page.navigate', { url: `https://booking.naver.com/my/bookings/${data.bookingId}` }).catch(() => {});
          await sleep(3000); c.close(); process.exit(0);
        }
        const cd = code(r);
        log(`✗ 확정 거절 (${Date.now() - t}ms): ${cd} :: ${(r.text ?? JSON.stringify(r.json)).slice(0, 300)}`);
        if (r.status === 429 || /"status":429/.test(r.text ?? '')) { notify('예약 요청이 너무 많다고 거절됐습니다. 오 분 쉽니다.'); await sleep(300000); break; }
        if (/UNAUTHENTICATED|InvalidBookingUser/.test(cd)) { notify('예약 요청이 로그인 문제로 거절됐습니다.'); await sleep(60000); break; }
        if (/RT\d+|SlotNotFound/.test(cd)) break; // 남이 먼저 잡음 → 계속 감시
        await sleep(3500); // Duplicated 등 → 락이 풀린 뒤 한 번 더
      }
      last = '';
    }
  }
  if (Date.now() - beat > 30 * 60000) { beat = Date.now(); log(`감시 중 (조회 ${n}회, 확정 시도 ${tries}회, 현재 ${last || '?'})`); }
  await sleep(Math.max(200, every - (Date.now() - t0)));
}
log('회차 시작 시각이 지나 감시를 끝냅니다.'); c.close(); process.exit(1);
