# Buffett Screener

Buffett said he read the Moody's manuals page by page, looking for good small businesses at silly prices, and that on small sums he could earn 50% a year. This repo is a shortcut to that habit. Every month a GitHub Actions job reads up to ten years of SEC financials for every exchange-listed US company and writes dossiers on the 25 that score best. A Claude routine then reads those dossiers the way an analyst would, throws out the ones that don't deserve your time, and picks five for you to research yourself.

**Latest picks on the web:** [mindymallory.com/buffett-screener](https://mindymallory.com/buffett-screener/). This repo and that page are public.

These are research leads for your own due diligence, not investment advice.

## Latest picks

<!-- LATEST_PICKS_START -->
**December 2026** ([full report](reports/2026-12.md)), prices as of 2026-12-02:

| # | Company | Ticker | Price at pick | Score | Upside if things go right | Why |
|---|---|---|---|---|---|---|
| 1 | lululemon athletica inc. | LULU | $104.77 | 78 | 50%/yr | 35%+ ROIC brand, no debt, ~5x TTM EV/EBIT; Americas slump and new CEO are the risk |
| 2 | Stride, Inc. | LRN | $79.58 | 72 | 45%/yr | Online K-12 operator, margins up 6 straight years, ~6.4x EV/EBIT with net cash; class action must be checked |
| 3 | Adobe Inc. | ADBE | $223.96 | 76 | 31%/yr | Wonderful company at a fair price: 88% gross margin, ROIC 24%+, net cash, ~9x EV/EBIT on AI fears |
| 4 | Gartner, Inc. | IT | $185.30 | 74 | 31%/yr | Research subscription franchise at ~10x EV/EBIT, shrinking share count ~15%/yr; needs contract value to reaccelerate |
| 5 | InMode Ltd. | INMD | $12.84 | 77 | 60%/yr | 84% gross margin device maker at ~5x EBIT net of cash; founder bid of $16.20 vs $12.84, but revenue shrinking |
<!-- LATEST_PICKS_END -->

## Where to look each month

| What | Where |
|---|---|
| The five picks, at a glance | [the web page](https://mindymallory.com/buffett-screener/) |
| The five picks, with the reasoning | `reports/YYYY-MM.md` |
| The 25 dossiers the judge read | `shortlists/YYYY-MM/` |
| Every eligible company, all metrics and scores | `results/YYYY-MM/eligible.csv` |
| Every company screened and why it was dropped | `results/YYYY-MM/screened.csv` |
| Every pick ever made | `picks/ledger.csv` |
| How the picks have done | `picks/performance.md` |

## How it decides

**1. Who gets screened.** Common stocks listed on Nasdaq, NYSE, or NYSE American that file financial statements with the SEC. No OTC stocks, ETFs, funds, warrants, units, preferreds, or foreign ADRs.

**2. Minimum standards.** A company must pass every one of these:

- At least five fiscal years of SEC data, and a recent annual report.
- Profitable in the latest year and in at least four of the last five.
- Positive owner cash flow over five years: operating cash flow less capital spending and stock-based pay.
- Revenue of at least $25M.
- Diluted share count up no more than 30% over five years.
- Market cap between $50M and $100B, price at least $2, at least $25k of stock traded a day, and trades on at least 80% of days so the price is current.

**3. Exclusions.**

- **Biotech.** Biological products, research labs, and drug makers that spend more than 15% of revenue on R&D are out. They're lottery tickets on trial results.
- **SPACs and de-SPACs.** That means the blank-check industry code, or a former name that looks like a SPAC in the last six years.
- **Banks, insurers, REITs, and lenders.** Their accounts don't fit these metrics. The old screener was overrun by them.
- **Bankruptcy filings** in the last three years.

Other warnings are kept and shown in the dossier for the judge to weigh: late filings, auditor changes, restatements, and headquarters outside the US.

**4. Five pillars.** Each metric becomes a percentile among this month's eligible companies. A pillar averages its metrics. Missing data counts against a company instead of being skipped.

| Pillar | Weight | Metrics |
|---|---|---|
| Moat | 25% | Return on capital, meaning equity plus debt (5-yr median and worst year), gross margin, steadiness of operating margin over 10 years, margin trend |
| Earnings power | 15% | Loss years in the last 10, owner cash flow vs net income, capital spending vs operating cash flow |
| Growth | 20% | Revenue growth, smoothed EPS growth, book value per share growth, return on retained earnings |
| Balance sheet | 15% | Net debt vs owner earnings, debt vs equity, interest coverage, current ratio, change in share count |
| Price | 25% | Owner earnings yield on enterprise value, operating income yield, upside if things go right |

**5. Upside if things go right.** This is a three-year scenario, not a forecast:

- **Owner earnings** blend recent owner cash flow (after capital spending and stock-based pay) with "earning power": today's revenue at the company's typical ten-year cash margin. Blending keeps a cyclical peak from passing as a new normal.
- **Growth** comes from the company's own recent pace, capped at 25% a year.
- **The ending value** is 15 times owner earnings, plus the cash generated along the way, less today's net debt. The result is annualized.

Only a cheap price combined with real growth produces numbers near 50%. That's the point.

**6. Shortlist and judgment.** The 25 best total scores with at least 15% a year of upside get dossiers. Each dossier has scores, the ten-year record, trailing-twelve-month figures, red flags, and the business section of the latest 10-K. The Claude routine follows [prompts/judge.md](prompts/judge.md). It rejects anything that fails Buffett's standard, checks recent news on its finalists, and writes the report with five picks.

**7. Verdicts.** Each of the five gets a label and a "compelling below" price:

- **Fat pitch:** compelling now, with a margin of safety on demonstrated numbers.
- **Worth a look:** a good business whose price isn't compelling yet.
- **Pass for now:** the best of what was left.

Buffett's base rate is three or four fat pitches a year, so most months have none. Expect to pass on most of the five; the "compelling below" prices are there for price alerts. The track record reports each label's returns separately, so you can see whether the labels earn their keep.

## The 50% test

`picks/performance.md` follows every pick from the day it was picked, with dividends, against small caps (IWM) and the S&P 500 (SPY). After a year of picks you'll have an honest answer.

There is no historical backtest, on purpose. Free price data leaves out companies that went bankrupt or were bought, so a backtest of small caps would flatter itself.

## How it runs

Everything runs in the cloud, in three steps:

1. **GitHub Actions, days 1 through 7 at 11:17 UTC.** The [Monthly data run](.github/workflows/monthly-data.yml) workflow screens the market, writes the shortlist and dossiers, updates the track record, and commits. Once a month's run has succeeded, later runs that month stop within a minute. SEC downloads are cached between months. Each run's log is kept as an artifact for 30 days.
2. **Claude routine, days 1 through 10 at 18:00 UTC** (1 PM Eastern in winter, 2 PM in summer). "Buffett Screener Monthly" judges the shortlist once it appears, commits the report, and sends a push notification with the five tickers. If no shortlist has appeared by the 8th, it tells you that instead.
3. **GitHub Pages** rebuilds the web page from the `docs` folder whenever either step commits.

To run the data step by hand, open the repo's **Actions** tab, choose **Monthly data run**, and click **Run workflow**. Tick "force" to redo a month, or "dry run" to skip committing. Enter a "limit" to try a small sample. The same from a terminal:

```
gh workflow run monthly-data.yml -f force=true
gh workflow run monthly-data.yml -f dry_run=true -f limit=300
```

Change thresholds and weights in `config.toml`. No code edits are needed. Tests run locally with `py -m pytest -q`.

## Setup notes

- The SEC requires a contact email on every request. It comes from the repository secret `SEC_USER_AGENT`, in the form `Your Name you@example.com`, set under Settings, then Secrets and variables, then Actions. To run the screener on your own computer, set the same value as an environment variable.
- Data sources are SEC EDGAR for financials and filings, Nasdaq Trader for listings, and Yahoo Finance for prices.

## Known limits

- XBRL tags vary between companies. Debt in particular can be understated when a company uses unusual tags, so always check the balance sheet in the 10-K.
- Fiscal years are aligned to calendar years by the SEC's frames, so a June-year-end company's "year" can be off by one.
- Multi-class companies use total diluted shares, which can misstate market cap when classes trade at different prices.
