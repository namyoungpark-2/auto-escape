// 네이버 로그인 유지 여부 확인. 종료 코드 0 = 로그인됨, 2 = 로그아웃됨, 3 = 브라우저 연결 실패
import { connect } from './cdp.mjs';
import { account } from './submit-lib.mjs';
try { const c = await connect(); const a = await account(c); c.close(); console.log(a?.isLoggedIn ? '로그인 유지됨' : '로그아웃 상태'); process.exit(a?.isLoggedIn ? 0 : 2); }
catch (e) { console.log('확인 실패:', e.message); process.exit(3); }
