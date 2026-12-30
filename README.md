# n3-trace

Read a Neo N3 transaction like a debugger, and preview one before you sign it, from public RPC only. The replay
needs a NeoGo node (the default public COZ nodes are); see [Requirements and limitations](#requirements-and-limitations).

```
pip install git+https://github.com/apeirs/n3-trace
n3-trace tx 0x45221017442f49751845059878b0ac3f08ba36c918510c181eae50fed14dd6ea
n3-trace preview --call gas transfer NXV… NYm… 0.5 null --signer NXV…
n3-trace preview --request @request.json --signer NXV…      # what a dApp asks your wallet to sign (sample request below)
```

For one transaction, `n3-trace tx` gives you:

- the entry script's calls decoded against each contract's ABI;
- the events and token movements, with net balance changes;
- the fee split;
- a **replay on the state the transaction started from** (after the previous block, plus the earlier transactions
  of its block when needed), checked against the real execution. When it matches the chain in state, gas and
  events, it yields the contract call tree and the storage writes with their values before and after.

`n3-trace preview` does the same for a transaction that is not on chain yet: raw bytes from a wallet or dApp, the
invocation request a dApp sends to a wallet (neon-dappkit / WalletConnect JSON), an entry script, or a single call
typed on the command line. It says whether the transaction would succeed, be
rejected, or FAULT, and why.

No keys, nothing signed or sent, no indexer, no dependencies beyond the Python standard library (3.10+).

## Why

When a Neo N3 transaction surprises you, the tools stop at "what was emitted":

- Explorers show notifications, the result stack and the exception. They do not show which contracts called which,
  what storage changed, or what the entry script's arguments mean.
- [neo-express#708](https://github.com/neo-project/neo-express/issues/708) (open since June 2026): "Neo has had no
  working source-level debugger since neo-debugger went dormant". Its last release was v3.8.7 in May 2023.
- `neotrace` writes a binary trace that only that debugger can open, and it broke on mainnet four ways in 2025
  ([#484](https://github.com/neo-project/neo-express/issues/484)–[#487](https://github.com/neo-project/neo-express/issues/487)).
- Local-chain tools replay only their own chain. Nanvil's `--print-traces` is "reserved for future extended trace
  output".
- Before signing, wallets and dApps have `invokescript` and a gas number. Open requests ask for a tool that turns
  that into "this moves 0.5 GAS out of your account, through these contracts, and writes these keys"
  ([neon-js#757](https://github.com/CityOfZion/neon-js/issues/757),
  [neon-js#681](https://github.com/CityOfZion/neon-js/issues/681)).

NeoGo nodes, including the public COZ ones, already compute all of this: `invokescripthistoric` with diagnostics
returns the call tree and the storage changes. `n3-trace` asks for it on the right state, fetches the values from
before, decodes everything against the contracts' manifests, and checks the replay against the real execution.

## Output (real, mainnet, 2026-11-12)

### `tx`: a Flamingo swap, replayed

```
$ n3-trace tx 0x45221017442f49751845059878b0ac3f08ba36c918510c181eae50fed14dd6ea
Transaction 0x45221017442f49751845059878b0ac3f08ba36c918510c181eae50fed14dd6ea
  HALT  block 14,831,181 (tx 1 of 1)  2026-11-12 09:56:49Z
  sender NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq   size 364 B   valid until block 14,836,938
  fees 0.02507052 GAS = system 0.02466988 (used 0.02466988) + network 0.00040064 (size 364 B x 20 = 0.0000728, verification 0.00032784)

Signers (1)
  1. NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq  CustomContracts  single signature
        CustomContracts: FlamingoSwapRouter (0x41ee590749816ef96a2adde02c375b8f64cb26af), GasToken (0xd2a4cff31913016155e38e474a2c06d08be276cf), FreeTheBird (0xf85f93d672cbf79f7749fb50a2d46a48421d7e71)

Calls in the entry script (145 bytes, decoded exactly)
  1. FlamingoSwapRouter.swapTokenInForTokenOut  0x41ee5907…26af  result kept
       sender        Hash160   NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq
       amountIn      Integer   130000000
       amountOutMin  Integer   175743773179
       paths         Array     [GasToken (0xd2a4cff31913016155e38e474a2c06d08be276cf), FreeTheBird (0xf85f93d672cbf79f77…
       deadLine      Integer   1794477586950

Result: HALT, gas 0.02466988
  stack: true

Events (4)
  GasToken.Transfer(from=NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq, to=FlamingoSwapPair (0x683dc96420041cb70adbda64eff4fa8f3e6173b9), amount=1.3 GAS (130000000))
  FreeTheBird.Transfer(from=FlamingoSwapPair (0x683dc96420041cb70adbda64eff4fa8f3e6173b9), to=NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq, amount=1793.30380795 FTB (179330380795))
  FlamingoSwapPair.Synced(balance0=3032462667, balance1=4015891793220)
  FlamingoSwapPair.Swapped(caller=Nbt5upFxprqL331KWwyq1yBAR7ThywPFUN, amount0In=130000000, amount1In=0, amount0Out=0, amount1Out=179330380795, to=NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq)

Token movements (2)
                     1.3 GAS  NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq -> NcpYQyfknkSrqW1ZW6ku4LRu9h5Tt3dqGv (FlamingoSwapPair)
           1793.30380795 FTB  NcpYQyfknkSrqW1ZW6ku4LRu9h5Tt3dqGv (FlamingoSwapPair) -> NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq

Balance changes
  NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq                     -1.3 GAS   +1793.30380795 FTB
  NcpYQyfknkSrqW1ZW6ku4LRu9h5Tt3dqGv (FlamingoSwapPair)  +1.3 GAS   -1793.30380795 FTB

Replay on the state after block 14,831,180: HALT, gas 0.02466988, same as on chain

Call tree (19 contract calls, depth 4)
  entry script
  └─ FlamingoSwapRouter.swapTokenInForTokenOut 0x41ee5907…26af
     ├─ FlamingoSwapFactory 0xa809b0f5…970b
     ├─ FlamingoSwapPair 0x683dc964…73b9
     │  └─ StdLib 0xacce6fd8…efc0
     ├─ FlamingoSwapFactory 0xa809b0f5…970b
     ├─ GasToken 0xd2a4cff3…76cf
     │  └─ FlamingoSwapPair 0x683dc964…73b9
     ├─ FlamingoSwapFactory 0xa809b0f5…970b
     └─ FlamingoSwapPair 0x683dc964…73b9
        ├─ FlamingoSwapPairWhiteList 0xa66e8ba2…ba6a
        ├─ StdLib 0xacce6fd8…efc0
        ├─ FreeTheBird 0xf85f93d6…7e71
        │  └─ ContractManagement 0xfffdc937…a3fd
        ├─ GasToken 0xd2a4cff3…76cf
        ├─ FreeTheBird 0xf85f93d6…7e71
        └─ StdLib 0xacce6fd8…efc0  x4

Storage writes (7, 1 rewrote the value already there)
  ~ FlamingoSwapPair  'Cumulative'
      [7232505839096641852947276191, 448510165156247512… -> [7232506706337186590331145528, 448510165197758486…  ([0] +867240544737383869337, [1] +415109743409211, [2] +6)
  ~ FlamingoSwapPair  'ReservePair'
      [2902462667, 4195222174015] -> [3032462667, 4015891793220]  ([0] +130000000, [1] -179330380795)
  ~ FlamingoSwapPair  'enteredentered'
      unchanged: 0x (empty)
  ~ FreeTheBird       0x01 + NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq
      0xac7be86518 (int 104788949932) -> 0xa7efd42642 (int 284119330727)  (+179330380795)
  ~ FreeTheBird       0x01 + NcpYQyfknkSrqW1ZW6ku4LRu9h5Tt3dqGv
      0x3f39bac6d003 (int 4195222174015) -> 0x44c5cd05a703 (int 4015891793220)  (-179330380795)
  ~ GasToken          balance[NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq]
      [503172739] -> [373172739]  (-130000000)
  ~ GasToken          balance[NcpYQyfknkSrqW1ZW6ku4LRu9h5Tt3dqGv]
      [2902462667] -> [3032462667]  (+130000000)
```

Things to notice:

- `same as on chain` means the replay on the state after block H-1 produced the same VM state, the same gas to
  the datoshi and the same notifications as the real execution. Only then are the tree and the storage writes
  shown as the transaction's own.
- On chain a transaction runs with its system fee as the gas limit; a test invocation gets the node's limit (30 GAS
  on the COZ nodes). Contracts that read `GasLeft` can then take another path. When the plain replay differs,
  n3-trace replays again with the system fee as the limit and says so: `Replay on the state after block … with the
  system fee as gas limit: …, same as on chain`.
  Its gas is a difference of totals that nodes round up since the Huyao hardfork (mainnet block 15,990,000), so from
  there on it may be 1 datoshi off the chain's, and the line says so. The same holds for a replay behind the earlier
  transactions of the block.
- Storage keys are labelled: native prefixes by name (`balance[N…]`), text keys as text, `prefix + account`
  layouts as addresses.
- Struct values get a delta per field. `unchanged:` marks a write of the value that was already there, which
  costs storage gas for nothing.
- The fee line splits the network fee into the size part (`feePerByte` read at block H-1) and the
  verification part.

### `tx --at latest`: would it still work today?

The same swap, replayed on the current state (2026-12-24). Its deadline argument has passed, so it FAULTs, and the
tool says where:

```
$ n3-trace tx 0x4522…d6ea --at latest      # exit code 3
…
Replay on the latest state: FAULT, gas 0.00012522, DIFFERENT from the chain (state, gas, notifications)
  exception: at instruction 268 (ASSERT): ASSERT failed
  faulted in: FlamingoSwapRouter, function at 239 (0x41ee5907…26af) at instruction 268 (ASSERT)
  likely cause: a contract (or the entry script) ASSERTed on a false value: a check in the contract failed

Replay events (1)
  FlamingoSwapRouter.Fault(message='Exceeded the deadline', paras=null)

Call tree (1 contract call, depth 1)
  entry script
  └─ FlamingoSwapRouter.swapTokenInForTokenOut 0x41ee5907…26af

Storage writes (0), all discarded because the run FAULTed
  (none)
```

`--at HEIGHT` replays on any state within the node's history (NeoGo), for example to find the block where a call
started failing.

### `preview`: before you sign

The samples in this section and the next were run before the Huyao hardfork (mainnet block 15,990,000), which lowered
prices, so the same commands now show less gas. On 2026-12-24, at block 15,993,913, the GAS transfers below needed
0.00184429 GAS (the ASSERTed one 0.00184431), and the node asked a network fee of 0.00007371 GAS for the raw
transaction.

A call typed on the command line. Its arguments are checked against the ABI, and NEP-17 amounts are in whole
tokens (`1` is 1 GAS; give raw units in hex, `0x…`):

```
$ n3-trace preview --call gas transfer NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq NcpYQyfknkSrqW1ZW6ku4LRu9h5Tt3dqGv 0.5 null \
    --signer NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq
Preview on the state after block 14,832,692: would succeed
  gas needed 0.00216088

What the signers' balances do
  NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq  -0.5 GAS

…
```

This account no longer holds any GAS, so today the same command reports that nothing is transferred. Use an
address that holds enough.

An entry script that would FAULT (a transfer of 1,000,000 GAS, more than that account holds, with the result ASSERTed; the script is one `transfer` call followed by the `ASSERT` opcode `39`, so you can paste it as is):

```
$ n3-trace preview --script 0b0300407a10f35a00000c14b973613e8ffaf4ef64dadb0ab71c042064c93d680c1406454d58f0dace9a8d1b0595353b4fe6f3f0de4114c01f0c087472616e736665720c14cf76e28bd0062c4a478ee35561011319f3cfa4d241627d5b5239 \
    --signer NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq      # exit code 3
Preview on the state after block 15,417,729: would FAIL
  gas needed 0.00215926
  X the script FAULTs: at instruction 94 (ASSERT): ASSERT failed
  faulted in: entry script, after call #1 at instruction 94 (ASSERT)
  likely cause: the entry script asserts that transfer #1 returned true, and it returned false (for a NEP-17 transfer: balance too low, or the sender did not sign)

What the signers' balances do
  no token leaves or reaches a signer (fees aside)

…
```

Raw transaction bytes, signed or not, as a wallet would send them (hex or base64, `-` for stdin, `@file`). Here
the transaction had already been mined, so the network would refuse it:

```
$ n3-trace preview @tx.raw      # exit code 3
Preview on the state after block 14,832,691: would be REJECTED
  transaction 0x1e8700a6f80de6b59849617709d79f0ea21a3e173a8fec3e39f5ff7952b1f29d  size 252 B  valid until block 14,832,441
  gas needed 0.00215925   system fee set 0.00215925   network fee set 0.00037824 (node asks 0.00037824)
  X validUntilBlock 14832441 has passed (chain is at 14832691): nodes will reject it

What the signers' balances do
  NdJbpKzsxT3UtHDDQnfgMWemsvuh7Tj64J  -26.51670361 GAS

…
```

`preview` checks:

- that the script HALTs;
- that the system fee covers the gas;
- that `validUntilBlock` has not passed;
- the network fee against `calculatenetworkfee` (signed transactions);
- that the signer and witness counts match;
- the signer scopes.

### `preview --request`: what a dApp asks your wallet to sign

A Neo N3 dApp does not hand the wallet a transaction. Through WalletConnect it sends a request, a
[neon-dappkit](https://github.com/CityOfZion/neon-dappkit) `ContractInvocationMulti`: contract calls with typed
arguments, signers and scopes. The wallet builds the entry script from it with neon-js and asks you to approve.
`--request` takes that JSON (as is, or inside its WalletConnect envelope), builds the same script, and previews it.
`--signer` fills in the account the request leaves to the wallet.

A complete one to try. It asks for a transfer of 0.5 GAS; nothing is signed or sent:

```
cat > request.json <<'EOF'
{
  "invocations": [{
    "scriptHash": "0xd2a4cff31913016155e38e474a2c06d08be276cf",
    "operation": "transfer",
    "args": [
      {"type": "Hash160", "value": "NhWXj9JfCsF4X6v5ahzHrRH8PQHnrfB8FT"},
      {"type": "Hash160", "value": "NcpYQyfknkSrqW1ZW6ku4LRu9h5Tt3dqGv"},
      {"type": "Integer", "value": "50000000"},
      {"type": "Any", "value": null}
    ],
    "abortOnFail": true
  }],
  "signers": [{"scopes": "CalledByEntry"}]
}
EOF
n3-trace preview --request @request.json --signer NhWXj9JfCsF4X6v5ahzHrRH8PQHnrfB8FT
```

It answers "would succeed", shows -0.5 GAS for the signer, and names the contract its `CalledByEntry` scope covers.

The script is built as neon-js builds it, quirks included, and the quirks are named: a Boolean given as the text
`"false"` is signed as `true` (`!!value`), an Integer `"1.9"` as `1` (the fraction is dropped), a JSON number is
rounded, and a ByteArray `"0xab"` is read as base64, not hex. `scripts/request_roundtrip.py` checks the encoder on
real transactions: it writes each recent mainnet entry script that a dApp request can express as that request,
builds it again, and compares the bytes. On the 300 transactions of mainnet blocks 15,720,701-15,734,096
(2026-12-15): 289 identical, 9 not plain calls, and 2 different: both GAS transfers whose signer pushes the amount
as a 32-byte `PUSHINT256` (119.89 and 124.1235 GAS), where neon-js uses the smallest size.

A Flamingo swap request, rebuilt from mainnet transaction 0x4829507c…465d and previewed a day later
(`scripts/request_roundtrip.py --export TXID` writes it):

```
$ n3-trace preview --request @swap-request.json      # exit code 3
Preview on the state after block 15,733,758: would FAIL
  built from a dApp request: 1 invocation, encoded as neon-js does (145 B script)
  gas needed 0.00097292
  X the script FAULTs: at instruction 268 (ASSERT): ASSERT failed
  faulted in: FlamingoSwapRouter, function at 239 (0x41ee5907…26af) at instruction 268 (ASSERT)
  …
Signers (1)
  1. NNhcouqdeKPiuE4SWiuAPau33cdaRQ24yf  CustomContracts
        CustomContracts: FlamingoSwapRouter (0x41ee590749816ef96a2adde02c375b8f64cb26af), GasToken (0xd2a4cff31913016155e38e474a2c06d08be276cf), FreeTheBird (0xf85f93d672cbf79f7749fb50a2d46a48421d7e71), FlamingoSwapPair (0x683dc96420041cb70adbda64eff4fa8f3e6173b9)
…
Events (1)
  FlamingoSwapRouter.Fault(message='Exceeded the deadline', paras=null)
```

A transfer whose result the request does not check (no `abortOnFail`) HALTs even when it moves nothing, and the
fees are still paid. The preview says so (mainnet transaction 0x31dc636e…09e5 as a request, after its sender's GAS
had left):

```
$ curl -sO https://raw.githubusercontent.com/apeirs/n3-trace/master/tests/fixtures/request-gas-transfer.json
$ n3-trace preview --request @request-gas-transfer.json
Preview on the state after block 15,733,770: would succeed
  built from a dApp request: 1 invocation, encoded as neon-js does (94 B script)
  gas needed 0.00215925
  ! call #1 GasToken.transfer returns false: nothing is transferred, yet the transaction succeeds and its fees are paid (balance too low, or the sender did not sign)

What the signers' balances do
  no token leaves or reaches a signer (fees aside)
```

A `systemFeeOverride` below the gas the script needs is an error (the transaction would FAULT on chain with its
fees paid); `extraSystemFee` and the network-fee fields are shown.

### Signer scopes, gas surprises

```
$ n3-trace tx 0x27b9ce06871a0a150824f5a9ed17895f1f7a4dcc5358ab63dffa81c7e07257ea
Transaction 0x27b9ce06871a0a150824f5a9ed17895f1f7a4dcc5358ab63dffa81c7e07257ea
  HALT  block 14,825,476 (tx 1 of 1)  2026-11-12 05:00:18Z
  sender NUWq8bh6HcctnSW4ag8JJKE7438AcstUMT   size 294 B   valid until block 14,831,233
  fees 0.21 GAS = system 0.2 (used 0.18836817) + network 0.01 (size 294 B x 20 = 0.0000588, verification 0.0099412)

Signers (1)
  1. NUWq8bh6HcctnSW4ag8JJKE7438AcstUMT  Global  single signature
     !! Global scope: every contract this transaction reaches, directly or through other contracts, can act with this signature (move its tokens, change its votes). Wallets should never need it.
```

A replay starts from the state after the previous block, so it misses what earlier transactions of the same
block changed. Here one of them had already sent NEO to the same recipient, which paid out its GAS bonus on chain;
replayed alone, this transfer pays the bonus again (one more `GasToken.Transfer`). When the plain replay differs and
there are earlier transactions, n3-trace replays them first in the same invocation, checks that they reproduce
their own on-chain events, and keeps only this transaction's part:

```
$ n3-trace tx 0xa20c19c6a1df6a04a882b7a27016ffe3892a2327603cbb6ab06f09688a6053cf
…
Replay on the state after block 15,409,163 plus 1 earlier transaction of block 15,409,164: HALT, gas 0.00215925, same as on chain

Call tree (1 contract call, depth 1)
  entry script
  └─ NeoToken.transfer 0xef4073a0…63f5

Storage writes (4)
  ~ GasToken  totalSupply
      0x7f6684ca2ee620 (int 9260287895299711) -> 0x875c86ca2ee620 (int 9260287895428231)  (+128520)
  ~ GasToken  balance[NarkT1LVnkoW1smkjWsq9BHRyWmGfAWB6W]
      [874155] -> [1002675]  (+128520)
  - NeoToken  account (balance, height, vote, lastGasPerVote)[NarkT1LVnkoW1smkjWsq9…
      was [10800, 15409045, null, 0]
  ~ NeoToken  account (balance, height, vote, lastGasPerVote)[NdJbpKzsxT3UtHDDQnfgM…
      [629949, 15409164, null, 0] -> [640749, 15409164, null, 0]  ([0] +10800)
```

A replay that does not match the chain is never passed off as the transaction's own trace: the replay line says
DIFFERENT, and a warning names the likely cause.

A system fee far above the gas used gets a warning, because N3 burns the unused part:

```
  ! system fee 0.055 GAS was 25x the gas used (0.00215925 GAS); the unused 0.05284075 GAS was burned, N3 does not refund it
```

### A FAULT: where it happened and why

For a FAULTed transaction `tx` names the contract, the function and the instruction that faulted, from the
replay's call stack and the contracts' NEF scripts. Here a NEX transfer (block 15,206,549) was refused by the
receiving contract: its `onNEP17Payment` called a private function at offset 1406, which logs and ABORTs:

```
$ n3-trace tx 0x178ac52e21b015588b9b34104d1a1be37670169d77c1467e75fea9cbb7421e6c
...
Result: FAULT, gas 0.0042034
  exception: at instruction 1430 (ABORT): ABORT
  faulted in: NEX Swap to Polygon contract.onNEP17Payment > function at 1406 (0x3b4e98dc…5b44) at instruction 1430 (ABORT)
  likely cause: a contract called ABORT: it rejected the call on purpose
```

When the contract's manifest confirms it, a `cause:` line names one of three causes:

- an event the manifest does not declare, or one emitted with the wrong number or type of parameters (these
  FAULT since the Basilisk hardfork, mainnet block 4,120,000);
- a `System.Contract.Call` that the caller's manifest permissions do not allow, with the callee, the method and
  what the permissions do allow;
- a NEP-17 `transfer` that throws (ASSERT, THROW, ABORT) where the standard says it should return false.

Every other FAULT keeps the raw exception, without a guess. Older nodes logged a contract's FAULT under the native
that called it (`at instruction 29 (SYSCALL): failed native call: at instruction 3849 (THROW): ...`); `tx` locates
the inner one, here a function of `TTMMarket.onNEP17Payment` under `GasToken.transfer`.

### `disasm` and `block`

```
$ n3-trace disasm 0x45221017442f49751845059878b0ac3f08ba36c918510c181eae50fed14dd6ea
; entry script of 0x45221017442f49751845059878b0ac3f08ba36c918510c181eae50fed14dd6ea, 145 bytes
0000  PUSHINT64    06fa32cfa1010000      ; 1794477586950
0009  PUSHDATA1                          ; 0xf85f93d672cbf79f7749fb50a2d46a48421d7e71 / NWG4d1PM1KhhWkZHyZK7bG3HpYz3Vp7XTX
0031  PUSHDATA1                          ; 0xd2a4cff31913016155e38e474a2c06d08be276cf / NepwUjd9GhqgNkrfXaxj9mmsFhFzGoFuWM
0053  PUSH2
0054  PACK
0055  PUSHINT64    fb2925eb28000000      ; 175743773179
0064  PUSHINT32    80a4bf07              ; 130000000
0069  PUSHDATA1                          ; 0x41def0f3e64f3b3595051b8d9acedaf0584d4506 / NLV8G6yrNsroQwmzTzrA9GSNJcv1BRiZtq
0091  PUSH5
0092  PACK
0093  PUSH15
0094  PUSHDATA1                          ; 'swapTokenInForTokenOut'
0118  PUSHDATA1                          ; 0x41ee590749816ef96a2adde02c375b8f64cb26af / Nbt5upFxprqL331KWwyq1yBAR7ThywPFUN
0140  SYSCALL      627d5b52              ; System.Contract.Call
; 1 contract call(s): 0x41ee590749816ef96a2adde02c375b8f64cb26af.swapTokenInForTokenOut
```

`disasm` also takes a raw script (offline), a contract hash or address (its NEF), or a native name such as
`GasToken`. `block 14831181` prints one line per transaction with its calls, state and gas.

### `faults`: which contracts FAULT, and why

`faults --blocks A-B` (or `--last N`) reads every block and execution log in the range and groups the FAULTed
transactions by contract, method and cause, with a count and an example for each group:

```
$ n3-trace faults --blocks 15114998-15414997
FAULTed transactions in blocks 15,114,998-15,414,997 (300,000 blocks, 2026-11-22 16:09:20Z to 2026-12-03 14:08:20Z)
  14,928 transactions, 20 FAULTed (0.1%)

By contract, method and cause (5 groups)
     13  FlamingoBroker, function at 873  [exception]
         ABORTMSG is executed. Reason: Invalid balance in contract [IncreaseUserBalance]
         e.g. 0xdbf02000713a0068d705a4de1d12211013bd3a9e48e20e04da1006aee9967174
      3  Kangaroo, function at 971  [exception]
         ABORTMSG is executed. Reason: GAS losed
         e.g. 0x7dbd38379a327547de0063299de954b00097167bcd007bab7242e09b2d3cf288
      2  FlamingoConvert.standardConvert  [exception]
         ABORTMSG is executed. Reason: Trade amount is less than minAmountOut
         e.g. 0x36c0d1eb44119fbb4faefc781d47bb83061281f951cf1ae84d8e482f5ad82d70
      1  NEX Swap to Polygon contract.onNEP17Payment > function at 1406  [exception]
         ABORT
         e.g. 0x178ac52e21b015588b9b34104d1a1be37670169d77c1467e75fea9cbb7421e6c
      1  NeoXBridge, function at 5806  [exception]
         ABORTMSG is executed. Reason: Token transfer failed
         e.g. 0xa3d68cf298858a695f4286eccd3ad07f055f967ae99936be2ac68fa4d8d99df3
```

That is the last 300,000 mainnet blocks (about 10 days) on 2026-12-03, read in 22 minutes from the public nodes.
All 20 FAULTs were contracts rejecting a call on purpose (ABORT/ABORTMSG). None of the three causes above occurred:
no undeclared or malformed event, no forbidden call, no NEP-17 transfer that throws. Those are covered by
hand-built contracts in the tests. A function that the ABI does not list is named by its offset, after the only ABI
method that calls it, if there is one.

### `transfers`: why does my node miss transfers another node has?

[neo-go#4558](https://github.com/nspcc-dev/neo-go/issues/4558) (open, 2026-12-11): a COZ testnet node's
`getnep17transfers` returned 3 sent and 0 received for an account where the NSPCC node returned 7 sent and 10 received,
and "it is unclear why". `getnep17transfers` is read from the node's own transfer index, not from the chain.
`n3-trace transfers` fetches the list from both nodes and, for every transfer only one lists, asks the other for the
block hash and the application log of that transaction:

```
$ n3-trace transfers NUrtCMCLLRADEm4yyxqjFP2Sg6BxcHDkAu --network testnet \
      --rpc https://testnet1.neo.coz.io:443 --against https://rpc.t5.n3.nspcc.ru:20331
NEP-17 transfers of NUrtCMCLLRADEm4yyxqjFP2Sg6BxcHDkAu
  node A (checked): 3 sent, 0 received
  node B (reference): 7 sent, 10 received
  ! node A runs with SaveInvocations: before NeoGo 0.125.0 such a node indexed no transfer made by a transaction, ordinary wallet transfers included, and an upgrade does not add them (nspcc-dev/neo-go#4558)

Listed by B, missing on A (13)
  block 21,773,746  received 10 DEMO from Ng1b49pzjgvHydm3fW7g4x7K2PQDkNL88C
      0x055a973d83a9109c53df4d331400073a3488db4e0c8ff29b72aca096cceef733  -> index gap
  ...
  block 21,545,496  received 100 GAS from NUkx2GwYFH3XA172UswBaeUxiHgZ8aDEK9
      0xc3d05f1cd829f6fa93761a25756d321fc8c45a08f7d6c3083d0e54bed15aaa1d  -> index gap
  node B lists 1 entry twice (same transaction, event and amount)

Verdicts
    13  index gap: the other node's application log holds the transfer and the block hash is the same: the chain and the execution agree, only this node's transfer index lacks it
```

Real run, testnet, 2026-12-12, 9.8 s, exit code 3: 13 of 14 distinct transfers missing on node A, all 13 with the same
block hash on both nodes and the same application log, so the node is on the same chain and executed the transactions;
only its transfer index is incomplete, which points at the index rather than at sync or state. The other verdicts are
`chains differ` (block hash differs), `no application log`, `log lacks the transfer`, `block not compared` (one node did not
serve the block) and `block-level transfer`.

The exit code is `0` when the lists match and neither node shows a sign of missing transfers, `3` when the lists differ,
and `2` when they match but a node shows such a sign, or on an error. Two nodes can lack the same transfers, so a match
alone proves little. The signs, each printed as a `!` line (`incomplete` in `--json`), are:

- `getversion` shows SaveInvocations. Before NeoGo 0.125.0 such a node left every transfer made by a transaction out of its
  index, ordinary wallet transfers included, and listed only block-level ones such as fee burns (the 3 entries of node A
  above are fee burns). 0.125.0 indexes new blocks correctly but does not add the missing ones, and nothing in the RPC
  says when a node was upgraded, so the line appears for any such node.
- the node does not answer `getversion`;
- an answer holds exactly 1,000 entries, the usual limit: older transfers are probably cut off.

A gap without such a sign cannot be seen when both nodes have it.

NeoGo and C# neo-cli number `transfernotifyindex` differently (0 and 1 for the
same Transfer), so entries that differ only in that index are paired. NeoGo also lists fee burns, which happen in
the block's `OnPersist` step; neo-cli 3.10's TokensTracker does not, and those get the verdict `block-level transfer`.
`--since MS` and `--until MS` narrow the window (default: everything the node serves); at most 60 transactions per side are
diagnosed. The command only reads: it compares two nodes' answers and does not say which of the two index
bugs or settings caused the gap.

### `neofs-epoch`: what a NeoFS epoch costs in GAS

On a NeoFS FS chain the Inner Ring sends `netmap.newEpoch` every epoch (about an hour on mainnet), and the
settlement sends `settleContainerPayment` transactions (343 per epoch on mainnet in December 2026).
`n3-trace neofs-epoch` reads every transaction of the epoch's blocks and replays `newEpoch` on the current state to split its cost by contract:

```
$ n3-trace neofs-epoch --epoch 45212 --last 2
NeoFS epochs 45211-45212 (netmap 0x7c5bdb23…1df1, current epoch 45213)
                                            newEpoch                                 settleContainerPayment
  epoch  blocks                     txs     GAS used       txs       GAS used     system fee    network fee
  45211  21,435,731-21,435,925      448     5.8544476      343    420.3185893   462.35044823    372.6425059
  45212  21,435,926-21,436,129      517     5.8544476      343    420.3185893   462.35044823    372.6425059

Transactions by entry-script call (2 epochs)
     686  NeoFS Balance.settleContainerPayment, 2 returned false
          GAS used 840.6371786 (min 0.4298287, medians per epoch 1.4687911/1.4687911, max 2.1213467); system fee 924.70089646; network fee 745.2850118
  ...
       2  NeoFS Netmap.newEpoch
          GAS used 11.7088952 (min 5.8544476, medians per epoch 5.8544476/5.8544476, max 5.8544476); system fee 12.87978472; network fee 2.1719826

newEpoch(45214) replayed on the state after block 21,436,146; on chain, epoch 45212 used 5.8544476: same
     5.8544476  100.0%  netmap.newEpoch, whole
     5.2842327   90.3%  NeoFS Balance.newEpoch, called on its own
     0.5702149    9.7%  the rest: netmap's own code and its native calls
  calls from netmap: NeoToken, StdLib x6, NeoFS Balance, LedgerContract
  balance walk: 114 accounts, 0.04635291 GAS per account on average; one more account adds 0.0450972 GAS (replay after minting to a new account)
```

Public FS nodes no longer serve blocks this old, so this exact command now ends with `Unknown block`. Run
`n3-trace neofs-epoch` for the last complete epoch.

Real run, NeoFS mainnet FS chain (default `--network fs-mainnet`, NeoGo 0.124.0), 2026-12-15, 7.5 s, before the Huyao
hardfork (FS block 21,475,000) lowered prices: on 2026-12-24 `newEpoch` used 1.07058228 GAS. Read it as:

- Epoch `e` runs from block `getEpochBlock(e) + 1`, which holds its `newEpoch` transaction, to `getEpochBlock(e + 1)`.
  The netmap contract comes from the chain's NNS (`netmap.neofs`), or `--netmap HASH`.
- Every transaction is grouped by the calls its entry script makes, with its GAS used (`gasconsumed` from the
  application log), system fee and network fee. Default: the last complete epoch; `--epoch N --last K` reads K
  epochs ending at N. A `+` after the block range marks the current epoch, read up to the latest block.
- The split: the public FS-chain nodes refuse historic invocations (`failed to create historic VM`), so `newEpoch(current + 1)` is replayed on the
  current state with the signers of the last `newEpoch` transaction, then each NeoFS contract it calls with a
  `newEpoch` method is called on its own, and the rest is netmap's own code and its native calls. Each call runs
  between two `System.Runtime.GasLeft` syscalls, so the entry script's own cost is left out; the whole call
  reproduces the on-chain GAS exactly when the state has not changed since (`same`).
- The balance walk: `newEpoch` of the balance contract reads every account (one `StdLib` call each). The mean is
  its GAS divided by the accounts; the marginal cost is measured by replaying `newEpoch` once more after the same
  script first mints 1 unit to an account that has none. On mainnet that step, 0.0450972 GAS, equals the on-chain
  rise from epoch 45171 (5.8093504) to 45172 (5.8544476).

Exit code `0`, or `2` if an epoch is out of range or any block or log cannot be read (no partial result).
`--no-replay` skips the split; `--json` gives every group per epoch.

## How it works

| Step | RPC |
|---|---|
| transaction, its block, its execution log | `getrawtransaction`, `getblock`, `getapplicationlog` |
| replay on the state the tx started from | `invokescripthistoric(H-1, script, signers, diagnostics=true)` |
| call tree and storage writes | `diagnostics.invokedcontracts`, `diagnostics.storagechanges` of that replay |
| values before each write | `getstateroot(H-1)` + `getstate(root, contract, key)` |
| names, ABIs, token symbols and decimals | `getnativecontracts`, `getcontractstate`, `symbol`/`decimals` via `invokefunction` |
| fee split | `Policy.getFeePerByte` at H-1 (`invokefunctionhistoric`) |
| same gas limit as on chain, if the plain replay differs | the entry script behind `GasLeft PUSHINT64 SUB BurnGas`, which burns all but the system fee; the prefix's cost is measured with two probe scripts |
| earlier transactions of the block, if the replay still differs | their entry scripts, each followed by `CLEAR`, in front of this one in one `invokescripthistoric`, with their signers added; a second call runs them alone and must reproduce their on-chain events; this transaction's events, gas, calls and writes are what follows |
| preview | `invokescript(script, signers, diagnostics=true)`, `calculatenetworkfee`, `getstorage` |
| where a FAULT happened | the exception's `at instruction N (OP)`, matched against the scripts on the replay's call stack (the last branch of `invokedcontracts`); the deepest one with `OP` at `N` wins. The function is the ABI method or the compiler's private function (it starts at an `INITSLOT`) that holds `N`; a private one is named after the only ABI method that calls it, if there is one |
| why | the faulting contract's manifest: declared events, `permissions`, `supportedstandards` |
| `transfers` | `getversion` and `getnep17transfers` on both nodes; for each transfer only one lists, `getblock` on both and `getapplicationlog` on the node that lacks it |
| `faults` | `getblock` (verbose) and `getapplicationlog` in batches of 40, at most `--jobs` requests at a time |
| `neofs-epoch` | NNS `resolve` (`netmap.neofs`, `balance.neofs`), netmap `epoch` and `getEpochBlock`, then as `faults`; the split: `invokescript` with `GasLeft` before and after each call |

The entry script is decoded by a small symbolic NeoVM pass. It covers the `PUSH… PACK PUSH15 PUSHDATA SYSCALL
System.Contract.Call` pattern that wallets and SDKs emit, results passed between calls, and ASSERTs on results.
Anything it cannot follow exactly (loops, computed arguments) is marked `partly computed` rather than guessed.
Requests are batched, so a full trace takes 8–10 HTTP round trips, 2–4 seconds on the public mainnet nodes.

[TUTORIAL.md](TUTORIAL.md) does the same by hand with curl on one GAS transfer, step by step, if you want the
technique without the tool.

## Options

| | |
|---|---|
| `--network mainnet\|testnet` | the public COZ NeoGo nodes (default mainnet) |
| `--rpc URL` | your own node; repeat for failover. The `tx` replay needs a NeoGo node (`invokescripthistoric`) |
| `--at HEIGHT\|latest` | `tx`: replay on another state |
| `--signer ACCOUNT[:SCOPES]`, `--allow C` | `preview`: signers for `--script`/`--call` (default `CalledByEntry`); with `--request`, the wallet's accounts |
| `--request JSON` | `preview`: a neon-dappkit / WalletConnect `ContractInvocationMulti` (`-` = stdin, `@FILE`) |
| `--json` | everything above as JSON (values typed: hashes big-endian, amounts as integers) |
| `--no-storage` | skip storage writes |
| `--tree-lines N`, `--storage-rows N` | how much to print (0 = all) |
| `--against URL`, `--since MS`, `--until MS` | `transfers`: the reference node (`--rpc`/`--network` is the node in doubt), and the time window |
| `--blocks A-B`, `--last N`, `--jobs N` | `faults`: the block range, and how many requests run at once (default 3, at most one per endpoint) |
| `--epoch N`, `--last K`, `--netmap HASH`, `--no-replay` | `neofs-epoch`: the epochs (default the last complete one), the netmap contract (default from NNS), skip the split. `--network fs-mainnet\|fs-testnet` picks the public NeoFS FS-chain nodes (the default for this command) |

Exit codes: `0` HALT, `3` FAULT or would be rejected, `2` bad input or RPC error. `transfers` exits `0` when the two lists match, `3` when they differ, and `2` when they match but a node shows a sign of missing transfers. `faults` exits `0` when the
scan completed, whatever it found, and `2` if any block or log could not be read: it never prints a partial result. A CI step can run
`n3-trace preview` on the transaction a deploy script is about to send and stop on 3.

## Requirements and limitations

Every command reads public JSON-RPC; nothing is signed or sent. The replay of a past transaction uses NeoGo's
`invokescripthistoric` with diagnostics, which C# neo-cli nodes do not serve. Run on mainnet on 2026-12-12 against
NeoGo 0.124.0 (`mainnet1.neo.coz.io`, `rpc10.n3.nspcc.ru`) and neo-cli 3.10.2 (`seed1.neo.org:10332`, with the
TokensTracker and StateService plugins), same transactions and accounts on both:

| Command | RPC methods | NeoGo 0.124.0 | neo-cli 3.10.2 |
|---|---|---|---|
| `tx TXID` | `getrawtransaction`, `getblock`, `getapplicationlog`, `getnativecontracts`, `getcontractstate`, `invokefunction`; replay: `invokescripthistoric`, `invokefunctionhistoric`, `getstateroot`, `getstate` | full output, replay `same as on chain` | decoded calls, events, token movements, balance changes and fees; the replay line says `not available (this node has no invokescripthistoric, which only NeoGo serves; use a NeoGo node, or --at latest)` |
| `tx TXID --at latest` | `invokescript` with diagnostics instead of the historic call | works | works since 0.4.1 (0.4.0 crashed: neo-cli returns `invokedcontracts` as one object, NeoGo as a list). neo-cli's exception text has no instruction offset (`ASSERT is executed with false result.`), so the FAULT is placed by the last contract entered only |
| `preview` | `invokescript` with diagnostics, `calculatenetworkfee`, `getstorage` | works | works since 0.4.1 (0.4.0 crashed, same cause); same result as NeoGo on the tested GAS transfer |
| `faults` | `getblock`, `getapplicationlog`; to locate a FAULT, `invokescripthistoric` | works | the 200-block scan ran (no FAULT in the range); locating a FAULT was not tested and needs the historic replay |
| `transfers` | `getversion`, `getnep17transfers` (neo-cli: TokensTracker plugin), `getblock`, `getapplicationlog` | works | works; see the two index differences under `transfers` above |
| `block`, `disasm` | `getblock`, `getapplicationlog`, `getcontractstate` | works | works |

C# nodes after neo-node v3.11.3 serve diagnostics only when the operator sets RpcServer's `AllowDiagnostic`. Without it,
`preview` and `tx --at latest` (since 0.6.1) leave out the call tree and storage writes and say so, and `neofs-epoch`
does not work.

Recorded neo-cli answers (`tests/fixtures/neocli-*.json`, `transfers-neocli.json` against `transfers-neogo.json`)
keep these results under test.

## Limits

- The replay runs on the state after block H-1. If it differs from the chain and the transaction is not the
  first in its block, the earlier transactions of the block (up to 20; FAULTed ones changed nothing but fees and
  are skipped) are replayed in front of it in the same invocation. That result is used only when they reproduce
  their own on-chain events and this transaction then matches the chain in state, gas and events; the replay line
  says so. Otherwise the plain replay is shown as DIFFERENT, with a warning. In that combined run each account
  signs with the scope of the first transaction that lists it, and the block's fees, which the chain burns before
  any transaction runs, are not deducted; a script that depends on either can still differ.
- A test invocation runs the script inside a stand-in transaction the node builds. Contracts that key something
  by `GetScriptContainer().hash` (Nash Staking's `OnStake` id, for example) see the stand-in's hash. When every
  event difference is the real hash against one consistent other value, n3-trace puts the real hash back in the
  replay's events, stack and storage writes and says so on the replay line. Contracts that hash or branch on
  that value still diverge and are reported DIFFERENT.
- Values before a write come from the node's state roots. If the node cannot serve them, `before` is `?`.
- History reaches back as far as the node keeps state (about 2.1M blocks on the public mainnet nodes).
- Storage values are decoded without the contract's source: integers, structs and addresses come out readable,
  other layouts are shown as hex.
- Private functions are told apart by their `INITSLOT`. One without arguments or locals has none, so a FAULT in
  it is attributed to the function compiled just before it. Without a replay that
  reproduces the FAULT (state too old, or a replay that differs), only the entry script and the contracts it
  calls directly are checked, and the output says so. Source lines are out of scope: N3 contracts ship no debug
  info on chain.
- `preview` refuses `WitnessRules` and `CustomGroups` signers typed on the command line. Pass the raw
  transaction instead, which carries them.

## Development

```
PYTHONPATH=src:tests python -m unittest discover -s tests -t . -v              # offline, recorded mainnet fixtures
N3_LIVE=1 PYTHONPATH=src:tests python -m unittest tests.test_live -v           # live mainnet and testnet
```

The fixtures in `tests/fixtures/` are recorded RPC answers for thirteen mainnet transactions (a GAS transfer, a
swap, three order-book trades, a two-signer NEO transfer, an overpaid fee, a bridge withdrawal, a stake keyed by
its tx hash, a NEO transfer after another to the same account in its block, a NEX transfer whose receiver
ABORTs, a 2022 GAS payment that a market's `onNEP17Payment` THROWs on), a 100-block `faults` scan, five previews (one from a dApp request, `request-gas-transfer.json`) and a testnet `transfers` comparison (`transfers-a.json`, `transfers-b.json`: one tape per node). `neofs-epoch.json` and `neofs-settle.json` hold a trimmed NeoFS mainnet epoch with its `newEpoch` replays and four settlement transactions. `test_fault.py` also builds small contracts by hand for the
three FAULT causes, which recent mainnet blocks do not contain (see below).
The CLI can record new ones with the hidden `--record FILE` option and play them back with `--replay FILE`.

### Mainnet sweep

`scripts/sweep.py` takes the latest mainnet transactions (walking back from the tip, skipping empty blocks), runs
`n3-trace tx` on each through the public RPC, one transaction at a time with a pause in between, replays the
recorded answers offline as JSON, and counts crashes, timeouts and replays that differ from `getapplicationlog` in
state, gas or events:

```
python3 scripts/sweep.py --count 300 --out sweep.jsonl            # --txids FILE re-runs a fixed set
```

Result on the 300 transactions of mainnet blocks 15,406,166–15,410,739 (2026-12-03):

| | ok | mismatch | crash | timeout |
|---|---|---|---|---|
| 0.1.0 | 290 | 10 | 0 | 0 |
| 0.2.0 | 295 | 5 | 0 | 0 |
| 0.2.1 | 300 | 0 | 0 | 0 |

0.2.0 fixed the two causes behind five of the mismatches: four Flamingo order-book trades that read `GasLeft`
(replayed again with the system fee as gas limit) and a Nash Staking stake keyed by its tx hash (stand-in hash put
back). 0.2.1 fixed the other five: NEO transfers, each the 2nd or 3rd transaction in its block, whose account had
already received or sent NEO in an earlier transaction of that block. They are now replayed after those earlier
transactions (see Limits) and match the chain in state, gas and events.

## License

Apache-2.0
