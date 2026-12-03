# 온체인 정책 프로그램 설계 (Anchor) — 아직 빌드·배포하지 않음

이 문서는 데모 다음 단계의 **설계도**입니다. 이 환경에는 Rust·Anchor 툴체인과 프로그램 배포에 필요한 devnet SOL이 없어서 프로그램을 빌드·배포하지 못했습니다. 그래서 컴파일되지 않는 Rust 코드 대신 계정 구조·인스트럭션·검증 항목을 적습니다.

지금 데모(`../index.html`)는 **프로그램 없이** SystemProgram 전송 + Memo 프로그램으로 결제하고, 정책 판정은 지갑 앱(`../lib/policy.js`)이 합니다. 이 문서는 그 판정을 온체인으로 옮길 때의 구조입니다.

## 왜 프로그램으로 옮기는가

지금 구조에서는 비서 앱을 뜯어고치면 한도를 넘길 수 있습니다. 프로그램으로 옮기면 **비서 키가 유출돼도** 프로그램이 거절합니다. 이 차이가 데모데이 질문 3번(“앱 코드면 뚫리는 것 아닌가”)의 답입니다.

## 무엇을 온체인에 두는가

| 대상 | 지금(데모) | 프로그램 도입 후 |
| --- | --- | --- |
| 결제 | 비서 지갑 → 매장 지갑 전송 | **정책 금고(PDA) → 매장** 전송. 비서는 지시만 |
| 정책(한도·허용 매장) | 앱 메모리 + 메모 기록 | `Policy` PDA에 저장, 프로그램이 검사 |
| 오늘 사용액 | 앱이 체인에서 재계산 | `Policy.spent_today` (프로그램이 갱신) |
| 허용 매장 | 앱 상수 | `Merchant` PDA 화이트리스트 |
| 감사 | explorer 메모 | 프로그램 이벤트 + 계정 상태 |

## 계정

```
Policy PDA: seeds = ["policy", owner, agent]
  owner: Pubkey          // 여행자 지갑 (정책 변경·해지 권한)
  agent: Pubkey          // AI 비서 키 (결제 지시 권한만)
  per_tx_limit: u64      // 원 단위
  daily_limit: u64
  spent_today: u64
  day: u32               // KST 기준 일자 (바뀌면 spent_today = 0)
  valid_until: i64
  paused: bool
  merchant_root: [u8; 32]  // 허용 매장 목록의 머클 루트 (목록이 커져도 계정 크기 고정)
  bump: u8

Vault PDA: seeds = ["vault", policy]
  // 여행자가 넣어 둔 예산. 비서 키로는 인출 불가, 프로그램만 전송.

Merchant PDA: seeds = ["merchant", merchant_code]
  authority: Pubkey, code: [u8; 16], active: bool

Receipt PDA: seeds = ["receipt", policy, order_id]
  // 같은 주문번호의 이중 결제를 프로그램이 거절 (중복 결제 차단)
```

## 인스트럭션

1. `open_policy(per_tx_limit, daily_limit, valid_until, merchant_root)`
   - 여행자가 서명. Policy·Vault PDA 생성.
2. `fund_vault(amount)`
   - 여행자가 예산을 넣음. `amount`는 `daily_limit × 일수`를 넘지 않게 제한.
3. `pay_with_policy(order_id, merchant_code, krw, merchant_proof[])`
   - **비서가 서명**, 금고에서 매장으로 전송.
   - 검사: `paused == false` · `now <= valid_until` · `day` 갱신 · `krw <= per_tx_limit` · `spent_today + krw <= daily_limit` · 매장이 `merchant_root`에 포함 · `Receipt` PDA가 없음(중복 아님) · 매장 `active`
   - 성공 시 `spent_today += krw`, `Receipt` 생성, 이벤트 `Paid{policy, merchant, krw, spent_today}`
   - 실패 사유는 Anchor 에러 코드로 돌려주고, 지갑 앱이 그 코드를 그대로 화면에 표시
4. `update_policy(...)` / `revoke()`
   - **여행자만**. 해지하면 비서는 즉시 결제 불가, 남은 예산은 여행자에게 반환.
5. `register_merchant(code)` — 매장 등록(부산 상권 심사 후 활성화).

## 화면과의 연결

- 데모의 `lib/policy.js` 판정 6개 규칙이 그대로 프로그램 검사 항목이 됩니다. 규칙 ID(`perTx`, `daily`, `duplicate`…)를 에러 코드와 1:1로 맞춰 두면, 지금 화면의 차단 사유 문구를 그대로 씁니다.
- 메모에 남기던 `perTx=…|daily=…`는 프로그램 배포 후 `Policy` 계정 읽기로 바뀝니다.

## 테스트 목록 (구현 시)

| 테스트 | 기대 |
| --- | --- |
| 한도 경계값(정확히 daily_limit) | 성공 |
| 한도 +1 | `DailyLimitExceeded` |
| 같은 order_id 두 번 | `DuplicateOrder` |
| 목록 밖 매장 | `MerchantNotAllowed` |
| 만료 후 결제 | `PolicyExpired` |
| 비서가 아닌 키가 pay 호출 | `Unauthorized` |
| 여행자가 아닌 키가 update/revoke | `Unauthorized` |
| 해지 후 결제 | `PolicyRevoked` |
| 날짜가 바뀐 뒤 첫 결제 | `spent_today` 0에서 시작 |
| 금고 잔액 부족 | `InsufficientVault` |

## 구현 순서 (30일 계획)

1. Anchor 프로젝트 생성, `open_policy`/`fund_vault`/`pay_with_policy` 최소 구현
2. 위 테스트를 `anchor test`(localnet)로 통과
3. devnet 배포 후 데모의 결제 경로를 프로그램 호출로 교체
4. `merchant_root`를 부산 상권 목록으로 채우고, 지갑 앱은 목록을 읽기만 하게 변경
