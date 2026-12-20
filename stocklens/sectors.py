"""Canonical sector vocabulary (v0.8 contract §1).

Yahoo labels a company's sector one way (``profile.sector``: "Financial
Services", "Real Estate", ...) and a fund's sector weightings another
(``funds_data.sector_weightings`` keys: ``financial_services``,
``realestate``, ...). Portfolio look-through needs one set of labels, so
both map onto the 11 below. Anything else is ``UNCLASSIFIED`` and the
caller adds a note naming the unknown label.
"""
from __future__ import annotations

import re

CANONICAL = (
    "Basic Materials",
    "Communication Services",
    "Consumer Cyclical",
    "Consumer Defensive",
    "Energy",
    "Financial Services",
    "Healthcare",
    "Industrials",
    "Real Estate",
    "Technology",
    "Utilities",
)
UNCLASSIFIED = "Unclassified"

# normalized key (lowercase letters only) -> canonical label
_ALIASES = {
    "basicmaterials": "Basic Materials",
    "materials": "Basic Materials",
    "communicationservices": "Communication Services",
    "communication": "Communication Services",
    "telecommunications": "Communication Services",
    "consumercyclical": "Consumer Cyclical",
    "consumerdiscretionary": "Consumer Cyclical",
    "consumerdefensive": "Consumer Defensive",
    "consumerstaples": "Consumer Defensive",
    "energy": "Energy",
    "financialservices": "Financial Services",
    "financials": "Financial Services",
    "financial": "Financial Services",
    "healthcare": "Healthcare",
    "industrials": "Industrials",
    "realestate": "Real Estate",
    "technology": "Technology",
    "informationtechnology": "Technology",
    "utilities": "Utilities",
}


def _key(label) -> str:
    return re.sub(r"[^a-z]", "", str(label).lower())


def canonical(label) -> str | None:
    """Canonical sector for a company sector or fund weighting key, or
    ``None`` when the label is unknown (caller maps to UNCLASSIFIED + note)."""
    if label is None or not str(label).strip():
        return None
    return _ALIASES.get(_key(label))
