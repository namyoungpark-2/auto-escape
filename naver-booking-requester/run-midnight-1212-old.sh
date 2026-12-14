#!/bin/bash
# 2026-12-12 00:00 오픈: 채널27 버터플라이점 12/18 두 상품을 동시에 잡는다 (각자 전용 탭, 서로 독립).
#   붐붐박사(7193259) 19:20 / 사요나라 세이코(7094790) 19:00, 참여인원 3인
# 끝난 뒤 슬롯 번호를 다시 떠서 오픈 전과 비교한다.
cd "$(dirname "$0")"
NODE="$(ls -d "$HOME"/.nvm/versions/node/v22*/bin/node | sort -V | tail -1)"
run() { caffeinate -is "$NODE" book.mjs --biz=1498729 --item="$1" --date=2026-12-18 --time="$2" \
  --open=2026-12-12T00:00:00+09:00 --answer="참여인원=3인" --lead=10000 --every=100 > "midnight-$1.out" 2>&1; echo "[$1] 종료 코드 $?"; }
run 7193259 19:20 &
run 7094790 19:00 &
wait
for it in 7193259 7094790; do
  echo; echo "################ $it"; cat "midnight-$it.out"
  BEFORE="$(ls snapshots/$it-before-*.txt | tail -1)"; AFTER="snapshots/$it-after-$(date +%m%d-%H%M).txt"
  "$NODE" slots.mjs --biz=1498729 --item=$it --from=2026-12-11 --days=9 > "$AFTER"
  echo "=== 오픈 전후 슬롯 번호 비교"
  diff <(sed -E 's/\([^)]*\)//g' "$BEFORE") <(sed -E 's/\([^)]*\)//g' "$AFTER") && echo "변화 없음"
  echo "=== 12/17, 12/18"; grep -E '^2026-12-1[78]' "$AFTER"
done
