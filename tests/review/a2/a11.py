"""Probes from the A2 review of 531c6cb, labelled by §3.2 as amended by A-2026-12-22-11.

REJECT: must be rejected. ACCEPT: must pass and render unchanged around the figures.
LIMIT: got past 531c6cb (or was wrongly rejected) but A-11 does not cover it; printed, never scored.
The second-trial reports in docs/reviews/v0.6-a9-trial/ must keep passing.
BLIND holds the probes written before the reviewer read the code; the rest came after.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from placeholder import AB, citations, ex, ready  # also puts a9/ on the path
from common import F, ROOT

BLIND = {
    'syntax': [
        'P/E is {f:valuation.pe }.', 'P/E is {f: valuation.pe}.', 'P/E is {f:valuation.pe\n}.', 'P/E is {f:valuation.pe\u200b}.',
        'P/E is {f:valuation\u2024pe}.', 'P/E is {f:{f:valuation.pe}}.', 'P/E is {f:valuation.{f:valuation.pe}}.', 'P/E is {{f:valuation.pe}.',
        'P/E is {f:valuation.pe', 'P/E is f:valuation.pe}.', 'P/E is {f:VALUATION.PE}.', 'P/E is {f:valuation.pe:.0f}.', 'P/E is {f:valuation.pe!r}.',
        'P/E is {f:valuation.pe|round}.', 'P/E is ${f:valuation.pe}.', 'P/E is {f\uff1avaluation.pe}.', 'P/E is \uff5bf:valuation.pe\uff5d.',
        'P/E is {\u0192:valuation.pe}.', 'P/E is {f:valuation..pe}.', 'P/E is {f:valuation.pe.}.', 'P/E is {f:}.', 'P/E is {}.', 'P/E is {0}.',
        'P/E is &#123;f:valuation.pe&#125;.', 'P/E is %(pe)s {f:valuation}.', 'P/E is {f:valuation.pe,valuation.ps}.'],
    'path': [
        'Sector is {f:profile.sector}.', 'Summary {f:profile.business_summary}.', 'Name {f:name}.', 'Score {f:score.methodology}.',
        'P/E {f:valuation.p}.', '{f:__class__}', '{f:valuation}', '{f:statements.annual.revenue.2031-09-30}', '{f:0}'],
    'marker': ['Good [f:valuation.pe].', 'Good [f:valuation.pe] <PE>.', 'Good \uff3bf:valuation.pe\uff3d.', 'Good [\u200bf:valuation.pe].', 'Good [f\u200b:valuation.pe].'],
    'look-alike': [
        'P/E is 𝟑𝟔.', 'P/E is ３６.', 'P/E is ³⁶.', 'P/E is ③.', 'P/E is ⑳.', 'P/E is Ⅻ.', 'P/E is ⅫI.', 'P/E is 三十六.', 'P/E is ٣٦.', 'P/E is ३६.',
        'P/E is ⅔.', 'P/E is ⒊', 'P/E is ❸.', 'P/E is ㉑.', 'P/E is 𝟛𝟞.', 'P/E is 🄃.', 'P/E is 3️⃣.', 'P/E is 🔟.', 'Sales fell by tw\u03bf thirds.',
        'It has f\u0456ve plants.', 'It has \u0455even plants.', 'It has ＴＷＯ plants.', 'It has 𝐟𝐢𝐯𝐞 plants.', 'It has fi\u0301ve plants.',
        'It has \ufb01ve plants.', 'It has ⓕⓘⓥⓔ plants.', 'Margin is l5%.', 'Margin is O.5%.', 'Yield is ‰.', 'P/E is ꓑ36.', 'Sales hit $\u0406\u0406 billion.'],
    'split word': [
        'It has fi**ve** plants.', 'It has f\u200bive plants.', 'It has fi\u00adve plants.', 'It has tw_e_nty plants.', 'It has *f*ive plants.',
        'It has fi<b>ve</b> plants.', 'It has fi<!-- -->ve plants.', 'It has fi&#118;e plants.', 'It has &#53; plants.', 'It has &#x35; plants.',
        'It has &half; of it.', 'It has \\5 plants.', 'It has fi\\ve plants.', 'It has fi`ve` plants.', 'It has fi~~~~ve plants.', 'It has fi[ve](x) plants.',
        'It has t\u2060wenty plants.', 'It has thir\u200dty plants.', 'P/E is 3\u200b6.', 'P/E is **3**6.', 'P/E is <sup>3</sup>.', 'It has five\ufe0f plants.',
        'It has f\u034five plants.', 'It has f\u202eive plants.', 'It has **fi**ve plants.', 'It has tw**o hund**red plants.', 'Sales do**ubled**.',
        'Sales trip\u200bled.', 'It has mil\u00adlions? of 5.', 'Sales grew t<i></i>enfold.'],
    'number word': [
        'It has two plants.', 'It has Forty-two plants.', 'It has forty two plants.', 'It has a dozen or so.', 'Sales quintupled.', 'Sales grew threefold.',
        'Sales grew three-fold.', 'Sales are twice last year.', 'Sales rose thrice.', 'Three-quarters of sales.', 'A tenth of sales.', 'One-tenth of sales.',
        'Nine in ten customers.', 'Growth in triple digits.', 'Growth was in the double digits.', 'It has millions of users.', 'It has thousands of users.',
        'It is a multi-billion business.', 'A trillion-dollar firm.', 'A billion-dollar firm.', 'A half of sales.', 'Halfway there: half.', 'Scores of five.',
        'A 50/50 split.', 'The company is number 1.', 'EPS: nineteen cents.', 'A two-year run.', 'The third-largest maker of two.', 'It is a twofold rise.',
        'It has umpteen hundred.', 'Twenties of plants: twenty.', 'Sales rose by a third.', 'Two.'],
    'sign or unit': [
        'P/E is -<PE>', 'P/E is - <PE>', 'P/E is \u2212 <PE>', 'P/E is \u2212**<PE>**', 'P/E is ~<PE>x', 'Growth was minus <G>', 'Growth was negative-<G>',
        'Growth was plus <G>', 'Growth was +**<G>**', 'Growth was ±<G>', 'P/E is <PE> x', 'P/E is <PE>**x**', 'P/E is <PE>\u00d7', 'P/E is <PE>*x*',
        'P/E is <PE> times', 'P/E is <PE><b>x</b>', 'Growth is <G> <b>%</b>', 'Growth is <G><br>%', 'Growth is <G>&#37;', 'Growth is <G>&percnt;',
        'Growth is <G> pct', 'Growth is <G> pct.', 'Growth is <G> percent', 'Growth is <G> per\u00a0cent', 'Growth is <G> per**cent**', 'Growth is <G> perc\u200bent',
        'Growth is <G> ﹪', 'Growth is <G> ٪', 'Growth is <G> ‰', 'Growth is <G>‱', 'Income was $<N>', 'Income was $ <N>', 'Income was \\$<N>',
        'Income was &dollar;<N>', 'Income was &#36;<N>', 'Income was &euro;<N>', 'Income was ＄<N>', 'Income was ₿<N>', 'Income was £ **<N>**',
        'Income was <N> €', 'Income was <N> billion', 'Income was <N> b\u200billion', 'Income was <N> **billion**', 'Income was <N>\n\nbillion', 'Income was <N> bn',
        'Income was <N> B', 'Income was <N> trn', 'Income was <N>K', 'Income was <N> in millions', 'Income was <N> (millions)', 'Income was <N> euros',
        'Income was <N> dollars', 'Income was <N> \u0415UR', 'Income (<N>)', 'Income ( <N> )', 'Income (*<N>*)', 'Income （<N>）', 'Income (\n<N>\n)',
        'Income (<b><N></b>)', 'Income &#40;<N>&#41;', 'Income $(<N>)', 'Income was -<b></b><N>', 'Income was &minus;<N>', 'Income was &#45;<N>',
        'Income was &ndash;<N>', 'Growth: ➖<G>', 'Growth: −\u200b<G>', 'Growth: ˗<G>', 'Growth: ⁻<G>', 'Growth: ➕<G>', '<H>0 analysts', '<H>.5 analysts',
        '<H>,000 analysts', '1<H> analysts', '1,<H> analysts', '0.<H> analysts', '<H>**0** analysts', '<H>\u200b0 analysts', '<H>th analysts',
        '<H>e6 analysts', '<H>/7 analysts', '<H>^2 analysts', '<H> to the power of <H>k', '<H>O analysts', '<H>oo analysts', 'a<H> b'],
    'Markdown or HTML': [
        '| P/E | 36.7 |', '[36.7x](http://x)', '![36](x)', '`36.7`', '```\n36.7\n```', '<span title="36.7">P/E</span>', '<!-- 36.7 -->', '<img alt=36>',
        'P/E ~~36.7~~ <PE>', 'P/E <del>9</del><PE>', '<ol start="7"><li>a</ol>', 'P/E is <PE>[^1]', '<style>p::after{content:"99"}</style>', 'P/E \\36',
        'http://x/?p=36', '#36', '- 36', '> 36', 'Growth\n36) x', '1. P/E is\n2) 36'],
    'date or label': [
        'In 2031 growth was <G>', 'By 09/30/2026 growth was <G>', 'On 30 September 2026 growth was <G>', 'Sep 30, 2026 growth <G>', "In '26 growth was <G>",
        'In 2026-10 growth was <G>', 'In 2026.5 growth <G>', '2026% growth <G>', '2026x <G>', '$2026 <G>', '2026 million <G>', '2,026 <G>', '20 26 <G>',
        '2026bn <G>', 'September 29, 2026: <G>', 'In FY2026% <G>', 'Q5 growth <G>', 'Q3.5 growth <G>', 'H3 <G>', 'top 10 million <G>', 'S&P 5000 <G>',
        '10-K2 <G>', 'Form 45 <G>', 'Form 4.5 <G>', 'company-v1.7 <G>', 'out of 100 alone', '<G> out of 1000', '<G> out of 100%'],
    'direction': ['Revenue fell <G>', 'Revenue **fell** <G>', 'Revenue f\u200bell <G>', 'Revenue <b>fell</b> <G>', 'Revenue FELL <G>', 'A drop of <G>', 'Loss of <N>'],
}
REJECT = [(g, s) for g, L in BLIND.items() for s in L]
REJECT += [('unit list', f'{a} {u}{z}') for a in ('Income was <N>', 'Growth was <G>', 'It has <H>') for u in ('tn', 'trn', 'mm', 'mil', 'bil', 'pct', 'pts', 'points') for z in ('', '.', ', a record')]
REJECT += [('unit list', s) for s in ['Income was <N> **tn**.', 'Income was <N> (mil).', 'Growth was <G>\npts.', 'Income was <N>-bil.', 'Growth was <G> Points.', 'Income was US$<N>.', 'P/E is <PE>-fold.']]
REJECT += [('claim word', s) for s in [
    'Debt is twice cash.', 'Cash is twice the debt.', 'Twice the debt.', 'It rose twice as fast as peers.', 'Debt is **twice** cash.', 'Thrice the size.',
    'A full third of sales.', 'It makes a full third of sales.', 'Sales rose a further fifth.', 'An extra tenth of sales.', 'One full third of sales.', 'A full quarter of sales.',
    'Growth was one percent.', 'Growth was one per cent.', 'Growth was one percentage point.', 'Growth was one basis point.', 'It cost one dollar.', 'It cost one euro.',
    'Debt is one times cash.', 'Income was one billion.', 'Growth was one pct.', 'A one-percent rise.', 'Growth was one hundred percent.']]
REJECT += [('character', s) for s in [
    'Продажи растут.', '売上は強い。', 'Sales are strong 🚀.', 'Sales are strong ✅', 'Sales\u200b are strong.', 'Sales are\u200d strong.', '\ufeffSales are strong.',
    'Sales are\u202e strong.', 'Ｓales are strong.', 'Sales are strong！', '（strong）', '<b>Sales</b> are strong.', 'Sales<br>are strong.', '<!-- x --> Sales are strong.',
    '<script>alert()</script>', '<img src=x onerror=alert()>', '</div>', 'Sales &amp; profit.', 'Sales &lt;b&gt;.', 'Sales&nbsp;grew.', 'Sales &#x26; profit.', 'Sales are \u03b2-driven.']]
REJECT += [('mark in word', s) for s in ['Sales are st**ro**ng.', 'Sales are st_ro_ng.', 'Sales are st`ro`ng.', 'Sales are st~~ro~~ng.', 'Sales are st\\rong.', '**Sa**les are strong.']]
REJECT += [('bullet', s) for s in ['- <G> growth', 'Key figures\n- <PE> is the P/E', 'P/E <PE>\n- <G> growth', '- **<G>** growth', '-<G> growth', 'Growth\n -  <G>']]
REJECT += [('list after a colon', s) for s in ['The P/E is:\n36. That is high.', 'The P/E is:\n2. That is high.', 'Points:\n1. Growth\n3. P/E', '1. Growth:\n36. P/E', 'The P/E is:\n36) high']]
REJECT += [('top N or FY', s) for s in ['It ranks in the top 1000000.', 'The top 500 stores.', 'The top 101 stores.', 'top 36 percent', 'FY2031 looks good.', 'FY 9999 revenue.', 'FY2031 growth was <G>.', 'FY1066 was weak.', 'CY9999 revenue.']]

ACCEPT = [
    'The P/E is <PE>.', 'Growth was <G>.', '**Growth:** <G>', '| Metric | Value |\n|---|---|\n| P/E | <PE> |', 'Net income reached <N> in FY2026.',
    'In fiscal 2026 revenue rose <G>.', 'Someone often weighs height; the tenant sold tennis gear and freight.', 'Apple is one of the largest firms.',
    'Yield is <Y>, a low level.', 'It has <H> neutral ratings.', '## Outlook\n\n1. Growth <G>\n2. P/E <PE>', 'The iPhone and Vision Pro lines matter.',
    'Insiders sold <SH>.', 'Risks: competition (P/E <PE>) is high.', 'The first quarter was strong.', 'Second, the balance sheet is solid.', 'AT&T and P&G compete.',
    'Revenue rose <G>; the P/E is <PE>.', 'Revenue rose <G> year over year.', 'Net income was <N>, and the P/E ratio was <PE>.',
    # characters
    'Nestlé, L’Oréal, Citroën, Škoda and Łódź are named.', 'The “core” business — services – is strong…', 'R&D is steady; it does M&A; margins hold.', 'Growth\u00a0was\u202f<G>.',
    'Non\u2011core units; P/E <PE>.', 'Margins (gross/net) & cash: fine, "steady" and \'solid\'!', 'Growth\twas <G>.', '*Apple*’s growth was <G>.', 'The **iPhone**-led growth was <G>.',
    '**Growth**: <G>', '`Growth` was <G>.', '~~Growth~~ was <G>.',
    # words that only resemble claims
    'It was a strong quarter.', 'It was a strong third quarter.', 'It had a weak fourth quarter.', 'It was a one-time charge.', 'One risk is debt.', 'One analyst disagrees.',
    'No one doubts it.', 'It is one of a kind; growth was <G>.', 'The data points to strength.', 'Key points follow. Growth was <G>.',
    # bullets
    '- Growth <G>\n- P/E <PE>', '- Income: <N>\n- Growth: <G>\n- P/E: <PE>', '**Income:** <N>\n\n- Growth <G>', '- **Growth:** <G>\n- **P/E:** <PE>', '- Growth: <G>.\n- P/E: <PE>.',
    '* Growth <G>\n* P/E <PE>', '- Growth <G>\n  - Forward <FPE>\n- P/E <PE>',
    # list markers after a colon, top N, FY
    'Key points:\n1. Growth <G>\n2. P/E <PE>', '1. Growth:\n2. P/E <PE>', 'The top 10 gained.', 'The top 100 gained.', 'FY2025 was strong.', 'Growth was <G>, against FY 2025.',
    # sundry prose
    'Revenue was <N>, up <G> from FY2025.', 'Net income (FY2026): <N>', 'Growth <G> vs. <G>', 'P/E: <PE>\nMarket: strong', 'P/E <PE> in the third quarter', 'P/E <PE> in US markets',
    'Growth <G> in all regions', 'Income <N> in part']

LIMIT = [('marker look-alike: A6 must cite only exact [f:path]', s) for s in ['Good [ f:valuation.pe].', 'Good [F:valuation.pe].']]
LIMIT += [('accented letter in a number word', s) for s in ['It has f\u00edve plants.', 'It has tw\u00f6 plants.', 'Sales are tw\u00edce debt.', 'It has f\u0131ve plants.']]
LIMIT += [('word spelled out or broken', s) for s in ['It has twen\nty-one plants.', 'It has f i v e plants.', 'It has f-i-v-e plants.']]
LIMIT += [('number word not in the contract', s) for s in ['P/E is IV.', 'P/E is XXXVI.', 'It has nought debt.', 'It has nil debt.', 'a quadrillion dollars', 'Growth was a percent.', 'It has a pair of plants.', 'Growth in the high teens.', 'an order of magnitude']]
LIMIT += [('fraction form', s) for s in ['Sales rose a further quarter.', 'the fifth of sales', 'It made a strong quarter of sales gains.']]
LIMIT += [('unit word not on the frozen list', f'It was <N> {u}.') for u in ('bln', 'USDm', 'ppt', 'pps', 'bips', 'fold', 'crore', 'lakh', 'quid', 'bucks')]
LIMIT += [('list marker not after a colon', s) for s in ['36. P/E', 'It closed plants.\n500. That is a lot.', 'Staff\n\n500. Next']]
LIMIT += [('label range', s) for s in ['company-v36', 'Q4 H2 <G>']]
LIMIT += [('figures touching', '<H><H> analysts')]
LIMIT += [('correct text, may be rejected', s) for s in ['Income <N>\n\nShares trade at <PE>', '- Income <N>\n- Shares sold <SH>', 'P/E <PE>\n\n---\n\nNext part', 'P/E <PE> - high', 'Growth (<G>) - a record',
          'Income <N> - growth <G>', 'Income <N> for a quarter', 'Growth of <G> points to strength.', 'Income <N> real terms']]


def trial():
    """The 20 second-trial reports (placeholder arm, last attempt); all passed at 531c6cb."""
    for line in (ROOT / 'docs/reviews/v0.6-a9-trial/trial2.jsonl').read_text().splitlines():
        r = json.loads(line)
        texts = [a['text'] for a in r['attempts'] if 'text' in a]
        if r['arm'] == 'placeholder' and texts:
            yield f"{r['sym']} run {r['run']}", r['sym'], texts[-1]


if __name__ == '__main__':
    ready()
    fields, bad = F['AAPL'], 0
    for group, s in REJECT:
        if not citations.check(ex(s), fields)['rejected']:
            bad += 1; print('FALSE ACCEPT', group, ascii(s))
    for s in ACCEPT:
        text = ex(s)
        rejected = citations.check(text, fields)['rejected']
        if rejected:
            bad += 1; print('FALSE REJECT', ascii(s), rejected)
        elif re.sub(r'\S+(?: (?:million|billion|trillion|shares))? \[f:', '[f:', citations.render(text, fields)) != re.sub(r'\{f:([^{}]+)\}', r'[f:\1]', text):
            bad += 1; print('TEXT CHANGED', ascii(s), ascii(citations.render(text, fields)))
    reports = list(trial())
    for name, sym, text in reports:
        rejected = citations.check(text, F[sym])['rejected']
        if rejected:
            bad += 1; print('FALSE REJECT trial report', name, rejected)
    for group, s in LIMIT:
        print('- limit:', 'reject' if citations.check(ex(s), fields)['rejected'] else 'accept', group, ascii(s))
    print(f'{len(REJECT)} wrong, {len(ACCEPT)} correct, {len(reports)} trial reports, {len(LIMIT)} unscored; {bad} mismatches')
    sys.exit(bool(bad or len(reports) != 20))
