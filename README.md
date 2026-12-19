# auto-escape

방탈출 예약 도우미 — 키이스케이프·제로월드 다이브·둠이스케이프·비트포비아 던전을 한 프로그램(`AutoEscape.exe`)의 탭으로 씁니다.

## 준비물

- **Windows** 컴퓨터, 인터넷 연결
- **Google Chrome**: 키이스케이프·제로월드 다이브·비트포비아 던전에 필요합니다(둠이스케이프는 불필요).

## 내려받기

1. **https://github.com/namyoungpark-2/auto-escape/releases** 에 들어갑니다.
2. 맨 위(최신, `Latest` 표시) 릴리스의 **Assets**에서 **`AutoEscape.exe`** 를 눌러 받습니다.
   - `AutoEscape-windows.zip`은 같은 프로그램을 압축해 둔 것입니다. 받지 않아도 됩니다.
3. 받은 `AutoEscape.exe`를 바탕화면 등 편한 곳에 둡니다.

> 브라우저가 "흔히 다운로드되는 파일이 아닙니다"라고 막으면, 다운로드 목록에서 **…** → **유지**(또는 **계속**)를 누릅니다.

새 버전이 나오면 같은 곳에서 다시 받아 덮어쓰면 됩니다. 예약자 정보와 기록은 그대로 남습니다.

## 첫 실행 경고

받은 파일을 더블클릭하면 됩니다. 처음 열 때 경고 창이 뜰 수 있습니다. 개인이 만든 프로그램이라 뜨는 것이니 아래처럼 열어 주세요.

- "Windows의 PC 보호" 창이 뜨면 **추가 정보** → **실행**을 누릅니다.
- 백신 프로그램이 막으면 예외(허용)로 등록합니다.

## 브랜드 고르기

- 창 위의 **탭**(키이스케이프 / 제로월드 다이브 / 둠이스케이프 / 비트포비아 던전)으로 브랜드를 고릅니다. 처음 고르는 탭은 그때 불러옵니다.
- 예약 대기를 걸어 둔 채 다른 탭으로 옮겨도 대기는 계속됩니다.
- 창을 닫을 때는 진행 중인 브랜드마다 확인 창이 뜹니다. 한 탭에서 **예**를 누르면 그 대기는 바로 취소되니, 다른 탭에서 **아니오**를 눌러도 되살아나지 않습니다.

## 사용 설명서

- [키이스케이프](keyescape/README.md)
- [제로월드 다이브](zero-dive/README.md)
- [둠이스케이프](doom-escape/README.md)
- [비트포비아 던전](xdungeon/README.md)

네이버 예약은 따로 뽑는 단독 프로그램(`NaverBooking.exe`)입니다: [네이버 예약 도우미](naver-booking/README.md)

## 개발자용

- 실행: `python app.py`
- 테스트: 각 폴더에서 `python -m unittest ...`, 저장소 최상단에서 `python -m unittest test_app`
- 빌드·릴리스: [keyescape/DEVELOP.md](keyescape/DEVELOP.md)
- 플레이33·지구별 오픈 시각 예약(Mac 명령줄, 앱과 별개): [api-booker/README.md](api-booker/README.md)
- 네이버 예약 도우미(단독 프로그램)의 구조와 설계 배경: [docs/architecture/naver-booking-app.md](docs/architecture/naver-booking-app.md)
- 네이버 예약 도우미의 첫 요청 시점 자동 조정과 여러 계정: [docs/architecture/naver-booking-auto-timing.md](docs/architecture/naver-booking-auto-timing.md)
- 네이버 예약 오픈 시각 예약의 Mac 명령줄판(도우미의 원본, 예약 API 실측 기록): [naver-booking-requester/README.md](naver-booking-requester/README.md)
