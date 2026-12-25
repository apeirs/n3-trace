"""`neofs-epoch`: what a NeoFS FS-chain epoch costs in GAS.

Per epoch, from the chain: the `netmap.newEpoch` transaction and every other transaction in the epoch's blocks,
grouped by the method the entry script calls (`settleContainerPayment` among them), with GAS used, system fee and
network fee. Epoch e runs from block getEpochBlock(e) + 1 (the block with its newEpoch transaction) to
getEpochBlock(e + 1).

Where the newEpoch GAS goes is measured by test invocations on the current state, because the public FS-chain
nodes refuse historic invocations: newEpoch(current + 1) as a whole, each NeoFS contract it calls on its own, and
newEpoch again after minting to one new balance account. Each call sits between two System.Runtime.GasLeft
syscalls, so the entry script's own cost is not counted. The signers are those of the last newEpoch transaction.
"""

from __future__ import annotations

import hashlib
import statistics
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .chain import ContractBook
from .codec import b64d, b64e, hash_to_le, to_hash
from .rpc import RpcError, app_execution, block_txs
from .script import decode_script
from .vm import emit_contract_call, syscall_id

BATCH = 40
STDLIB = "0xacce6fd80d44e1796aa0c2c625e9e4e0ce39efc0"
SETTLE = "settleContainerPayment"
_GASLEFT = b"\x41" + syscall_id("System.Runtime.GasLeft")
# The account minted to in the marginal-cost replay; any account without a balance entry does.
PROBE_ACCOUNT = hashlib.sha256(b"n3-trace neofs-epoch probe account").digest()[:20]


class EpochError(ValueError):
    """The epoch range or the NeoFS contracts could not be read."""


def _stack_int(res: Any) -> int:
    if isinstance(res, RpcError) or res.get("state") != "HALT":
        raise EpochError(f"invocation failed: {res if isinstance(res, RpcError) else res.get('exception')}")
    return int(res["stack"][0]["value"])


def _nns(rpc: Any, name: str) -> str:
    nns = rpc.call("getcontractstate", [1])["hash"]
    res = rpc.call("invokefunction", [nns, "resolve", [{"type": "String", "value": name}, {"type": "Integer", "value": "16"}]])
    try:
        text = b64d(res["stack"][0]["value"][0]["value"]).decode()
        return to_hash(text if text.startswith("N") else "0x" + text.removeprefix("0x"))
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise EpochError(f"NNS has no TXT record for {name}; give --netmap HASH") from exc


def _fetch(rpc: Any, reqs: list[tuple[str, list[Any]]], what: str, jobs: int,
           progress: Callable[[str], None] | None) -> list[Any]:
    """Batches of 40, `jobs` at a time on separate endpoints; any failed request stops the run."""
    jobs = max(1, min(jobs, getattr(rpc, "lanes", 1)))
    chunks = [reqs[i:i + BATCH] for i in range(0, len(reqs), BATCH)]

    def one(k: int) -> list[Any]:
        res = rpc.batch(chunks[k], k % jobs)
        for (m, p), r in zip(chunks[k], res):
            if isinstance(r, RpcError):
                raise EpochError(f"{what}: {m} {p[0]} failed: {r}")
        return res

    out: list[Any] = []
    with ThreadPoolExecutor(jobs) as ex:
        for k, res in enumerate(ex.map(one, range(len(chunks)))):
            out += res
            if progress:
                progress(f"{what}: {min((k + 1) * BATCH, len(reqs)):,} of {len(reqs):,}")
    return out


def _group(rows: list[dict[str, Any]]) -> dict[str, Any]:
    gas = sorted(r["gasconsumed"] for r in rows)
    return {
        "count": len(rows),
        "faulted": sum(r["state"] != "HALT" for r in rows),
        "false": sum(r["result"] is False for r in rows),
        "gasconsumed": sum(gas),
        "min": gas[0] if gas else 0,
        "median": statistics.median_low(gas) if gas else 0,
        "max": gas[-1] if gas else 0,
        "sysfee": sum(r["sysfee"] for r in rows),
        "netfee": sum(r["netfee"] for r in rows),
    }


def summarize(blocks: list[dict[str, Any]], logs: dict[str, Any], book: ContractBook, netmap: str,
              balance: str | None) -> dict[str, Any]:
    """Transactions of one epoch's blocks, grouped by entry-script calls. `logs` maps tx hash to application log."""
    rows = []
    for b in blocks:
        for t in block_txs(b):
            calls = decode_script(b64d(t["script"])).calls
            book.prefetch(c.contract for c in calls if c.contract)
            ex = app_execution(logs[t["hash"]], t["hash"])
            stack = ex.get("stack") or []
            rows.append({
                "hash": t["hash"], "block": int(b["index"]),
                "calls": ", ".join(f"{book.name(c.contract) if c.contract else '?'}.{c.method or '?'}" for c in calls) or "(no calls)",
                "methods": {(c.contract, c.method) for c in calls},
                "state": ex.get("vmstate"), "gasconsumed": int(ex.get("gasconsumed") or 0),
                "sysfee": int(t.get("sysfee") or 0), "netfee": int(t.get("netfee") or 0),
                "result": stack[0].get("value") if stack and isinstance(stack[0], dict) and stack[0].get("type") == "Boolean" else None,
                "signers": t.get("signers") or [],
            })
    new = [r for r in rows if (netmap, "newEpoch") in r["methods"]]
    by: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by.setdefault(r["calls"], []).append(r)
    groups = sorted(({"calls": k, **_group(v)} for k, v in by.items()), key=lambda x: (-x["count"], x["calls"]))
    times = [int(b.get("time") or 0) for b in blocks]
    return {
        "transactions": len(rows),
        "time": [min(times), max(times)] if times else None,
        "newepoch": [{k: r[k] for k in ("hash", "block", "state", "gasconsumed", "sysfee", "netfee")} for r in new],
        "settle": _group([r for r in rows if (balance, SETTLE) in r["methods"]]),
        "groups": groups,
        "_signers": new[-1]["signers"] if new else None,
    }


def _bracket(contract: str, method: str, args: list[Any]) -> bytes:
    return _GASLEFT + emit_contract_call(hash_to_le(contract), method, args) + _GASLEFT


def _cost(res: Any, gl: int) -> int:
    """GAS between the two GasLeft results at the end of the stack, less one GasLeft syscall."""
    if isinstance(res, RpcError):
        raise EpochError(f"replay failed: {res}")
    if res.get("state") != "HALT":
        raise EpochError(f"replay FAULTed: {res.get('exception')}")
    ints = [int(x["value"]) for x in res.get("stack") or [] if x.get("type") == "Integer"]
    return ints[-2] - ints[-1] - gl


def split(rpc: Any, book: ContractBook, netmap: str, balance: str | None, signers: list[dict[str, Any]],
          epoch: int) -> dict[str, Any]:
    """newEpoch(epoch) on the current state, its NeoFS callees on their own, and the cost of one more account."""
    gl_res, whole, height = rpc.batch([("invokescript", [b64e(_GASLEFT + _GASLEFT), signers]),
                                       ("invokescript", [b64e(_bracket(netmap, "newEpoch", [epoch])), signers, True]),
                                       ("getblockcount", [])])
    if isinstance(gl_res, RpcError):
        raise EpochError(f"invokescript failed: {gl_res}")
    ints = [int(x["value"]) for x in gl_res["stack"]]
    gl = ints[0] - ints[1]
    total = _cost(whole, gl)

    def find(nodes: list[dict[str, Any]]) -> dict[str, Any] | None:
        for n in nodes:
            if n.get("hash") == netmap:
                return n
            hit = find(n.get("call") or [])
            if hit:
                return hit
        return None

    node = find((whole.get("diagnostics") or {}).get("invokedcontracts") or [])
    if node is None:
        raise EpochError("the node's answer has no call tree for newEpoch, so its cost cannot be split")
    callees = [c for c in node.get("call") or [] if c.get("hash")]
    book.prefetch(c["hash"] for c in callees)
    measured = []
    for h in dict.fromkeys(c["hash"] for c in callees):
        c = book.get(h)
        if c is not None and (c.id or 0) >= 0 and c.method("newEpoch", 1) is not None:
            measured.append(h)
    reqs = [("invokescript", [b64e(_bracket(h, "newEpoch", [epoch])), signers]) for h in measured]
    bal = book.get(balance) if balance else None
    marginal_ok = balance in measured and bal is not None and bal.method("mint", 3) is not None
    if marginal_ok:
        mint = emit_contract_call(hash_to_le(balance), "mint", [PROBE_ACCOUNT, 1, b"n3-trace"])
        reqs.append(("invokescript", [b64e(mint + _bracket(netmap, "newEpoch", [epoch])), signers]))
    res = rpc.batch(reqs) if reqs else []
    parts = [{"contract": h, "name": book.name(h), "method": "newEpoch", "gas": _cost(r, gl)} for h, r in zip(measured, res)]
    out: dict[str, Any] = {
        "epoch": epoch, "state_after": int(height) - 1 if not isinstance(height, RpcError) else None,
        "total": total, "parts": parts, "netmap_rest": total - sum(p["gas"] for p in parts),
        "calls": {book.name(h): sum(c["hash"] == h for c in callees) for h in dict.fromkeys(c["hash"] for c in callees)},
    }
    bnode = next((c for c in callees if c["hash"] == balance), None)
    if bnode is not None:
        accounts = sum(c.get("hash") == STDLIB for c in bnode.get("call") or [])
        bgas = next((p["gas"] for p in parts if p["contract"] == balance), None)
        out["accounts"] = accounts
        out["per_account_mean"] = bgas // accounts if bgas is not None and accounts else None
        out["per_account_marginal"] = _cost(res[-1], gl) - total if marginal_ok else None
    return out


def epoch_report(rpc: Any, epoch: int | None = None, last: int = 1, netmap: str | None = None, jobs: int = 3,
                 progress: Callable[[str], None] | None = None, replay: bool = True) -> dict[str, Any]:
    if last < 1:
        raise EpochError("--last takes a positive number of epochs")
    netmap = to_hash(netmap) if netmap else _nns(rpc, "netmap.neofs")
    try:
        balance: str | None = _nns(rpc, "balance.neofs")
    except (EpochError, RpcError):
        balance = None
    book = ContractBook(rpc)
    current, count = rpc.batch([("invokefunction", [netmap, "epoch", []]), ("getblockcount", [])])
    current = _stack_int(current)
    hi = current - 1 if epoch is None else epoch
    lo = hi - last + 1
    if hi > current or lo < 1:
        raise EpochError(f"epochs {lo}-{hi} are outside 1-{current} (the current epoch)")
    eps = list(range(lo, hi + 1))
    marks = rpc.batch([("invokefunction", [netmap, "getEpochBlock", [{"type": "Integer", "value": str(e)}]])
                       for e in eps + ([hi + 1] if hi < current else [])])
    starts = [_stack_int(r) for r in marks]
    if starts[0] == 0:
        raise EpochError(f"the netmap contract keeps no block for epoch {lo}")
    ends = starts[1:] + ([int(count) - 1] if hi == current else [])
    ranges = [(s + 1, e) for s, e in zip(starts, ends)]
    blocks = _fetch(rpc, [("getblock", [i, True]) for a, b in ranges for i in range(a, b + 1)], "blocks", jobs, progress)
    hashes = [t["hash"] for b in blocks for t in block_txs(b)]
    logs = dict(zip(hashes, _fetch(rpc, [("getapplicationlog", [h]) for h in hashes], "application logs", jobs, progress)))
    out_eps, k, signers = [], 0, None
    for e, (a, b) in zip(eps, ranges):
        mine = blocks[k:k + b - a + 1]
        k += b - a + 1
        s = summarize(mine, logs, book, netmap, balance)
        signers = s.pop("_signers") or signers
        out_eps.append({"epoch": e, "from": a, "to": b, "complete": e < current, **s})
    model: dict[str, Any] = {"kind": "neofs-epoch", "netmap": netmap, "balance": balance, "current_epoch": current,
                             "epochs": out_eps}
    if replay:
        if signers is None:
            model["split"] = {"error": "no newEpoch transaction in these epochs to take the signers from"}
        else:
            if progress:
                progress(f"replaying newEpoch({current + 1})")
            try:
                model["split"] = split(rpc, book, netmap, balance, signers, current + 1)
            except (EpochError, RpcError, KeyError, IndexError, TypeError) as exc:
                model["split"] = {"error": str(exc)}
    return model
