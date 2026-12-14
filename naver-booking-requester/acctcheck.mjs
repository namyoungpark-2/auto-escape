// 계정 준비 상태 확인(조회만): 로그인, 저장된 연락처. PORT=9336 node acctcheck.mjs --biz --item
import { connect } from './cdp.mjs';
import { account, supply } from './submit-lib.mjs';
const arg = (k, d) => process.argv.find((a) => a.startsWith(`--${k}=`))?.slice(k.length + 3) ?? d;
const c = await connect();
const a = await account(c); const s = await supply(c, arg('biz'), arg('item'));
console.log(`로그인 ${a?.isLoggedIn} 토큰 ${a?.csrfToken?.length ?? 0}자 / 연락처 해시 ${s?.contact?.requesterPhoneNumberItem?.unmaskedSha512Hex ? '있음' : '없음'} / 이름 ${s?.contact?.requesterName ? '있음' : '?'} / supply 키 ${Object.keys(s ?? {}).join(',')} contact 키 ${Object.keys(s?.contact ?? {}).join(',')}`);
c.close(); process.exit(0);
