"""Run a transaction that is not on chain yet and say what signing it would do.

Input is one of: the raw transaction bytes a wallet or dApp is about to sign (signed or not), an entry script
plus signers, the invocation request a dApp sends to a wallet (neon-dappkit / WalletConnect
`ContractInvocationMulti` JSON), or a single contract call written as `contract method args...` (arguments are
checked against the contract's ABI). Nothing is signed or sent: the node only runs the script in a test invocation.
"""

from __future__ import annotations

import base64
import json
import math
import re
from decimal import Decimal
from typing import Any

from . import storage as storage_mod
from .chain import ContractBook
from .codec import address_to_le, b64e, hash_to_le, parse_amount, to_hash
from .fault import explain
from .rpc import RpcError
from .script import decode_script
from .trace import (
    MISSING_DIAGNOSTICS, NO_DIAGNOSTICS, TraceError, balance_deltas, call_tree, calls_view, fault_hint, gas, notifications_view, scope_notes,
    lacks_diagnostics, last_entered, plain_invoke, transfers_view, tree_count, tree_depth, unread_transfers,
)
from .tx import Transaction, TxFormatError, parse_scopes, rpc_signer, scope_names, signer_view
from .values import item_value, render
from .vm import emit_contract_call

ALIASES = {"gas": "GasToken", "neo": "NeoToken", "policy": "PolicyContract", "management": "ContractManagement",
           "ledger": "LedgerContract", "oracle": "OracleContract", "roles": "RoleManagement", "stdlib": "StdLib",
           "crypto": "CryptoLib", "notary": "Notary"}

VALID_SCOPES = {"None", "CalledByEntry", "CustomContracts", "CustomGroups", "WitnessRules", "Global"}


class PreviewError(ValueError):
    """The input could not be turned into something to run."""


# -- inputs -------------------------------------------------------------------------------------------------------
def parse_signer(spec: str, allowed: list[str] | None = None) -> dict[str, Any]:
    """'NAddr' or 'NAddr:CalledByEntry' or '0xhash:CustomContracts' -> internal signer dict."""
    acct, _, scopes = spec.partition(":")
    try:
        h = to_hash(acct)
    except ValueError as exc:
        raise PreviewError(str(exc)) from exc
    names = parse_scopes(scopes) if scopes else ["CalledByEntry"]
    bad = [n for n in names if n not in VALID_SCOPES]
    if bad:
        raise PreviewError(f"unknown scope {bad[0]!r}; use one of {', '.join(sorted(VALID_SCOPES))}")
    if "WitnessRules" in names or "CustomGroups" in names:
        raise PreviewError("WitnessRules and CustomGroups signers can only be previewed from raw transaction bytes")
    s: dict[str, Any] = {"account": h, "scopes": names}
    if "CustomContracts" in names:
        if not allowed:
            raise PreviewError("a CustomContracts signer needs --allow CONTRACT")
        s["allowedcontracts"] = [to_hash(a) for a in allowed]
    return s


def resolve_contract(ref: str, book: ContractBook) -> str:
    book.load_natives()
    name = ALIASES.get(ref.lower(), ref)
    for h, c in list(book._by_hash.items()):
        if c is not None and c.native and c.name.lower() == name.lower():
            return h
    try:
        h = to_hash(ref)
    except ValueError as exc:
        raise PreviewError(f"{ref!r} is not a contract hash or a native contract name") from exc
    if book.get(h) is None:
        raise PreviewError(f"no contract {h} on this network")
    return h


def _loose(v: Any) -> Any:
    """A JSON value as a stack value: N-addresses and 0x+40 hex become Hash160, other 0x hex bytes, text UTF-8."""
    if isinstance(v, str):
        if v.startswith("N") and len(v) == 34:
            return address_to_le(v)
        if v.lower().startswith("0x"):
            h = v[2:]
            return hash_to_le(v) if len(h) == 40 else bytes.fromhex(h)
        return v.encode()
    if isinstance(v, list):
        return [_loose(x) for x in v]
    if isinstance(v, dict):
        raise PreviewError("maps are not supported as call arguments; pass the raw script with --script")
    return v


def parse_arg(text: str, typ: str, decimals: int | None = None) -> Any:
    """One command-line argument as the ABI type asks for it."""
    try:
        if typ == "Hash160":
            return hash_to_le(to_hash(text))
        if typ == "Integer":
            t = text.replace("_", "")
            if decimals is not None and not t.lower().lstrip("-").startswith("0x"):
                return parse_amount(t, decimals)  # NEP-17 amount in whole tokens; hex stays raw units
            return int(t, 0)
        if typ == "Boolean":
            if text.lower() not in ("true", "false", "1", "0"):
                raise ValueError("expected true or false")
            return text.lower() in ("true", "1")
        if typ == "String":
            return text.encode()
        if typ == "Hash256":
            h = text[2:] if text.lower().startswith("0x") else text
            if len(h) != 64:
                raise ValueError("expected 32 bytes of hex")
            return bytes.fromhex(h)[::-1]
        if typ == "PublicKey":
            b = bytes.fromhex(text[2:] if text.lower().startswith("0x") else text)
            if len(b) != 33:
                raise ValueError("expected a 33-byte compressed key")
            return b
        if typ == "ByteArray":
            return bytes.fromhex(text[2:]) if text.lower().startswith("0x") else text.encode()
        if typ in ("Array", "Any"):
            if typ == "Any" and text == "null":
                return None
            try:
                v = json.loads(text)
            except json.JSONDecodeError:
                if typ == "Array":
                    raise ValueError("expected a JSON list, e.g. '[\"NXV…\", 5]'") from None
                return _loose(text)
            return _loose(v)
    except ValueError as exc:
        raise PreviewError(f"argument {text!r} is not a valid {typ}: {exc}") from exc
    raise PreviewError(f"arguments of type {typ} are not supported on the command line; pass --script")


def build_call(book: ContractBook, contract_ref: str, method: str, args: list[str]) -> bytes:
    h = resolve_contract(contract_ref, book)
    c = book.get(h)
    assert c is not None
    meta = c.methods.get((method, len(args)))  # exact arity: the node would refuse any other count
    if meta is None:
        same = sorted({f"{n}/{k}" for (n, k) in c.methods if n == method})
        if same:
            raise PreviewError(f"{c.name}.{method} takes {' or '.join(s.split('/')[1] for s in same)} argument(s), got {len(args)}")
        raise PreviewError(f"{c.name} has no method {method!r}")
    dec = None
    tok = book.token(h)
    if tok is not None and tok.standard == "NEP-17":
        dec = tok.decimals
    values = []
    for text, p in zip(args, meta["params"]):
        d = dec if p["type"] == "Integer" and p["name"] in ("amount", "value") else None
        values.append(parse_arg(text, p["type"], d))
    return emit_contract_call(hash_to_le(h), method, values)


# -- dApp requests -------------------------------------------------------------------------------------------------
# A dApp asks a wallet to sign a ContractInvocationMulti (CityOfZion/neon-dappkit, the WalletConnect SDK for Neo N3).
# The wallet turns it into an entry script with neon-js; build_request repeats neon-js's encoding, quirks included,
# so the preview runs the script the wallet would sign.
_HEX = re.compile(r"^(?:[0-9a-f]{2})*$|^(?:[0-9A-F]{2})*$")
_B64 = re.compile(r"^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$")


def _hexstr(v: Any, what: str) -> bytes:
    """neon-js HexString.fromHex: optional 0x, then hex."""
    if not isinstance(v, str):
        raise PreviewError(f"{what} must be a hex string, got {v!r}")
    h = v[2:] if v.lower().startswith("0x") else v
    try:
        return bytes.fromhex(h)
    except ValueError:
        raise PreviewError(f"{what} {v!r} is not hex") from None


def request_arg(a: Any, notes: list[str], where: str) -> Any:
    """One neon-dappkit Arg {type, value} as neon-js pushes it."""
    if not isinstance(a, dict) or "type" not in a or "value" not in a:
        raise PreviewError(f"{where}: an argument must be {{\"type\": ..., \"value\": ...}}, got {a!r}")
    t, v = a["type"], a["value"]
    if t == "Any":
        return None if v is None else _hexstr(v, f"{where} Any")
    if t == "String":
        if not isinstance(v, str):
            raise PreviewError(f"{where}: String value must be text, got {v!r}")
        return v.encode()
    if t == "Boolean":
        if not isinstance(v, bool):
            notes.append(f"{where}: Boolean value {json.dumps(v)} is not true/false; neon-js signs it as {bool(v)} (!!value)")
        return bool(v)
    if t == "Integer":
        if isinstance(v, bool) or not isinstance(v, (str, int, float)):
            raise PreviewError(f"{where}: Integer value must be a decimal string or a number, got {v!r}")
        if not isinstance(v, str):
            try:
                f = float(v)  # JSON.parse reads every number as a double
            except OverflowError:
                f = math.inf
            if not abs(f) < 1e21:  # also catches NaN
                raise PreviewError(f"{where}: Integer {v} as a JSON number is refused by neon-js; pass it as a string")
            n = int(Decimal(repr(f))) if f.is_integer() else math.floor(f + 0.5)  # Math.round(v).toString()
            if abs(f) >= 2**53:
                notes.append(f"{where}: Integer {v} is a JSON number beyond 2^53, which JavaScript can't hold exactly; "
                             f"neon-js signs {n}. Pass it as a string")
            elif n != v:
                notes.append(f"{where}: Integer {v} is rounded to {n} by neon-js")
            return n
        whole = v.split(".")[0]  # neon-js drops a fraction
        if not re.fullmatch(r"-?[0-9]+", whole):
            raise PreviewError(f"{where}: Integer {v!r} is not a decimal number (neon-js reads base 10)")
        if whole != v:
            notes.append(f"{where}: Integer {v!r} is cut to {whole} by neon-js (the fraction is dropped, not rounded)")
        return int(whole)
    if t in ("Hash160", "Address", "ScriptHash"):
        if t != "ScriptHash" and isinstance(v, str) and v.startswith("N") and len(v) == 34:
            try:
                return address_to_le(v)
            except ValueError as exc:
                raise PreviewError(f"{where}: {exc}") from exc
        b = _hexstr(v, f"{where} {t}")
        if len(b) != 20:
            raise PreviewError(f"{where}: {t} needs 20 bytes, got {len(b)}")
        return b[::-1]
    if t == "Hash256":
        b = _hexstr(v, f"{where} Hash256")
        if len(b) != 32:
            raise PreviewError(f"{where}: Hash256 needs 32 bytes, got {len(b)}")
        return b[::-1]
    if t == "PublicKey":
        b = _hexstr(v, f"{where} PublicKey")
        if len(b) != 33 or b[0] not in (2, 3):
            raise PreviewError(f"{where}: PublicKey needs a 33-byte compressed key")
        return b
    if t == "ByteArray":
        if not isinstance(v, str):
            raise PreviewError(f"{where}: ByteArray value must be hex or base64 text")
        if _HEX.match(v):
            return bytes.fromhex(v)
        if _B64.match(v):
            if v.lower().startswith("0x"):
                notes.append(f"{where}: ByteArray {v!r} has a 0x prefix, so neon-dappkit reads it as base64, not hex")
            return base64.b64decode(v)
        raise PreviewError(f"{where}: ByteArray {v!r} is neither hex nor base64; neon-dappkit refuses it")
    if t == "Array":
        if not isinstance(v, list):
            raise PreviewError(f"{where}: Array value must be a list")
        return [request_arg(x, notes, f"{where}[{i}]") for i, x in enumerate(v)]
    if t == "Map":
        if not isinstance(v, list) or not all(isinstance(e, dict) and "key" in e and "value" in e for e in v):
            raise PreviewError(f"{where}: Map value must be a list of {{\"key\": Arg, \"value\": Arg}}")
        for i, e in enumerate(v):
            if e["key"].get("type") not in ("Signature", "Boolean", "Integer", "Hash160", "Hash256", "ByteArray",
                                            "PublicKey", "String"):
                raise PreviewError(f"{where}: Map key {i} has type {e['key'].get('type')!r}, which neon-js refuses")
        return _MapArg([(request_arg(e["key"], notes, f"{where}.key{i}"), request_arg(e["value"], notes, f"{where}.value{i}"))
                        for i, e in enumerate(v)])
    raise PreviewError(f"{where}: argument type {t!r} is not one neon-dappkit accepts")


class _MapArg(list):
    """(key, value) pairs; emitted as neon-js does: value, key for each entry in order, count, PACKMAP."""


def _emit_arg(v: Any, top: bool = False) -> bytes:
    """neon-js emitContractCall: NEWARRAY0 only for an empty top-level args list; an empty Array argument is PUSH0 PACK."""
    from .vm import BY_NAME, emit_push
    if isinstance(v, _MapArg):
        return b"".join(_emit_arg(val) + _emit_arg(key) for key, val in v) + emit_push(len(v)) + bytes([BY_NAME["PACKMAP"]])
    if isinstance(v, list):
        if not v and top:
            return bytes([BY_NAME["NEWARRAY0"]])
        return b"".join(_emit_arg(x) for x in reversed(v)) + emit_push(len(v)) + bytes([BY_NAME["PACK"]])
    return emit_push(v)


def load_request(text: str) -> dict[str, Any]:
    """The request JSON; a WalletConnect envelope ({params: {request: {params: ...}}}) is unwrapped."""
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PreviewError(f"the request is not JSON: {exc}") from None
    for _ in range(4):
        if not isinstance(obj, dict) or "invocations" in obj:
            break
        obj = obj.get("params", obj.get("request"))
    if not isinstance(obj, dict) or not isinstance(obj.get("invocations"), list) or not obj["invocations"]:
        raise PreviewError("the request has no \"invocations\" list (expected a neon-dappkit ContractInvocationMulti)")
    return obj


def build_request(req: dict[str, Any], wallet_accounts: list[str]) -> tuple[bytes, list[dict[str, Any]], dict[str, Any]]:
    """ContractInvocationMulti -> (entry script, signers, request summary), as NeonInvoker builds them."""
    from .vm import BY_NAME, CALL_FLAGS_ALL, emit_push, syscall_id
    notes: list[str] = []
    script = b""
    for i, c in enumerate(req["invocations"]):
        where = f"invocation {i + 1}"
        if not isinstance(c, dict) or not isinstance(c.get("operation"), str):
            raise PreviewError(f"{where} needs scriptHash and operation")
        h = _hexstr(c.get("scriptHash"), f"{where} scriptHash")
        if len(h) != 20:
            raise PreviewError(f"{where}: scriptHash needs 20 bytes, got {len(h)}")
        args = [request_arg(a, notes, f"{where} arg {k + 1}") for k, a in enumerate(c.get("args") or [])]
        script += (_emit_arg(args, top=True) + emit_push(CALL_FLAGS_ALL) + emit_push(c["operation"]) + emit_push(h[::-1])
                   + bytes([BY_NAME["SYSCALL"]]) + syscall_id("System.Contract.Call"))
        if c.get("abortOnFail"):
            script += bytes([BY_NAME["ASSERT"]])
    rs = req.get("signers") or []
    if not isinstance(rs, list):
        raise PreviewError("\"signers\" must be a list")
    signers: list[dict[str, Any]] = []
    for i in range(max(len(rs), len(wallet_accounts))):  # NeonInvoker.buildMultipleSigner
        e = rs[i] if i < len(rs) else {}
        acct = e.get("account") or (wallet_accounts[i] if i < len(wallet_accounts) else None)
        if not acct:
            raise PreviewError(f"signer {i + 1} has no account: the wallet fills in its own; pass --signer YOUR_ADDRESS")
        scopes = e.get("scopes", "CalledByEntry")
        try:
            names = scope_names(scopes) if isinstance(scopes, int) else parse_scopes(scopes)
            s: dict[str, Any] = {"account": to_hash(acct), "scopes": names}
        except (ValueError, TxFormatError) as exc:
            raise PreviewError(f"signer {i + 1}: {exc}") from exc
        bad = [n for n in names if n not in VALID_SCOPES]
        if bad:
            raise PreviewError(f"signer {i + 1}: unknown scope {bad[0]!r}")
        if e.get("allowedContracts"):
            s["allowedcontracts"] = [to_hash(x) for x in e["allowedContracts"]]
        if e.get("allowedGroups"):
            s["allowedgroups"] = list(e["allowedGroups"])
        if e.get("rules"):
            s["rules"] = list(e["rules"])
        signers.append(s)
    summary = {"invocations": len(req["invocations"]), "notes": notes,
               "fees": {k: req[k] for k in ("extraSystemFee", "systemFeeOverride", "extraNetworkFee", "networkFeeOverride")
                        if req.get(k) not in (None, 0)}}
    return script, signers, summary


# -- the run ---------------------------------------------------------------------------------------------------------
def preview(rpc: Any, script: bytes, signers: list[dict[str, Any]], tx: Transaction | None = None,
            book: ContractBook | None = None, with_storage: bool = True,
            request: dict[str, Any] | None = None) -> dict[str, Any]:
    book = book or ContractBook(rpc)
    book.load_natives()
    decoded = decode_script(script)
    rsigners = [rpc_signer(s) for s in signers]
    reqs: list[tuple[str, list[Any]]] = [("getblockcount", []), ("invokescript", [b64e(script), rsigners, True])]
    if tx is not None and tx.witnesses:
        reqs.append(("calculatenetworkfee", [b64e(tx.unsigned + _witness_bytes(tx))]))
    res = rpc.batch(reqs)
    if isinstance(res[0], RpcError):
        raise TraceError(f"node did not answer getblockcount: {res[0]}")
    height = int(res[0]) - 1
    inv, no_diagnostics = plain_invoke(rpc, res[1], b64e(script), rsigners)
    if isinstance(inv, RpcError):
        raise TraceError(f"the node refused the test invocation: {inv}")
    if not isinstance(inv, dict) or inv.get("state") is None or inv.get("gasconsumed") is None:
        raise TraceError("the node's answer to the test invocation has no state or no gasconsumed")
    missing_diagnostics = not no_diagnostics and lacks_diagnostics(inv)
    netfee_needed = None
    netfee_error = None
    if len(res) > 2:
        if isinstance(res[2], RpcError):
            netfee_error = str(res[2])
        else:
            netfee_needed = int(res[2].get("networkfee"))

    witnesses = tx.witnesses if tx is not None else []
    sview = [signer_view(s, witnesses[i] if i < len(witnesses) else None) for i, s in enumerate(signers)]
    diag = inv.get("diagnostics") or {}
    notifs = inv.get("notifications") or []
    tree = call_tree(diag.get("invokedcontracts"), book, decoded)
    transfers = transfers_view(notifs, book)
    calls = calls_view(decoded, book)
    deltas = balance_deltas(transfers, book)
    state = inv.get("state")
    gasconsumed = int(inv.get("gasconsumed") or 0)

    errors: list[str] = []
    warnings: list[str] = unread_transfers(notifs, book)
    if "notifications" not in inv:
        warnings.append("the node's answer has no list of events, so token movements and balance changes cannot be shown")
    transfers_incomplete = bool(warnings)
    if state != "HALT":
        errors.append(f"the script FAULTs: {inv.get('exception')}")
    if tx is not None:
        if tx.sysfee < gasconsumed:
            errors.append(f"system fee {gas(tx.sysfee)} is below the {gas(gasconsumed)} the script needs: it will FAULT on chain "
                          "and the fees are still paid")
        elif gasconsumed and tx.sysfee > 2 * gasconsumed and tx.sysfee - gasconsumed > 10**6:
            warnings.append(f"system fee {gas(tx.sysfee)} is {tx.sysfee / gasconsumed:.0f}x the {gas(gasconsumed)} needed; "
                            "the unused part is burned, not refunded")
        if tx.validuntilblock <= height:
            errors.append(f"validUntilBlock {tx.validuntilblock} has passed (chain is at {height}): nodes will reject it")
        if netfee_needed is not None and tx.netfee < netfee_needed:
            errors.append(f"network fee {gas(tx.netfee)} is below the {gas(netfee_needed)} the node asks: nodes will reject it")
        if not tx.witnesses:
            warnings.append("the transaction is not signed yet, so the network fee cannot be checked")
        elif netfee_error:
            warnings.append(f"the node could not price the network fee: {netfee_error}")
        if len(tx.witnesses) not in (0, len(tx.signers)):
            errors.append(f"{len(tx.signers)} signers but {len(tx.witnesses)} witnesses")
    if request is not None:
        warnings.extend(request["notes"])
        over = request["fees"].get("systemFeeOverride")
        if over is not None and int(over) < gasconsumed:
            errors.append(f"the request sets systemFeeOverride {gas(int(over))}, below the {gas(gasconsumed)} the script needs: "
                          "it will FAULT on chain and the fees are still paid")
    kept = [c for c in decoded.calls if c.result_use == "kept"]
    stack = inv.get("stack") or []
    if state == "HALT" and decoded.exact and len(kept) == len(stack):
        for c, item in zip(kept, stack):
            if c.method == "transfer" and item.get("type") == "Boolean" and item.get("value") is False:
                name = (book.get(c.contract).name if book.get(c.contract) else c.contract)
                warnings.append(f"call #{c.index + 1} {name}.transfer returns false: nothing is transferred, yet the "
                                "transaction succeeds and its fees are paid (balance too low, or the sender did not sign)")
    if not signers:
        warnings.append("no signer given: any CheckWitness in the call fails (use --signer)")
    if decoded.calls and not decoded.exact:
        warnings.append("the script does more than plain contract calls: " + "; ".join(decoded.notes[:3]))

    signer_accounts = {s["address"] for s in sview}
    yours = [d for d in deltas if d["account"] in signer_accounts]

    model: dict[str, Any] = {
        "kind": "preview",
        "request": request,
        "height": height,
        "hash": tx.hash if tx is not None else None,
        "size": tx.size if tx is not None else None,
        "validuntilblock": tx.validuntilblock if tx is not None else None,
        "signers": sview,
        "scope_notes": scope_notes(sview, calls, decoded.exact, book),
        "script": {"bytes": len(script), "base64": b64e(script), "exact": decoded.exact, "notes": decoded.notes,
                   "syscalls": sorted(set(decoded.other_syscalls))},
        "calls": calls,
        "result": {
            "state": state,
            "gasconsumed": gasconsumed,
            "exception": inv.get("exception"),
            "stack": [{"type": s.get("type"), "text": render(item_value(s), None, book)} for s in inv.get("stack") or []],
            "notifications": notifications_view(notifs, book),
        },
        "transfers": transfers,
        "deltas": deltas,
        "signer_deltas": yours,
        "tree": tree,
        "contract_calls": max(tree_count(tree) - len(tree), 0),
        "depth": max(tree_depth(tree) - 1, 0),
        "storage": storage_mod.collect(rpc, book, diag.get("storagechanges") or [], None)
        if with_storage and not no_diagnostics and not missing_diagnostics else None,
        "fees": {
            "gas_needed": gasconsumed,
            "sysfee": tx.sysfee if tx is not None else None,
            "netfee": tx.netfee if tx is not None else None,
            "netfee_needed": netfee_needed,
        },
        "errors": errors,
        "warnings": warnings,
        "verdict": "FAULT" if state != "HALT" else ("REJECT" if errors else "HALT"),
    }
    if state != "HALT":
        model["fault_path"] = last_entered(tree)
        model["fault_hint"] = fault_hint(inv.get("exception"), gasconsumed, tx.sysfee if tx is not None else None,
                                         decoded, model["fault_path"])
        model["fault"] = explain(inv.get("exception"), diag.get("invokedcontracts"), script, decoded, book)
    if transfers_incomplete:
        model["transfers_incomplete"] = True
    if no_diagnostics or missing_diagnostics:
        model["no_diagnostics"] = NO_DIAGNOSTICS if no_diagnostics else MISSING_DIAGNOSTICS
    return model


def _witness_bytes(tx: Transaction) -> bytes:
    from .codec import b64d

    def var(n: int) -> bytes:
        if n < 0xFD:
            return bytes([n])
        if n <= 0xFFFF:
            return b"\xfd" + n.to_bytes(2, "little")
        return b"\xfe" + n.to_bytes(4, "little")

    out = var(len(tx.witnesses))
    for w in tx.witnesses:
        inv, ver = b64d(w["invocation"]), b64d(w["verification"])
        out += var(len(inv)) + inv + var(len(ver)) + ver
    return out
