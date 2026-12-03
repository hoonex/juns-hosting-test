#!/usr/bin/env python3
"""지출 정책 엔진 단위 테스트 — lib/policy.js를 QuickJS로 실제 실행한다.

브라우저와 같은 코드를 그대로 돌리므로, 화면에서 쓰는 판정 규칙이 테스트와 어긋나지 않는다.

    python3 tools/test_policy.py
"""
import json
import pathlib
import sys

import quickjs

ROOT = pathlib.Path(__file__).resolve().parent.parent
POLICY_JS = ROOT / "lib" / "policy.js"
POLICY_JSON = ROOT / "policy.json"


def build_ctx():
    ctx = quickjs.Context()
    ctx.eval(POLICY_JS.read_text(encoding="utf-8"))
    return ctx


def evaluate(ctx, policy, order, state, now):
    payload = json.dumps({"policy": policy, "order": order, "state": state, "now": now})
    js = f"""
    (function () {{
      const input = {payload};
      const r = PADO.evaluate(input.policy, input.order, input.state, input.now);
      return JSON.stringify({{ok: r.ok, rule: r.rule, label: r.label, spentAfter: r.spentAfter, remainingAfter: r.remainingAfter}});
    }})()
    """
    return json.loads(ctx.eval(js))


def main() -> int:
    policy = json.loads(POLICY_JSON.read_text(encoding="utf-8"))
    ctx = build_ctx()
    now = 1796266800000  # 2026-12-03 12:00 KST 고정 시각
    cases = []

    def case(name, order, expected_ok, expected_rule, state=None, pol=None):
        cases.append((name, order, expected_ok, expected_rule, state or {"spentToday": 0, "recent": []}, pol or policy))

    def order(merchant, krw, category="food"):
        return {"merchant": merchant, "krw": krw, "category": category, "at": now}

    case("정책 안 결제", order("HAEUNDAE-01", 15000), True, None)
    case("건당 한도 경계값(2만원)", order("HAEUNDAE-01", 20000), True, None)
    case("건당 한도 초과", order("GWANGALLI-02", 45000, "leisure"), False, "perTx")
    case("허용 목록 밖 매장", order("SEOUL-ONLINE-09", 12000, "online"), False, "merchant")
    case("허용 업종 아님", order("HAEUNDAE-01", 12000, "online"), False, "category")
    case("하루 한도 경계값(3만+2만)", order("HAEUNDAE-01", 20000),
         True, None, {"spentToday": 30000, "recent": []})
    case("하루 한도 초과(4.3만+2만)", order("GWANGALLI-02", 20000, "leisure"),
         False, "daily", {"spentToday": 43000, "recent": []})
    case("중복 결제(30초 전 같은 결제)", order("NAMPO-03", 8000, "cafe"),
         False, "duplicate", {"spentToday": 8000, "recent": [{"merchant": "NAMPO-03", "krw": 8000, "at": now - 30000}]})
    case("같은 결제라도 5분 전이면 통과", order("NAMPO-03", 8000, "cafe"),
         True, None, {"spentToday": 8000, "recent": [{"merchant": "NAMPO-03", "krw": 8000, "at": now - 300000}]})
    case("위임 만료", order("HAEUNDAE-01", 15000), False, "expired",
         {"spentToday": 0, "recent": []},
         dict(policy, validUntil="2026-12-01T23:59:59+09:00"))

    failed = 0
    for name, o, exp_ok, exp_rule, state, pol in cases:
        got = evaluate(ctx, pol, o, state, now)
        ok = (got["ok"] == exp_ok) and (got["rule"] == exp_rule)
        print(("PASS " if ok else "FAIL ") + name + f" → ok={got['ok']} rule={got['rule']}")
        if not ok:
            failed += 1
            print(f"       기대: ok={exp_ok} rule={exp_rule}")
            print(f"       실제: {got}")

    # 남은 한도 계산도 확인 (화면 진행률이 이 값을 쓴다)
    got = evaluate(ctx, policy, order("HAEUNDAE-01", 15000), {"spentToday": 20000, "recent": []}, now)
    if got["spentAfter"] != 35000 or got["remainingAfter"] != 15000:
        failed += 1
        print(f"FAIL 남은 한도 계산 → {got}")
    else:
        print("PASS 남은 한도 계산 (2만 사용 + 1.5만 → 3.5만, 남은 1.5만)")

    print(f"\n{len(cases) + 1}개 중 {len(cases) + 1 - failed}개 통과")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
