# Changelog

## 0.6.5 (2026-12-25)

- `block`: a transaction whose application log or script the node did not give was shown with `gas 0` and `(0 events)`, exit 0.
  The command now stops, names the transaction and the node's reason, and **exits 2**.
- `tx`: without an application log it printed `?`, gave no reason and exited 3, the code for FAULT. It now says that the
  on-chain result, events and token movements are not shown, and why, and **exits 2**.
- `tx`, `preview`: a result item that the node sends as a text (`"error: ..."`, because it could not serialize the item)
  ended in a Python traceback. The text is now shown. C# nodes write such items to application logs since 3.11.6.

## 0.6.4 (2026-12-24)

Node answers with something missing are no longer read as complete:

- `transfers` (since 0.4.0): when both nodes lacked the same transfers, the result was `identical`, exit 0. NeoGo nodes with
  SaveInvocations lack them for every block processed before NeoGo 0.125.0: every transfer made by a transaction, ordinary
  wallet transfers included (neo-go#4558). An answer of exactly 1,000 entries is probably cut as well. The tool now
  asks both nodes for `getversion`, prints a `!` line for each such sign, and **exits 2 when the lists match but there is
  one**. Lists that differ still exit 3.
- `transfers` without `--since` asked C# neo-cli for the last 7 days only (that is what a start of 0 means there), so
  older transfers were reported as an `index gap` of that node, or two such nodes as `identical`. It now asks for all.
- `transfers`: when a block could not be read from both nodes, the verdict was still `index gap` ("the block hash is the
  same"). It is now `block not compared`.
- `faults`, `neofs-epoch`, `block`, `tx`: a block's transaction list is checked against its merkle root; a cut or absent list
  stops the command (exit 2). `faults` and `neofs-epoch` also stop on an application log without execution state or GAS,
  which counted as a FAULT or as 0 GAS. `neofs-epoch` no longer splits a cost for which the node sent no call tree.
- `tx`, `preview`: an answer without call tree or storage changes was shown as `0 contract calls` and `Storage writes (0)`.
  It now says they are not available. A token whose symbol or decimals the node did not give was left out of the token
  movements without a word; there is now a warning. `preview` stops when the answer has no GAS figure (it showed 0) and
  no longer says "no token leaves or reaches a signer" when the node sent no list of events.

## 0.6.3 (2026-12-24)

- `preview --request`: an `Integer` argument given as a bare JSON number beyond 2^53 was encoded exactly, while neon-js
  reads it as a JavaScript double and signs a rounded amount (`9007199254740993` is signed as `9007199254740992`).
  The preview now encodes what neon-js signs and says so. From 1e21 on neon-js refuses such a number, and so does the
  preview. Integers passed as strings were and are exact.

## 0.6.2 (2026-12-24)

- `tx` after the Huyao hardfork (testnet block 21,560,000, mainnet block 15,990,000): Huyao charges fractions of a
  datoshi and nodes round totals up, so gas measured as a difference of two totals comes out up to 1 datoshi off.
  Replays with the system fee as gas limit, or behind the earlier transactions of the block, were then reported as
  `DIFFERENT from the chain (gas)` although nothing differed. From Huyao on, these two kinds of replay accept that
  1 datoshi and the output says so (`gas_rounded` in JSON). The plain replay is still compared exactly.
- C# nodes on neo-cli 3.11.6 refuse JSON-RPC batches of more than 10 requests, so commands that send
  larger batches stop with "batch refused" there. The batch is now sent again in the size the node names. NeoGo nodes are not
  affected.

## 0.6.1 (2026-12-22)

- C# nodes after neo-node v3.11.3 refuse invocation diagnostics unless the operator sets RpcServer's
  `AllowDiagnostic` (neo-node#1172). `preview` stopped with "the node refused the test invocation" and
  `tx --at latest` lost its replay. Both now repeat the call without diagnostics: verdict, events, token movements
  and fees as before, and one line says that the call tree and storage writes are not available. In JSON the result
  has `no_diagnostics`. Tested on recorded answers, not on a released node; NeoGo nodes are not affected.
  `neofs-epoch` still needs diagnostics.
- `disasm` and FAULT locations name `System.Storage.FindWithStart` and `System.Storage.Local.FindWithStart`, the two
  syscalls the Huyao hardfork adds.

## 0.6.0 (2026-12-21)

- `preview --request JSON`: preview the request a dApp sends to a wallet, a neon-dappkit / WalletConnect
  `ContractInvocationMulti` (the WalletConnect envelope is unwrapped). The entry script is built as neon-js builds
  it, and its quirks are named (Boolean `"false"` signs as true, Integer fractions dropped or rounded, `0x` ByteArray
  read as base64). An empty Array argument is `PUSH0 PACK`, as neon-js emits it (`NEWARRAY0` only for an empty
  argument list). `--signer` fills accounts the request leaves to the wallet. A `systemFeeOverride` below the gas
  needed is an error. `scripts/request_roundtrip.py`: of the 300 transactions in mainnet blocks
  15,720,701-15,734,096, 289 rebuild byte-identical from their request form, 2 differ (their signer pads integers
  to 32 bytes; neon-js does not), 9 are not plain calls.
- `preview`: a kept `transfer` result of `false` gets a warning: the transaction HALTs, moves nothing and still
  pays its fees.

## 0.5.0 (2026-12-15)

- `neofs-epoch [--epoch N] [--last K]`: what a NeoFS FS-chain epoch costs in GAS. Per epoch, every transaction
  grouped by entry-script call (`netmap.newEpoch`, `settleContainerPayment`, ...) with GAS used, system fee and
  network fee; `newEpoch` replayed on the current state and split by contract call; the balance walk's cost per
  account, as a mean and as the marginal cost of one more account. On NeoFS mainnet epochs 45211-45212: 343
  settlement transactions per epoch, 420.3185893 GAS used, 462.35044823 system fee, 372.6425059 network fee;
  `newEpoch` 5.8544476 GAS, of which `balance.newEpoch` 5.2842327 (114 accounts, 0.0450972 per added account).
- `--network fs-mainnet|fs-testnet`: the public NeoFS FS-chain nodes (default for `neofs-epoch`).

## 0.4.1 (2026-12-12)

- C# neo-cli nodes: `preview` and `tx --at latest` no longer crash (neo-cli returns `invokedcontracts` as one object,
  NeoGo as a list); `tx` says the replay needs NeoGo's `invokescripthistoric` instead of printing the node's stack
  trace.
- `transfers` between NeoGo and neo-cli: entries that differ only in `transfernotifyindex` (0 vs 1 for the same
  Transfer) are paired, and fee burns that only NeoGo lists get the verdict `block-level transfer` instead of
  `index gap` (mainnet account NLV8G6…: 31 false `index gap` before, 11 `block-level transfer` now).
- README: Requirements and limitations, with a node table from real runs on NeoGo 0.124.0 and neo-cli 3.10.2.

## 0.4.0 (2026-12-12)

- `transfers ACCOUNT --against URL`: compare one account's `getnep17transfers` on two nodes and say, per transfer,
  whether the chain agrees and the application log holds it (`index gap`, `chains differ`, `no application log`,
  `log lacks the transfer`). Answers [neo-go#4558](https://github.com/nspcc-dev/neo-go/issues/4558); on the account
  from that issue it finds 13 transfers missing on the COZ testnet node, all `index gap`. Exit 3 when the lists differ.

## 0.3.0

- FAULT location and cause in `tx`, and the `faults` command.

## 0.2.1

- Replay after the earlier transactions of the block when the plain replay differs.

## 0.2.0

- Replay with the transaction's own gas limit and hash when the plain replay differs.

## 0.1.0

- `tx`, `preview`, `block`, `disasm`.
