# eip2929-state-access-sim

EIP-2929 gas-cost increases for state-access opcodes (Berlin hard fork) — a
small simulator in pure Python, no dependencies.

## What EIP-2929 changed

Before Berlin, state accesses were cheap no matter how often a slot was
touched: `SLOAD` always cost 800 gas, `BALANCE` / `EXTCODEHASH` / `CALL`
always cost 700. EIP-2929 made the **first** access to an account or storage
slot inside a transaction expensive ("cold") and later accesses cheap
("warm"), so gas finally reflects the real disk I/O cost of a trie lookup.

| Access | Cold | Warm |
| ------ | ---- | ---- |
| Account (`BALANCE`, `EXTCODEHASH`, `CALL`, ...) | 2,600 | 100 |
| Storage slot (`SLOAD`) | 2,100 | 100 |

`SSTORE` adds EIP-2200 write costs on top of the access cost: 20,000 gas
to set a zero slot, 5,000 gas to rewrite or clear one (clearing earns a
15,000 gas refund, capped at 1/5 of gas used per EIP-3529). `CALL` adds
9,000 gas for a value transfer and 25,000 gas when it creates a new
account. An EIP-2930 access list pre-warms addresses (2,400 gas) and slots
(1,900 gas) as intrinsic gas, so the opcodes then pay only warm prices.

## Usage

```python
from eip2929 import GasMeter

m = GasMeter()
m.begin_tx()
m.sload("0xA", 0)   # 2100 — first touch of the slot is cold
m.sload("0xA", 0)   # 100  — now warm
m.balance("0xB")    # 2600 — first touch of the account is cold
m.sstore("0xA", 0, 0, 42)  # 20100 — warm slot + 20,000 set cost
m.sstore("0xA", 0, 42, 0)  # 5100  — warm clear, 15,000 refund earned
print(m.gas_used, m.refund, m.net_gas())
```

Pre-warm with an access list:

```python
m.begin_tx(access_list=[("0xA", [0, 1]), ("0xB", [])])
```

## Run

```bash
python3 eip2929.py            # demo: cold SLOAD storm, warm re-reads,
                              # access-list savings, SSTORE set/clear
python3 eip2929.py --test     # 51 doctests
```

## Demo output (highlights)

- 5 cold `SLOAD`s: 10,500 gas (pre-Berlin: 4,000) — Berlin made first
  touches more expensive; the win is re-reading warm slots at 100 gas.
- The same 5 slots with an EIP-2930 access list: 12,400 gas total vs
  11,000 without one here — the list only pays off when the opcodes
  would otherwise touch the slots many times.
