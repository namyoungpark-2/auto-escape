# 네이버 예약 요청 도구

전용 Chrome for Testing(프로필 `.cft-profile`, 디버깅 포트 9335)을 띄워 사람이 네이버에 로그인해 두면,
그 탭 안에서 예약 API 를 조회·기록한다. 쿠키는 브라우저가 붙이고 파일에는 저장하지 않는다.

2026-12-06 00:00 플레이더월드 강남점 「이웃집 또도와」 오픈 때 처음 썼다. 아래는 그때 확인한 사실이다.

## 파일

| 파일 | 하는 일 | 상태 |
|---|---|---|
| `start.sh` | 전용 브라우저 띄우기 | 정상 |
| `slots.mjs` | 날짜별·시간별 `slotId` 조회 | 정상 (실측) |
| `record.mjs` | 모든 네이버 탭의 API 요청·응답을 파일에 기록 | 정상 (실측) |
| `sniff.mjs` | 탭을 새로고침하며 예약 API 만 찍어 보기 | 정상 |
| `book.mjs`, `submit-lib.mjs` | 오픈 전에는 조회만, 서버 기준 오픈 직후에 도착하도록 `submitBooking` 1건 (실예약). 거절이면 3.3초 뒤 재시도. `--dry` 로 예행연습 | 단발 방식(12/12 수정). 실전 미검증 |
| `book-v1-parallel.mjs` | 12/12 00:00 에 쓴 0.1초 연타판 | **쓰지 말 것** (3초 락에 걸림) |
| `once.mjs` | 지금 열려 있는 회차에 `submitBooking` 1건 (실예약) | 정상 (12/18 세이코 10:20 성공) |
| `duptest.mjs`, `duptest2.mjs` | 미오픈 상품으로 `Duplicated` 락 측정 | 정상 |
| `state.mjs` | 상품 페이지의 `window.__APOLLO_STATE__` 에서 업체·상품 정보 읽기 | 정상 |
| `intercept.mjs` | 화면이 보내는 `submitBooking` 을 가로채 저장하고 서버로는 안 보냄 | 가로채기까지만 확인 |
| `run-midnight.sh` | 12/12 00:00 채널27 실행 묶음 (예약 → 슬롯 번호 전후 비교) | |
| `fire.mjs` | 오픈 시각에 조회 연타 → 날짜·시간·다음 자동 클릭 | **클릭 부분 고장, 그대로 쓰지 말 것** (아래) |
| `send.mjs`, `request.json` | 임의 요청 1건 보내기 (처음 만든 nlog 통계 요청용) | 예약과 무관 |
| `hourly.json`, `headers.json` | `hourlySchedule` 쿼리 원문, `x-booking-*` 헤더 | 화면 요청에서 떠 온 것 |
| `capture-*.log` | 기록 결과. **이름·전화번호·네이버 ID 가 들어 있으니 밖에 내보내지 말 것** | |

Node 22 이상 필요(내장 WebSocket): `NODE=$(ls -d ~/.nvm/versions/node/v22*/bin/node | tail -1)`

## 예약 API 흐름

모두 `POST https://booking.naver.com/graphql?opName=<이름>` (모바일 `m.booking.naver.com` 도 구조·헤더 동일).

| 단계 | opName | 얻는 것 |
|---|---|---|
| 회차 조회 | `hourlySchedule` | 회차별 `slotId`, `scheduleId`, 시작 시각, 예약 수/정원, 가격(`priceId`) |
| 시간 선택 | `Slot`, `option` | 좌석·추가 옵션 (두 업체 모두 없음) |
| 신청서 열기 | `account` | **`csrfToken`** |
| 신청서 열기 | `bookingRequestSupply` | 이름, **전화번호 해시**(`unmaskedSha512Hex`) |
| 확정 | `submitBooking` (mutation) | `bookingId` + 네이버페이 결제 주소 |
| 결제 | `orders.pay.naver.com/order/checkout/easybooking/<id>` | 사람이 결제 |

- `csrfToken` 과 전화번호 해시는 회차와 무관해서 오픈 전에 미리 받아 둘 수 있다.
- `submitBooking` 에서 회차를 가리키는 값: `slotId`, `startDate`/`endDate`, `startDateTime`(UTC), `startMinute`/`endMinute`(자정부터 분), `priceTypeJson`(안에 `priceId`·`slotId`).
- 업체마다 다른 값: 업체·상품 이름과 주소, `customFormInputJson`(유의사항 문항과 답), `refundPolicyId`, `termsVersion`.
- `submitBooking` 이 성공하면 자리가 잡히고 결제는 그 다음이다. 미결제 시 처리 코드(`uncompletedBookingProcessCode: UC01`)가 있어 결제를 안 끝내면 취소될 수 있다.
- 실제 요청 원문은 `capture-2026-12-12.log` 의 `opName=submitBooking` 부분.

## slotId 가져오기

`hourlySchedule` 에 `businessId`, `bizItemId`, `startDateTime`, `endDateTime` 을 넣는다. 날짜 범위를 벌리면 요청 1번으로 여러 날이 온다.

```bash
$NODE slots.mjs --biz=843881 --item=4977602 --from=2026-12-06 --days=14          # 날짜별 한 줄
$NODE slots.mjs --biz=843881 --item=4977602 --from=2026-12-06 --days=14 --range  # 요청 1번
```

출력 `11:30=1377607635(0/0)` = 시간=slotId(예약 수/정원). 정원 0 은 아직 판매 전.

업체에 따라 미리 보이는지가 다르다.

| 업체 / 상품 | 미오픈 날짜의 slotId |
|---|---|
| Dolphin (`843881` / `4977602`) | **미리 나온다** (정원 0 으로 표시). 오픈 전 확보 가능 |
| 이웃집 또도와 (`999864` / `5399654`) | **안 나온다** (`hourly: null`). 12/12 회차는 23:50 에 없다가 23:59:54 에 나타남 → 오픈 직전 반복 조회 필요 |

slotId 는 날짜마다 대체로 1씩 늘지만 건너뛰는 곳이 있어 계산으로 추정하면 안 된다.

## 12/6 00:00 오픈 때 있었던 일

- 서버 시계는 PC 보다 약 110~150ms 빨랐다 (`Date` 헤더로 측정).
- 12/12 11:35 는 23:59:54 에 0/1 이었고 **00:00:02 에 이미 1/1** 이었다. 화면을 눌러서는 못 잡는 속도다.
- `fire.mjs` 의 결함 두 가지:
  1. 시간 버튼(`GridSlotPicker__btn_time`, 글자 "오전 11:35")을 찾지 못해 날짜만 누르고 멈췄다.
  2. 사람이 같은 탭에서 신청서(`/request`)로 넘어가면 "다음 버튼이 없다 = 아직 안 열렸다"로 오판해 새로고침했다. 사람의 예약 시도를 세 번 튕겨냈다.
- 오픈 뒤 화면 구조: 날짜 `MonthCalendar__calendar_date`(선택 불가 `unselectable`), 시간 `GridSlotPicker__btn_time`(마감 `unselectable`), 다음 `NextButton__btn_next`.

## 다음에 만든다면

화면 클릭 대신 API 로 간다: 오픈 전에 `account`·`bookingRequestSupply` 로 `csrfToken`·해시를 받아 두고,
`hourlySchedule` 에 원하는 회차가 보이는 즉시 `submitBooking` 을 보낸 뒤 응답의 결제 주소를 탭에 띄운다.
확인이 남은 것: `csrfToken` 의 유효 시간, 오픈 전에 보낸 `submitBooking` 이 어떻게 거절되는지, 다른 업체의 `submitBooking` 본문 차이(아직 1건만 수집).
`submitBooking` 은 실제 예약을 만들므로 회차마다 사용자 승인을 받고 보낸다.

## submitBooking 본문 조립 규칙 (2026-12-11 화면 코드에서 확인)

화면 코드 `mobile_components_Booking_Business_shared_bizItem_request_SubmitButton_index_tsx.*.chunk.js` 의 조립 함수를 그대로 옮긴 것이 `submit-lib.mjs` 의 `buildInput`.

- 업체·상품 값은 상품 페이지의 `window.__APOLLO_STATE__['Business:<id>']`, `['BizItem:<id>_…']` 에 다 있다 (별도 조회 불필요).
- 신청서 문항은 **업체**의 `customFormJson` 에 있고, 각 문항에 `value`·`originalValue` 를 붙여 `customFormInputJson` 으로 보낸다. 선택지가 여럿인 필수 문항은 사람이 정해야 한다 (`--answer="제목 일부=값"`).
- 네이버페이를 쓰는 상품(`isNPayUsed` + `nPayRegStatusCode: PA01`)만 `paymentSettingJson`·`naverPayBackUrl` 이 채워지고 응답이 결제 주소다. 아니면 `paymentSettingJson: null`, `bookingConfirmCode` 는 상품 값(없으면 업체 값).
- `termsVersion` 은 화면 코드의 `srvAgrVer` 마지막 값. 화면이 새로 배포되면 바뀔 수 있다.
- 상품의 `bookableSettingJson.openDateTime` 은 매일 그날 00:00 으로 굴러간다 (채널27·또도와 모두) → 새 날짜는 자정에 열린다.

## 채널27 버터플라이점 (업체 1498729)

지도 장소 2009700690. 상품: 붐붐박사의 폭죽놀이 유토피아 `7193259`, 사요나라 세이코 `7094790`, 채널27 `7531350`(2027-05 오픈 예정 자리표시자).
네이버페이 없음(예약금 33,000원 계좌 입금, 예약 후 10분 내), 즉시 확정(`CF01`), 위약금 있음. 필수 문항 "참여인원 설정"(2~5인).
오픈 전 날짜는 `hourly: null` 이라 slotId 를 미리 알 수 없다. 오픈 전 슬롯 번호는 `snapshots/` 에 저장.

## 12/12 00:00 채널27 실전 결과 (12/18 붐붐 19:20, 세이코 19:00) — 둘 다 실패

- 12/18 회차는 **오픈 10초 전(23:59:50) 첫 조회에 이미 0/1 로 보였다** (그 전 언제부터인지는 미측정). slotId 는 오픈 전에 확보 가능.
- 오픈 전 `submitBooking` 응답: 첫 요청은 `BizItem is not opened.`, 이후 같은 계정의 요청은 거의 전부 `Duplicated`.
  두 상품이 같은 계정이라 서로의 요청에도 걸린 것으로 보인다(세이코 첫 요청부터 `Duplicated`). **추정: 계정 단위 중복 요청 잠금.**
- 자정 뒤에도 00:00:00.5 까지 `Duplicated` 가 이어졌고, 붐붐 1건(00:00:00.201 발송)만 `RT47`(의미 미확인, 419ms 걸린 걸 보면 실제 처리까지 간 듯), 00:00:00.6 부터는 전부 HTTP 429.
- 00:00:09 에 두 회차 모두 1/1 (남이 잡음). 내 예약 목록에 12/18 건 없음. 요청 99건씩, 응답 99건씩 전부 거절로 확인.
- 교훈: **오픈 전에 미리 쏘면 `Duplicated` 잠금에 걸려 정작 자정 요청이 심사도 못 받는다.** 다음에는 오픈 전 발사 금지,
  자정 직후 1건(많아야 0.3~0.5초 간격 2~3건), 같은 계정으로 두 상품 동시 금지(계정을 나누거나 하나만). 0.1초 연타는 429 를 부른다.
- slotId: 12/17→12/18 사이 약 73만 차이, 세이코는 하루 안에서도 번호가 하나 건너뜀(…197 → …199). 계산으로 추정 불가.

## `Duplicated` 락 실측 (12/12 00:15, 미오픈 상품 7531350 대상 `duptest.mjs`·`duptest2.mjs`, 기록 `duptest.log`)

- `submitBooking` 이 한 번 심사받으면(거절 `BizItem is not opened.` 포함) **그 계정은 약 3초 동안 다음 요청이 전부 `Duplicated`**.
  실측: 1.5·2.0·2.5·3.0초 뒤 발송분은 `Duplicated`, 3.5초 뒤는 다시 심사됨. 자정 로그의 심사 간격(3.05초·4.0초·3.05초)과 일치.
- 응답을 받고 바로 보내도(직렬) `Duplicated`. 겹쳐 보내면 먼저 닿은 1건만 심사. `Duplicated` 로 튕긴 요청은 락을 연장하지 않는다.
- 락은 상품이 달라도 걸린다(자정에 붐붐·세이코가 서로 막음) → 계정 단위로 추정.
- 결론: 오픈 3초 전부터는 확정 요청 금지, 정각 직후 1건이 전부. 일찍 닿아 `not opened` 를 받으면 3초간 끝. 성공·RT47 뒤에도 락이 걸리는지는 미확인.
- 화면에서 만든 예약 본문 그대로 네이버페이 없는 업체에 통함: `once.mjs` 로 세이코 12/18 10:20 예약 성공(632ms).

## book.mjs 단발 방식 (12/12 수정)

```bash
caffeinate -is $NODE book.mjs --biz=1498729 --item=7193259 --date=<날짜> --time=19:20 --open=<오픈시각+09:00> --answer="참여인원=3인"
```

- 오픈 80초 전: 서버 시계 30초 측정(오차 ±40ms 안팎이 한계 — 왕복 시간의 절반 이하로는 못 줄임, 최소 왕복으로 편도 추정)·토큰 갱신. 30초 전부터 1초마다 조회만, 0.4초 전 마지막 조회.
- 확정 요청은 서버 기준 `오픈 + aim ms`(기본 20, `--safe` 면 시계 오차+10 이상) 도착 겨냥 1건. `not opened`·`Duplicated`·알 수 없는 오류면 그 발송 3.3초 뒤 재시도(`--retries=2`), `RT**`·429 면 중단.
- **한 계정으로 두 상품을 동시에 돌리지 말 것** (락이 계정 단위로 보임). `run-midnight.sh` 는 옛 방식이라 그대로 쓰면 안 된다.
- 조회(`hourlySchedule`)는 락을 걸지 않는다: 조회가 날아가는 중(0ms·30ms 뒤, 5건 동시, 다른 상품 조회)에 보낸 확정 요청도 정상 심사됨 (`duptest3.mjs`).
- `--then=상품@HH:MM`: 첫 예약이 **성공했을 때만** 같은 업체·날짜의 두 번째 상품을 바로 1건 보낸다 (`Duplicated` 면 3.3초 뒤 재시도). 12/13 00:00 에 붐붐 12/19 19:20 → 세이코 19:00 으로 첫 실전 (`midnight-1213.out`).

### `--extra=N --gap=MS` (2026-12-12 추가)

겨냥한 1건 뒤에 `gap` ms 간격으로 `N` 건을 응답을 기다리지 않고 더 보낸다 (첫 차례에만). 서버가 밀려 요청마다 지연이 달라져도 오픈 뒤에 닿은 것 중 가장 빠른 1건이 심사받게 하려는 것. 나머지는 `Duplicated` 로 튕기고 락을 늘리지 않는다(실측). 성공 응답이 오면 남은 추가 발은 보내지 않는다. 겨냥한 1건이 오픈 전에 닿으면(`not opened`) 추가 발도 전부 락에 걸리므로 이 옵션으로는 구제되지 않는다. 이전 단발판 백업: `book-v2-single.mjs`.

## 12/13~12/15 실전에서 확인한 것

- **락은 계정 단위**: 서로 다른 계정은 동시에 보내도 각각 정상 심사된다(`duptest4.mjs`·`duptest5.mjs`). 같은 계정은 창·프로필이 달라도 락을 공유한다. 그래서 계정마다 브라우저를 따로 띄우고(`PORT=9336 node book.mjs …`, 프로필 `.cft-profile2`) 한 계정에 한 상품씩 건다.
- **추가 발(`--extra=2 --gap=100`)은 무해**: 뒤따라간 요청은 전부 `Duplicated` 로 튕기고 첫 발을 방해하지 않는다.
- **오픈 +20ms 도착 겨냥**: 세이코는 이틀 연속 성공, 붐붐은 +20ms·+10ms 모두 `RT47`(재고 없음)로 늦었다.
- **오픈 전 발송이 통한다(12/15)**: 붐붐을 두 계정으로 걸어 오픈 0.2초 전 발송(`--send=-200`, 도착 추정 −166ms)은 성공, 0.1초 전 발송은 `RT47`. 서버는 오픈 여부를 도착 순간이 아니라 처리 도중(응답 290~470ms)에 검사하는 것으로 보인다. 얼마나 더 일찍까지 되는지는 미확인.
- `InvalidBookingUser` = 실명 미인증 계정. 인증 직후에는 브라우저를 껐다 켜야 예약 서버에 반영된다.

## 그 밖의 도구

| 파일 | 하는 일 |
|---|---|
| `book.mjs --send=MS` | 도착 겨냥 대신 오픈 기준 발송 시각을 직접 지정 (음수 = 오픈 전) |
| `watch.mjs` | 취소 자리 감시(기본 5초 간격). 자리가 나면 확정 요청 1건 |
| `inspect.mjs` | 상품 오픈 설정·회차 조회(조회만) |
| `whoami.mjs`, `acctcheck.mjs`, `logincheck.mjs` | 창별 로그인·실명 인증·연락처 확인 |
| `adjust.mjs`, `tonight.sh` | 다른 업체로 먼저 시험한 뒤 겨냥 값을 보정해 본 실행으로 넘기는 야간 자동 진행 |
| `book-v1-parallel.mjs`, `book-v2-single.mjs`, `book-v3-extra.mjs` | 이전 판 백업. v1 은 쓰지 말 것 |

실행 기록(`*.log`, `*.out`)과 요청 본문(`*-input.json`)에는 예약자 정보가 들어가므로 저장소에 올리지 않는다(`.gitignore`).
