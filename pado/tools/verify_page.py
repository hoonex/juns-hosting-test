#!/usr/bin/env python3
"""index.html 정적 검증 — 브라우저 없이 잡을 수 있는 것만 검사한다.

1. 인라인 스크립트 문법 (QuickJS)
2. 스크립트가 찾는 id가 HTML에 있는지
3. 참조하는 로컬 파일(QR, web3 번들, lib/policy.js)이 있는지
4. 페이지에 박아 둔 MERCHANTS·DEFAULT_POLICY가 merchants.json·policy.json과 같은지
5. 화면 문구에 이모지가 섞이지 않았는지
6. 정책 엔진이 QuickJS에서 로드되는지

    python3 tools/verify_page.py
"""
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = ROOT / "index.html"

EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")


def inline_json(html: str, name: str):
    """`const NAME = {...}` 또는 `= [...]` 를 JSON으로 파싱한다."""
    m = re.search(r"const " + name + r"\s*=\s*(\{.*?\}|\[.*?\]);\s*\n", html, re.S)
    if not m:
        return None
    return json.loads(m.group(1))


def main() -> int:
    html = PAGE.read_text(encoding="utf-8")
    problems: list[str] = []

    ids = set(re.findall(r'\bid="([^"]+)"', html))
    scripts = re.findall(r"<script(?![^>]*src)[^>]*>(.*?)</script>", html, re.S)
    js = "\n".join(scripts)

    used = set(re.findall(r'\$\("([^"]+)"\)', js)) | set(re.findall(r'getElementById\("([^"]+)"\)', js))
    missing = sorted(used - ids)
    if missing:
        problems.append(f"HTML에 없는 id를 참조: {', '.join(missing)}")

    for ref in sorted(set(re.findall(r'"(assets/[^"]+|vendor/[^"]+|lib/[^"]+)"', js + html))):
        if not (ROOT / ref).exists():
            problems.append(f"파일 없음: {ref}")

    # 페이지에 박아 둔 데이터가 JSON 원본과 같은지
    page_merchants = inline_json(html, "MERCHANTS")
    file_merchants = json.loads((ROOT / "merchants.json").read_text(encoding="utf-8"))
    if page_merchants is None:
        problems.append("index.html에서 MERCHANTS를 찾지 못함")
    elif page_merchants != file_merchants:
        problems.append("MERCHANTS가 merchants.json과 다름")

    page_policy = inline_json(html, "DEFAULT_POLICY")
    file_policy = json.loads((ROOT / "policy.json").read_text(encoding="utf-8"))
    if page_policy is None:
        problems.append("index.html에서 DEFAULT_POLICY를 찾지 못함")
    elif page_policy != file_policy:
        problems.append("DEFAULT_POLICY가 policy.json과 다름")

    for m in file_merchants:
        if m.get("qr") and not (ROOT / m["qr"]).exists():
            problems.append(f"매장 QR 파일 없음: {m['qr']}")

    emo = EMOJI.findall(html)
    if emo:
        problems.append(f"이모지 {len(emo)}개 발견: {' '.join(sorted(set(emo)))}")

    try:
        import quickjs
    except ImportError:
        print("quickjs 없음 — 문법·엔진 검사는 건너뜀 (pip install quickjs)")
    else:
        ctx = quickjs.Context()
        try:
            ctx.eval((ROOT / "lib" / "policy.js").read_text(encoding="utf-8"))
            ctx.eval("PADO.evaluate({perTxLimit:10000,dailyLimit:10000,merchants:['A']},{merchant:'A',krw:5000},{spentToday:0},Date.now()).ok")
            print("정책 엔진 로드: OK")
        except Exception as e:  # noqa: BLE001
            problems.append(f"정책 엔진 실행 실패: {e}")
        try:
            quickjs.Context().eval("(function(){" + js + "})")
            print("인라인 스크립트 문법: OK")
        except Exception as e:  # noqa: BLE001
            problems.append(f"스크립트 문법 오류: {e}")

    print(f"id {len(ids)}개 · 참조 {len(used)}개 · 매장 {len(file_merchants)}곳")
    if problems:
        print("\n문제:")
        for p in problems:
            print("  -", p)
        return 1
    print("정적 검증 통과")
    return 0


if __name__ == "__main__":
    sys.exit(main())
