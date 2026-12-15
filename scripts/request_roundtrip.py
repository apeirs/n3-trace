#!/usr/bin/env python3
"""Does `preview --request` run the script the wallet would sign?

Takes the newest mainnet transactions, writes each entry script that a dApp could have asked for (plain contract
calls with CallFlags.All, results kept or ASSERTed) as a neon-dappkit ContractInvocationMulti, typed by the
contract's ABI the way a dApp writes it (Hash160 as an address, String as text, Integer as a decimal string,
other bytes as hex), builds the script again with n3-trace's request encoder, and compares it with the
transaction's own script byte for byte.

  identical    rebuilt script == on-chain script
  different    rebuilt script != on-chain script (first differing offset recorded)
  not a dApp request shape: no calls, computed values, other syscalls, other call flags, results DROPped

Read-only: getblockcount, getblock and getcontractstate on the public COZ mainnet nodes.

  python3 scripts/request_roundtrip.py --count 300 --out roundtrip.jsonl
  python3 scripts/request_roundtrip.py --export TXID > request.json   # one transaction as a dApp request
"""

from __future__ import annotations

import argparse
import base64
import collections
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from n3trace.chain import ContractBook  # noqa: E402
from n3trace.codec import le_to_address  # noqa: E402
from n3trace.preview import build_request  # noqa: E402
from n3trace.rpc import Rpc  # noqa: E402
from n3trace.script import decode_script  # noqa: E402


class Skip(Exception):
    pass


def to_arg(v, hint: str) -> dict:
    if v is None:
        return {"type": "Any", "value": None}
    if isinstance(v, bool):
        return {"type": "Boolean", "value": v}
    if isinstance(v, int):
        return {"type": "Integer", "value": str(v)}
    if isinstance(v, bytes):
        if hint == "Hash160" and len(v) == 20:
            return {"type": "Hash160", "value": le_to_address(v)}
        if hint == "Hash256" and len(v) == 32:
            return {"type": "Hash256", "value": v[::-1].hex()}
        if hint == "PublicKey" and len(v) == 33:
            return {"type": "PublicKey", "value": v.hex()}
        if hint == "String":
            try:
                t = v.decode("utf-8")
                if t.encode() == v:
                    return {"type": "String", "value": t}
            except UnicodeDecodeError:
                pass
        return {"type": "ByteArray", "value": v.hex()}
    if isinstance(v, list) and all(isinstance(p, tuple) and len(p) == 2 for p in v) and v:
        return {"type": "Map", "value": [{"key": to_arg(k, "Any"), "value": to_arg(x, "Any")} for k, x in reversed(v)]}
    if isinstance(v, dict):
        return {"type": "Map", "value": [{"key": to_arg(k, "Any"), "value": to_arg(x, "Any")} for k, x in reversed(list(v.items()))]}
    if isinstance(v, list):
        return {"type": "Array", "value": [to_arg(x, "Any") for x in v]}
    raise Skip("computed value")


def to_request(tx: dict, book: ContractBook) -> dict:
    d = decode_script(base64.b64decode(tx["script"]))
    if not d.calls:
        raise Skip("no contract call")
    if not d.exact or d.other_syscalls:
        raise Skip("more than plain calls")
    invs = []
    for c in d.calls:
        if c.flags != 0x0F:
            raise Skip("call flags other than All")
        if c.result_use == "dropped":
            raise Skip("result DROPped")
        con = book.get(c.contract)
        meta = con.method(c.method, len(c.args)) if con else None
        hints = [p["type"] for p in meta["params"]] if meta else ["Any"] * len(c.args)
        inv = {"scriptHash": c.contract, "operation": c.method, "args": [to_arg(a, h) for a, h in zip(c.args, hints)]}
        if c.result_use == "asserted":
            inv["abortOnFail"] = True
        invs.append(inv)
    signers = []
    for s in tx.get("signers") or []:
        e = {"account": s["account"], "scopes": s["scopes"]}
        for k, k2 in (("allowedcontracts", "allowedContracts"), ("allowedgroups", "allowedGroups"), ("rules", "rules")):
            if s.get(k):
                e[k2] = s[k]
        signers.append(e)
    return {"invocations": invs, "signers": signers}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=300)
    ap.add_argument("--out")
    ap.add_argument("--network", default="mainnet")
    ap.add_argument("--export", metavar="TXID", help="print this transaction as a request JSON and exit")
    a = ap.parse_args()
    rpc = Rpc.for_network(a.network, [])
    book = ContractBook(rpc)
    book.load_natives()
    if a.export:
        try:
            json.dump(to_request(rpc.call("getrawtransaction", [a.export, True]), book), sys.stdout, indent=2)
        except Skip as exc:
            raise SystemExit(f"not a dApp request shape: {exc}")
        print()
        return 0
    if not a.out:
        ap.error("--out is required for a sweep")
    tip = int(rpc.call("getblockcount", [])) - 1
    txs, height = [], tip
    while len(txs) < a.count:
        idx = list(range(height, height - 50, -1))
        for i, b in zip(idx, rpc.batch([("getblock", [i, True]) for i in idx])):
            if not isinstance(b, dict):
                raise SystemExit(f"getblock {i} failed: {b}")
            txs += [(i, t) for t in b.get("tx") or []]
        height -= 50
        print(f"\r  {len(txs)} transactions, back to block {height:,}", end="", file=sys.stderr, flush=True)
    print(file=sys.stderr)
    txs = txs[: a.count]
    counts: collections.Counter = collections.Counter()
    with open(a.out, "w", encoding="utf-8") as out:
        for block, tx in txs:
            row = {"block": block, "txid": tx["hash"]}
            try:
                req = to_request(tx, book)
                script, signers, _ = build_request(req, [])
                onchain = base64.b64decode(tx["script"])
                same_signers = [s["scopes"] for s in signers] == [[x.strip() for x in s["scopes"].split(",")] for s in tx["signers"]]
                if script == onchain and same_signers:
                    row["result"] = "identical"
                else:
                    row["result"] = "different"
                    row["first_diff"] = next((k for k, (x, y) in enumerate(zip(script, onchain)) if x != y), min(len(script), len(onchain)))
                    row["signers_same"] = same_signers
                row["calls"] = [f"{i['scriptHash']}.{i['operation']}" for i in req["invocations"]]
            except Skip as exc:
                row["result"] = f"skip: {exc}"
            counts[row["result"]] += 1
            out.write(json.dumps(row) + "\n")
    print(f"{len(txs)} mainnet transactions, blocks {txs[-1][0]:,}-{txs[0][0]:,}")
    for k, n in counts.most_common():
        print(f"  {n:4d}  {k}")
    return 0 if not counts["different"] else 1


if __name__ == "__main__":
    sys.exit(main())
