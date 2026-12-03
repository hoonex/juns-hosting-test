/*
 * 파도지갑(PADO) 지출 정책 엔진
 *
 * 같은 코드를 브라우저(index.html)와 테스트(tools/test_policy.py → QuickJS)가 함께 쓴다.
 * 정책은 "여행자가 AI 비서에게 건 조건"이고, 이 함수는 결제 요청 하나를 승인/차단으로 판정한다.
 *
 *   evaluate(policy, order, state, now) -> {
 *     ok: boolean,
 *     rule: "expired" | "merchant" | "category" | "perTx" | "daily" | "duplicate" | null,
 *     reason: 사람이 읽는 한 문장,
 *     spentBefore, spentAfter, remainingBefore, remainingAfter
 *   }
 */
(function (root) {
  "use strict";

  var RULE_LABEL = {
    expired: "위임 만료",
    merchant: "허용 매장 아님",
    category: "허용 업종 아님",
    perTx: "건당 한도 초과",
    daily: "하루 한도 초과",
    duplicate: "중복 결제 의심"
  };

  function won(n) {
    return Number(n).toLocaleString("ko-KR") + "원";
  }

  function sameOrder(a, b) {
    return a && b && a.merchant === b.merchant && Number(a.krw) === Number(b.krw);
  }

  /* 같은 매장·같은 금액이 짧은 시간 안에 두 번 오면 중복으로 본다.
     (에이전트가 프롬프트 인젝션·재시도 루프에 걸려 두 번 결제하는 사고를 막는 장치) */
  function isDuplicate(policy, order, recent, now) {
    var windowMs = Number(policy.duplicateWindowMs || 180000);
    for (var i = 0; i < recent.length; i++) {
      var r = recent[i];
      if (!sameOrder(r, order)) continue;
      var at = Number(r.at || 0);
      if (now - at <= windowMs) return true;
    }
    return false;
  }

  function evaluate(policy, order, state, now) {
    now = Number(now || Date.now());
    state = state || {};
    var spent = Number(state.spentToday || 0);
    var recent = state.recent || [];

    var daily = Number(policy.dailyLimit || 0);
    var perTx = Number(policy.perTxLimit || 0);
    var krw = Number(order.krw || 0);
    var remainingBefore = Math.max(0, daily - spent);

    function block(rule, reason) {
      return {
        ok: false,
        rule: rule,
        label: RULE_LABEL[rule],
        reason: reason,
        spentBefore: spent,
        spentAfter: spent,
        remainingBefore: remainingBefore,
        remainingAfter: remainingBefore
      };
    }

    if (policy.validUntil && now > Date.parse(policy.validUntil)) {
      return block("expired", "위임 기간이 끝났습니다(" + policy.validUntil.slice(0, 10) + "까지). 여행자가 다시 위임해야 합니다.");
    }

    var merchants = policy.merchants || [];
    if (merchants.indexOf(order.merchant) < 0) {
      return block("merchant", "여행자가 허용한 매장이 아닙니다(" + order.merchant + "). 이 매장은 정책 목록에 없습니다.");
    }

    if (order.category && policy.categories && policy.categories.length) {
      if (policy.categories.indexOf(order.category) < 0) {
        return block("category", "여행자가 허용한 업종이 아닙니다(" + order.category + ").");
      }
    }

    if (perTx > 0 && krw > perTx) {
      return block("perTx", "건당 한도 " + won(perTx) + "을 넘습니다(요청 " + won(krw) + ").");
    }

    if (daily > 0 && spent + krw > daily) {
      return block("daily", "오늘 쓸 수 있는 " + won(daily) + " 중 " + won(spent) + "을 이미 썼습니다. " +
        won(krw) + "을 더하면 " + won(spent + krw) + "이 되어 한도를 넘습니다.");
    }

    if (isDuplicate(policy, order, recent, now)) {
      return block("duplicate", "같은 매장·같은 금액 결제가 방금 있었습니다. 중복 결제로 보고 멈춥니다.");
    }

    return {
      ok: true,
      rule: null,
      label: "승인",
      reason: "정책 범위 안입니다. 결제를 서명합니다.",
      spentBefore: spent,
      spentAfter: spent + krw,
      remainingBefore: remainingBefore,
      remainingAfter: Math.max(0, daily - (spent + krw))
    };
  }

  /* 여행자 화면에 보여 줄 한 줄 요약 */
  function summarize(policy) {
    var merchants = (policy.merchants || []).length;
    return "건당 " + won(policy.perTxLimit) + " · 하루 " + won(policy.dailyLimit) +
      " · 매장 " + merchants + "곳 · " + String(policy.validUntil || "").slice(0, 10) + "까지";
  }

  /* 메모에 넣을 정책 표시 — 해시 대신 한도 값을 그대로 적어 누구나 읽고 검증할 수 있게 한다. */
  function memoTag(policy) {
    return "perTx=" + policy.perTxLimit + "|daily=" + policy.dailyLimit +
      "|merchants=" + (policy.merchants || []).length;
  }

  var PADO = {
    evaluate: evaluate,
    summarize: summarize,
    memoTag: memoTag,
    RULE_LABEL: RULE_LABEL,
    won: won
  };

  if (typeof module !== "undefined" && module.exports) module.exports = PADO;
  root.PADO = PADO;
})(typeof globalThis !== "undefined" ? globalThis : this);
