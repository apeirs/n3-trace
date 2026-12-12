"""n3-trace against a C# neo-cli node (Neo 3.10.2, seed1.neo.org, mainnet, recorded 2026-12-12)."""

import unittest

from helpers import fixture_path, run_cli

from n3trace.rpc import ReplayRpc
from n3trace.trace import NO_HISTORIC, trace_tx

TX = "0x45221017442f49751845059878b0ac3f08ba36c918510c181eae50fed14dd6ea"


class PerItemErrors(ReplayRpc):
    """neo-cli answers a batch of two unknown methods with two per-item errors, not a failed batch."""

    def batch(self, requests, lane=0):
        return [self._get(m, p) for m, p in requests]


class NeoCli(unittest.TestCase):
    def test_tx_without_historic_calls(self):
        m = trace_tx(PerItemErrors.load(fixture_path("neocli-tx.json")), TX)
        self.assertEqual(m["replay"]["error"], NO_HISTORIC)
        self.assertIn("invokescripthistoric, which only NeoGo serves", NO_HISTORIC)
        self.assertEqual(len(m["transfers"]), 2)

    def test_latest_replay_takes_one_root_object(self):
        # neo-cli answers diagnostics.invokedcontracts as one object, NeoGo as a list; this used to crash
        code, out, _ = run_cli("tx", TX, "--at", "latest", "--replay", fixture_path("neocli-tx-latest.json"))
        self.assertEqual(code, 3)
        self.assertIn("Replay on the latest state: FAULT", out)
        self.assertIn("FlamingoSwapRouter.swapTokenInForTokenOut", out)


if __name__ == "__main__":
    unittest.main()
