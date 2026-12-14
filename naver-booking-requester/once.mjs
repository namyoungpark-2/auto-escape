// 지금 열려 있는 회차 하나에 submitBooking 을 딱 1번 보낸다 (실제 예약). 재시도 없음.
//  node once.mjs --biz=1498729 --item=7094790 --date=2026-12-18 --time=10:20 --answer="참여인원=3인"
import { appendFileSync } from 'node:fs';
import { connect } from './cdp.mjs';
import { loadState } from './state.mjs';
import { buildInput, hourly, account, supply, submit } from './submit-lib.mjs';
const arg = (k, d) => process.argv.find((a) => a.startsWith(`--${k}=`))?.slice(k.length + 3) ?? d;
const biz = arg('biz'), item = arg('item'), date = arg('date'), time = arg('time');
const formAnswers = Object.fromEntries(process.argv.filter((a) => a.startsWith('--answer=')).map((a) => a.slice(9).split('=')));
const stamp = () => new Date(Date.now() + 9 * 3600e3).toISOString().slice(11, 23);
const log = (...a) => { const s = `[${stamp()}] ${a.join(' ')}`; console.log(s); appendFileSync(new URL(`./once-${item}-${date}.log`, import.meta.url), s + '\n'); };
const c = await connect({ newTab: 'about:blank' });
const st = await loadState(c, biz, item);
const acc = await account(c), sup = await supply(c, biz, item);
if (!acc?.isLoggedIn) { log('실패: 로그인 안 됨'); process.exit(2); }
const list = await hourly(c, biz, item, date);
const slot = list?.find((h) => h.unitStartTime.slice(11, 16) === time);
log(`회차: ${list?.map((h) => `${h.unitStartTime.slice(11, 16)}(${h.unitBookingCount}/${h.unitStock})`).join(' ')}`);
if (!slot || slot.unitBookingCount >= slot.unitStock) { log(`중단: ${time} 회차가 없거나 이미 찼습니다.`); process.exit(3); }
const input = buildInput({ business: st.business, bizItem: st.bizItem, slot, account: acc, supply: sup, ua: st.ua, href: '', formAnswers });
log(`보냄: ${st.bizItem.name} ${date} ${time} slotId=${slot.slotId} 문항 ${JSON.stringify(input.customFormInputJson.map((f) => [f.title, f.value]))} 가격 ${input.price}`);
const t = Date.now();
const r = await submit(c, input);
const ok = r.json?.data?.submitBooking;
log(`${ok?.bookingId ? '✓ 성공' : '✗ 거절'} (${Date.now() - t}ms) HTTP ${r.status}: ${JSON.stringify(r.json ?? r.text).slice(0, 800)}`);
if (ok?.bookingId) await c.send('Page.navigate', { url: `https://booking.naver.com/my/bookings/${ok.bookingId}` });
const after = await hourly(c, biz, item, date);
log(`이후: ${after?.map((h) => `${h.unitStartTime.slice(11, 16)}(${h.unitBookingCount}/${h.unitStock})`).join(' ')}`);
c.close(); process.exit(ok?.bookingId ? 0 : 1);
