# KeyEscape

키이스케이프 예약 도우미(Tkinter). Mac은 로컬에서 빌드하고, Windows 단일 exe는 GitHub Actions로 만든다.

## 실행에 필요한 것
- Google Chrome
- 인터넷 연결(첫 실행 때 chromedriver를 자동으로 내려받는다. 사내망·프록시에서는 실패할 수 있다)
- 예약자 정보는 홈 폴더의 `.keyescape_gui.json`에만 저장된다. 저장소와 실행 파일에는 들어가지 않는다.
- Mac 빌드는 Apple Silicon 전용이고, 빌드한 Mac과 같은 macOS 버전 이상에서만 실행된다.

## 사용법

### 실행
- 실행 파일: Mac은 `KeyEscape.app`, Windows는 `KeyEscape.exe`를 연다.
- 소스로 실행(Python 3.12, Tk 필요):

      cd keyescape
      python3 -m venv .venv
      .venv/bin/pip install -r requirements.txt
      .venv/bin/python app.py

### 바로 예약 (이미 열린 날짜)
1. **지점 → 테마 → 날짜**를 차례로 고른다.
2. **시간** 목록에서 시각을 고른다. `(마감)`이 붙은 시각은 고를 수 없다.
3. 예약자 정보를 적는다.
   - **이름**(예: 김또깡), **휴대폰**(예: 010-1234-5678)
   - **인원**을 고르면 **금액**이 자동으로 채워진다. 못 채우면 직접 입력한다.
4. **이용약관·개인정보 수집에 동의**에 체크하고 **예약**을 누른다.
5. 확인 창에서 내용을 보고 **예**를 누른다. 크롬이 떠서 캡차 토큰을 받은 뒤 예약을 보낸다.
6. 결제는 무통장 입금이다. 입금해야 예약이 확정된다. **쓰지 않을 예약은 꼭 취소한다.**
   입금하지 않은 예약이 쌓이면 사이트에서 온라인 예약을 막을 수 있다.

### 예약 대기 (오픈 시각에 자동 예약)
지점마다 정해진 시각에 며칠 뒤 날짜가 새로 열린다(예: LOG_IN 1은 매일 10:00에 7일 뒤 날짜).
예약 대기는 그 시각에 맞춰 예약을 보낸다.

1. **지점 → 테마**를 고른 뒤, **날짜** 목록 맨 아래 **`YYYY-MM-DD (요일) · HH:MM 오픈 대기`** 항목을 고른다.
2. **시간** 목록에서 원하는 시각을 고른다.
   - 시간 목록은 같은 요일에 조회한 기록에서 나온다. 기록이 없으면 "같은 요일 기록이 없습니다"가 뜬다.
     그 요일 날짜를 날짜 목록에서 한 번 조회하면 기록이 쌓인다.
3. 예약자 정보와 동의를 채우고 **예약 대기**를 누른다. 확인 창의 기록 날짜와 시간표 번호를 확인하고 **예**를 누른다.
4. 오픈 시각 **100초 전**에 크롬이 뜬다. 버튼은 그보다 몇 분, 몇 시간 일찍 눌러 두어도 된다.
   - **크롬 창을 닫지 않는다.**
   - **그림 문제(신호등 고르기 등)가 뜨면 직접 푼다.** 그동안 프로그램은 자동 클릭을 멈춘다.
5. 오픈 1초 전부터 0.2초 간격으로 여러 번 보내고, 정각에 한 번 더 보낸다. 결과는 창으로 알려 준다.
   - 토큰을 1개만 받았으면 정각 이후 오픈을 확인한 뒤 한 번 보낸다.
6. 대기 중에는 상태 줄에 남은 시간이 보인다. 그만두려면 **대기 취소**를 누른다. 보내기 시작한 뒤에는 취소할 수 없다.

주의
- 대기는 프로그램이 켜져 있고 PC가 깨어 있을 때만 동작한다. 절전 모드를 끄거나 화면 잠금만 쓴다.
- 결과는 확인 문자나 사이트의 예약 조회 페이지에서 꼭 다시 확인한다.

### 창 여러 개 띄우기
- 최대 5개까지 동시에 띄워서 서로 다른 예약 대기를 걸 수 있다. 창마다 토큰용 크롬을 따로 쓴다.
- 두 번째 창부터는 제목에 `(창 2)`처럼 번호가 붙고, 로그 줄 앞에 `[창2]`가 붙는다.
- 처음 쓰는 창은 그림 문제가 더 자주 뜰 수 있다.

### 그 밖의 기능
- **새로고침**: 지금 고른 단계(시간표 > 날짜 > 테마 > 지점)부터 다시 불러온다.
- **이 PC에 예약자 정보 저장**: 체크하면 다음 실행 때 이름과 휴대폰이 채워진다. 평문 파일이니 공용 PC에서는 쓰지 않는다. 체크를 풀고 예약하면 파일을 지운다.

### 프로그램이 만드는 파일 (모두 홈 폴더)
| 파일 | 내용 |
|---|---|
| `~/.keyescape_wait.log` | 예약·예약 대기 로그. 문제가 생기면 이 파일을 본다 |
| `~/.keyescape_slots.json` | 시간표를 조회할 때마다 쌓이는 회차 번호 기록(예약 대기가 쓴다) |
| `~/.keyescape_gui.json` | 저장을 체크했을 때만 생기는 예약자 정보 |
| `~/keyescape_tok`, `~/keyescape_tok2` … | 토큰용 크롬 사용자 폴더(창마다 하나) |

## Mac 빌드
    cd keyescape
    ./build_mac.sh
결과물은 `keyescape/dist/KeyEscape.app`과 `keyescape/dist/KeyEscape-mac-arm64.zip`이다. Homebrew `python@3.12`와 `python-tk@3.12`가 필요하다. 다른 Python을 쓰려면 `PYTHON=/경로/python3.12 ./build_mac.sh`로 실행한다.

## Windows exe 만들기와 받기
GitHub에 올린 뒤(`git push`) 빌드를 실행하고 결과를 받는다.

    cd ~/escape
    gh workflow run build-windows.yml
    sleep 10
    RUN=$(gh run list --workflow build-windows.yml --limit 1 --json databaseId --jq '.[0].databaseId')
    gh run watch "$RUN" --exit-status
    gh run download "$RUN" --name KeyEscape-windows --dir keyescape/dist-win

웹에서는 저장소 → Actions → build-windows → Run workflow를 누른다. 끝나면 실행 페이지 아래 Artifacts에서 받는다.

## 처음 열 때 경고
- Mac(다른 기기로 옮긴 경우): 시스템 설정 → 개인정보 보호 및 보안 → "그래도 열기"를 누른다. 또는 `xattr -dr com.apple.quarantine KeyEscape.app`을 실행한다.
- Windows: "Windows의 PC 보호" 창에서 추가 정보 → 실행을 누른다. 백신이 오탐하면 예외로 등록한다.

## 테스트
    cd keyescape
    python -m unittest test_reserve test_reserve_wait

## 파일
| 파일 | 역할 |
|---|---|
| `app.py` | 화면(Tkinter). 실행: `python app.py` |
| `reserve.py` | 바로 예약 |
| `reserve_wait.py` | 오픈 시각 예약 대기(겹쳐 보내기) |
| `captcha.py` | reCAPTCHA 토큰용 크롬. 단독 실행하면 토큰 발급 진단 |
| `api.py` | 키이스케이프 지점·테마·시간표·금액 조회. 단독 실행하면 전체 시간표를 `keyescape.json`으로 저장 |
| `test_reserve.py`, `test_reserve_wait.py` | 테스트(네트워크 없이 동작) |
