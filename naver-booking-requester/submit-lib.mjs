// submitBooking 본문을 화면 코드(SubmitButton 청크의 조립 함수)와 같은 규칙으로 만든다.
// 재료: 업체·상품(window.__APOLLO_STATE__), 회차(hourlySchedule), 계정(account: csrfToken), 연락처(bookingRequestSupply).
import { readFileSync } from 'node:fs';

const dir = new URL('.', import.meta.url);
const load = (f) => JSON.parse(readFileSync(new URL(f, dir), 'utf8'));
export const headers = (() => { const h = load('./headers.json'); delete h.baggage; delete h['sentry-trace']; return h; })();
const queries = { hourlySchedule: load('./hourly.json'), account: load('./q-account.json'), bookingRequestSupply: load('./q-bookingRequestSupply.json'), submitBooking: load('./q-submitBooking.json') };
const TERMS_VERSION = '20260831'; // 화면 코드의 srvAgrVer 마지막 값 (2026-12-11 확인)

// 탭 안에서 GraphQL 호출 (쿠키는 브라우저가 붙인다). { status, json | text } 를 돌려준다.
export async function gql(c, op, variables) {
  const body = JSON.stringify({ operationName: op, variables, query: queries[op].query });
  const r = await c.evaluate(`fetch('/graphql?opName=${op}',{method:'POST',credentials:'include',headers:${JSON.stringify(headers)},body:${JSON.stringify(body)}}).then(async r=>({status:r.status,text:await r.text()}),e=>({status:0,text:String(e)}))`);
  try { r.json = JSON.parse(r.text); } catch { /* text 만 남긴다 */ }
  return r;
}
export const hourly = async (c, biz, item, date) => (await gql(c, 'hourlySchedule', { scheduleParams: { businessId: biz, bizItemId: item, businessTypeId: 12, startDateTime: `${date}T00:00:00+09:00`, endDateTime: `${date}T00:00:00+09:00` } })).json?.data?.schedule?.bizItemSchedule?.hourly ?? null;
export const account = async (c) => (await gql(c, 'account', {})).json?.data?.account;
export const supply = async (c, biz, item) => (await gql(c, 'bookingRequestSupply', { bookingRequestSupplyInput: { isBusinessGroupOrder: false, businessId: biz, bizItemId: item } })).json?.data?.bookingRequestSupply;

function userAgentJson(raw) { // 화면은 UA 분석기를 쓴다. 맥 크롬에서 실제로 보낸 값과 같게 만든다.
  const mac = raw.match(/Mac OS X ([\d_]+)/);
  return mac ? { raw, os: 'Mac OS', os_version: mac[1].replaceAll('_', '.'), device: 'Macintosh' } : { raw, os: '', os_version: '', device: '' };
}

// formAnswers: { '문항 제목에 들어가는 글자': '고를 값' }. 선택지가 하나뿐인 필수 문항은 자동으로 그 값을 고른다.
export function buildInput({ business: a, bizItem: d, slot, account: acc, supply: sup, ua, href, formAnswers = {} }) {
  const isNPay = Boolean(d.isNPayUsed) && a.nPayRegStatusCode === 'PA01';
  const strip = ({ __typename, ...o }) => o; // eslint-disable-line no-unused-vars
  const priceTypeJson = slot.prices.map(({ __typename, ...p }, i) => ({ __typename, ...p, bookingCount: i === 0 ? 1 : 0 }));
  const price = priceTypeJson.reduce((s, p) => s + (p.bookingCount ? p.price * p.bookingCount : 0), 0);
  const customFormInputJson = (a.customFormJson ?? []).map((f) => {
    const key = Object.keys(formAnswers).find((k) => f.title.includes(k));
    let value = key ? formAnswers[key] : undefined;
    if (value === undefined && f.options?.length === 1) value = f.options[0].value;
    if (value === undefined && f.required === 'y') throw new Error(`필수 문항의 답이 없습니다: ${f.title}`);
    if (value !== undefined && f.options && !f.options.some((o) => o.value === value)) throw new Error(`"${f.title}" 에 없는 선택지: ${value} (가능: ${f.options.map((o) => o.value).join(', ')})`);
    return value === undefined ? f : { ...f, value, originalValue: value };
  });
  const start = new Date(slot.unitStartDateTime);
  const kst = new Date(start.getTime() + 9 * 3600e3);
  const minute = kst.getUTCHours() * 60 + kst.getUTCMinutes();
  const date = kst.toISOString().slice(0, 10);
  const paymentSettingJson = { ...(isNPay ? d.paymentSettingJson : null) };
  return {
    businessTypeId: a.businessTypeId, isNPayUsed: d.isNPayUsed, businessId: a.businessId,
    businessName: a.rawNames.name, serviceName: a.rawNames.serviceName, businessAddressJson: strip(a.addressJson),
    bookingTimeUnitCode: a.bookingTimeUnitCode, translateStatusJson: a.translationStatusJson,
    bizItemId: d.bizItemId, bizItemName: d.name, isPeriodFixed: d.isPeriodFixed, bizItemAddressJson: strip(d.addressJson), isSeatUsed: d.isSeatUsed,
    uncompletedBookingProcessCode: a.uncompletedBookingProcessCode, uncompletedBookingRefundRate: a.uncompletedBookingRefundRate,
    language: 'ko', userAgentJson: userAgentJson(ua), bookingCount: 1, price, priceTypeJson,
    name: sup.contact.requesterNameItem.supplyValue,
    contactSupplyReuseRequest: { requesterPhoneNumberItem: { isReusingSupply: true, unmaskedSha512Hex: sup.contact.requesterPhoneNumberItem.unmaskedSha512Hex, hashVersion: sup.hashVersion } },
    customFormInputJson, termsVersion: TERMS_VERSION, isSmsAlarm: acc.isSmsAlarm, csrfToken: acc.csrfToken,
    optionCategories: [], isPostPayment: false, slotId: slot.slotId, startMinute: minute, endDate: date, bizItemPrice: price,
    slotName: slot.name ?? '', hasVisitor: false, paymentSettingJson: Object.keys(paymentSettingJson).length ? paymentSettingJson : null, extraFeeJson: {},
    nPayRegStatusCode: a.nPayRegStatusCode ?? a.nPayErrorStatus?.originCode, startDate: date, hourBit: '',
    startDateTime: start.toISOString(), endDateTime: start.toISOString(), endMinute: minute,
    refundPolicyId: a.refundPolicy ? String(a.refundPolicy.refundPolicyId) : a.refundPolicy,
    businessThumbImage: a.businessResources?.[0]?.resourceUrl, isAgency: (a.agencies?.length ?? 0) > 0, bizItemThumbImage: d.resources?.[0]?.resourceUrl,
    bookingCondition: '', bookingConfirmCode: isNPay ? 'CF01' : d.bookingConfirmCode || a.bookingConfirmCode,
    naverPayBackUrl: isNPay ? href : '', isAdminBooking: false, globalTimezone: 'Asia/Seoul', bookingOptionJson: [], birthday: null, todayDealRate: null,
  };
}
export const submit = (c, input) => gql(c, 'submitBooking', { input });
