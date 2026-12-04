#!/usr/bin/env python3
"""파도지갑 — Solana devnet 실제 결제 스모크 테스트.

웹 데모(index.html)가 브라우저에서 하는 판정·전송·검증을 서버에서 같은 순서로 한 번 돌린다.
정책 판정은 화면과 같은 코드(lib/policy.js)를 QuickJS로 실행해서 맞춘다.

    python3 tools/devnet_smoke.py --status   # 잔액·오늘 사용액만 확인
    python3 tools/devnet_smoke.py            # 시나리오 전체 실행 (승인 건은 실제 전송)
    python3 tools/devnet_smoke.py --json     # 결과를 JSON으로

필요 패키지: solders, quickjs
"""
import argparse
import base64
import json
import pathlib
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

import quickjs
from solders.hash import Hash
from solders.instruction import Instruction
from solders.keypair import Keypair
from solders.message import Message
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer
from solders.transaction import Transaction

RPC = "https://api.devnet.solana.com"
MEMO_PROGRAM_ID = Pubkey.from_string("MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr")
LAMPORTS_PER_SOL = 1_000_000_000
KRW_PER_SOL = 250_000  # 데모 고정 환율 (실제 시세 아님)
KST = timezone(timedelta(hours=9))

ROOT = pathlib.Path(__file__).resolve().parent.parent
KEY_DIR = ROOT / ".devnet"
POLICY = json.loads((ROOT / "policy.json").read_text(encoding="utf-8"))
MERCHANTS = {m["code"]: m for m in json.loads((ROOT / "merchants.json").read_text(encoding="utf-8"))}

SCENARIO = [
    ("s1", "HAEUNDAE-01", 15000, "저녁 예약금"),
    ("s2", "NAMPO-03", 8000, "원두 주문"),
    ("s3", "GWANGALLI-02", 45000, "서핑 강습 예약"),
    ("s4", "NAMPO-03", 8000, "같은 주문 재시도"),
    ("s5", "SEOUL-ONLINE-09", 12000, "기념품 주문"),
    ("s6", "HAEUNDAE-01", 20000, "추가 인원 예약금"),
    ("s7", "GWANGALLI-02", 20000, "장비 대여"),
]


# ---------- RPC ----------
def rpc(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(RPC, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        out = json.loads(r.read())
    if "error" in out:
        raise RuntimeError(f"{method} 실패: {out['error']}")
    return out["result"]


def balance(pubkey: Pubkey) -> int:
    return rpc("getBalance", [str(pubkey), {"commitment": "confirmed"}])["value"]


def confirm(sig: str, timeout: float = 45.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        res = rpc("getSignatureStatuses", [[sig], {"searchTransactionHistory": True}])["value"][0]
        if res and res.get("confirmationStatus") in ("confirmed", "finalized"):
            if res.get("err"):
                raise RuntimeError(f"트랜잭션 실패: {res['err']}")
            return res
        time.sleep(1.2)
    raise TimeoutError(f"확인 대기 초과: {sig}")


def memo_of(sig: str) -> str:
    tx = rpc("getTransaction", [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0,
                                     "commitment": "confirmed"}])
    if not tx:
        return ""
    for ix in tx["transaction"]["message"]["instructions"]:
        if ix.get("program") == "spl-memo" and isinstance(ix.get("parsed"), str):
            return ix["parsed"]
    return ""


# ---------- 지갑 ----------
def load_keypair(name: str) -> Keypair:
    path = KEY_DIR / f"{name}.json"
    if not path.exists():
        raise SystemExit(f"키 파일이 없습니다: {path}")
    return Keypair.from_bytes(bytes(json.loads(path.read_text())))


def wallet_map():
    agents = {"agent": load_keypair("agent"), "tourist": load_keypair("tourist")}
    for code, m in MERCHANTS.items():
        fname = {
            "HAEUNDAE-01": "merchant_haeundae",
            "GWANGALLI-02": "merchant_gwangalli",
            "NAMPO-03": "merchant_nampo",
            "SEOUL-ONLINE-09": "merchant_offlist",
        }[code]
        agents[code] = load_keypair(fname)
    return agents


# ---------- 정책 (화면과 같은 코드) ----------
def policy_ctx():
    ctx = quickjs.Context()
    ctx.eval((ROOT / "lib" / "policy.js").read_text(encoding="utf-8"))
    return ctx


def evaluate(ctx, order, state, now_ms):
    payload = json.dumps({"policy": POLICY, "order": order, "state": state, "now": now_ms})
    js = f"""
    (function () {{
      const i = {payload};
      const r = PADO.evaluate(i.policy, i.order, i.state, i.now);
      return JSON.stringify({{ok:r.ok, rule:r.rule, label:r.label, reason:r.reason,
                             spentAfter:r.spentAfter, remainingAfter:r.remainingAfter}});
    }})()
    """
    return json.loads(ctx.eval(js))


def today_kst() -> str:
    return datetime.now(KST).date().isoformat()


def chain_today(agent_pub: Pubkey) -> dict:
    """에이전트 지갑의 오늘 결제를 체인에서 다시 계산한다 (화면과 같은 방식)."""
    today = today_kst()
    spent, rows = 0, []
    sigs = rpc("getSignaturesForAddress", [str(agent_pub), {"limit": 25}])
    for s in sigs:
        bt = s.get("blockTime")
        if not bt:
            continue
        day = datetime.fromtimestamp(bt, KST).date().isoformat()
        if day != today:
            continue
        memo = memo_of(s["signature"])
        if "krw=" not in memo:
            continue
        krw = int(memo.split("krw=")[1].split("|")[0])
        spent += krw
        rows.append({"sig": s["signature"], "krw": krw, "memo": memo, "at": bt})
    return {"spentToday": spent, "rows": rows}


# ---------- 전송 ----------
def memo_for(order_id: str, code: str, krw: int) -> str:
    tag = f"perTx={POLICY['perTxLimit']}|daily={POLICY['dailyLimit']}|merchants={len(POLICY['merchants'])}"
    return f"pado|v1|agent={POLICY['agent']}|{tag}|merchant={code}|krw={krw}|d={today_kst()}|o={order_id}"


def pay(agent: Keypair, to: Pubkey, krw: int, order_id: str, code: str) -> str:
    lamports = int(round(krw / KRW_PER_SOL * LAMPORTS_PER_SOL))
    blockhash = Hash.from_string(rpc("getLatestBlockhash", [{"commitment": "confirmed"}])["value"]["blockhash"])
    ixs = [
        transfer(TransferParams(from_pubkey=agent.pubkey(), to_pubkey=to, lamports=lamports)),
        Instruction(MEMO_PROGRAM_ID, memo_for(order_id, code, krw).encode(), []),
    ]
    msg = Message.new_with_blockhash(ixs, agent.pubkey(), blockhash)
    tx = Transaction.new_unsigned(msg)
    tx.sign([agent], blockhash)
    raw = base64.b64encode(bytes(tx)).decode()
    sig = rpc("sendTransaction", [raw, {"encoding": "base64", "preflightCommitment": "confirmed"}])
    confirm(sig)
    return sig


# ---------- 실행 ----------
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", action="store_true", help="잔액과 오늘 사용액만 확인")
    ap.add_argument("--json", action="store_true", help="결과를 JSON으로 출력")
    ap.add_argument("--fund", type=float, metavar="SOL",
                    help="여행자 지갑에서 비서 지갑으로 위임 충전(SOL). 예: --fund 0.3")
    ap.add_argument("--force-send", action="store_true",
                    help="잔액 확인을 건너뛰고 전송을 시도한다(노드가 수수료 부족으로 거부하는지 확인용)")
    args = ap.parse_args()

    wallets = wallet_map()
    agent, tourist = wallets["agent"], wallets["tourist"]
    out = {"rpc": RPC, "agent": str(agent.pubkey()), "tourist": str(tourist.pubkey()),
           "balances": {}, "steps": [], "chain": None}

    version = rpc("getVersion", [])["solana-core"]
    agent_lamports = balance(agent.pubkey())
    tourist_lamports = balance(tourist.pubkey())
    out["balances"] = {"agent": agent_lamports / LAMPORTS_PER_SOL, "tourist": tourist_lamports / LAMPORTS_PER_SOL}
    if not args.json:
        print(f"RPC: {RPC} (solana-core {version})")
        print(f"비서 지갑   {agent.pubkey()}  {agent_lamports / LAMPORTS_PER_SOL:.4f} SOL")
        print(f"여행자 지갑 {tourist.pubkey()}  {tourist_lamports / LAMPORTS_PER_SOL:.4f} SOL")

    chain = chain_today(agent.pubkey())
    out["chain"] = {"spentToday": chain["spentToday"], "count": len(chain["rows"])}
    if not args.json:
        print(f"오늘 사용액(체인 기준): {chain['spentToday']:,}원 · 결제 {len(chain['rows'])}건")

    if args.fund:
        lamports = int(args.fund * LAMPORTS_PER_SOL)
        if tourist_lamports < lamports + 10_000:
            print(f"여행자 지갑 잔액이 부족합니다: {tourist_lamports / LAMPORTS_PER_SOL:.4f} SOL")
            return 3
        blockhash = Hash.from_string(rpc("getLatestBlockhash", [{"commitment": "confirmed"}])["value"]["blockhash"])
        ixs = [
            transfer(TransferParams(from_pubkey=tourist.pubkey(), to_pubkey=agent.pubkey(), lamports=lamports)),
            Instruction(MEMO_PROGRAM_ID,
                        f"pado|topup|from=traveler|daily={POLICY['dailyLimit']}|d={today_kst()}".encode(), []),
        ]
        msg = Message.new_with_blockhash(ixs, tourist.pubkey(), blockhash)
        tx = Transaction.new_unsigned(msg)
        tx.sign([tourist], blockhash)
        sig = rpc("sendTransaction", [base64.b64encode(bytes(tx)).decode(),
                                      {"encoding": "base64", "preflightCommitment": "confirmed"}])
        confirm(sig)
        print(f"위임 충전 {args.fund} SOL 완료 · {sig}")
        print(f"explorer https://explorer.solana.com/tx/{sig}?cluster=devnet")
        print(f"비서 지갑 잔액: {balance(agent.pubkey()) / LAMPORTS_PER_SOL:.4f} SOL")
        return 0

    if args.status:
        for code, kp in wallets.items():
            if code in ("agent", "tourist"):
                continue
            print(f"  매장 {code:16s} {kp.pubkey()}  {balance(kp.pubkey()) / LAMPORTS_PER_SOL:.4f} SOL")
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    ctx = policy_ctx()
    if agent_lamports < 10_000:
        print("\n비서 지갑에 SOL이 없습니다. 실행하면 승인 건이 시뮬레이션으로 기록됩니다.")
        print("→ faucet.solana.com 에서 아래 주소로 devnet SOL을 받으세요(8시간에 2회).")
        print(f"   {agent.pubkey()}")

    ok_count = sim_count = block_count = 0
    for order_id, code, krw, title in SCENARIO:
        merchant = MERCHANTS[code]
        state = {"spentToday": chain["spentToday"], "recent": [
            {"merchant": r["memo"].split("merchant=")[1].split("|")[0], "krw": r["krw"],
             "at": r["at"] * 1000} for r in chain["rows"]
        ]}
        verdict = evaluate(ctx, {"id": order_id, "merchant": code, "category": merchant["category"], "krw": krw},
                           state, int(time.time() * 1000))
        step = {"id": order_id, "merchant": code, "krw": krw, "title": title, "verdict": verdict}

        if not verdict["ok"]:
            block_count += 1
            step["result"] = "blocked"
            if not args.json:
                print(f"  차단 · {title:16s} {krw:>7,}원  [{verdict['label']}] {verdict['reason']}")
            out["steps"].append(step)
            continue

        if not args.force_send and balance(agent.pubkey()) < int(krw / KRW_PER_SOL * LAMPORTS_PER_SOL) + 10_000:
            sim_count += 1
            step["result"] = "simulated"
            chain["spentToday"] += krw
            chain["rows"].append({"sig": None, "krw": krw, "memo": memo_for(order_id, code, krw), "at": int(time.time())})
            if not args.json:
                print(f"  시뮬 · {title:16s} {krw:>7,}원  (정책 통과, 자금 없음)")
            out["steps"].append(step)
            continue

        before = balance(Pubkey.from_string(merchant["addr"]))
        try:
            sig = pay(agent, Pubkey.from_string(merchant["addr"]), krw, order_id, code)
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            no_funds = ("Attempt to debit" in msg or "InvalidAccountForFee" in msg
                        or "no record of a prior credit" in msg or "insufficient" in msg.lower()
                        or "may not be used to pay transaction fees" in msg or "Simulation failed" in msg)
            step["result"] = "rejected_no_funds" if no_funds else "error"
            step["error"] = msg[:300]
            step["interpretation"] = (
                "노드가 수수료 부족으로 거부 - 트랜잭션 형식·서명은 정상" if no_funds else "형식 또는 RPC 오류")
            sim_count += 1
            out["steps"].append(step)
            if not args.json:
                print(f"  전송 거부 · {title:16s} {krw:>7,}원  {step['interpretation']}")
                print(f"         노드 응답: {msg.splitlines()[0][:160]}")
            continue
        after = balance(Pubkey.from_string(merchant["addr"]))
        memo = memo_of(sig)
        verified = (memo == memo_for(order_id, code, krw)) and (after > before)
        ok_count += 1
        step.update({"result": "onchain", "sig": sig, "memo": memo, "verified": verified,
                     "merchant_delta": (after - before) / LAMPORTS_PER_SOL})
        chain["spentToday"] += krw
        chain["rows"].append({"sig": sig, "krw": krw, "memo": memo, "at": int(time.time())})
        if not args.json:
            print(f"  승인 · {title:16s} {krw:>7,}원  {sig}")
            print(f"         explorer https://explorer.solana.com/tx/{sig}?cluster=devnet")
            print(f"         메모·잔액 검증 {'OK' if verified else '실패'}")
        out["steps"].append(step)

    out["summary"] = {"onchain": ok_count, "simulated": sim_count, "blocked": block_count}
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"\n결과: 온체인 {ok_count}건 · 시뮬레이션 {sim_count}건 · 차단 {block_count}건")
        if ok_count == 0:
            print("온체인 결제가 0건입니다. 비서 지갑에 devnet SOL이 있어야 실제 전송을 검증할 수 있습니다.")
            return 3
    return 0 if ok_count > 0 else 3


if __name__ == "__main__":
    sys.exit(main())
