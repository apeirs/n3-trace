"""n3-trace against a C# neo-cli node (Neo 3.10.2, seed1.neo.org, mainnet, recorded 2026-12-12)."""

import unittest

from helpers import fixture_path, run_cli

from n3trace.preview import build_request, load_request, preview
from n3trace.render import preview as render_preview, transaction as render_tx
from n3trace.rpc import ReplayRpc, RpcError
from n3trace.trace import NO_DIAGNOSTICS, NO_HISTORIC, trace_tx

TX = "0x45221017442f49751845059878b0ac3f08ba36c918510c181eae50fed14dd6ea"


class PerItemErrors(ReplayRpc):
    """neo-cli answers a batch of two unknown methods with two per-item errors, not a failed batch."""

    def batch(self, requests, lane=0):
        return [self._get(m, p) for m, p in requests]


class NoDiagnostics(ReplayRpc):
    """neo-node after v3.11.3 with AllowDiagnostic off (its default): Access denied for useDiagnostic = true."""

    def batch(self, requests, lane=0):
        return [RpcError("invokescript: Access denied", -600) if m == "invokescript" and len(p) > 2 and p[2]
                else self._get(m, p) for m, p in requests]

    def call(self, method, params=()):
        if method != "invokescript":
            return super().call(method, params)
        assert len(params) == 2, "asked for diagnostics again"
        res = dict(super().call(method, [*params, True]))
        res.pop("diagnostics", None)
        return res


class DiagnosticsRefused(unittest.TestCase):
    def test_preview(self):
        rpc = NoDiagnostics.load(fixture_path("preview-request.json"))
        full = ReplayRpc.load(fixture_path("preview-request.json"))
        with open(fixture_path("request-gas-transfer.json"), encoding="utf-8") as fh:
            script, signers, info = build_request(load_request(fh.read()), [])
        m, want = (preview(r, script, signers, request=info) for r in (rpc, full))
        for key in ("verdict", "warnings", "errors", "transfers", "deltas", "fees"):
            self.assertEqual(m[key], want[key], key)
        self.assertIsNone(m["storage"])
        out = render_preview(m)
        self.assertIn(f"Call tree and storage writes: not available ({NO_DIAGNOSTICS})", out)
        self.assertNotIn("0 contract calls", out)

    def test_tx_at_latest(self):
        m = trace_tx(NoDiagnostics.load(fixture_path("neocli-tx-latest.json")), TX, at="latest")
        self.assertEqual(m["replay"]["state"], "FAULT")
        self.assertIn("Replay on the latest state: FAULT", render_tx(m))
        self.assertIn(NO_DIAGNOSTICS, render_tx(m))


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
