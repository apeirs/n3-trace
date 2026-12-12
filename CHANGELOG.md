# Changelog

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
