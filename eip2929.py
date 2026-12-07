"""EIP-2929 gas-cost increases for state-access opcodes (Berlin hard fork).

Before Berlin, state accesses were cheap no matter how often a slot was
touched: ``SLOAD`` always cost 800 gas and ``BALANCE``/``EXTCODEHASH``/
``CALL`` always cost 700.  EIP-2929 made the *first* access to an account or
storage slot in a transaction expensive ("cold") and later accesses cheap
("warm"), which is what makes state-access gas reflect the real disk I/O
cost of a trie lookup.

Cold / warm access costs (EIP-2929):

    cold account access ......... 2,600 gas
    warm account access .........   100 gas
    cold storage access (SLOAD) . 2,100 gas
    warm storage access .........   100 gas

An EIP-2930 access list pre-warms addresses (2,400 gas each) and storage
keys (1,900 gas each) as part of the transaction's intrinsic gas, so the
opcodes themselves then pay only the warm price.

This module simulates the gas charged by the state-access opcodes
(``SLOAD``, ``SSTORE``, ``BALANCE``, ``EXTCODEHASH``, ``CALL``,
``SELFDESTRUCT``) inside one transaction, with a warm set that resets at
every ``begin_tx()``.  It is a teaching simulator, not an EVM: it models
gas accounting only.

>>> from eip2929 import GasMeter
>>> m = GasMeter()
>>> m.begin_tx()
0
>>> m.sload("0xA", 0)
2100
>>> m.sload("0xA", 0)   # same slot, now warm
100
>>> m.balance("0xB")    # first touch of account 0xB
2600
>>> m.balance("0xB")
100
>>> m.gas_used
4900
"""

__all__ = [
    "COLD_ACCOUNT_ACCESS_COST",
    "WARM_ACCOUNT_ACCESS_COST",
    "COLD_SLOAD_COST",
    "WARM_SLOAD_COST",
    "NEW_ACCOUNT_COST",
    "CALL_VALUE_TRANSFER_COST",
    "SELFDESTRUCT_COST",
    "SSTORE_SET_COST",
    "SSTORE_RESET_COST",
    "SSTORE_CLEAR_REFUND",
    "ACCESS_LIST_ADDRESS_COST",
    "ACCESS_LIST_SLOT_COST",
    "GasMeter",
]

# --- EIP-2929 constants ----------------------------------------------------
COLD_ACCOUNT_ACCESS_COST = 2600
WARM_ACCOUNT_ACCESS_COST = 100
COLD_SLOAD_COST = 2100
WARM_SLOAD_COST = 100
NEW_ACCOUNT_COST = 25000
CALL_VALUE_TRANSFER_COST = 9000
SELFDESTRUCT_COST = 5000

# EIP-2200 SSTORE write costs (charged on top of the access cost).
SSTORE_SET_COST = 20000    # 0 -> non-zero
SSTORE_RESET_COST = 5000   # non-zero -> different non-zero, or -> 0
SSTORE_CLEAR_REFUND = 15000  # non-zero -> 0

# EIP-2930 access-list intrinsic costs.
ACCESS_LIST_ADDRESS_COST = 2400
ACCESS_LIST_SLOT_COST = 1900

# EIP-3529: total refund is capped at 1/5 of the gas used.
MAX_REFUND_QUOTIENT = 5


class GasMeter:
    """Gas accounting for EIP-2929 state-access opcodes in one transaction.

    >>> m = GasMeter()
    >>> m.begin_tx()
    0
    >>> m.sload("0xA", 1)
    2100
    >>> m.sload("0xA", 2)   # different slot, same account: slot still cold
    2100
    >>> m.sstore("0xA", 1, 0, 42)  # slot already warm from the SLOAD
    20100
    >>> m.sstore("0xA", 1, 42, 0)  # clearing a slot: warm write + refund
    5100
    >>> m.refund
    15000
    >>> m.gas_used
    29400
    """

    def __init__(self):
        self.gas_used = 0
        self.refund = 0
        self._warm_accounts = set()
        self._warm_slots = set()

    # -- transaction lifecycle -------------------------------------------
    def begin_tx(self, access_list=()):
        """Start a new transaction: empty warm set, zero gas and refunds.

        ``access_list`` is an iterable of ``(address, [slot, ...])`` pairs
        (EIP-2930); each entry is pre-warmed for its intrinsic cost.

        >>> m = GasMeter()
        >>> m.begin_tx(access_list=[("0xA", [0, 1]), ("0xB", [])])
        8600
        >>> m.sload("0xA", 0)   # pre-warmed, so only the warm price
        100
        >>> m.balance("0xB")
        100
        """
        self.gas_used = 0
        self.refund = 0
        self._warm_accounts = set()
        self._warm_slots = set()
        intrinsic = 0
        for address, slots in access_list:
            intrinsic += ACCESS_LIST_ADDRESS_COST
            self._warm_accounts.add(address)
            for slot in slots:
                intrinsic += ACCESS_LIST_SLOT_COST
                self._warm_slots.add((address, slot))
        self.gas_used += intrinsic
        return intrinsic

    # -- access-cost primitives -------------------------------------------
    def _access_account(self, address):
        """Charge for touching an account; 2,600 cold, 100 warm."""
        if address in self._warm_accounts:
            cost = WARM_ACCOUNT_ACCESS_COST
        else:
            cost = COLD_ACCOUNT_ACCESS_COST
            self._warm_accounts.add(address)
        self.gas_used += cost
        return cost

    def _access_slot(self, address, slot):
        """Charge for touching a storage slot; 2,100 cold, 100 warm."""
        if (address, slot) in self._warm_slots:
            cost = WARM_SLOAD_COST
        else:
            cost = COLD_SLOAD_COST
            self._warm_slots.add((address, slot))
        self.gas_used += cost
        return cost

    # -- opcodes -----------------------------------------------------------
    def sload(self, address, slot):
        """SLOAD: 2,100 gas the first time a slot is read, 100 after.

        >>> m = GasMeter(); m.begin_tx()
        0
        >>> [m.sload("0xA", i) for i in range(3)]
        [2100, 2100, 2100]
        >>> m.sload("0xA", 0)
        100
        """
        return self._access_slot(address, slot)

    def sstore(self, address, slot, old_value, new_value):
        """SSTORE: access cost + write cost (EIP-2200 on top of EIP-2929).

        * ``new == old``: only the access cost (a no-op write).
        * ``0 -> non-zero``: +20,000 gas.
        * ``non-zero -> 0``: +5,000 gas and a 15,000 gas refund.
        * ``non-zero -> other non-zero``: +5,000 gas.

        >>> m = GasMeter(); m.begin_tx()
        0
        >>> m.sstore("0xA", 0, 0, 7)    # cold set: 2,100 + 20,000
        22100
        >>> m.sstore("0xA", 0, 7, 7)    # no-op write on a warm slot
        100
        >>> m.sstore("0xA", 1, 0, 9)    # cold set of a fresh slot
        22100
        >>> m.refund
        0
        """
        access = self._access_slot(address, slot)
        if new_value == old_value:
            return access
        if old_value == 0:
            write = SSTORE_SET_COST
        else:
            write = SSTORE_RESET_COST
            if new_value == 0:
                self.refund += SSTORE_CLEAR_REFUND
        self.gas_used += write
        return access + write

    def balance(self, address):
        """BALANCE: 2,600 gas cold, 100 gas warm (was 700 pre-Berlin).

        >>> m = GasMeter(); m.begin_tx()
        0
        >>> m.balance("0xC")
        2600
        >>> m.balance("0xC")
        100
        """
        return self._access_account(address)

    def extcodehash(self, address):
        """EXTCODEHASH: same access pricing as BALANCE.

        >>> m = GasMeter(); m.begin_tx()
        0
        >>> m.extcodehash("0xD")
        2600
        """
        return self._access_account(address)

    def call(self, callee, value=0, callee_exists=True):
        """CALL: access cost + 9,000 if value is sent + 25,000 for a new
        account (a transfer to a non-existent account creates it).

        >>> m = GasMeter(); m.begin_tx()
        0
        >>> m.call("0xE")                       # cold call, no value
        2600
        >>> m.call("0xE", value=1)              # warm call with value
        9100
        >>> m.call("0xF", value=1, callee_exists=False)  # cold + value + new
        36600
        """
        cost = self._access_account(callee)  # already added to gas_used
        extra = 0
        if value:
            extra += CALL_VALUE_TRANSFER_COST
            if not callee_exists:
                extra += NEW_ACCOUNT_COST
        self.gas_used += extra
        return cost + extra

    def selfdestruct(self, beneficiary, beneficiary_exists=True, balance=0):
        """SELFDESTRUCT: 5,000 gas + the beneficiary's access cost if it
        is cold + 25,000 if it creates a new account with a balance.

        >>> m = GasMeter(); m.begin_tx()
        0
        >>> m.selfdestruct("0xB", beneficiary_exists=True, balance=100)
        7600
        >>> m.selfdestruct("0xC", beneficiary_exists=False, balance=5)
        32600
        """
        cost = SELFDESTRUCT_COST
        cost += self._access_account(beneficiary)
        if balance and not beneficiary_exists:
            cost += NEW_ACCOUNT_COST
        self.gas_used += SELFDESTRUCT_COST
        self.gas_used += NEW_ACCOUNT_COST if (balance and not beneficiary_exists) else 0
        return cost

    # -- settlement ---------------------------------------------------------
    def net_gas(self):
        """Gas actually paid: used minus refund, refund capped at 1/5 of
        gas used (EIP-3529).

        >>> m = GasMeter(); m.begin_tx()
        0
        >>> m.sstore("0xA", 0, 1, 0)   # cold clear: 2,100 + 5,000, refund 15,000
        7100
        >>> m.refund
        15000
        >>> m.net_gas()   # refund capped at 7,100 // 5 = 1,420
        5680
        """
        return self.gas_used - min(self.refund, self.gas_used // MAX_REFUND_QUOTIENT)

    def is_warm(self, address, slot=None):
        """True if ``address`` (or ``(address, slot)``) is already warm.

        >>> m = GasMeter(); m.begin_tx()
        0
        >>> m.is_warm("0xA")
        False
        >>> m.balance("0xA")
        2600
        >>> m.is_warm("0xA")
        True
        >>> m.is_warm("0xA", 3)
        False
        """
        if slot is None:
            return address in self._warm_accounts
        return (address, slot) in self._warm_slots


def berlin_vs_pre_berlin(n_cold_sloads):
    """Compare SLOAD gas for ``n_cold_sloads`` distinct slots, Berlin vs
    pre-Berlin (where every SLOAD cost a flat 800 gas).

    Reading many cold slots got *more* expensive in Berlin; the win comes
    from re-reading warm slots at 100 gas instead of 800.

    >>> berlin_vs_pre_berlin(10)
    (21000, 8000)
    >>> berlin_vs_pre_berlin(1)
    (2100, 800)
    """
    return COLD_SLOAD_COST * n_cold_sloads, 800 * n_cold_sloads


def demo():
    """Run a small Berlin-era transaction and print the gas breakdown."""
    m = GasMeter()
    print("=== cold SLOAD storm: 5 distinct slots ===")
    m.begin_tx()
    for i in range(5):
        print(f"SLOAD slot {i}: {m.sload('0xA', i)} gas")
    print(f"total: {m.gas_used} gas (pre-Berlin would be {5 * 800})")
    print()
    print("=== same slots again: all warm ===")
    for i in range(5):
        print(f"SLOAD slot {i}: {m.sload('0xA', i)} gas")
    print(f"total: {m.gas_used} gas")
    print()
    print("=== access list pre-warms the same 5 slots ===")
    m2 = GasMeter()
    intrinsic = m2.begin_tx(access_list=[("0xA", list(range(5)))])
    print(f"access-list intrinsic gas: {intrinsic}")
    for i in range(5):
        m2.sload("0xA", i)
    print(f"total with access list: {m2.gas_used} gas")
    print()
    print("=== SSTORE set then clear ===")
    m3 = GasMeter()
    m3.begin_tx()
    print(f"SSTORE 0 -> 42 (cold): {m3.sstore('0xA', 0, 0, 42)} gas")
    print(f"SSTORE 42 -> 0 (warm): {m3.sstore('0xA', 0, 42, 0)} gas")
    print(f"refund earned: {m3.refund}, net gas: {m3.net_gas()}")


if __name__ == "__main__":
    import sys

    if "--test" in sys.argv:
        import doctest

        result = doctest.testmod(verbose=False)
        print(f"{result.attempted} doctests, {result.failed} failed")
        sys.exit(1 if result.failed else 0)
    demo()
