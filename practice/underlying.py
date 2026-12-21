"""Only completed Gamma event metadata. Not a live oracle or a settlement signal."""

import time
from datetime import datetime
from .market import EVENTS, get, require, number


def previous(asset, start):
    slug = f"{asset}-updown-5m-{start - 300}"
    raw = get(EVENTS + slug)
    end = datetime.fromisoformat(raw["endDate"].replace("Z", "+00:00"))
    require(
        raw["slug"] == slug
        and raw["closed"] is True
        and end.tzinfo is not None
        and end.timestamp() == start,
        "Referência anterior indisponível",
    )
    metadata = raw["eventMetadata"]
    opening = number(metadata["priceToBeat"])
    closing = number(metadata["finalPrice"])
    require(
        min(opening, closing) > 0 and time.time() >= start, "Preço subjacente inválido"
    )
    return dict(
        source="Gamma.eventMetadata",
        slug=slug,
        end=start,
        received=time.time(),
        opening=opening,
        closing=closing,
        change=closing / opening - 1,
    )


def live_reference(m):
    """Only trust explicit opening metadata tied to this exact contract."""
    raw = get(EVENTS + m.slug)
    require(
        raw["slug"] == m.slug
        and raw["closed"] is False
        and any(
            x.get("conditionId") == m.cid and x.get("slug") == m.slug
            for x in raw["markets"]
        ),
        "Referência de abertura divergente",
    )
    ref = number(raw["eventMetadata"]["priceToBeat"])
    require(ref > 0, "Referência de abertura inválida")
    return ref
