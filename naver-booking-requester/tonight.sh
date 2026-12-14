#!/bin/zsh
# 2026-12-12 밤 전체 자동 실행: 22:45 로그인 점검 → 23:00 이스케이프월드 ESCAPE SCHOOL 12/19 18:50 (실예약, 겨냥 시험)
#  → 결과로 --aim 보정(adjust.mjs) → 00:00 붐붐박사 12/19 19:20, 성공하면 세이코 19:00.  기록: tonight.log
cd "$(dirname "$0")"
N=$(ls -d ~/.nvm/versions/node/v22*/bin/node | sort -V | tail -1)
L=tonight.log
note() { echo "[$(date '+%F %T')] $*" >> $L }
wait_until() { local T=$(date -j -f '%Y-%m-%d %H:%M:%S' "$1" +%s); while [ $(date +%s) -lt $T ]; do sleep 15; done }
notify() { osascript -e "display notification \"$1\" with title \"예약 스크립트\" sound name \"Sosumi\"" 2>/dev/null }
login() { $N logincheck.mjs >> $L 2>&1; local R=$?; note "로그인 점검 종료코드 $R"; if [ $R -ne 0 ]; then notify "네이버 로그인이 풀렸습니다. Chrome for Testing 에서 지금 로그인하세요."; /usr/bin/say -v Yuna "네이버 로그인이 풀렸습니다" 2>/dev/null; fi }
note "시작 (pid $$). 전원: $(pmset -g batt | head -1)"
wait_until '2026-12-12 22:45:00'; login; note "전원: $(pmset -g batt | tail -1)"
AIM=20
if [ $(date +%s) -lt $(date -j -f '%Y-%m-%d %H:%M:%S' '2026-12-12 22:58:00' +%s) ]; then
  note "테스트 실행 시작: ESCAPE SCHOOL 12/19 18:50, aim $AIM"
  $N book.mjs --biz=1413691 --item=8205144 --date=2026-12-19 --time=18:50 --open=2026-12-12T23:00:00+09:00 --answer="참여인원=3명" --aim=$AIM --extra=2 --gap=100 > test-2300.out 2>&1 &
  TP=$!
  ( wait_until '2026-12-12 23:05:00'; kill $TP 2>/dev/null ) & KP=$!
  wait $TP; note "테스트 종료코드 $?"; kill $KP 2>/dev/null
  grep -E "겨냥|✔|✗|결과|실패|멈춥니다" test-2300.out | cut -c1-300 >> $L
  NEW=$($N adjust.mjs book-8205144-2026-12-19.log $AIM 2>> $L)
  [[ "$NEW" =~ '^[0-9]+$' ]] && AIM=$NEW
else
  note "23:00 테스트 시간을 놓쳐 건너뜁니다."
fi
note "본 실행 aim = $AIM"
wait_until '2026-12-12 23:50:00'; login
$N book.mjs --biz=1498729 --item=7193259 --date=2026-12-19 --time=19:20 --then=7094790@19:00 --open=2026-12-13T00:00:00+09:00 --answer="참여인원=3인" --aim=$AIM --extra=2 --gap=100 > midnight-1213.out 2>&1
note "본 실행 종료코드 $?"
grep -E "겨냥|✔|✗|결과|실패|멈춥니다" midnight-1213.out | cut -c1-300 >> $L
R=$(grep "결과:" midnight-1213.out | tail -1 | cut -c16-200)
notify "자정 예약 끝. ${R:-결과 줄 없음}"
note "끝"
