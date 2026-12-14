// 테스트 실행 로그(book-*.log)의 첫 차례 확정 요청 결과를 보고 다음 실행의 --aim 값을 정한다.
//  node adjust.mjs <로그 파일> <지금 aim>   → 표준출력: 새 aim (숫자만), 표준오류: 이유
//  규칙: 첫 차례(#1~#3)에서 Duplicated 가 아닌 첫 응답 = 실제로 심사받은 요청.
//    성공            → 그대로 (오픈 뒤에 닿았다)
//    not opened      → +40ms (오픈 전에 닿았다 = 일찍 쐈다)
//    RT47 등 마감    → 10ms 로 당김 (늦었다)
//    그 밖/로그 없음 → 그대로
import { readFileSync } from 'node:fs';
const [file, cur = '20'] = process.argv.slice(2);
const aim = Number(cur);
let text = '';
try { text = readFileSync(file, 'utf8'); } catch { console.error(`로그 없음(${file}) → aim ${aim} 유지`); console.log(aim); process.exit(0); }
{ const ls = text.split('\n'); const k = ls.findLastIndex((l) => l.includes('겨냥:')); text = k < 0 ? '' : ls.slice(k).join('\n'); } // 마지막 실행분만 본다
const shots = [];
for (const l of text.split('\n')) {
  let m = l.match(/✔ .* 예약 성공 \(확정 #(\d+), ([\d:.]+) 발송, (\d+)ms\)/);
  if (m) { shots.push({ i: +m[1], at: m[2], ms: +m[3], code: 'OK' }); continue; }
  m = l.match(/✗ .* 확정 #(\d+) 거절 \(([\d:.]+) 발송, (\d+)ms\): (.*?) ::/);
  if (m) shots.push({ i: +m[1], at: m[2], ms: +m[3], code: m[4] });
}
shots.sort((a, b) => a.i - b.i);
const aimLine = text.split('\n').filter((l) => l.includes('겨냥:')).pop() ?? '';
console.error(`겨냥 줄: ${aimLine}`);
console.error(`확정 요청: ${shots.map((s) => `#${s.i} ${s.at} ${s.code} (${s.ms}ms)`).join(' | ') || '없음'}`);
const judged = shots.filter((s) => s.i <= 3).find((s) => s.code !== 'Duplicated');
let next = aim, why = '심사받은 요청이 없어 유지';
if (judged?.code === 'OK') why = `#${judged.i} 성공 = 오픈 뒤에 닿음 → 유지`;
else if (/not opened/i.test(judged?.code ?? '')) { next = aim + 40; why = `#${judged.i} not opened = 오픈 전에 닿음 → 40ms 늦춤`; }
else if (/RT\d+/.test(judged?.code ?? '')) { next = Math.min(aim, 10); why = `#${judged.i} ${judged.code} = 늦음 → 10ms 로 당김`; }
else if (judged) why = `#${judged.i} ${judged.code} = 시각과 무관한 거절 → 유지`;
console.error(`판정: ${why}. aim ${aim} → ${next}`);
console.log(next);
