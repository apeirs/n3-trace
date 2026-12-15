"""`neofs-epoch` on NeoFS mainnet FS-chain data recorded 2026-12-15 (epoch 45212, current epoch 45213).

neofs-epoch.json is a recorded session, trimmed to stay small: the epoch ends at block 21,435,929 (on chain it ends at
21,436,129; the getEpochBlock(45213) answer was changed), busy blocks keep their first and last transaction, logs keep
no notifications, and contract states keep part of their ABI. The newEpoch replays are as recorded.
neofs-settle.json holds four real settleContainerPayment transactions of that epoch (the cheapest, the median, the
dearest, and the one that returned false) with their blocks and logs.
"""

import json
import unittest

from helpers import fixture_path, replay, run_cli

from n3trace.chain import ContractBook
from n3trace.neofs import EpochError, epoch_report, summarize
from n3trace.rpc import _slim

NETMAP = "0x7c5bdb23e36cc7cce95bf42f3ab9e452c2501df1"
BALANCE = "0xdc1ec98d9d0c5f9dfade16144defe08cffc5ca55"
TAPE = "neofs-epoch.json"


class Report(unittest.TestCase):
    def setUp(self):
        self.m = epoch_report(replay(TAPE), 45212, 1)

    def test_contracts_from_nns(self):
        self.assertEqual((self.m["netmap"], self.m["balance"], self.m["current_epoch"]), (NETMAP, BALANCE, 45213))

    def test_epoch_blocks_and_newepoch(self):
        e = self.m["epochs"][0]
        self.assertEqual((e["epoch"], e["from"], e["to"], e["complete"], e["transactions"]), (45212, 21435926, 21435929, True, 7))
        ne = e["newepoch"][0]
        self.assertEqual((ne["block"], ne["gasconsumed"], ne["sysfee"], ne["netfee"]), (21435926, 585444760, 643989236, 108599130))

    def test_groups(self):
        g = {x["calls"]: x for x in self.m["epochs"][0]["groups"]}
        self.assertEqual(g["GasToken.transfer"]["count"], 4)
        self.assertEqual(g["NeoFS Alphabet.emit"]["gasconsumed"], 112738230)
        self.assertEqual(self.m["epochs"][0]["settle"]["count"], 0)

    def test_split(self):
        s = self.m["split"]
        self.assertEqual((s["epoch"], s["total"], s["netmap_rest"]), (45214, 585444760, 57021490))
        self.assertEqual([(p["name"], p["gas"]) for p in s["parts"]], [("NeoFS Balance", 528423270)])
        self.assertEqual(s["calls"], {"NeoToken": 1, "StdLib": 6, "NeoFS Balance": 1, "LedgerContract": 1})
        self.assertEqual((s["accounts"], s["per_account_mean"], s["per_account_marginal"]), (114, 4635291, 4509720))

    def test_out_of_range(self):
        with self.assertRaises(EpochError):
            epoch_report(replay(TAPE), 45300, 1)
        with self.assertRaises(EpochError):
            epoch_report(replay(TAPE), 45212, 0)


class Settlement(unittest.TestCase):
    def test_settle_group(self):
        with open(fixture_path("neofs-settle.json"), encoding="utf-8") as fh:
            fx = json.load(fh)
        s = summarize(fx["blocks"], fx["logs"], ContractBook(replay(TAPE)), NETMAP, BALANCE)["settle"]
        self.assertEqual(s, {"count": 4, "faulted": 0, "false": 1, "gasconsumed": 465923140, "min": 42982870,
                             "median": 63926490, "max": 212134670, "sysfee": 512515454, "netfee": 434568520})


class Command(unittest.TestCase):
    def test_text(self):
        code, out, _ = run_cli("neofs-epoch", "--epoch", "45212", "--replay", fixture_path(TAPE))
        self.assertEqual(code, 0)
        for part in ("45212  21,435,926-21,435,929", "5.8544476", "on chain, epoch 45212 used 5.8544476: same",
                     "5.2842327   90.3%  NeoFS Balance.newEpoch", "0.5702149    9.7%  the rest",
                     "balance walk: 114 accounts, 0.04635291 GAS per account on average; one more account adds 0.0450972 GAS"):
            self.assertIn(part, out)

    def test_json_no_replay(self):
        code, out, _ = run_cli("neofs-epoch", "--epoch", "45212", "--no-replay", "--json", "--replay", fixture_path(TAPE))
        self.assertEqual(code, 0)
        m = json.loads(out)
        self.assertEqual((m["kind"], m["network"]), ("neofs-epoch", "fs-mainnet"))
        self.assertNotIn("split", m)

    def test_bad_range_exits_2(self):
        code, _, err = run_cli("neofs-epoch", "--epoch", "45300", "--replay", fixture_path(TAPE))
        self.assertEqual(code, 2)
        self.assertIn("outside 1-45213", err)


class Recording(unittest.TestCase):
    def test_getblock_keeps_what_neofs_epoch_reads(self):
        tx = {"hash": "0x01", "sysfee": "1", "netfee": "2", "script": "QA==", "signers": [], "witnesses": [{}], "size": 9}
        self.assertEqual(_slim("getblock", {"index": 1, "tx": [tx]})["tx"], [{k: tx[k] for k in ("hash", "sysfee", "netfee", "script", "signers")}])
