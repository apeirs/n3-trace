"""Where a FAULT happened and, for a few causes the manifest can confirm, why. Plus `faults`: a block range scan.

NeoGo reports a FAULT as `at instruction N (OPCODE): message`, where N is an offset in the script of the context
that failed, not in the entry script. The contexts alive at that moment are a prefix of the replay's call tree,
taken along the last call at each level. The faulting one is found by checking which of them has OPCODE at offset
N, in the entry script or in a contract's NEF; the ABI method is the one whose code holds that offset.
"""

from __future__ import annotations

import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .chain import Contract, ContractBook
from .codec import b64d, le_to_hash
from .rpc import RpcError, app_execution, block_txs
from .script import DecodedScript, decode_script
from .vm import SYSCALLS, DisassemblyError, Instr, disassemble

_AT = re.compile(r"^at instruction (\d+) \(([A-Z0-9_]+)\): (.*)$", re.S)
_NESTED = re.compile(r"^[^:]*: (at instruction \d+ \(.*)$", re.S)
_THROWS = {"THROW", "ABORT", "ABORTMSG", "ASSERT", "ASSERTMSG"}
BASILISK_MAINNET = 4_120_000


def parse_exception(exc: str | None) -> tuple[int, str, str] | None:
    """(offset, opcode, message) of a NeoGo FAULT exception, or None for any other text."""
    m = _AT.match(exc or "")
    return (int(m.group(1)), m.group(2), m.group(3)) if m else None


def _instr_at(script: bytes | None, offset: int) -> tuple[list[Instr], int] | None:
    """The disassembly and the index of the instruction starting at `offset`, if there is one."""
    if not script:
        return None
    try:
        ins = disassemble(script)
    except DisassemblyError:
        return None
    for i, x in enumerate(ins):
        if x.offset == offset:
            return ins, i
        if x.offset > offset:
            break
    return None


def _function_at(c: Contract, inits: list[int], offset: int) -> tuple[str | None, int] | None:
    """(ABI method or None, start) of the function holding `offset`. Functions start at an ABI offset or, for the
    compiler's private ones, at an INITSLOT (one without arguments or locals has none and is not told apart)."""
    m = c.method_at(offset)
    start = max((o for o in inits if o <= offset), default=-1)
    if m and m[1] >= start:
        return m
    return (None, start) if start >= 0 else None


def _active_path(invoked: list[dict[str, Any]]) -> list[str]:
    """Hashes along the last call at each level, from the entry script down."""
    out: list[str] = []
    nodes = invoked
    while nodes:
        out.append(nodes[-1].get("hash"))
        nodes = nodes[-1].get("call") or []
    return out


def locate(exception: str | None, invoked: list[dict[str, Any]] | None, entry: bytes,
           decoded: DecodedScript | None, book: ContractBook) -> dict[str, Any] | None:
    """The contract, ABI method, offset and opcode where the FAULT happened, or None when it cannot be pinned.

    With a call tree, the candidates are the contexts along its last branch; without one, the entry script and the
    contracts it calls directly. A candidate matches when an instruction with the reported opcode starts at the
    reported offset in its script. The deepest match wins; `also` counts other contracts that match too.
    """
    p = parse_exception(exception)
    if p is None:
        return None
    offset, op, message = p
    # Older NeoGo nodes logged a contract's FAULT under a native that called it (onNEP17Payment under a transfer)
    # as `at instruction N (SYSCALL): failed native call: at instruction M (OP): ...`: the inner one is deeper.
    inner = _NESTED.match(message)
    if inner:
        loc = locate(inner.group(1), invoked, entry, decoded, book)
        if loc is not None:
            return loc
    if invoked:
        path = _active_path(invoked)
        cands: list[str | None] = [None] + path[1:]  # None = the entry script
    else:
        cands = [None] + [c.contract for c in (decoded.calls if decoded else []) if c.contract]
    book.prefetch(h for h in cands if h)
    hits: list[tuple[Contract | None, list[Instr], int]] = []
    for h in reversed(cands):
        c = book.get(h) if h else None
        if h and c is None:
            continue
        found = _instr_at(c.script if c else entry, offset)
        if found and found[0][found[1]].name == op:
            hits.append((c, *found))
    if not hits:
        return None
    c, ins, i = hits[0]
    loc: dict[str, Any] = {"offset": offset, "opcode": op, "message": message,
                           "contract": c.hash if c else None, "name": c.name if c else "entry script"}
    if op == "SYSCALL":
        loc["syscall"] = SYSCALLS.get(ins[i].operand)
    if c is not None:
        inits = [x.offset for x in ins if x.name == "INITSLOT"]
        fn = _function_at(c, inits, offset)
        if fn and fn[0]:
            loc["method"], loc["method_offset"] = fn
        elif fn:
            loc["function_offset"] = fn[1]  # a function the ABI does not list: name the one method that calls it
            refs = {(_function_at(c, inits, x.offset) or (None,))[0] for x in ins
                    if x.name in ("CALL", "CALL_L", "PUSHA") and x.jump_target() == fn[1]}
            if len(refs) == 1 and None not in refs:
                loc["called_from"] = refs.pop()
    elif decoded is not None:
        before = [x for x in decoded.calls if x.offset <= offset]
        if before:
            loc["entry_call"] = before[-1].index + 1
    others = {x[0].hash if x[0] else None for x in hits[1:]} - {loc["contract"]}
    if others:
        loc["also"] = len(others)
    if not invoked:
        loc["direct_only"] = True  # deeper contracts were not checked: a callee's callee may have faulted
    loc["_ins"], loc["_i"] = ins, i
    return loc


def _pushed(ins: list[Instr], i: int) -> Any:
    try:
        return ins[i].push_value() if i >= 0 else None
    except ValueError:
        return None


def _callee(loc: dict[str, Any], c: Contract) -> tuple[str | None, str | None]:
    """(hash, method) of the call at the fault, when the script names them as constants."""
    ins, i = loc["_ins"], loc["_i"]
    x = ins[i]
    if x.name == "CALLT":
        k = int.from_bytes(x.operand, "little")
        if k < len(c.tokens):
            t = c.tokens[k]
            return t.get("hash"), t.get("method")
        return None, None
    h, m = _pushed(ins, i - 1), _pushed(ins, i - 2)
    h = le_to_hash(h) if isinstance(h, bytes) and len(h) == 20 else None
    m = m.decode("utf-8", "replace") if isinstance(m, bytes) else None
    return h, m


def _perm_text(perms: list[dict[str, Any]] | None, book: ContractBook) -> str:
    out = []
    for p in perms or []:
        c, ms = p.get("contract"), p.get("methods")
        who = "any contract" if c == "*" else (book.name(c) if isinstance(c, str) and c.startswith("0x") else f"group {str(c)[:12]}…")
        out.append(f"{who}: {'any method' if ms == '*' else ', '.join(ms or []) or 'no method'}")
    return "; ".join(out) or "none"


def cause(loc: dict[str, Any] | None, book: ContractBook, height: int | None = None) -> dict[str, Any] | None:
    """A cause the contract's manifest confirms: an undeclared or malformed event, a call its permissions do not
    allow, or a NEP-17 transfer that throws. None otherwise: the raw exception then speaks for itself."""
    if not loc or loc.get("contract") is None:
        return None
    c = book.get(loc["contract"])
    if c is None:
        return None
    msg = loc["message"]
    if loc.get("syscall") == "System.Runtime.Notify":
        m = re.search(r"notification (.+?) (does not exist|is invalid: (.*))$", msg)
        if m:
            ev = m.group(1)
            rule = (" Since the Basilisk hardfork (mainnet block 4,120,000) that FAULTs the transaction; before it the "
                    "node only logged it.")
            declared = c.events.get(ev)
            if m.group(2) == "does not exist":
                if declared is not None:
                    return {"kind": "undeclared-event", "event": ev, "text": (
                        f"{c.name} emitted event '{ev}' that its manifest did not declare then; the current manifest "
                        f"declares it, so the contract was updated after this transaction.")}
                names = ", ".join(c.events) or "none"
                return {"kind": "undeclared-event", "event": ev, "text": (
                    f"{c.name} emitted event '{ev}' (Runtime.Notify), which its manifest does not declare "
                    f"(declared: {names}).{rule}")}
            detail = m.group(3)
            n = re.search(r"number of parameters and items: (\d+) vs (\d+)", detail)
            if n:
                want, got = int(n.group(1)), int(n.group(2))
                params = ", ".join(p["name"] for p in declared or [])
                ok = declared is not None and len(declared) == want
                return {"kind": "event-arity", "event": ev, "declared": want, "emitted": got, "text": (
                    f"{c.name} emitted '{ev}' with {got} argument(s); its manifest declares {want} ({params})"
                    + ("" if ok else "; the current manifest differs, so the contract was updated since") + f".{rule}")}
            return {"kind": "event-type", "event": ev, "text": f"{c.name} emitted '{ev}' with arguments its manifest "
                    f"does not allow: {detail}.{rule}"}
    if msg.endswith("disallowed method call") and (loc.get("syscall") == "System.Contract.Call" or loc["opcode"] == "CALLT"):
        h, meth = _callee(loc, c)
        perms = _perm_text(c.permissions, book)
        out = {"kind": "permission", "callee": h, "method": meth, "permissions": c.permissions}
        target = book.get(h) if h else None
        if target is not None and meth and c.permissions is not None:
            if c.can_call(target, meth):
                out["text"] = (f"the node refused {c.name}'s call to {target.name}.{meth}, which its current manifest "
                               f"permissions allow ({perms}): the manifest was updated since")
            else:
                out["text"] = (f"{c.name} called {target.name}.{meth}, which its manifest permissions do not allow "
                               f"(they allow {perms})")
        else:
            what = f"{book.name(h) if h else 'a contract computed at run time'}.{meth or '?'}"
            out["text"] = f"{c.name} called {what}, which its manifest permissions do not allow (they allow {perms})"
        return out
    if loc.get("method") == "transfer" and loc["opcode"] in _THROWS and "NEP-17" in _standards(c):
        return {"kind": "nep17-transfer-throws", "text": (
            f"{c.name}.transfer threw ({msg}) instead of returning false. NEP-17 has transfer return false when the "
            "balance is too low or the sender did not sign; it throws only on bad arguments (a negative amount, an "
            "invalid address). Callers that check the result FAULT instead of handling false.")}
    return None


def _standards(c: Contract) -> set[str]:
    return {"NEP-17" if s in ("NEP-17", "NEP17") else s for s in c.standards}


def explain(exception: str | None, invoked: list[dict[str, Any]] | None, entry: bytes,
            decoded: DecodedScript | None, book: ContractBook) -> dict[str, Any] | None:
    """Location and confirmed cause of one FAULT, as JSON-ready data (None when the location is unknown)."""
    loc = locate(exception, invoked, entry, decoded, book)
    if loc is None:
        return None
    why = cause(loc, book)
    loc.pop("_ins"), loc.pop("_i")
    if why is not None:
        loc["cause"] = why
    return loc


def _who(f: dict[str, Any]) -> str:
    """`Contract.method`, or `Contract.caller > function at N` / `Contract, function at N` for one the ABI does not list."""
    if f.get("method"):
        return f"{f['name']}.{f['method']}"
    if "function_offset" not in f:
        return f"{f['name']}.?"
    if f.get("called_from"):
        return f"{f['name']}.{f['called_from']} > function at {f['function_offset']}"
    return f"{f['name']}, function at {f['function_offset']}"


def where_text(f: dict[str, Any]) -> str:
    """`Contract.method (0x…) at instruction N (OP)` for one located FAULT."""
    if f.get("contract") is None:
        who = "entry script" + (f", after call #{f['entry_call']}" if f.get("entry_call") else "")
    else:
        h = f["contract"]
        who = f"{_who(f)} ({h[:10]}…{h[-4:]})"
    op = f["opcode"] + (f" {f['syscall']}" if f.get("syscall") else "")
    also = f"; {f['also']} other contract(s) on the call path have the same opcode there" if f.get("also") else ""
    if f.get("direct_only"):
        also += "; no replay reproduced the FAULT, so only the entry script and the contracts it calls were checked"
    return f"{who} at instruction {f['offset']} ({op}){also}"


# -- faults: scan a block range ------------------------------------------------------------------------------------
BATCH = 40
PROGRESS_EVERY = 10.0  # seconds between progress lines on a terminal


class ScanError(Exception):
    """A block or log could not be read: the scan stops rather than report a partial result."""


def _app(log: Any) -> dict[str, Any]:
    return next((e for e in (log.get("executions") or []) if e.get("trigger") == "Application"), {})


def scan(rpc: Any, lo: int, hi: int, jobs: int = 3, progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Every FAULTed transaction in blocks lo..hi, located and grouped by contract, method and cause.

    Blocks and logs are read in batches of 40, `jobs` at a time, each job on its own endpoint. Any batch that fails
    after the client's retries stops the scan with ScanError: no partial result is returned as if it were complete.
    """
    jobs = max(1, min(jobs, getattr(rpc, "lanes", 1)))

    last = [time.monotonic()]

    last = [time.monotonic()]

    def run(reqs: list[tuple[str, list[Any]]], what: str) -> list[Any]:
        chunks = [reqs[i:i + BATCH] for i in range(0, len(reqs), BATCH)]

        def one(k: int) -> list[Any]:
            try:
                res = rpc.batch(chunks[k], k % jobs)
            except RpcError as exc:
                raise ScanError(f"{what}: {exc}") from exc
            for (m, p), r in zip(chunks[k], res):
                if isinstance(r, RpcError):
                    raise ScanError(f"{what}: {m} {p[0]} failed: {r}")
            return res

        out: list[Any] = []
        ex = ThreadPoolExecutor(jobs)
        try:
            for k, res in enumerate(ex.map(one, range(len(chunks)))):
                out += res
                if progress and time.monotonic() - last[0] >= PROGRESS_EVERY:
                    last[0] = time.monotonic()
                    bad = sum(1 for r in out if isinstance(r, dict) and _app(r).get("vmstate", "HALT") != "HALT")
                    progress(f"{what}: {min((k + 1) * BATCH, len(reqs)):,} of {len(reqs):,}"
                             + (f", {bad:,} FAULTs so far" if what != "blocks" else ""))
        finally:
            ex.shutdown(wait=True, cancel_futures=True)  # on a failure, do not keep loading the nodes
        return out

    blocks = run([("getblock", [i, True]) for i in range(lo, hi + 1)], "blocks")
    try:
        txs = [(int(b["index"]), t.get("hash") if isinstance(t, dict) else t) for b, ts in
               zip(blocks, map(block_txs, blocks)) for t in ts]
    except RpcError as exc:
        raise ScanError(f"blocks: {exc}") from exc
    logs = run([("getapplicationlog", [h]) for _b, h in txs], "application logs")
    faulted = []
    for (bi, h), log in zip(txs, logs):
        try:
            ex = app_execution(log, h)
        except RpcError as exc:
            raise ScanError(f"application logs: {exc}") from exc
        if ex["vmstate"] != "HALT":
            faulted.append({"hash": h, "block": bi, "exception": ex.get("exception"),
                            "gasconsumed": int(ex.get("gasconsumed") or 0)})

    book = ContractBook(rpc)
    for k, f in enumerate(faulted):
        if progress:
            progress(f"locating FAULT {k + 1} of {len(faulted)}")
        try:
            tx = rpc.call("getrawtransaction", [f["hash"], True])
        except RpcError as exc:
            raise ScanError(f"getrawtransaction {f['hash']}: {exc}") from exc
        script = b64d(tx["script"])
        decoded = decode_script(script)
        invoked = None
        try:
            r = rpc.call("invokescripthistoric", [f["block"] - 1, tx["script"], tx.get("signers") or [], True])
            if r.get("exception") == f["exception"]:
                invoked = (r.get("diagnostics") or {}).get("invokedcontracts")
        except RpcError:
            pass  # beyond the node's state history: locate against the entry script and its direct callees
        f["sender"] = tx.get("sender")
        f["calls"] = [f"{book.name(c.contract) if c.contract else '?'}.{c.method or '?'}" for c in decoded.calls]
        f["fault"] = explain(f["exception"], invoked, script, decoded, book)

    groups: dict[tuple[Any, ...], dict[str, Any]] = {}
    for f in faulted:
        loc = f["fault"] or {}
        why = loc.get("cause") or {}
        kind = why.get("kind") or "exception"
        detail = why.get("event") or (f"{why.get('callee')}.{why.get('method')}" if kind == "permission" else
                                      loc.get("message") or f["exception"] or "?")
        if loc.get("contract"):
            where = _who(loc)
        else:
            where = "entry script" if loc else "not located: " + (", ".join(f["calls"]) or "no calls")
        g = groups.setdefault((loc.get("contract"), where, kind, detail), {
            "contract": loc.get("contract"), "where": where, "cause": kind,
            "text": why.get("text") or detail, "count": 0, "txs": []})
        g["count"] += 1
        g["txs"].append(f["hash"])
    ordered = sorted(groups.values(), key=lambda g: (-g["count"], g["where"]))
    times = [int(b.get("time") or 0) for b in blocks]
    return {"kind": "faults", "from": lo, "to": hi, "blocks": hi - lo + 1,
            "time": [min(times), max(times)] if times else None,
            "transactions": len(txs), "faulted": faulted, "groups": ordered}


def progress_printer() -> Callable[[str], None] | None:
    if not sys.stderr.isatty():
        return None
    return lambda s: print(f"\r\x1b[K{s}", end="", file=sys.stderr, flush=True)
