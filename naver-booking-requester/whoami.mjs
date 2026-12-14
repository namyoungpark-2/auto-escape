// 각 브라우저에 로그인된 계정을 가려서 보여 준다(조회만): node whoami.mjs 9335,9336,9337
import { connect } from './cdp.mjs';
import { account } from './submit-lib.mjs';
for (const port of (process.argv[2] ?? '9335').split(',').map(Number)) {
  try { const c = await connect({ port }); const a = await account(c); c.close();
    const id = String(a.userId ?? a.id ?? ''); 
    console.log(`${port}: 아이디 ${id.slice(0, 3)}${'*'.repeat(Math.max(0, id.length - 3))} (${id.length}자) 실명 ${a.isRealName} 본인인증 ${a.isNCertified} 신규 ${a.isNewUser} 약관동의 ${a.isTermsAgreed} 예약수 ${a.bookingCount} 성인 ${a.isAdult}`);
  } catch (e) { console.log(port, '오류', e.message); }
}
process.exit(0);
