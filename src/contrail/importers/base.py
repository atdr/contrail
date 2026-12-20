"""The Importer seam: anything that can produce flights from some source."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol, runtime_checkable

from contrail.models import FlightRecord, UnparsedEvent


@runtime_checkable
class Importer(Protocol):
    """Produces flights from one source.

    Adding a new source should mean: one new module implementing this protocol,
    one entry in the registry in ``importers/__init__.py``, and nothing else.
    """

    id: str  # stable string, used in FlightRecord.source and for CSV dedup

    # Optional, read with ``getattr(importer, "vouched", False)`` once ``fetch``
    # has been consumed: True when the source was really read, so that finding
    # nothing means there is nothing, rather than that the source is broken or
    # absent. A TripIt calendar that parsed vouches; a path matching no export
    # does not. A source that vouched may have its upcoming rows cancelled even
    # when it returned no records at all, within the cap ``cli`` sets.
    # Leaving it out keeps the old rule: only a source that returned something
    # may cancel.

    # Optional ``states_not_cancelled(flight) -> bool``, read through
    # ``cli._states_flew``: True when the record says outright that the flight was
    # not cancelled. ``FlightRecord.cancelled`` defaults to False, which a TripIt
    # or OpenFlights record carries without having said anything, and a blank
    # Flighty ``Canceled`` cell is the same, so only a source that can tell the
    # two apart provides it. Leaving it out keeps a record from speaking for a
    # departed row stored as cancelled (atdr/contrail#138).

    # Optional, read with ``getattr(importer, "ordinal_key", None)``: a compiled
    # pattern matching the ``source_id`` of a record keyed on its date and route
    # and numbered ``#2`` onwards for a repeat, with the unnumbered part in a
    # group named ``base``. Such a number is recomputed from the source on every
    # read, so reconciliation may move it onto the stored row with the same
    # departure (``cli._remap_ordinals``). Leave it out for a source whose ids
    # are its own.

    def fetch(self, config: dict) -> Iterable[FlightRecord | UnparsedEvent]:
        """Yield everything this source knows about.

        ``config`` is the importer's own entry from the ``sources:`` list, so
        each importer is free to define its own shape (a URL, OAuth creds, a
        file path) without the config schema having to anticipate it.
        """
        ...
