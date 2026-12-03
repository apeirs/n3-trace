"""Where a FAULT happened and why, on hand-built contracts: the error strings are NeoGo's own (pkg/vm/vm.go,
pkg/core/interop/runtime/engine.go, pkg/core/interop/contract/call.go)."""

import json
import unittest
from unittest import mock

from helpers import FAULT_NESTED, FAULT_RANGE, FAULT_RECEIVER, fixture_path, replay, run_cli

from n3trace.chain import Contract, ContractBook
from n3trace.codec import b64e, hash_to_le
from n3trace.fault import ScanError, cause, explain, locate, parse_exception, scan, where_text
from n3trace.rpc import ReplayRpc
from n3trace.trace import trace_tx
from n3trace.script import decode_script
from n3trace.vm import BY_NAME, emit_push, syscall_id

A = "0x" + "11" * 20
B = "0x" + "22" * 20
TOKEN = "0x" + "33" * 20


def op(name):
    return bytes([BY_NAME[name]])


def notify(event):  # NEWARRAY0, PUSHDATA1 event, SYSCALL System.Runtime.Notify
    return op("NEWARRAY0") + emit_push(event) + op("SYSCALL") + syscall_id("System.Runtime.Notify")


def call(contract, method):  # NEWARRAY0, PUSH15, PUSHDATA1 method, PUSHDATA1 hash, SYSCALL System.Contract.Call
    return op("NEWARRAY0") + emit_push(15) + emit_push(method) + emit_push(hash_to_le(contract)) + op("SYSCALL") + \
        syscall_id("System.Contract.Call")


def state(h, name, script, methods, events=(), permissions=None, standards=()):
    return {"id": 1, "hash": h, "nef": {"script": b64e(script), "tokens": []},
            "manifest": {"name": name, "supportedstandards": list(standards), "groups": [],
                         "permissions": permissions if permissions is not None else [{"contract": "*", "methods": "*"}],
                         "abi": {"methods": [{"name": n, "offset": o, "parameters": [], "returntype": "Void", "safe": False}
                                             for n, o in methods],
                                 "events": [{"name": e, "parameters": [{"name": p, "type": "Any"} for p in ps]}
                                            for e, ps in events]}}}


class Book(ContractBook):
    def __init__(self, *states):
        super().__init__(None)
        self._natives_loaded = True
        for s in states:
            self._add(Contract.from_state(s))


ENTRY = call(A, "go")
CODE_A = op("NOP") + notify("Pinged") + op("RET") + call(B, "burn") + op("RET")
NOTIFY_AT = len(op("NOP") + notify("Pinged")) - 5  # in method go (offset 0)
OTHER = NOTIFY_AT + 6  # method other starts after the RET
CALL_AT = OTHER + len(call(B, "burn")) - 5
CODE_TOKEN = op("PUSHF") + op("ASSERT") + op("RET")
TREE = [{"hash": "0x" + "ee" * 20, "call": [{"hash": A, "call": [{"hash": TOKEN}]}]}]


class Parse(unittest.TestCase):
    def test_neogo_format(self):
        self.assertEqual(parse_exception('at instruction 268 (ASSERT): ASSERT failed'), (268, "ASSERT", "ASSERT failed"))
        self.assertIsNone(parse_exception("insufficient gas"))
        self.assertIsNone(parse_exception(None))


class Locate(unittest.TestCase):
    def setUp(self):
        self.book = Book(state(A, "Pinger", CODE_A, [("go", 0), ("other", OTHER)], events=[("Pong", [])]),
                         state(TOKEN, "Tok", CODE_TOKEN, [("transfer", 0)], standards=["NEP-17"]))

    def test_contract_method_and_offset(self):
        exc = f"at instruction {NOTIFY_AT} (SYSCALL): System.Runtime.Notify failed: notification Pinged does not exist"
        f = locate(exc, TREE, ENTRY, decode_script(ENTRY), self.book)
        self.assertEqual((f["name"], f["method"], f["offset"], f["opcode"]), ("Pinger", "go", NOTIFY_AT, "SYSCALL"))
        self.assertEqual(f["syscall"], "System.Runtime.Notify")

    def test_deeper_context_must_hold_the_opcode(self):
        # Tok was entered last, but that offset is no instruction there: the FAULT is Pinger's, after Tok returned.
        exc = f"at instruction {NOTIFY_AT} (SYSCALL): System.Runtime.Notify failed: notification Pinged does not exist"
        f = locate(exc, TREE, ENTRY, None, self.book)
        self.assertEqual(f["contract"], A)

    def test_entry_script(self):
        script = ENTRY + op("ASSERT")
        exc = f"at instruction {len(ENTRY)} (ASSERT): ASSERT failed"
        f = locate(exc, TREE, script, decode_script(script), self.book)
        self.assertIsNone(f["contract"])
        self.assertEqual(f["entry_call"], 1)
        self.assertIn("entry script, after call #1 at instruction", where_text(f))

    def test_nested_native_fault_is_located_inside(self):
        # older nodes: a contract's FAULT under the native that called it (mainnet 0x7b2c4901…, block 2,876,698)
        exc = f"at instruction {NOTIFY_AT} (SYSCALL): failed native call: at instruction 1 (ASSERT): ASSERT failed"
        f = locate(exc, TREE, ENTRY, None, self.book)
        self.assertEqual((f["name"], f["offset"], f["message"]), ("Tok", 1, "ASSERT failed"))
        exc = f"at instruction {NOTIFY_AT} (SYSCALL): failed native call: at instruction 77 (THROW): boom"
        self.assertEqual(locate(exc, TREE, ENTRY, None, self.book)["offset"], NOTIFY_AT)  # inner unknown: outer

    def test_private_function(self):
        # go: CALL +3, RET | private function at 3: INITSLOT 0 0, PUSHF, ASSERT, RET | pub: RET (ABI offset 9)
        code = op("CALL") + b"\x03" + op("RET") + op("INITSLOT") + b"\x00\x00" + op("PUSHF") + op("ASSERT") + op("RET") + \
            op("RET")
        book = Book(state(A, "Helper", code, [("go", 0), ("pub", 9)]))
        tree = [{"hash": TREE[0]["hash"], "call": [{"hash": A}]}]
        f = locate("at instruction 7 (ASSERT): ASSERT failed", tree, ENTRY, None, book)
        self.assertEqual((f.get("method"), f["function_offset"], f["called_from"]), (None, 3, "go"))
        self.assertEqual(where_text(f), "Helper.go > function at 3 (0x11111111…1111) at instruction 7 (ASSERT)")
        f = locate("at instruction 9 (RET): odd", tree, ENTRY, None, book)
        self.assertEqual(f["method"], "pub")

    def test_no_match_is_none(self):
        self.assertIsNone(locate("at instruction 999 (THROW): unhandled exception", TREE, ENTRY, None, self.book))

    def test_without_tree_uses_direct_callees(self):
        exc = f"at instruction {NOTIFY_AT} (SYSCALL): System.Runtime.Notify failed: notification Pinged does not exist"
        f = locate(exc, None, ENTRY, decode_script(ENTRY), self.book)
        self.assertEqual(f["contract"], A)
        self.assertIn("only the entry script and the contracts it calls were checked", where_text(f))


class Causes(unittest.TestCase):
    def book(self, permissions=None):
        return Book(state(A, "Pinger", CODE_A, [("go", 0), ("other", OTHER)], events=[("Pong", []), ("Two", ["a", "b"])],
                          permissions=permissions),
                    state(B, "Burner", op("RET"), [("burn", 0)]),
                    state(TOKEN, "Tok", CODE_TOKEN, [("transfer", 0)], standards=["NEP-17"]))

    def test_undeclared_event(self):
        exc = f"at instruction {NOTIFY_AT} (SYSCALL): System.Runtime.Notify failed: notification Pinged does not exist"
        f = explain(exc, TREE, ENTRY, None, self.book())
        self.assertEqual(f["cause"]["kind"], "undeclared-event")
        self.assertIn("'Pinged'", f["cause"]["text"])
        self.assertIn("declared: Pong, Two", f["cause"]["text"])
        self.assertIn("Basilisk", f["cause"]["text"])

    def test_wrong_arity(self):
        exc = (f"at instruction {NOTIFY_AT} (SYSCALL): System.Runtime.Notify failed: notification Two is invalid: "
               "mismatch between the number of parameters and items: 2 vs 0")
        f = explain(exc, TREE, ENTRY, None, self.book())
        self.assertEqual((f["cause"]["kind"], f["cause"]["declared"], f["cause"]["emitted"]), ("event-arity", 2, 0))
        self.assertIn("declares 2 (a, b)", f["cause"]["text"])

    def test_disallowed_call(self):
        exc = f"at instruction {CALL_AT} (SYSCALL): System.Contract.Call failed: disallowed method call"
        f = explain(exc, TREE, ENTRY, None, self.book([{"contract": TOKEN, "methods": ["transfer"]}]))
        self.assertEqual((f["method"], f["cause"]["kind"], f["cause"]["callee"], f["cause"]["method"]),
                         ("other", "permission", B, "burn"))
        self.assertIn("Pinger called Burner.burn, which its manifest permissions do not allow (they allow Tok: transfer)",
                      f["cause"]["text"])

    def test_disallowed_call_now_allowed(self):
        exc = f"at instruction {CALL_AT} (SYSCALL): System.Contract.Call failed: disallowed method call"
        f = explain(exc, TREE, ENTRY, None, self.book([{"contract": B, "methods": "*"}]))
        self.assertIn("manifest was updated since", f["cause"]["text"])

    def test_nep17_transfer_throws(self):
        f = explain("at instruction 1 (ASSERT): ASSERT failed", TREE, ENTRY, None, self.book())
        self.assertEqual((f["name"], f["method"], f["cause"]["kind"]), ("Tok", "transfer", "nep17-transfer-throws"))

    def test_other_faults_get_no_cause(self):
        book = self.book()
        loc = locate("at instruction 0 (NOP): something odd", TREE, ENTRY, None, book)
        self.assertIsNone(cause(loc, book))


NEX_SWAP = "0x3b4e98dc0671385edea4ad4abe5d17f401f55b44"


class MainnetFault(unittest.TestCase):
    """NEX Token.transfer to the NEX swap contract, whose onNEP17Payment ABORTs (mainnet block 15,206,549)."""

    @classmethod
    def setUpClass(cls):
        cls.m = trace_tx(replay("tx-fault-receiver.json"), FAULT_RECEIVER)

    def test_located_in_the_receiver(self):
        # onNEP17Payment (offset 886) reaches the ABORT in a private function at 1406 through CALLA (PUSHA 1406)
        f = self.m["fault"]
        self.assertEqual((f["contract"], f["name"], f["called_from"], f["function_offset"], f["offset"], f["opcode"]),
                         (NEX_SWAP, "NEX Swap to Polygon contract", "onNEP17Payment", 1406, 1430, "ABORT"))
        self.assertNotIn("method", f)
        self.assertEqual(f["message"], "ABORT")
        self.assertNotIn("cause", f)  # a plain ABORT: shown raw, no guess

    def test_replay_located_the_same(self):
        self.assertTrue(self.m["replay"]["matches"])
        self.assertEqual(self.m["replay"]["fault"], self.m["fault"])

    def test_text(self):
        code, out, _ = run_cli("tx", FAULT_RECEIVER, "--replay", fixture_path("tx-fault-receiver.json"))
        self.assertEqual(code, 3)
        self.assertIn("faulted in: NEX Swap to Polygon contract.onNEP17Payment > function at 1406 (0x3b4e98dc…5b44) at "
                      "instruction 1430 (ABORT)", out)
        self.assertNotIn("last contract entered", out)


class MainnetNestedFault(unittest.TestCase):
    def test_located_in_the_contract_the_native_called(self):
        # "at instruction 29 (SYSCALL): failed native call: at instruction 3849 (THROW): unhandled exception: ..."
        m = trace_tx(replay("tx-fault-nested.json"), FAULT_NESTED)
        self.assertIn("failed native call", m["onchain"]["exception"])
        f = m["fault"]
        self.assertEqual((f["name"], f["called_from"], f["function_offset"], f["offset"], f["opcode"]),
                         ("TTMMarket", "onNEP17Payment", 3724, 3849, "THROW"))
        self.assertEqual(f["message"], 'unhandled exception: "This trade has been completed."')
        self.assertNotIn("cause", f)


class FaultScan(unittest.TestCase):
    def test_range(self):
        a, b = FAULT_RANGE
        code, out, _ = run_cli("faults", "--blocks", f"{a}-{b}", "--replay", fixture_path("faults-range.json"))
        self.assertEqual(code, 0)
        self.assertIn("FAULTed transactions in blocks 15,206,500-15,206,599 (100 blocks", out)
        self.assertIn("3 transactions, 1 FAULTed", out)
        self.assertIn("1  NEX Swap to Polygon contract.onNEP17Payment > function at 1406  [exception]", out)
        self.assertIn(f"e.g. {FAULT_RECEIVER}", out)

    def test_progress_goes_to_stderr_only(self):
        a, b = FAULT_RANGE
        argv = ("faults", "--blocks", f"{a}-{b}", "--replay", fixture_path("faults-range.json"))
        _, plain, _ = run_cli(*argv)
        lines: list[str] = []
        with mock.patch("n3trace.cli.progress_printer", return_value=lines.append), \
                mock.patch("n3trace.fault.PROGRESS_EVERY", 0):
            code, out, _ = run_cli(*argv)
        self.assertEqual((code, out), (0, plain))
        self.assertTrue(any(s.startswith("blocks: ") and " of 100" in s for s in lines))
        self.assertTrue(any("application logs: 3 of 3, 1 FAULTs so far" in s for s in lines))

    def test_json_groups(self):
        a, b = FAULT_RANGE
        code, out, _ = run_cli("faults", "--blocks", f"{a}-{b}", "--json", "--replay", fixture_path("faults-range.json"))
        m = json.loads(out)
        self.assertEqual((m["blocks"], m["transactions"], len(m["faulted"])), (100, 3, 1))
        g = m["groups"][0]
        self.assertEqual((g["contract"], g["count"], g["txs"]), (NEX_SWAP, 1, [FAULT_RECEIVER]))

    def test_failed_batch_stops_the_scan(self):
        with open(fixture_path("faults-range.json"), encoding="utf-8") as fh:
            tape = json.load(fh)
        key = json.dumps(["getblock", [15206550, True]], sort_keys=True, separators=(",", ":"))
        tape[key] = {"__error__": "node busy", "code": -32603}
        with self.assertRaises(ScanError) as ctx:
            scan(ReplayRpc(tape), *FAULT_RANGE)
        self.assertIn("getblock 15206550 failed", str(ctx.exception))

    def test_bad_range(self):
        self.assertEqual(run_cli("faults", "--blocks", "20-10")[0], 2)
        self.assertEqual(run_cli("faults")[0], 2)


if __name__ == "__main__":
    unittest.main()
