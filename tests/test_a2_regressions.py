"""A2 review regressions beyond the frozen reviewer scripts."""
import pytest

from stocklens.citations import validate


FIELDS = {
    'gain': dict(value=5, kind='pct', scale='percentage_points', as_of='2026-12-31'),
    'loss': dict(value=-5, kind='pct', scale='percentage_points'),
    'usd': dict(value=5, kind='money', unit='USD'),
}


def accepts(text):
    return not validate(text, FIELDS)['untraceable']


@pytest.mark.parametrize('dash', '–—‑－')
def test_minus(dash):
    assert accepts(f'Change: {dash}5% [f:loss]')
    assert not accepts(f'Change: {dash}5% [f:gain]')
    assert not accepts(f'Cost: ${dash}5 [f:usd]')
    assert accepts('Change—5% [f:gain]—was reported.')
