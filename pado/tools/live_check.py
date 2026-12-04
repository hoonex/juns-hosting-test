#!/usr/bin/env python3
"""라이브 배포본(https://hoonex.github.io/juns-hosting-test/pado/) 실화면 점검.

- 데스크톱 1280x800 / 모바일 390x844
- 4개 탭 전환, 인터랙션(정책 변경·적용, 심부름 실행, 매장 전환)
- 콘솔 에러·페이지 에러·가로 넘침 수집
- 스크린샷 저장: documents/busan-blockchain-2026/screenshots/
"""
import json
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = os.environ.get("PADO_URL", "https://hoonex.github.io/juns-hosting-test/pado/")
PREFIX = os.environ.get("PADO_PREFIX", "live")
OUT = Path(os.environ.get("PADO_OUT") or (Path(__file__).resolve().parents[2] / "screenshots"))
OUT.mkdir(parents=True, exist_ok=True)

OVERFLOW_JS = """
() => {
  const vw = document.documentElement.clientWidth;
  const sw = document.documentElement.scrollWidth;
  const bad = [];
  document.querySelectorAll('body *').forEach(el => {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || cs.position === 'fixed') return;
    if (r.right > vw + 0.5 || r.left < -0.5) {
      bad.push({
        tag: el.tagName,
        id: el.id || '',
        cls: String(el.className || '').slice(0, 50),
        left: Math.round(r.left), right: Math.round(r.right), w: Math.round(r.width),
        text: (el.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 40)
      });
    }
  });
  return { vw, sw, overflow: sw - vw, bad: bad.slice(0, 12) };
}
"""


def collect_errors(page, errors, tag):
    if errors:
        print(f"  [{tag}] console/page errors: {len(errors)}")
        for e in errors:
            print("    -", e)


def run(pw, name, viewport, dpr):
    print(f"\n=== {name} {viewport[0]}x{viewport[1]} ===")
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport={"width": viewport[0], "height": viewport[1]},
                              device_scale_factor=dpr, is_mobile=(name == "mobile"),
                              has_touch=(name == "mobile"), locale="ko-KR")
    page = ctx.new_page()
    errors = []
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text[:300]}") if m.type in ("error",) else None)
    page.on("pageerror", lambda e: errors.append(f"pageerror: {str(e)[:300]}"))

    result = {"viewport": name, "errors": [], "tabs": {}, "interactions": {}}
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(3500)

    tabs = [("owner", "여행자"), ("agent", "AI 비서"), ("merchant", "매장"), ("about", "작동 원리")]
    for key, label in tabs:
        page.click(f"#tab-{key}")
        page.wait_for_timeout(900)
        ov = page.evaluate(OVERFLOW_JS)
        visible = page.is_visible(f"#panel-{key}")
        result["tabs"][key] = {"label": label, "visible": visible, "overflow": ov}
        page.screenshot(path=str(OUT / f"{PREFIX}-{name}-{key}.png"), full_page=True)
        print(f"  tab {label}: visible={visible} overflow={ov['overflow']}px bad={len(ov['bad'])}")
        for b in ov["bad"]:
            print("     ", b)

    # --- 인터랙션: 여행자 탭에서 정책 변경 → 적용 ---
    page.click("#tab-owner")
    page.wait_for_timeout(500)
    page.click("#per-tx-chips .chip:nth-child(3)")   # 30,000원
    page.click("#daily-chips .chip:nth-child(2)")    # 100,000원
    page.click("#merch-picks .mpick:nth-child(2)")   # 광안리 해제
    page.click("#btn-apply")
    page.wait_for_timeout(700)
    receipt = page.inner_text("#policy-receipt")
    note = page.inner_text("#apply-note")
    per_tx_val = page.input_value("#per-tx")
    daily_val = page.input_value("#daily")
    pressed = page.eval_on_selector_all("#merch-picks .mpick", "els => els.map(e => e.getAttribute('aria-pressed'))")
    result["interactions"]["policy"] = {"perTx": per_tx_val, "daily": daily_val,
                                        "merchantPressed": pressed, "receipt": receipt, "note": note}
    print(f"  policy apply: perTx={per_tx_val} daily={daily_val} merchants={pressed}")
    print(f"    note={note}")
    ov = page.evaluate(OVERFLOW_JS)
    result["interactions"]["policyOverflow"] = ov
    page.screenshot(path=str(OUT / f"{PREFIX}-{name}-owner-applied.png"), full_page=True)

    # --- 인터랙션: AI 비서 실행 ---
    page.click("#tab-agent")
    page.wait_for_timeout(500)
    page.click("#btn-run")
    t0 = time.time()
    while time.time() - t0 < 120:
        state = page.inner_text("#run-state")
        if state.strip() in ("완료", "대기"):
            break
        page.wait_for_timeout(700)
    page.wait_for_timeout(1200)
    rows = page.eval_on_selector_all("#run-list > li", """els => els.map(e => ({
        title: e.querySelector('b') ? e.querySelector('b').textContent : '',
        why: e.querySelector('.why') ? e.querySelector('.why').textContent : '',
        badge: e.querySelector('.tag') ? e.querySelector('.tag').textContent : '',
        cls: e.className
    }))""")
    summary = page.inner_text("#run-summary")
    spent = page.inner_text("#spent-krw")
    result["interactions"]["run"] = {"state": page.inner_text("#run-state"), "summary": summary,
                                     "spent": spent, "rows": rows, "elapsed": round(time.time()-t0, 1)}
    print(f"  run: state={page.inner_text('#run-state')} summary={summary} spent={spent} ({round(time.time()-t0,1)}s)")
    for r in rows:
        print("    ", r["badge"], "|", r["title"], "|", r["why"][:80])
    ov = page.evaluate(OVERFLOW_JS)
    result["interactions"]["runOverflow"] = ov
    page.screenshot(path=str(OUT / f"{PREFIX}-{name}-agent-done.png"), full_page=True)

    # 결과가 여행자 탭에도 반영되는지
    page.click("#tab-owner")
    page.wait_for_timeout(900)
    result["interactions"]["afterRunSpent"] = page.inner_text("#spent-krw")
    result["interactions"]["logItems"] = page.eval_on_selector_all("#log-list > li", "els => els.length")
    page.screenshot(path=str(OUT / f"{PREFIX}-{name}-owner-after-run.png"), full_page=True)

    # --- 매장 탭 전환 ---
    page.click("#tab-merchant")
    page.wait_for_timeout(1200)
    before = page.inner_text("#m-sub")
    page.click("#merch-list .mpick:nth-child(3)")
    page.wait_for_timeout(1500)
    after = page.inner_text("#m-sub")
    result["interactions"]["merchant"] = {"before": before, "after": after,
                                          "bal": page.inner_text("#m-bal"),
                                          "status": page.inner_text("#m-status")}
    print(f"  merchant: {before} -> {after} bal={page.inner_text('#m-bal')} status={page.inner_text('#m-status')}")
    ov = page.evaluate(OVERFLOW_JS)
    result["interactions"]["merchantOverflow"] = ov
    page.screenshot(path=str(OUT / f"{PREFIX}-{name}-merchant-picked.png"), full_page=True)

    page.click("#tab-about")
    page.wait_for_timeout(600)
    ov = page.evaluate(OVERFLOW_JS)
    result["interactions"]["aboutOverflow"] = ov

    result["errors"] = list(errors)
    print(f"  TOTAL errors: {len(errors)}")
    for e in errors:
        print("   !", e)
    ctx.close()
    browser.close()
    return result


def main():
    all_results = []
    with sync_playwright() as pw:
        all_results.append(run(pw, "desktop", (1280, 800), 1))
        all_results.append(run(pw, "mobile", (390, 844), 2))
    summary = {
        "url": URL,
        "checkedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "results": all_results,
    }
    (OUT / f"{PREFIX}-check.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== SUMMARY ===")
    for r in all_results:
        errs = len(r["errors"])
        overflow = {k: v["overflow"] for k, v in r["tabs"].items()}
        print(f"{r['viewport']}: errors={errs} tabOverflow={overflow} run={r['interactions']['run']['summary']}")
    print(f"saved: {OUT}")


if __name__ == "__main__":
    main()
