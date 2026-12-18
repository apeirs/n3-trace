"""Live checks against public RPC nodes. Skipped unless N3_LIVE=1 (they need the network and a NeoGo node)."""

import os
import unittest

from helpers import FAULT_RANGE, FAULT_RECEIVER, SWAP

from n3trace.chain import ContractBook
from n3trace.fault import scan
from n3trace.preview import build_call, build_request, parse_signer, preview
from n3trace.rpc import Rpc, RpcError
from n3trace.trace import trace_tx

LIVE = os.environ.get("N3_LIVE") == "1"


def has_historic(rpc):
    """True if the node serves invokescripthistoric (NeoGo does, C# neo-cli answers -32601)."""
    try:
        rpc.call("invokescripthistoric", [1, "EA==", [], False])
        return True
    except RpcError as exc:
        if exc.code == -32601:
            return False
        raise


@unittest.skipUnless(LIVE, "set N3_LIVE=1 to run live checks")
class Mainnet(unittest.TestCase):
    def setUp(self):
        self.rpc = Rpc.for_network("mainnet", [], timeout=30)

    def test_swap_replays_exactly(self):
        if not has_historic(self.rpc):
            self.skipTest("the replay needs invokescripthistoric, which only NeoGo serves (README: Requirements)")
        m = trace_tx(self.rpc, SWAP)
        self.assertEqual(m["onchain"]["state"], "HALT")
        self.assertTrue(m["replay"]["matches"], m["warnings"])
        self.assertEqual(m["replay"]["contract_calls"], 19)

    def test_preview_balance_read(self):
        book = ContractBook(self.rpc)
        script = build_call(book, "gas", "balanceOf", ["NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq"])
        m = preview(self.rpc, script, [], book=book)
        self.assertEqual(m["verdict"], "HALT")
        self.assertEqual(m["storage"], [])

    def test_preview_request(self):
        req = {"invocations": [{"scriptHash": "0xef4073a0f2b305a38ec4050e4d3d28bc40ea63f5", "operation": "balanceOf",
                                "args": [{"type": "Hash160", "value": "NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq"}]}]}
        script, signers, summary = build_request(req, ["NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq"])
        m = preview(self.rpc, script, signers, request=summary)
        self.assertEqual(m["verdict"], "HALT")
        self.assertEqual(m["result"]["stack"][0]["type"], "Integer")

    def test_faults_scan(self):
        m = scan(self.rpc, *FAULT_RANGE)
        self.assertEqual([f["hash"] for f in m["faulted"]], [FAULT_RECEIVER])
        if not has_historic(self.rpc):  # detection works on any node; locating the FAULT needs the historic replay
            self.assertIsNone(m["faulted"][0]["fault"])
            self.skipTest("locating a FAULT needs invokescripthistoric, which only NeoGo serves")
        self.assertEqual(m["faulted"][0]["fault"]["called_from"], "onNEP17Payment")


@unittest.skipUnless(LIVE, "set N3_LIVE=1 to run live checks")
class Testnet(unittest.TestCase):
    def test_transfers_compare(self):
        from n3trace.transfers import compare
        a = Rpc(["https://testnet1.neo.coz.io:443"], timeout=30)
        b = Rpc(["https://rpc.t5.n3.nspcc.ru:20331"], timeout=30)
        m = compare(a, b, "NUrtCMCLLRADEm4yyxqjFP2Sg6BxcHDkAu")
        self.assertGreater(m["b"]["sent"] + m["b"]["received"], 0)  # the numbers may change once node A is fixed

    def test_latest_block_traces(self):
        rpc = Rpc.for_network("testnet", [], timeout=30)
        height = int(rpc.call("getblockcount", [])) - 1
        # testnet is quiet: find the newest block with transactions (an empty block has a zero merkle root)
        empty = "0x" + "00" * 32
        h = None
        for start in range(height, height - 30000, -500):
            headers = rpc.batch([("getblockheader", [i, True]) for i in range(start, start - 500, -1)])
            h = next((x["index"] for x in headers if isinstance(x, dict) and x.get("merkleroot") != empty), None)
            if h is not None:
                break
        if h is None:
            self.skipTest("no testnet transaction in the last 30000 blocks")
        txid = rpc.call("getblock", [h, True])["tx"][0]["hash"]
        m = trace_tx(rpc, txid)
        self.assertIn(m["replay"]["state"], ("HALT", "FAULT"))
        self.assertEqual(m["block"]["index"], h)


@unittest.skipUnless(LIVE, "set N3_LIVE=1 to run live checks")
class NeoFSMainnet(unittest.TestCase):
    def test_neofs_epoch(self):
        from n3trace.neofs import epoch_report
        m = epoch_report(Rpc.for_network("fs-mainnet", [], timeout=30))
        e = m["epochs"][0]
        self.assertTrue(e["complete"])
        self.assertEqual(len(e["newepoch"]), 1)
        self.assertGreater(e["settle"]["count"], 0)
        self.assertGreater(m["split"]["total"], 0, m["split"])
        self.assertGreater(m["split"]["accounts"], 0)


if __name__ == "__main__":
    unittest.main()
