"""Node answers with something missing: each test takes one thing out of a recorded answer. What the tool can see is
missing must be said, never read as "none", "identical" or a complete total."""

import copy
import json
import os
import tempfile
import unittest

from helpers import SWAP, fixture_path, run_cli

from n3trace import render
from n3trace.preview import preview
from n3trace.rpc import ReplayRpc, RpcError, block_txs
from n3trace.trace import trace_tx
from n3trace.transfers import compare

FTB_SWAP = "tx-swap.json"
ACCOUNT = "NUrtCMCLLRADEm4yyxqjFP2Sg6BxcHDkAu"


def tape(name):
    with open(fixture_path(name), encoding="utf-8") as fh:
        return json.load(fh)


def saved(test, t):
    """The path of a file holding this tape, removed after the test."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False) as fh:
        json.dump(t, fh)
    test.addCleanup(os.remove, fh.name)
    return fh.name


def keys(t, *parts):
    return [k for k in t if all(p in k for p in parts)]


# Mainnet, two nodes (seed1.neo.org, rpc10.n3.nspcc.ru) on 2026-12-24.
BLOCK = {"index": 1, "merkleroot": "0x038b9aa9aed0e602276c0291d950417dd8c67e743d662707351996f92fc93875", "tx": [
    {"hash": "0xaa31aa5174d9511032c2b48dc1a5d2cc5640f69dd2974c6447dc04b07d64962c"},
    {"hash": "0xa20c19c6a1df6a04a882b7a27016ffe3892a2327603cbb6ab06f09688a6053cf"},
    {"hash": "0xdcfc2e0e1984ca406329eeeae546dd7cbebe51c0f7654d7591d73bf498c33c8a"}]}


# getapplicationlog for an unknown transaction: C# neo-node 3.11.6 and 3.11.3 (seed1t5.neo.org, 2026-12-25 and -15), and
# any node without the plugin.
NO_LOG = [("Unknown script container", -105), ("Invalid params - Unknown transaction/blockhash", -32602),
          ("Method not found - getapplicationlog", -32601)]


class BlockTransactions(unittest.TestCase):
    def test_complete(self):
        self.assertEqual(len(block_txs(BLOCK)), 3)
        self.assertEqual(block_txs({"tx": [], "merkleroot": "0x" + "00" * 32}), [])
        self.assertEqual(len(block_txs(dict(BLOCK, tx=[t["hash"] for t in BLOCK["tx"]]))), 3)

    def test_one_dropped(self):
        for i in range(3):
            with self.assertRaisesRegex(RpcError, "merkle root"):
                block_txs(dict(BLOCK, tx=BLOCK["tx"][:i] + BLOCK["tx"][i + 1:]))

    def test_no_list(self):
        for block in (None, {"index": 1}, {"index": 1, "tx": None}):
            with self.assertRaisesRegex(RpcError, "no transaction list"):
                block_txs(block)


class Totals(unittest.TestCase):
    """`faults` and `neofs-epoch` promise no partial result."""

    def run_tape(self, t, *argv):
        path = saved(self, t)
        return run_cli(*argv, "--replay", path)

    def faults(self, t):
        return self.run_tape(t, "faults", "--blocks", "15206500-15206599")

    def test_faults_block_without_list(self):
        t = tape("faults-range.json")
        k = next(k for k in keys(t, '"getblock"') if t[k]["tx"])
        del t[k]["tx"]
        code, out, err = self.faults(t)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("no transaction list", err)

    def test_faults_block_with_a_cut_list(self):
        t = tape("faults-range.json")
        k = next(k for k in keys(t, '"getblock"') if t[k]["tx"])
        t[k] = dict(BLOCK, index=t[k]["index"], tx=BLOCK["tx"][:2])
        code, out, err = self.faults(t)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("incomplete", err)

    def test_faults_log_without_execution(self):
        t = tape("faults-range.json")
        t[keys(t, "getapplicationlog")[0]]["executions"] = []
        code, out, err = self.faults(t)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("no complete Application execution", err)

    def test_neofs_newepoch_without_gas(self):
        t = tape("neofs-epoch.json")
        for k in keys(t, "getapplicationlog"):
            if t[k]["executions"][0]["gasconsumed"] == "585444760":
                del t[k]["executions"][0]["gasconsumed"]
        code, out, err = self.run_tape(t, "neofs-epoch", "--epoch", "45212")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("no complete Application execution", err)

    def test_neofs_block_without_list(self):
        t = tape("neofs-epoch.json")
        del t[keys(t, '"getblock"')[0]]["tx"]
        self.assertEqual(self.run_tape(t, "neofs-epoch", "--epoch", "45212")[:2], (2, ""))

    def test_neofs_split_without_call_tree(self):
        t = tape("neofs-epoch.json")
        for k in keys(t, '"invokescript"'):
            t[k].pop("diagnostics", None)
        code, out, _ = self.run_tape(t, "neofs-epoch", "--epoch", "45212")
        self.assertEqual(code, 0)
        self.assertIn("no call tree", out)
        self.assertNotIn("100.0%", out)


class Tx(unittest.TestCase):
    def run_tx(self, t):
        path = saved(self, t)
        return run_cli("tx", SWAP, "--replay", path)

    def test_no_diagnostics(self):
        for field in ("diagnostics", "invokedcontracts", "storagechanges"):
            t = tape(FTB_SWAP)
            r = t[keys(t, "invokescripthistoric")[0]]
            (r if field == "diagnostics" else r["diagnostics"]).pop(field)
            code, out, _ = self.run_tx(t)
            self.assertEqual(code, 0)
            self.assertIn("Call tree and storage writes: not available (the node's answer lacks them)", out, field)
            self.assertNotIn("(none)", out)

    def test_token_without_decimals(self):
        t = tape(FTB_SWAP)
        full = trace_tx(ReplayRpc(copy.deepcopy(t)), SWAP)
        self.assertFalse([w for w in full["warnings"] if "Transfer events are missing" in w])
        t[keys(t, '"decimals"')[0]]["stack"] = []
        m = trace_tx(ReplayRpc(t), SWAP)
        self.assertLess(len(m["transfers"]), len(full["transfers"]))
        self.assertEqual(len([w for w in m["warnings"] if "Transfer events are missing" in w]), 1)

    def test_log_without_execution(self):
        for log in ({"executions": []}, None):
            t = tape(FTB_SWAP)
            t[keys(t, "getapplicationlog")[0]] = log
            code, out, _ = self.run_tx(t)
            self.assertEqual(code, 2)
            self.assertIn("application log has no execution for this transaction", out)

    def test_no_log(self):
        for text, number in NO_LOG:
            t = tape(FTB_SWAP)
            t[keys(t, "getapplicationlog")[0]] = {"__error__": text, "code": number}
            code, out, _ = self.run_tx(t)
            self.assertEqual(code, 2)  # was 3, FAULT, for a transaction that HALTed
            self.assertIn(f"the node gave no application log for this transaction ({text}): its on-chain result", out)

    def test_unserializable_stack_item(self):
        """C# neo-node from 3.11.6 on puts a text in the log's stack; before, it left the stack out."""
        t = tape(FTB_SWAP)
        t[keys(t, "getapplicationlog")[0]]["executions"][0]["stack"] = ["error: too large", {"type": "Boolean", "value": True}]
        code, out, _ = self.run_tx(t)
        self.assertEqual(code, 0)
        self.assertIn("Result: HALT", out)
        self.assertRegex(out, "stack: .*error: too large.*, true")


class Block(unittest.TestCase):
    def test_unread_transaction(self):
        for method in ("getapplicationlog", "getrawtransaction"):
            for text, number in NO_LOG:
                t = tape("block.json")
                t[keys(t, method)[0]] = {"__error__": text, "code": number}
                code, out, err = run_cli("block", "14831181", "--replay", saved(self, t))
                self.assertEqual((code, out), (2, ""))  # was exit 0 with "gas 0" and "(0 events)"
                self.assertIn(f"could not be read ({text})", err)

    def test_log_without_execution(self):
        t = tape("block.json")
        t[keys(t, "getapplicationlog")[0]]["executions"] = []
        code, out, err = run_cli("block", "14831181", "--replay", saved(self, t))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("no complete Application execution", err)


class Preview(unittest.TestCase):
    def answer(self, **drop):
        r = {"state": "HALT", "gasconsumed": "1", "exception": None, "stack": [], "notifications": [],
             "diagnostics": {"invokedcontracts": [{"hash": "0x" + "11" * 20}], "storagechanges": []}}
        for k in drop:
            del r[k]
        return r

    def preview(self, r):
        class Node:
            def batch(self, reqs, lane=0):
                return [5 if m == "getblockcount" else r if m == "invokescript" else RpcError("unknown contract", -102)
                        for m, _p in reqs]

            def call(self, method, params=()):
                return [] if method == "getnativecontracts" else self.batch([(method, params)])[0]
        return preview(Node(), b"\x11", [{"account": "0x" + "22" * 20, "scopes": "CalledByEntry"}])

    def test_no_diagnostics(self):
        self.assertNotIn("no_diagnostics", self.preview(self.answer()))
        self.assertEqual(self.preview(self.answer(diagnostics=1))["no_diagnostics"], "the node's answer lacks them")

    def test_unserializable_stack_item(self):
        r = dict(self.answer(), stack=["error: too large"])
        self.assertIn("error: too large", render.preview(self.preview(r)))

    def test_no_events(self):
        out = render.preview(self.preview(self.answer(notifications=1)))
        self.assertIn("no list of events", out)
        self.assertNotIn("no token leaves", out)
        self.assertIn("no token leaves", render.preview(self.preview(self.answer())))


class Transfers(unittest.TestCase):
    A, B = "transfers-a.json", "transfers-b.json"

    def lists(self, t):
        return t[keys(t, "getnep17transfers")[0]]

    def test_both_nodes_with_saveinvocations(self):
        """The real case: testnet1 and testnet2.neo.coz.io both list 3 of this account's 17 transfers."""
        code, out, _ = run_cli("transfers", ACCOUNT, "--replay", fixture_path(self.A), "--replay-against", fixture_path(self.A))
        self.assertEqual(code, 2)  # not a pass for a script that reads only the exit code
        self.assertIn("! node A runs with SaveInvocations", out)
        self.assertIn("! node B runs with SaveInvocations", out)
        self.assertIn("the two lists match, but both can lack the same transfers", out)
        self.assertNotIn("identical", out)

    def test_exit_codes(self):
        full = tape(self.B)
        cut = copy.deepcopy(full)
        cut["[\"getversion\",[]]"] = tape(self.A)["[\"getversion\",[]]"]
        lacks = tape(self.A)
        unflagged = tape(self.A)
        unflagged["[\"getversion\",[]]"] = full["[\"getversion\",[]]"]

        def run(a, b):
            return run_cli("transfers", ACCOUNT, "--replay", saved(self, a), "--replay-against", saved(self, b))[0]
        self.assertEqual(run(full, full), 0)
        self.assertEqual([run(cut, full), run(full, cut), run(cut, cut)], [2, 2, 2])
        self.assertEqual([run(unflagged, full), run(lacks, full), run(unflagged, cut), run(lacks, cut)], [3, 3, 3, 3])

    def test_complete_nodes_get_no_warning(self):
        m = compare(ReplayRpc(tape(self.B)), ReplayRpc(tape(self.B)), ACCOUNT)
        self.assertEqual((m["identical"], m["incomplete"]), (True, {"a": [], "b": []}))

    def test_settings_unknown(self):
        a = tape(self.B)
        a['["getversion",[]]'] = {"__error__": "Method not found", "code": -32601}
        self.assertIn("did not say", compare(ReplayRpc(a), ReplayRpc(tape(self.B)), ACCOUNT)["incomplete"]["a"][0])

    def test_answer_cut_at_1000(self):
        t = tape(self.B)
        r = self.lists(t)
        r["sent"], r["received"] = [], [dict(r["received"][0], transfernotifyindex=i) for i in range(1000)]
        m = compare(ReplayRpc(t), ReplayRpc(t), ACCOUNT)
        self.assertTrue(m["identical"])
        self.assertIn("1,000 entries", m["incomplete"]["a"][0])

    def test_list_absent(self):
        for value in ("drop", None):
            t = tape(self.B)
            self.lists(t).pop("received") if value == "drop" else self.lists(t).update(received=None)
            path = saved(self, t)
            code, out, err = run_cli("transfers", ACCOUNT, "--replay", path, "--replay-against", path)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("no sent or no received list", err)

    def test_default_window_is_everything(self):
        """A start of 0 means the last 7 days to C# neo-cli: the default must not ask for that."""
        asked = []

        class Node:
            def call(self, method, params=()):
                asked.append((method, list(params)))
                return {"address": ACCOUNT, "sent": [], "received": []} if method == "getnep17transfers" else {}
        compare(Node(), Node(), ACCOUNT)
        self.assertEqual([p for m, p in asked if m == "getnep17transfers"], [[ACCOUNT, 1]] * 2)

    def test_block_not_served_is_no_index_gap(self):
        a = tape(self.A)
        for k in keys(a, '"getblock"'):
            a[k] = {"__error__": "Unknown block", "code": -101}
        m = compare(ReplayRpc(a), ReplayRpc(tape(self.B)), ACCOUNT)
        self.assertEqual(m["verdicts"], {"block not compared": 13})


if __name__ == "__main__":
    unittest.main()
