#!/bin/bash
# 예약 작업을 launchd 에 등록: ./schedule.sh <job이름> <월> <일> <시> <분>
#   예) ./schedule.sh play33-geunal-20261227 12 20 19 57   → 12/20 19:57 에 jobs/<job>.json 실행
# 오픈 3분 전쯤으로 거는 것을 권장(서버 시각 동기화 → 오픈 60초 전 새 세션 → lead 초 전부터 요청).
# 실행이 끝나면 run.sh 가 등록을 스스로 지움. 취소: ./schedule.sh --cancel <job이름>
set -e
cd "$(dirname "$0")"
DIR="$(pwd)"
if [ "$1" = "--cancel" ]; then
  L="com.namyoung.escape.$2"
  launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/$L.plist"
  echo "취소: $L"; exit 0
fi
JOB="$1"; MO="$2"; DD="$3"; HH="$4"; MI="$5"
[ -f "jobs/$JOB.json" ] || { echo "jobs/$JOB.json 없음"; exit 1; }
[ -n "$MI" ] || { echo "사용법: $0 <job> <월> <일> <시> <분>"; exit 1; }
L="com.namyoung.escape.$JOB"
P="$HOME/Library/LaunchAgents/$L.plist"
mkdir -p logs
cat > "$P" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$L</string>
  <key>ProgramArguments</key><array>
    <string>/bin/bash</string><string>$DIR/run.sh</string><string>$JOB</string><string>$L</string>
  </array>
  <key>StartCalendarInterval</key><dict>
    <key>Month</key><integer>$((10#$MO))</integer><key>Day</key><integer>$((10#$DD))</integer>
    <key>Hour</key><integer>$((10#$HH))</integer><key>Minute</key><integer>$((10#$MI))</integer>
  </dict>
  <key>StandardErrorPath</key><string>$DIR/logs/launchd.err</string>
</dict></plist>
PL
plutil -lint "$P" >/dev/null
launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$P"
echo "등록: $L → $MO/$DD $HH:$MI  (로그: $DIR/logs/$JOB.log)"
