#!/usr/bin/env python3
"""Run `n3-trace tx` on the latest mainnet transactions and count what holds up.

Walks back from the chain tip with getblock (blocks without transactions are skipped), takes the newest N
transactions, and runs `n3-trace tx TXID --json` on each in a subprocess with a timeout. Every transaction ends
in one of four buckets (the report is recorded live in text form, then played back offline as JSON from that
recording, so both output paths are exercised for the price of one set of RPC calls):

  ok        the replay on block H-1 gave the same VM state, gas and notifications as getapplicationlog
  mismatch  the tool ran, but its replay differs from the chain in state, gas or notifications
  crash     the tool exited with an error or a traceback, or printed no valid JSON
  timeout   the tool did not finish within --timeout seconds

Read-only and polite: one transaction at a time on the public COZ mainnet nodes, with a pause in between.

  python3 scripts/sweep.py --count 300 --out sweep.jsonl
  python3 scripts/sweep.py --resume --out sweep.jsonl                # continue an interrupted run
  python3 scripts/sweep.py --txids sweep.jsonl --out rerun.jsonl     # re-run the same transactions
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from n3trace.rpc import NETWORKS, Rpc  # noqa: E402


def latest_txids(rpc: Rpc, count: int, pause: float) -> list[tuple[int, str]]:
    """The newest `count` transactions, newest first, as (block index, txid)."""
    tip = int(rpc.call("getblockcount", [])) - 1
    out: list[tuple[int, str]] = []
    height, step = tip, 20
    while len(out) < count and height >= 0:
        idx = list(range(height, max(height - step, -1), -1))
        blocks = rpc.batch([("getblock", [i, True]) for i in idx])
        for i, b in zip(idx, blocks):
            if not isinstance(b, dict):
                raise SystemExit(f"getblock {i} failed: {b}")
            for t in b.get("tx") or []:
                out.append((i, t["hash"] if isinstance(t, dict) else t))
        height -= step
        time.sleep(pause)
    return out[:count]


def _run(args: list[str], timeout: float) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    return subprocess.run([sys.executable, "-m", "n3trace", *args], capture_output=True, text=True, timeout=timeout, env=env)


def _failed(p: subprocess.CompletedProcess) -> dict | None:
    if p.returncode in (0, 3):
        return None
    err = p.stderr.strip()
    return {"result": "crash", "error": err.splitlines()[-1] if err else f"exit {p.returncode}", "traceback": "Traceback" in err}


def run_one(txid: str, timeout: float, rpc_urls: list[str], tape: str) -> dict:
    """The text report a user sees, recorded live; then the JSON model, played back offline from that recording."""
    rpc_args = [a for u in rpc_urls for a in ("--rpc", u)]
    t0 = time.monotonic()
    try:
        p = _run(["tx", txid, "--record", tape, *rpc_args], timeout)
    except subprocess.TimeoutExpired:
        return {"result": "timeout", "seconds": round(time.monotonic() - t0, 1)}
    row: dict = {"seconds": round(time.monotonic() - t0, 1), "exit": p.returncode}
    bad = _failed(p)
    if bad is None:
        try:
            p = _run(["tx", txid, "--replay", tape, "--json"], timeout)
            bad = _failed(p)
        except subprocess.TimeoutExpired:
            bad = {"result": "crash", "error": "offline JSON replay of the recording timed out"}
    if bad is not None:
        row.update(bad)
        return row
    try:
        m = json.loads(p.stdout)
    except ValueError:
        row.update(result="crash", error="no valid JSON on stdout")
        return row
    replay, onchain = m.get("replay") or {}, m.get("onchain") or {}
    row["position"] = (m.get("block") or {}).get("position")
    row["onchain"] = [onchain.get("state"), onchain.get("gasconsumed")]
    if "error" in replay:
        row.update(result="mismatch", diff=["replay-error"], error=replay["error"])
    elif not replay.get("matches"):
        row.update(result="mismatch", diff=[k for k, ok in (replay.get("match") or {}).items() if not ok] or ["no-onchain-log"],
                   replay=[replay.get("state"), replay.get("gasconsumed")])
    else:
        row["result"] = "ok"
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--count", type=int, default=300, help="transactions to sweep (default 300)")
    ap.add_argument("--txids", metavar="FILE", help="re-run the transactions of an earlier --out file instead")
    ap.add_argument("--out", metavar="FILE", default="sweep.jsonl", help="one JSON line per transaction")
    ap.add_argument("--timeout", type=float, default=90.0, help="seconds per transaction (default 90)")
    ap.add_argument("--pause", type=float, default=0.5, help="seconds between transactions (default 0.5)")
    ap.add_argument("--tapes", metavar="DIR", default="sweep-tapes",
                    help="keep the RPC recording of every transaction that is not ok here (a ready test fixture)")
    ap.add_argument("--rpc", action="append", default=[], metavar="URL", help="RPC endpoint (default: the COZ mainnet nodes)")
    ap.add_argument("--resume", action="store_true", help="continue an interrupted run: same transactions, keep rows in --out")
    args = ap.parse_args()

    listing = args.out + ".txids"  # the selected transactions, so an interrupted run can resume on the same set
    if args.resume and not args.txids and os.path.exists(listing):
        args.txids = listing
    if args.txids:
        with open(args.txids, encoding="utf-8") as fh:
            txs = [(r["block"], r["txid"]) for r in map(json.loads, fh) if r.get("txid")]
    else:
        txs = latest_txids(Rpc(args.rpc or NETWORKS["mainnet"]), args.count, args.pause)
    if args.txids != listing:
        with open(listing, "w", encoding="utf-8") as fh:
            fh.writelines(json.dumps({"block": b, "txid": t}) + "\n" for b, t in txs)
    if not txs:
        raise SystemExit("no transactions found")
    print(f"sweeping {len(txs)} transactions, blocks {txs[-1][0]:,}..{txs[0][0]:,}", file=sys.stderr)

    os.makedirs(args.tapes, exist_ok=True)
    counts: dict[str, int] = {}
    done: set[str] = set()
    if args.resume and os.path.exists(args.out):
        with open(args.out, encoding="utf-8") as fh:
            for r in map(json.loads, fh):
                done.add(r["txid"])
                counts[r["result"]] = counts.get(r["result"], 0) + 1
    with open(args.out, "a" if args.resume else "w", encoding="utf-8") as out:
        for n, (block, txid) in enumerate(txs, 1):
            if txid in done:
                continue
            tape = os.path.join(args.tapes, f"{txid}.json")
            row = {"block": block, "txid": txid, **run_one(txid, args.timeout, args.rpc, tape)}
            if row["result"] == "ok" and os.path.exists(tape):
                os.remove(tape)
            counts[row["result"]] = counts.get(row["result"], 0) + 1
            out.write(json.dumps(row) + "\n")
            out.flush()
            if row["result"] != "ok":
                print(f"{n:4d} {txid} {row['result']} {row.get('diff') or ''} {row.get('error') or ''}", file=sys.stderr)
            time.sleep(args.pause)
    summary = {k: counts.get(k, 0) for k in ("ok", "mismatch", "crash", "timeout")}
    summary.update(total=len(txs), first_block=txs[-1][0], last_block=txs[0][0])
    print(json.dumps(summary))
    return 0 if summary["crash"] == 0 and summary["timeout"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
