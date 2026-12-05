"""The tiered lookup of ADR 0005: hits grouped by library, in a set order.

:mod:`physrag.lookup.order` reads the order and needs only the base install. The search
itself, :mod:`physrag.lookup.engine`, reads a dense index and needs the ``dense`` extra.
"""
