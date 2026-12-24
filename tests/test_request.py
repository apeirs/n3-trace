"""preview --request: a neon-dappkit ContractInvocationMulti becomes the script neon-js would build."""

import json
import os
import tempfile
import unittest

from helpers import ASSERT_SCRIPT, SENDER, fixture_path, run_cli

from n3trace.codec import le_to_address
from n3trace.preview import PreviewError, build_request, load_request, request_arg

GAS = "0xd2a4cff31913016155e38e474a2c06d08be276cf"
TO = le_to_address(bytes.fromhex("bec1ddfc831397956eb41504335214ab4df923b0"))

# ASSERT_SCRIPT written as the request a dApp would send for it (GAS transfer of 10000 GAS, result ASSERTed).
REQUEST = {
    "invocations": [{
        "scriptHash": GAS, "operation": "transfer", "abortOnFail": True,
        "args": [{"type": "Hash160", "value": SENDER}, {"type": "Hash160", "value": TO},
                 {"type": "Integer", "value": "1000000000000"}, {"type": "Any", "value": None}],
    }],
    "signers": [{"scopes": 1}],
}


class Encoding(unittest.TestCase):
    def test_same_bytes_as_the_wallet(self):
        script, signers, summary = build_request(REQUEST, [SENDER])
        self.assertEqual(script.hex(), ASSERT_SCRIPT)
        self.assertEqual(signers, [{"account": "0x41def0f3e64f3b3595051b8d9acedaf0584d4506", "scopes": ["CalledByEntry"]}])
        self.assertEqual(summary["invocations"], 1)
        self.assertEqual(summary["notes"], [])

    def test_hash_forms_agree(self):
        h = "41def0f3e64f3b3595051b8d9acedaf0584d4506"
        want = request_arg({"type": "Hash160", "value": SENDER}, [], "a")
        for a in ({"type": "Hash160", "value": h}, {"type": "Hash160", "value": "0x" + h},
                  {"type": "ScriptHash", "value": h}, {"type": "Address", "value": SENDER}):
            self.assertEqual(request_arg(a, [], "a"), want, a)

    def test_neon_js_quirks_are_kept_and_named(self):
        notes = []
        self.assertIs(request_arg({"type": "Boolean", "value": "false"}, notes, "a"), True)  # !!"false"
        self.assertEqual(request_arg({"type": "Integer", "value": "1.9"}, notes, "b"), 1)  # split('.')[0]
        self.assertEqual(request_arg({"type": "Integer", "value": 2.5}, notes, "c"), 3)  # Math.round
        self.assertEqual(request_arg({"type": "Integer", "value": -2.5}, notes, "d"), -2)
        self.assertEqual(request_arg({"type": "ByteArray", "value": "0xab"}, notes, "e"), bytes.fromhex("d3169b"))
        self.assertEqual(len(notes), 5)
        self.assertIn("signs it as True", notes[0])
        self.assertIn("base64", notes[4])

    def test_json_numbers_are_read_as_doubles(self):
        # expected values from neon-dappkit 1.0.0 buildScriptHex
        for v, want, noted in ((2**53 - 1, 2**53 - 1, 0), (2**53 + 1, 2**53, 1), (-(2**53) - 1, -(2**53), 1),
                               (1234567890123456789, 1234567890123456800, 1), (1e18, 10**18, 1)):
            notes = []
            self.assertEqual(request_arg({"type": "Integer", "value": v}, notes, "a"), want)
            self.assertEqual(len(notes), noted, v)
        self.assertEqual(request_arg({"type": "Integer", "value": "1234567890123456789"}, [], "a"), 1234567890123456789)
        for v in (10**21, -(10**21), 1e21, 10**400, float("nan")):  # String(1e21) is "1e+21", which neon-js cannot parse
            with self.assertRaises(PreviewError):
                request_arg({"type": "Integer", "value": v}, [], "a")

    def test_byte_array_hex_then_base64(self):
        self.assertEqual(request_arg({"type": "ByteArray", "value": "abcd"}, [], "a"), b"\xab\xcd")  # hex wins
        self.assertEqual(request_arg({"type": "ByteArray", "value": "aGk="}, [], "a"), b"hi")
        with self.assertRaises(PreviewError):
            request_arg({"type": "ByteArray", "value": "aGk"}, [], "a")

    def test_map_and_array_layout(self):
        req = {"invocations": [{"scriptHash": GAS, "operation": "m", "args": [
            {"type": "Map", "value": [{"key": {"type": "String", "value": "a"}, "value": {"type": "Integer", "value": "1"}},
                                      {"key": {"type": "String", "value": "b"}, "value": {"type": "Array", "value": []}}]}]}]}
        script, _, _ = build_request(req, [SENDER])
        # neon-js emitMap: value, key per entry in order, then count and PACKMAP; then the args array of 1.
        self.assertTrue(script.hex().startswith("110c0161" "10c00c0162" "12be" "11c0"))

    def test_empty_array_argument_is_push0_pack(self):
        # neon-js emitPush([]) = PUSH0 PACK; NEWARRAY0 only stands for an empty top-level args list.
        one = {"invocations": [{"scriptHash": GAS, "operation": "x", "args": [{"type": "Array", "value": []}]}]}
        self.assertTrue(build_request(one, [SENDER])[0].hex().startswith("10c011c01f"))  # = neon-dappkit buildScriptHex
        none = {"invocations": [{"scriptHash": GAS, "operation": "x", "args": []}]}
        self.assertTrue(build_request(none, [SENDER])[0].hex().startswith("c21f"))

    def test_signers(self):
        req = dict(REQUEST, signers=[{"account": SENDER, "scopes": "CalledByEntry, CustomContracts",
                                      "allowedContracts": [GAS]}, {"scopes": 128}])
        _, s, _ = build_request(req, ["NdJbpKzsxT3UtHDDQnfgMWemsvuh7Tj64J", TO])
        self.assertEqual(s[0]["scopes"], ["CalledByEntry", "CustomContracts"])
        self.assertEqual(s[0]["allowedcontracts"], [GAS])
        self.assertEqual(s[1]["scopes"], ["Global"])
        with self.assertRaises(PreviewError):  # the wallet would fill the account; we need --signer
            build_request(REQUEST, [])

    def test_bad_requests(self):
        for bad in ({"invocations": []}, {"invocations": [{"scriptHash": "12", "operation": "x"}]},
                    {"invocations": [{"scriptHash": GAS, "operation": "x", "args": [{"type": "Hash160", "value": "x"}]}]},
                    {"invocations": [{"scriptHash": GAS, "operation": "x", "args": [{"type": "Integer", "value": "0x10"}]}]},
                    {"invocations": [{"scriptHash": GAS, "operation": "x", "args": [{"type": "Signature", "value": ""}]}]}):
            with self.assertRaises(PreviewError, msg=bad):
                build_request(load_request(json.dumps(bad)), [SENDER])

    def test_walletconnect_envelope(self):
        env = {"topic": "t", "params": {"request": {"method": "invokeFunction", "params": REQUEST}, "chainId": "neo3:mainnet"}}
        self.assertEqual(load_request(json.dumps(env)), REQUEST)


class Cli(unittest.TestCase):
    def test_request_replays_the_recorded_invocation(self):
        # The recorded preview of ASSERT_SCRIPT answers only if --request builds the very same script and signer.
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(dict(REQUEST, systemFeeOverride=100000), fh)
        try:
            code, out, _ = run_cli("preview", "--request", "@" + fh.name, "--signer", SENDER,
                                   "--replay", fixture_path("preview-assert.json"))
        finally:
            os.unlink(fh.name)
        self.assertEqual(code, 3)
        self.assertIn("would FAIL", out)
        self.assertIn("built from a dApp request: 1 invocation, encoded as neon-js does (95 B script); "
                      "fees asked: systemFeeOverride 0.001", out)
        self.assertIn("the request sets systemFeeOverride 0.001 GAS, below the 0.00215926 GAS the script needs", out)

    def test_transfer_returning_false_is_named(self):
        # Mainnet 12-15: a request rebuilt from tx 0x31dc636e…09e5 (its script byte-identical); the sender's GAS
        # is gone, so transfer returns false and the script still HALTs.
        code, out, _ = run_cli("preview", "--request", "@" + fixture_path("request-gas-transfer.json"),
                               "--replay", fixture_path("preview-request.json"))
        self.assertEqual(code, 0)
        self.assertIn("would succeed", out)
        self.assertIn("! call #1 GasToken.transfer returns false: nothing is transferred, yet the transaction succeeds", out)
        self.assertIn("no token leaves or reaches a signer", out)

    def test_one_input_only(self):
        code, _, err = run_cli("preview", "--request", "{}", "--script", "00")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
