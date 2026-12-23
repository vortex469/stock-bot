"""Examples for A-2026-12-22-12, the last A2 amendment: seven rules, the added number words, the ambiguous words.

REJECT: must be rejected. ACCEPT: must pass and render unchanged around the figures. All are scored.
New gaps do not come here: they go to docs/reviews/v0.6-gate8-log.md (contract §3.2 point 10)."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from placeholder import citations, ex, ready  # also puts a9/ on the path
from common import F

REJECT = {
    'rule 1: one per cent': ['Sales had a one-per-cent rise.', 'Growth was one per\ncent.', 'Growth was one-per cent.', 'Growth was one\npercent.', 'A one-basis-point move.'],
    'rule 2: word inside a fraction': [
        'It made a well-earned third of sales.', 'It made a “full” third of sales.', 'It made a "full" third of sales.', 'It made a (full) third of sales.',
        'Sales rose a better-than-expected fifth.', 'One “full” quarter of sales.'],
    'rule 3: accents': [
        'It has fíve plants.', 'It has twö plants.', 'Sales are twíce debt.', 'It has fıve plants.', 'It has \u0192ive plants.', 'Sales døubled.', 'Growth was one pércent.',
        'Income was <N> bìllion.', 'Income was <N> dóllars.', 'Income was mínus <N>', 'Revenue féll <G>.', 'A full thírd of sales.', 'Top 10 pércent.'],
    'rule 4: list markers': [
        '36. P/E is high.', '2. P/E is high.', 'It closed plants.\n500. That is a lot.', 'Staff\n\n500. Next', 'Costs:\n\n36. High', 'It closed plants!\n12) Next',
        '1. Growth\n\n3. P/E', '1. Growth\n\nStaff was\n2. Next', '1. Growth\n   1. Sales\n   3. Costs', '1. Growth.\n36. P/E'],
    'rule 5: marks before a sign or unit': [
        "Income was -'<N>'", 'Income was -"<N>"', 'Income was -~~<N>~~', 'Income was $~~<N>~~', 'Income was -/<N>', 'Income was -\\<N>', 'Income was $\\<N>', 'Income was EUR/<N>',
        'Income was <N> ~~bn~~', "Income was <N> 'bn'", 'Income was <N>/bn', 'Income was <N>\\bn', 'Growth was <G> ~~%~~', 'Growth was <G>\\%', 'Growth was <G>/%',
        "Income ('<N>')", 'Income ("<N>")', 'Income (~~<N>~~)', 'Income ([<N>])'],
    'rule 6: a unit or sign alone is not a bullet': [
        'Income <N>\n- bn', 'Income <N>\n- **bn**', 'Income <N>\n- bn.', 'Income <N>\n- minus', 'Income <N>\n- EUR', 'Income <N>\n- dollars\n- Growth <G>', 'Growth <G>\n- percent'],
    'rule 7: currency sign before a label': ['Sales were $10-K.', 'Sales were $8-K.', 'Sales were $Q4.', 'Sales were $FY2025.'],
    'rule 7: touching figures': ['<H><H> analysts', '**<H>**<H> analysts', '<H>**<H>** analysts', '<N><G>'],
    'added words': [
        'Growth was in the high teens.', 'Growth was in the mid-teens.', 'Growth was in the low teens.', 'Growth was in the high-teens.', 'It made another third of sales.',
        'Sales rose another fifth.', 'Another tenth of sales came from Asia.', 'It has a pair of plants.', 'A pair of plants closed.', 'It has nil debt.', 'Debt is nil.',
        'Growth was a percent.', 'Sales rose a per cent.', 'Sales rose by a percent in the third quarter.', 'It is larger by an order of magnitude.', 'It is orders of magnitude larger.'],
    # still units after a figure, and still claims when nothing about them is ambiguous
    'ambiguous words after a figure': [
        'Income was <N> real.', 'Income was <N> won.', 'Growth was <G> points.', 'It sold <SH> shares.', 'It has <H> k holds.', 'Income was <N> M.', 'Income was <N> B.',
        'Income was <N> T.', 'P/E is <PE> x.', 'Growth was <G> (points).'],
    'unambiguous words after one or a label': [
        'Debt is one times cash.', 'It cost one dollar.', 'Growth was one pct.', 'Growth was one percentage point.', 'top 10 million', 'top 10 percent', 'The S&P 500% rose.', 'top 10 bn'],
    'an attached letter is still a reject': ['Income was K<N>', 'Income was T<N>', 'P/E is x<PE>', 'P/E is <PE>x', 'Income was <N>B'],
}
ACCEPT = {
    'rules 1 and 2': ['One person left.', 'It was one per customer.', 'It was a “strong” third quarter.', 'It was a better-than-expected third quarter.', 'It had a (weak) fourth quarter.'],
    'rule 3: names and words': [
        'Nestlé, L’Oréal, Citroën, Škoda, Łódź, Ørsted and Hermès are named.', "Nestlé's P/E is <PE>.", 'Société Générale: <N>', 'Nestlé (<PE>) leads.', 'Türkiye and São Paulo grew <G>.',
        'Telefónica’s café résumé is naïve.'],
    'rule 4: list markers': [
        '1. Growth <G>\n2. P/E <PE>', '1. Growth <G>\n\n2. P/E <PE>\n\n3. Income <N>', '1. **Growth**\n\nIt was <G>.\n\n2. **Value**\n\nP/E is <PE>.', 'Key points:\n\n1. Growth <G>\n2. P/E <PE>',
        '## Risks\n\n1. Debt.\n2. Rates.\n\n## Strengths\n\n1. Cash.\n2. Brand.', '1. Growth\n   1. Sales <G>\n   2. Margin\n2. P/E <PE>', '1. Growth\n   - Sales <G>\n\n2. P/E <PE>', '1) Growth <G>\n2) P/E <PE>'],
    'rule 5: quotes and slashes': ["Apple's 'core' margin was <G>.", 'Growth was "<G>" and P/E <PE>.', "Growth was '<G>'.", 'Growth/margin: <G>/<G>', 'Growth ~~was~~ <G>.', 'Income of "<N>" is strong.', 'Income was <N>/year.'],
    'rule 6: bullets': [
        '- Income <N>\n- Shares sold <SH>', '- Income <N>\n- Points to watch: debt', '- Income <N>\n- Percent of sales: <G>', '- Income <N>\n- Dollar strength is a risk', '- Income <N>\n- **Growth:** <G>',
        '- Income <N>\n- Growth'],
    'rule 7: labels and figures': ['The 10-K shows <N>.', 'In Q4 income was <N>.', 'P/E <PE> <G>', '**<G>** **<PE>**', 'Margins ran <G>–<G>.', 'It cost cash: 10-K filed.'],
    'added words that mean something else': [
        'It was another quarter of growth.', 'Another quarter passed.', 'Sales rose for another quarter.', 'It needs a further quarter.', 'It waited a further quarter.', 'It was another strong quarter.',
        'It was another third quarter to remember.', 'Debt as a percent of equity fell.', 'Results on a percent basis were flat.', 'It is a percentage of sales.', 'Teens and parents buy it.', 'The pair trade well.', 'Vanilla flavours sell.',
        'The order of events matters.'],
    'ambiguous words after one or no one': [
        'One real concern is debt.', 'The one real risk is debt.', 'No one shares that view.', 'No one points to debt.', 'One won contract helped.', 'One B share carries fewer votes.', 'One T-bill matured.',
        'No one times the market.', 'No one won.'],
    'ambiguous words after a label': [
        'The 10-K points to risks.', 'Q3 points to growth.', 'FY2025 points to growth.', 'The S&P 500 shares this trait.', 'The top 10 shares fell.', 'The 8-K shares detail.'],
    'ambiguous words before a figure': [
        'AT&T: <N>', 'AT&T (<PE>) is cheap.', '**AT&T** <G>', '10-K: <N>', 'Per the 10-K (<PE>), it is dear.', 'It won <N> in contracts.', 'In real terms: <G>', 'Growth in real: <G>', 'It sold shares: <SH>', 'Key points: <G>'],
}

if __name__ == '__main__':
    ready()
    fields, bad = F['AAPL'], 0
    for group, texts in REJECT.items():
        for s in texts:
            if not citations.check(ex(s), fields)['rejected']:
                bad += 1; print('FALSE ACCEPT', group, ascii(s))
    for group, texts in ACCEPT.items():
        for s in texts:
            text = ex(s)
            rejected = citations.check(text, fields)['rejected']
            if rejected:
                bad += 1; print('FALSE REJECT', group, ascii(s), rejected)
            else:
                # Each figure must be the one rendered alone, and nothing else may change.
                want = re.sub(r'\{f:[^{}]+\}', lambda m: citations.render(m[0], fields), text)
                if citations.render(text, fields) != want or '{' in want:
                    bad += 1; print('TEXT CHANGED', group, ascii(s))
    print(f"{sum(map(len, REJECT.values()))} wrong, {sum(map(len, ACCEPT.values()))} correct; {bad} mismatches")
    sys.exit(bool(bad))
