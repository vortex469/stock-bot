"""P1 — descriptive only (contract §0 P1, amended 2026-12-20: intelligence
text only). Banned-phrase scan over every intelligence payload string; the
#/intel view source and the `portfolio intel` CLI text are added to this
file with phases 3 and 4."""
import re

import pytest

from fixtures import portfolio_v08 as F
from stocklens import portfolio_intel as PI

BANNED = ("buy", "sell", "trim", "add to", "rebalance", "reduce", "increase your",
          "should", "recommend", "overweight", "underweight", "target weight")
_BANNED_RE = re.compile(r"\b(" + "|".join(re.escape(p) for p in BANNED) + r")\b", re.I)


def banned_hits(text: str) -> list:
    return [m.group(0) for m in _BANNED_RE.finditer(text or "")]


def strings(obj, path="$"):
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from strings(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            yield from strings(v, f"{path}[{i}]")


def _scenarios(db):
    yield "full", F.hand_snapshot(db)
    yield "missing quote", F.hand_snapshot(db, fetch=F.FixtureFetch(missing_quotes={"FXB"}))
    s = F.hand_snapshot(db)
    s["config"] = {"hhi": 2}
    yield "bad config", s
    s = F.hand_snapshot(db)
    s["holdings"][3]["package"]["dividends"] = None
    s["holdings"][2]["package"]["dividends"]["frequency"] = "irregular"
    yield "income gaps", s
    s = F.hand_snapshot(db)
    s["holdings"] = [h for h in s["holdings"] if h["symbol"] == "FXB"]
    yield "short risk window", s
    s = F.hand_snapshot(db)
    s["holdings"] = []
    yield "empty", s


def test_banned_regex_self_check():
    assert banned_hits("You should Buy more") == ["should", "Buy"]
    assert banned_hits("buyback sellers addto") == []          # word boundaries


def test_payload_strings_have_no_trade_language(tmp_path):
    db = F.build(tmp_path)
    hits = []
    for name, snap in _scenarios(db):
        for lb in ("1y", "3y"):
            out = PI.compose(snap, lookback=lb, start=None)
            hits += [(name, p, s) for p, s in strings(out) if banned_hits(s)]
        out = PI.compose(snap, start="2026-06-20")
        hits += [(name, p, s) for p, s in strings(out) if banned_hits(s)]
    assert hits == []


@pytest.mark.parametrize("text", [PI.LOWER_BOUND_NOTE, PI.ROC_UNKNOWN_NOTE, PI.RISK_METHOD,
                                  PI.opening_balance_limitation("2026-01-02")])
def test_constant_texts(text):
    assert banned_hits(text) == []


def test_cli_text_has_no_trade_language(tmp_path):
    from stocklens.portfolio_intel_text import render
    db = F.build(tmp_path)
    hits = []
    for name, snap in _scenarios(db):
        for lb in ("1y", "3y"):
            text = render(PI.compose(snap, lookback=lb, generated_at_utc="2026-06-30T21:00Z"))
            hits += [(name, h) for h in banned_hits(text)]
    assert hits == []


def test_cli_help_for_intel_commands_has_no_trade_language():
    from stocklens import cli
    sp = cli.build_parser()._subparsers._group_actions[0].choices["portfolio"]
    intel_help = " ".join(a.help or "" for a in sp._actions
                          if a.help and ("'intel" in a.help))
    assert intel_help and banned_hits(intel_help) == []
