"""`transfers`: two nodes' NEP-17 lists for one testnet account (neo-go#4558, recorded 2026-12-12)."""

import json
import unittest

from helpers import fixture_path, replay, run_cli

from n3trace.rpc import RpcError
from n3trace.transfers import compare

ACCOUNT = "NUrtCMCLLRADEm4yyxqjFP2Sg6BxcHDkAu"
A, B = "transfers-a.json", "transfers-b.json"


class Fake:
    """A node that answers from a dict; a missing key raises like an unknown tx would."""

    def __init__(self, transfers, blocks=None, logs=None):
        self.t, self.blocks, self.logs = transfers, blocks or {}, logs or {}

    def call(self, method, params=()):
        if method == "getnep17transfers":
            return self.t
        src = self.blocks if method == "getblock" else self.logs
        if params[0] not in src:
            raise RpcError(f"{method}: not found")
        return src[params[0]]


ASSET, TX = "0x" + "aa" * 20, "0x" + "bb" * 32


def entry():
    return {"timestamp": 1, "assethash": ASSET, "transferaddress": ACCOUNT, "amount": "7", "blockindex": 5,
            "transfernotifyindex": 0, "txhash": TX}


def log(amount="7", state="HALT"):
    return {"executions": [{"vmstate": state, "notifications": [
        {"contract": ASSET, "eventname": "Transfer",
         "state": {"type": "Array", "value": [{"type": "Any"}, {"type": "Any"}, {"type": "Integer", "value": amount}]}}]}]}


def pair(a_blocks=None, a_logs=None):
    full = {"address": ACCOUNT, "sent": [], "received": [entry()]}
    empty = {"address": ACCOUNT, "sent": [], "received": []}
    return Fake(empty, a_blocks or {5: {"hash": "h"}}, a_logs if a_logs is not None else {TX: log()}), \
        Fake(full, {5: {"hash": "h"}}, {TX: log()})


class Verdicts(unittest.TestCase):
    def verdict(self, a, b):
        m = compare(a, b, ACCOUNT)
        self.assertEqual(len(m["missing_in_a"]), 1)
        return m["missing_in_a"][0]["verdict"]

    def test_index_gap(self):
        self.assertEqual(self.verdict(*pair()), "index gap")

    def test_chains_differ(self):
        self.assertEqual(self.verdict(*pair(a_blocks={5: {"hash": "other"}})), "chains differ")

    def test_no_log(self):
        self.assertEqual(self.verdict(*pair(a_logs={})), "no application log")

    def test_log_lacks_transfer(self):
        self.assertEqual(self.verdict(*pair(a_logs={TX: log(amount="8")})), "log lacks the transfer")

    def test_identical(self):
        _, b = pair()
        m = compare(b, b, ACCOUNT)
        self.assertTrue(m["identical"])

    def test_limit(self):
        a, b = pair()
        m = compare(a, b, ACCOUNT, max_txs=0)
        self.assertEqual((m["undiagnosed"], m["missing_in_a"][0]["verdict"]), (1, None))


class Recorded(unittest.TestCase):
    def test_issue_case(self):
        m = compare(replay(A), replay(B), ACCOUNT)
        self.assertEqual((m["a"], m["b"]), ({"sent": 3, "received": 0}, {"sent": 7, "received": 10}))
        self.assertEqual(len(m["missing_in_a"]), 13)
        self.assertEqual(m["missing_in_b"], [])
        self.assertEqual(m["verdicts"], {"index gap": 13})
        self.assertEqual(m["repeats"], {"a": 0, "b": 1})

    def test_cli_text_and_exit(self):
        code, out, _ = run_cli("transfers", ACCOUNT, "--replay", fixture_path(A), "--replay-against", fixture_path(B))
        self.assertEqual(code, 3)
        self.assertIn("Listed by B, missing on A (13)", out)
        self.assertIn("received 10 DEMO from Ng1b49pzjgvHydm3fW7g4x7K2PQDkNL88C", out)
        self.assertIn("13  index gap", out)

    def test_cli_json(self):
        code, out, _ = run_cli("transfers", ACCOUNT, "--json", "--replay", fixture_path(A), "--replay-against", fixture_path(B))
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out)["verdicts"], {"index gap": 13})

    def test_cli_identical_exits_0(self):
        code, out, _ = run_cli("transfers", ACCOUNT, "--replay", fixture_path(B), "--replay-against", fixture_path(B))
        self.assertEqual(code, 0)
        self.assertIn("identical", out)

    def test_needs_reference(self):
        code, _, err = run_cli("transfers", ACCOUNT, "--replay", fixture_path(A))
        self.assertEqual(code, 2)
        self.assertIn("--against", err)


if __name__ == "__main__":
    unittest.main()
