"""trace_tx on recorded mainnet transactions: every fact here was checked against the chain when recorded."""

import json
import unittest
from unittest import mock

from helpers import (BRIDGE, DEX, GAS_TRANSFER, GASLEFT, GLOBAL, OVERPAID, PAIR, SAME_BLOCK, SENDER, SWAP, TWO_SIGNERS,
                     TX_HASH, replay, run_cli)

from n3trace.trace import TraceError, block_summary, gas, trace_tx

FTB = "0xf85f93d672cbf79f7749fb50a2d46a48421d7e71"
GAS = "0xd2a4cff31913016155e38e474a2c06d08be276cf"


class GasTransfer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = trace_tx(replay("tx-gas-transfer.json"), GAS_TRANSFER)

    def test_block_and_position(self):
        self.assertEqual(self.m["block"]["index"], 14832243)
        self.assertEqual((self.m["block"]["position"], self.m["block"]["count"]), (0, 1))

    def test_replay_matches(self):
        r = self.m["replay"]
        self.assertEqual(r["height"], 14832242)
        self.assertTrue(r["matches"])
        self.assertEqual(r["gasconsumed"], self.m["onchain"]["gasconsumed"])

    def test_fee_split(self):
        f = self.m["fees"]
        self.assertEqual(f["total"], f["sysfee"] + f["netfee"])
        self.assertEqual(f["size_fee"], 252 * 20)
        self.assertEqual(f["size_fee"] + f["verification_fee"], f["netfee"])
        self.assertEqual(f["unused_sysfee"], 0)

    def test_balances_net_to_zero(self):
        self.assertEqual(sum(d["delta"] for d in self.m["deltas"]), 0)
        self.assertEqual(len(self.m["transfers"]), 1)

    def test_storage_has_before_values(self):
        rows = self.m["replay"]["storage"]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["key_text"].startswith("balance[") for r in rows))
        changed, added = rows
        self.assertEqual((changed["state"], added["state"]), ("Changed", "Added"))
        self.assertEqual(changed["delta"], -2651670361)  # read from the state root of block H-1
        self.assertIsNotNone(changed["before"])
        self.assertIsNone(added["before"])
        self.assertEqual(added["delta"], 2651670361)


class Swap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = trace_tx(replay("tx-swap.json"), SWAP)

    def test_entry_call(self):
        c = self.m["calls"][0]
        self.assertEqual((c["name"], c["method"]), ("FlamingoSwapRouter", "swapTokenInForTokenOut"))
        self.assertEqual(c["args"][0]["text"], SENDER)
        self.assertIn("FreeTheBird", c["args"][3]["text"])  # hashes inside the path array are named

    def test_replay_tree(self):
        r = self.m["replay"]
        self.assertTrue(r["matches"])
        self.assertEqual((r["contract_calls"], r["depth"]), (19, 4))
        self.assertEqual(r["tree"][0]["calls"][0]["name"], "FlamingoSwapRouter")
        self.assertEqual(r["tree"][0]["calls"][0]["method"], "swapTokenInForTokenOut")

    def test_token_moves(self):
        moves = {(t["symbol"], t["from"], t["to"]) for t in self.m["transfers"]}
        self.assertIn(("GAS", SENDER, PAIR), moves)
        self.assertIn(("FTB", PAIR, SENDER), moves)
        mine = {d["symbol"]: d["delta"] for d in self.m["deltas"] if d["account"] == SENDER}
        self.assertEqual(mine, {"GAS": -130000000, "FTB": 179330380795})

    def test_reserve_struct_delta(self):
        rows = {r["key_text"]: r for r in self.m["replay"]["storage"]}
        self.assertEqual(rows["'ReservePair'"]["delta"], {"0": 130000000, "1": -179330380795})

    def test_custom_contracts_note(self):
        notes = self.m["scope_notes"]
        self.assertEqual(notes[0]["level"], "info")
        self.assertIn("FreeTheBird", notes[0]["text"])

    def test_storage_sorted(self):
        keys = [(r["name"].lower(), r["contract_id"]) for r in self.m["replay"]["storage"]]
        self.assertEqual(keys, sorted(keys))


class SwapAtLatest(unittest.TestCase):
    def test_deadline_fault(self):
        m = trace_tx(replay("tx-swap-latest.json"), SWAP, at="latest")
        r = m["replay"]
        self.assertEqual(r["state"], "FAULT")
        self.assertIsNone(r["height"])
        self.assertFalse(r["matches"])
        self.assertEqual(r["fault_path"], ["FlamingoSwapRouter.swapTokenInForTokenOut"])
        self.assertIn("ASSERT", r["fault_hint"])
        self.assertEqual(r["transfers"], [])
        self.assertTrue(any("deadline" in str(n).lower() for n in r["notifications"]) or "deadline" in
                        (r["exception"] or "").lower())


class GasLimit(unittest.TestCase):
    """Contracts that read GasLeft: the replay needs the transaction's gas limit (its sysfee), not the node's 30 GAS."""

    @classmethod
    def setUpClass(cls):
        cls.m = trace_tx(replay("tx-gasleft.json"), GASLEFT)

    def test_replays_exactly_with_sysfee_as_limit(self):
        r = self.m["replay"]
        self.assertTrue(r["matches"], r["match"])
        self.assertEqual(r["gas_limit"], self.m["fees"]["sysfee"])
        self.assertEqual(r["gasconsumed"], self.m["onchain"]["gasconsumed"])
        self.assertFalse(any("differs" in w for w in self.m["warnings"]))

    def test_tree_is_the_transactions_own(self):
        r = self.m["replay"]
        self.assertEqual(r["tree"][0]["name"], "entry script")
        self.assertEqual(r["tree"][0]["calls"][0]["name"], "FlamingoConvert")
        self.assertEqual(r["tree"][0]["calls"][0]["method"], "standardConvert")
        self.assertGreater(r["contract_calls"], 100)
        self.assertTrue(any(row["name"] == "FlamingoBroker" for row in r["storage"]))


class OwnTxHash(unittest.TestCase):
    """A contract that keys a stake by the transaction hash: the node's stand-in transaction has another hash."""

    @classmethod
    def setUpClass(cls):
        cls.m = trace_tx(replay("tx-hash.json"), TX_HASH)
        cls.le = bytes.fromhex(TX_HASH[2:])[::-1].hex()

    def test_matches_with_the_real_hash(self):
        r = self.m["replay"]
        self.assertTrue(r["matches"], r["match"])
        self.assertTrue(r["tx_hash_substituted"])
        self.assertNotIn("gas_limit", r)

    def test_storage_shows_the_real_hash(self):
        keys = [row["key"] for row in self.m["replay"]["storage"] if row["name"] == "Nash Staking"]
        self.assertEqual(len(keys), 1)
        self.assertIn(self.le, keys[0])

    def test_other_differences_stay_a_mismatch(self):
        from n3trace.trace import _own_tx_hash

        tape = replay("tx-hash.json").tape
        raw = next(v for k, v in tape.items() if k.startswith('["invokescripthistoric"') and "diagnostics" in v)
        log = next(v for k, v in tape.items() if k.startswith('["getapplicationlog"'))
        onchain = log["executions"][0]["notifications"]
        fixed, swapped = _own_tx_hash(raw, onchain, TX_HASH)
        self.assertTrue(swapped)
        self.assertNotEqual(raw["notifications"], onchain)  # the recorded replay really carries the stand-in hash
        tampered = [dict(n) for n in onchain]
        tampered[0] = dict(tampered[0], eventname="Other")
        self.assertFalse(_own_tx_hash(raw, tampered, TX_HASH)[1])


class SameBlock(unittest.TestCase):
    """An earlier transaction of the block sent NEO to the recipient and paid its GAS bonus there; replayed alone on
    block H-1, the transfer pays that bonus again (one more GasToken.Transfer). Replayed after it, it matches."""

    EARLIER = "0xaa31aa5174d9511032c2b48dc1a5d2cc5640f69dd2974c6447dc04b07d64962c"
    TO = "NdJbpKzsxT3UtHDDQnfgMWemsvuh7Tj64J"

    @classmethod
    def setUpClass(cls):
        cls.m = trace_tx(replay("tx-same-block.json"), SAME_BLOCK)

    def test_matches_after_the_earlier_transaction(self):
        r = self.m["replay"]
        self.assertEqual(self.m["block"]["position"], 1)
        self.assertTrue(r["matches"], r["match"])
        self.assertEqual(r["earlier_in_block"], 1)
        self.assertEqual(r["gasconsumed"], 215925)
        self.assertEqual(r["height"], 15409163)
        self.assertEqual(self.m["warnings"], [])

    def test_only_this_transactions_part(self):
        r = self.m["replay"]
        self.assertEqual(r["tree"][0]["name"], "entry script")
        self.assertEqual([(c["name"], c.get("method")) for c in r["tree"][0]["calls"]], [("NeoToken", "transfer")])
        self.assertEqual(len(r["storage"]), 4)
        # The recipient's NEO record before this transaction is the one the earlier transaction left (height H).
        row = next(x for x in r["storage"] if x["name"] == "NeoToken" and self.TO[:20] in x["key_text"])
        self.assertIn("629949, 15409164", row["before_text"])
        self.assertEqual(row["delta"], {"0": 10800})
        supply = next(x for x in r["storage"] if x["name"] == "GasToken" and x["key_text"] == "totalSupply")
        self.assertEqual(supply["delta"], 128520)

    def test_refused_when_the_prefix_differs_from_the_chain(self):
        rpc = replay("tx-same-block.json")
        key = json.dumps(["getapplicationlog", [self.EARLIER]], sort_keys=True, separators=(",", ":"))
        log = json.loads(json.dumps(rpc.tape[key]))
        log["executions"][0]["notifications"][0]["eventname"] = "Other"
        rpc.tape[key] = log
        m = trace_tx(rpc, SAME_BLOCK)
        self.assertFalse(m["replay"]["matches"])
        self.assertNotIn("earlier_in_block", m["replay"])
        self.assertTrue(any("1 earlier transaction(s) in block 15409164 ran first" in w for w in m["warnings"]))


class OffPlain:
    """Passes requests on, but makes the plain replay (first request to name the script) differ from the chain in gas.

    It stands for a contract that takes another path in the plain replay, so that the gas-limited replay and the one
    behind the earlier transactions run, on recorded answers.
    """

    def __init__(self, inner):
        self.inner = inner
        self.lanes = 1

    def call(self, method, params=()):
        return self.inner.call(method, params)

    def batch(self, requests, lane=0):
        res = self.inner.batch(requests, lane)
        methods = [m for m, _ in requests]
        if methods == ["invokescripthistoric", "invokefunctionhistoric"]:
            res = [dict(res[0], gasconsumed=str(int(res[0]["gasconsumed"]) + 1000)), res[1]]
        return res


class HuyaoRounding(unittest.TestCase):
    """Testnet block 21,571,769, after Huyao (21,560,000): gas is charged in fractions of a datoshi and totals are
    rounded up, so the gas of a script cut out of a longer replay comes out 1 datoshi below the chain's 137,799."""

    TX = "0xeecbc88a26473a1e6976cf6bb9f0c6528b886ede55d98cb077a85773e2748d98"
    GAS = 137799

    def check(self, rpc=None):
        m = trace_tx(rpc or OffPlain(replay("tx-huyao-testnet.json")), self.TX)
        self.assertEqual(m["onchain"]["gasconsumed"], self.GAS)
        return m["replay"], m

    def test_plain_replay_is_exact(self):
        r, _ = self.check(replay("tx-huyao-testnet.json"))
        self.assertTrue(r["matches"])
        self.assertEqual(r["gasconsumed"], self.GAS)
        self.assertNotIn("gas_rounded", r)

    def test_gas_limited_replay_matches(self):
        r, m = self.check()
        self.assertTrue(r["matches"], r["match"])
        self.assertIn("gas_limit", r)
        self.assertEqual(r["gasconsumed"], self.GAS - 1)
        self.assertTrue(r["gas_rounded"])
        self.assertNotIn("the replay differs", " ".join(m["warnings"]))

    def test_after_earlier_transactions_matches(self):
        with mock.patch("n3trace.trace._gas_limited_replay", return_value=None):
            r, _ = self.check()
        self.assertTrue(r["matches"], r["match"])
        self.assertEqual(r["earlier_in_block"], 1)
        self.assertEqual(r["gasconsumed"], self.GAS - 1)
        self.assertTrue(r["gas_rounded"])

    def test_one_datoshi_is_a_difference_before_huyao(self):
        rpc = replay("tx-huyao-testnet.json")
        key = next(k for k in rpc.tape if '"getversion"' in k)
        rpc.tape[key] = json.loads(json.dumps(rpc.tape[key]))
        for f in rpc.tape[key]["protocol"]["hardforks"]:
            if f["name"] == "Huyao":
                f["blockheight"] = 21571770
        r, m = self.check(OffPlain(rpc))
        self.assertFalse(r["matches"])
        self.assertNotIn("gas_rounded", r)
        self.assertTrue(any("the replay differs" in w for w in m["warnings"]))

    def test_the_plain_replay_gets_no_allowance(self):
        rpc = replay("tx-huyao-testnet.json")
        key = next(k for k, v in rpc.tape.items() if "invokescripthistoric" in k and v.get("gasconsumed") == str(self.GAS))
        rpc.tape[key] = dict(rpc.tape[key], gasconsumed=str(self.GAS - 1))
        with mock.patch("n3trace.trace._gas_limited_replay", return_value=None), \
                mock.patch("n3trace.trace._after_earlier", return_value=None):
            r, _ = self.check(rpc)
        self.assertFalse(r["matches"])

    def test_text(self):
        rpc = OffPlain(replay("tx-huyao-testnet.json"))
        with mock.patch("n3trace.cli.ReplayRpc.load", return_value=rpc):
            code, out, _ = run_cli("tx", self.TX, "--replay", "x")
        self.assertEqual(code, 0)
        self.assertIn("gas 0.00137798, same as on chain (gas within 1 datoshi", out)


class Divergent(unittest.TestCase):
    # Recorded before the gas-limited replay existed: the tape has no answer for it, as with a node that refuses it.
    def test_gas_difference_is_reported(self):
        m = trace_tx(replay("tx-dex.json"), DEX)
        r = m["replay"]
        self.assertEqual(r["match"], {"state": True, "gas": False, "notifications": True})
        self.assertEqual(r["gasconsumed"] - m["onchain"]["gasconsumed"], 47822)
        self.assertTrue(any("+47,822 datoshi" in w for w in m["warnings"]))
        self.assertEqual(m["fees"]["unused_sysfee"], 209983)


class Scopes(unittest.TestCase):
    def test_global_is_high(self):
        m = trace_tx(replay("tx-global.json"), GLOBAL)
        self.assertEqual(m["scope_notes"][0]["level"], "high")
        self.assertTrue(m["scope_notes"][0]["text"].startswith("Global"))

    def test_two_signers(self):
        m = trace_tx(replay("tx-two-signers.json"), TWO_SIGNERS)
        self.assertEqual(len(m["signers"]), 2)
        self.assertEqual(m["block"]["count"], 2)
        self.assertTrue(m["replay"]["matches"])


class Fees(unittest.TestCase):
    def test_overpaid(self):
        m = trace_tx(replay("tx-overpaid.json"), OVERPAID)
        self.assertEqual(m["fees"]["unused_sysfee"], 5284075)
        self.assertTrue(any("25x" in w and "burned" in w for w in m["warnings"]))

    def test_gas_text(self):
        self.assertEqual(gas(215925), "0.00215925 GAS")
        self.assertEqual(gas(None), "?")


class Bridge(unittest.TestCase):
    def test_map_argument_and_moves(self):
        m = trace_tx(replay("tx-bridge.json"), BRIDGE)
        self.assertTrue(m["replay"]["matches"])
        self.assertEqual(m["calls"][0]["method"], "withdrawToken")
        self.assertEqual((m["replay"]["contract_calls"], m["replay"]["depth"]), (16, 3))
        self.assertEqual(len(m["transfers"]), 3)


class Errors(unittest.TestCase):
    def test_bad_hash(self):
        with self.assertRaises(TraceError):
            trace_tx(replay("tx-swap.json"), "0x1234")

    def test_block(self):
        b = block_summary(replay("block.json"), "14831181")
        self.assertEqual(b["index"], 14831181)
        self.assertEqual(b["transactions"][0]["hash"], SWAP)
        self.assertEqual(b["transactions"][0]["calls"], ["FlamingoSwapRouter.swapTokenInForTokenOut"])


if __name__ == "__main__":
    unittest.main()
