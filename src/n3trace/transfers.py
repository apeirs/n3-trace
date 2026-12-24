"""Compare what two nodes say about one account's NEP-17 transfers, and find out why they differ.

`getnep17transfers` is served from a node's own transfer index, not from the chain. Two nodes on the same chain can
return different lists when one index is incomplete. For every transfer only one node lists, the other node is asked
for the block hash and the application log of that transaction: if the chain agrees and the log holds the transfer,
the node executed it and only its index is missing it.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from .codec import format_amount
from .rpc import RpcError

PAGE = 1000  # NeoGo returns at most this many entries per answer; neo-cli this many per direction by default
MAX_TXS = 60  # transactions diagnosed per side; the rest are listed without a verdict


class TransfersError(Exception):
    pass


def _key(e: dict[str, Any], direction: str) -> tuple[Any, ...]:
    return (direction, e["txhash"], e.get("transfernotifyindex"), e["assethash"], str(e["amount"]), e.get("transferaddress"))


def fetch(rpc: Any, account: str, since_ms: int, until_ms: int | None) -> dict[str, Any]:
    # 0 means "the last 7 days" to C# neo-cli and "everything" to NeoGo; 1 means everything to both.
    params: list[Any] = [account, max(since_ms, 1)] + ([until_ms] if until_ms is not None else [])
    try:
        res = rpc.call("getnep17transfers", params)
    except RpcError as exc:
        raise TransfersError(str(exc)) from exc
    if not isinstance(res, dict) or not all(isinstance(res.get(d), list) for d in ("sent", "received")):
        raise TransfersError("getnep17transfers: the node's answer has no sent or no received list")
    entries: dict[tuple[Any, ...], dict[str, Any]] = {}
    counts: Counter[tuple[Any, ...]] = Counter()
    for direction in ("sent", "received"):
        for e in res[direction]:
            k = _key(e, direction)
            entries[k] = {**e, "direction": direction}
            counts[k] += 1
    return {"address": res.get("address"), "entries": entries, "counts": counts,
            "sent": len(res["sent"]), "received": len(res["received"])}


def _gaps(rpc: Any, f: dict[str, Any]) -> list[str]:
    """Known reasons why this node's list can lack transfers, whatever the other node lists."""
    out = []
    try:
        version = rpc.call("getversion", [])
        if (version.get("application") or {}).get("saveinvocations"):
            # Before 0.125.0 such a node skipped the transfers of every transaction, a plain wallet transfer included, and kept
            # only block-level ones (fee burns, rewards). 0.125.0 indexes new blocks correctly, but older ones stay as they are.
            out.append("runs with SaveInvocations: before NeoGo 0.125.0 such a node indexed no transfer made by a transaction, "
                       "ordinary wallet transfers included, and an upgrade does not add them (nspcc-dev/neo-go#4558)")
    except (RpcError, KeyError, AttributeError):  # KeyError: a recording made before 0.6.4
        out.append("did not say how it runs (getversion), so its index may lack transfers")
    if PAGE in (f["sent"], f["received"], f["sent"] + f["received"]):
        out.append(f"returned {PAGE:,} entries, the usual limit of one answer: older transfers are probably cut off "
                   "(use --since and --until)")
    return out


def _holds(log: Any, entry: dict[str, Any]) -> bool:
    """Does the application log contain a Transfer of this asset and amount?"""
    want = str(entry["amount"])
    for ex in (log or {}).get("executions") or []:
        for n in ex.get("notifications") or []:
            if n.get("eventname") != "Transfer" or n.get("contract") != entry["assethash"]:
                continue
            vals = (n.get("state") or {}).get("value") or []
            if len(vals) == 3 and str(vals[2].get("value")) == want:
                return True
    return False


def _diagnose(holder: Any, lacker: Any, entry: dict[str, Any]) -> dict[str, Any]:
    """`holder` lists the transfer, `lacker` does not: what does `lacker` know about this transaction?"""
    height, tx = entry["blockindex"], entry["txhash"]
    out: dict[str, Any] = {"tx": tx, "block": height}
    try:
        out["block_hash_agrees"] = holder.call("getblock", [height, 1])["hash"] == lacker.call("getblock", [height, 1])["hash"]
    except RpcError as exc:
        out["block_hash_agrees"] = None
        out["note"] = str(exc)
    try:
        log = lacker.call("getapplicationlog", [tx])
        out["log_state"] = (log.get("executions") or [{}])[0].get("vmstate")
        out["block_level"] = all(ex.get("trigger") in ("OnPersist", "PostPersist") for ex in log.get("executions") or [{}])
        out["log_has_transfer"] = _holds(log, entry)
    except RpcError as exc:
        out["log_state"] = None
        out["log_has_transfer"] = False
        out["note"] = str(exc)
    if out["block_hash_agrees"] is False:
        out["verdict"] = "chains differ"
    elif out["block_hash_agrees"] is None:
        out["verdict"] = "block not compared"
    elif out["log_state"] is None:
        out["verdict"] = "no application log"
    elif not out["log_has_transfer"]:
        out["verdict"] = "log lacks the transfer"
    elif out.get("block_level"):
        out["verdict"] = "block-level transfer"
    else:
        out["verdict"] = "index gap"
    return out


def compare(a: Any, b: Any, account: str, since_ms: int = 0, until_ms: int | None = None,
            max_txs: int = MAX_TXS, book: Any = None) -> dict[str, Any]:
    """Compare node `a` (the one in doubt) with node `b` (the reference)."""
    fa, fb = fetch(a, account, since_ms, until_ms), fetch(b, account, since_ms, until_ms)
    only_b = [k for k in fb["entries"] if k not in fa["entries"]]
    only_a = [k for k in fa["entries"] if k not in fb["entries"]]
    # NeoGo and C# neo-cli number transfernotifyindex differently (0 and 1 for the same Transfer): pair entries
    # that differ only in that index.
    unpaired: dict[tuple[Any, ...], list[tuple[Any, ...]]] = {}
    for k in only_a:
        unpaired.setdefault(k[:2] + k[3:], []).append(k)
    paired = set()
    for k in only_b:
        if unpaired.get(k[:2] + k[3:]):
            paired.update((k, unpaired[k[:2] + k[3:]].pop()))
    only_b = [k for k in only_b if k not in paired]
    only_a = [k for k in only_a if k not in paired]
    dup = {n: sum(c - 1 for c in f["counts"].values()) for n, f in (("a", fa), ("b", fb))}
    m: dict[str, Any] = {
        "account": fb["address"] or account, "since": since_ms,
        "a": {"sent": fa["sent"], "received": fa["received"]},
        "b": {"sent": fb["sent"], "received": fb["received"]},
        "missing_in_a": [], "missing_in_b": [], "repeats": dup, "undiagnosed": 0,
        "incomplete": {"a": _gaps(a, fa), "b": _gaps(b, fb)},
    }
    # (result key, entries only the other node lists, where they come from, node that lacks them, node that has them)
    for field, keys, src, lacker, holder in (("missing_in_a", only_b, fb, a, b), ("missing_in_b", only_a, fa, b, a)):
        done: dict[str, dict[str, Any]] = {}
        for k in sorted(keys, key=lambda k: (-src["entries"][k]["blockindex"], k[1], str(k[2]))):
            e = src["entries"][k]
            row = {"direction": e["direction"], "block": e["blockindex"], "tx": e["txhash"], "asset": e["assethash"],
                   "amount": str(e["amount"]), "counterparty": e.get("transferaddress"), "timestamp": e["timestamp"],
                   "verdict": None}
            if e["txhash"] not in done and len(done) < max_txs:
                done[e["txhash"]] = _diagnose(holder, lacker, e)
            if e["txhash"] in done:
                row["verdict"] = done[e["txhash"]]["verdict"]
            else:
                m["undiagnosed"] += 1
            tok = book.token(e["assethash"]) if book else None
            if tok:
                row["token"], row["amount_text"] = tok.symbol, format_amount(int(e["amount"]), tok.decimals)
            m[field].append(row)
    m["verdicts"] = dict(Counter(r["verdict"] for r in m["missing_in_a"] + m["missing_in_b"] if r["verdict"]))
    m["identical"] = not (m["missing_in_a"] or m["missing_in_b"] or dup["a"] != dup["b"])
    return m
