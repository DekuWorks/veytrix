# Data permissions registry

This lists what Veytrix reads, what it stores, and whether each publisher's terms allow it. Terms were read on 23 December 2026. This is a careful reading, not legal advice.

**Audience.** Local mode shows data on one machine. Hosted mode shows the same data to one signed-in owner through a private site on Railway. Nobody else has an account, and nothing is republished. The public GitHub Pages copy contains no market data and cannot reach the hosted API.

**Before adding a source,** read that publisher's current terms and add a row here. Do not scrape a site because it has a public page.

## Open questions before the hosted site goes live

| Question | Source | State |
| --- | --- | --- |
| May Veytrix show profit and loss worked out from Coinbase prices? | Coinbase | Appears not allowed, so the figures were removed on 23 December 2026. Showing them again needs written consent |
| Does the CRYPTO-01 rule count as banned use for an "algorithm" or "automated system"? | Coinbase | Unclear. Ask Coinbase |
| Which Alpaca agreement covers this account? | Alpaca | Unclear. It depends on what the owner accepted at sign-up |

## Sources in use

| Source | Used for | Permission | Confidence |
| --- | --- | --- | --- |
| Coinbase Exchange public market data | BTC-USD, ETH-USD and SOL-USD tickers, daily bars and 1-minute bars. No key | Personal research display is allowed. One use is not clearly allowed, see below | High for display. Low for the open use |
| Alpaca market data, free Basic plan, IEX feed | Daily AAPL and SPY bars for STOCK-01, ETF-01 and MAC-01. Paper keys | Personal, non-commercial use is allowed. No redistribution | Medium. The governing agreement is not confirmed |
| SEC EDGAR | Recent 10-K, 10-Q and 8-K filings for Apple, Microsoft and NVIDIA. No key | Free to reuse, with a declared contact and at most 10 requests a second | High |
| USGS earthquake feed | The Worldview page loads it in the browser. Not stored | Not reviewed in this pass | Not rated |
| Synthetic SAMPLE | Example chart. Source id `synthetic-sample` | Invented by this repository. It is not a market price | High |
| TradingView Lightweight Charts | Chart library only, no data feed | Apache-2.0 | High |

## What is stored, and what reaches Claude

| Source | Stored in Postgres | Can reach a Claude prompt |
| --- | --- | --- |
| Coinbase | `paper_fills`: the BTC-USD daily close when the CRYPTO-01 rule fires. `desk_runs`: the bar date. `paper_positions` and `paper_size_journal`: the entry price, which starts as the Coinbase last trade, and figures worked out from it. `audit_events`: the share count | No stored value |
| Alpaca | `desk_runs`: the bar date for STOCK-01 and ETF-01. The worker does not store their prices. If MAC-01 runs, `mac01_signals` stores the AAPL close and four averages, and `mac01_orders` stores fill prices | The date of the last SPY bar. No price |
| SEC EDGAR | `source_events`: ticker, company, form type, filing date, acceptance time and a link. No filing text | The filing title, such as "AAPL Apple 8-K filed 2026-12-18" |

Tickers and chart bars are held in memory for up to 15 minutes and are not stored.

How the last column was checked: on 23 December 2026, recognisable values were put in every table above. All ten desks were then asked to report, and the worker ran a research task. None of the 43 captured prompts held a price, a share count or a MAC-01 value.

Two limits on that check:

- A price that the owner types into a chat message, a note title or a research subject can reach Claude. Do not type Coinbase prices there.
- There is no automated test for this yet. A later change to `comms/facts.py` or `comms/work.py` could alter it.

The paper-swap command line also reads a Coinbase SOL-USD price and stores it with the simulated swap. It is not part of the hosted deployment.

## Coinbase

Terms: https://www.coinbase.com/legal/market_data, last updated 7 August 2026.

**Allowed**

- Use is "exclusively for you or your entity's personal or research purposes".
- An app is allowed when it is not for "end users other than for you". One owner signing in to a private site fits.
- Public endpoints allow 10 requests a second for each IP address: https://docs.cdp.coinbase.com/exchange/rest-api/rate-limits. Veytrix caches each ticker for one second and stays below that in normal use. Railway may share an outgoing address between customers, so an occasional refusal is possible.

**Not allowed, and not done**

- Showing the data, or work derived from it, "to any third party".
- Training or improving an AI model with it.

**Appears not allowed, and removed: unrealised profit and loss**

- The terms ban using the data to create "valuations of any investment product, digital currency", "whether for internal use or otherwise".
- Overview and Portfolio used to compare the live price with a saved paper entry to show an unrealised gain or loss. On a plain reading, that is a valuation.
- The amounts, percentages and book total are gone from both pages, in local and hosted mode. Each page says they are hidden. No API response, chat fact or worker result held such a figure.
- To bring them back, first get written consent from marketdata@coinbase.com and record it here.
- Two related figures stay. "Distance to stop" compares the live price with the stop, not with what was paid. "Notional" and "planned risk" are sizing sums from the entry the owner saved. Neither is a gain or loss, but mention both when asking Coinbase.
- MAC-01's profit and loss on the Strategy page comes from Alpaca, not Coinbase.

**Unclear: the crypto desk's rule**

- The terms ban use to "develop, train, fine-tune, teach, validate, benchmark, or otherwise improve any artificial intelligence or machine learning model, algorithm, chatbot, agent, or other automated system".
- They also ban use "for any other purpose related to the research, development, or operation of artificial intelligence technologies".
- CRYPTO-01 is a fixed rule with no AI, and no Coinbase value reaches Claude. It is still an automated rule tested on Coinbase prices, so a strict reading could cover it.
- Smallest change: stop writing simulated BTC-USD fills and show only whether the price is fresh. The alternative is to ask Coinbase in the same message.

The terms do not say whether prices may be stored.

## Alpaca

Two sets of terms exist, and which one applies depends on the account.

**1. Brokerage terms.** These cover the Basic plan when it comes with an Alpaca brokerage account.

- Terms and Conditions, https://files.alpaca.markets/disclosures/library/TermsAndConditions.pdf: use is "solely for your own personal and non-commercial purposes". Making the data available to others through your own app needs 30 days' written notice.
- Customer Agreement, section 30, https://files.alpaca.markets/disclosures/library/AcctAppMarginAndCustAgmt.pdf: "I agree not to reproduce, distribute, sell or commercially exploit the market data in any manner without written consent from Alpaca." It is offered to "non-professional" customers, meaning personal and non-business use.

**2. Master Market Data Services User Agreement,** last updated 19 October 2026, https://files.alpaca.markets/disclosures/library/Alpaca+-+Market+Data+-+Master+Services+Agreement.pdf. It says Basic plan data that comes with a brokerage account stays under the brokerage terms until Alpaca says otherwise. A paper-only account may fall under this agreement instead. If it does:

- An individual may use the data "solely for your personal, non-commercial purposes".
- Processing by an automated system is "Non-Display Use". It has to be listed in the account's Use Declaration. The worker and MAC-01 both count.
- Data must not go to an AI tool "that may retain, train on or use Market Data for its own purposes". Veytrix sends Claude the SPY bar date and no price.
- Stored market data must be deleted within 5 business days after the agreement ends.

**Fit.** Personal use by one owner fits both. Two points need care:

- "Reproduce ... in any manner" is broad. The worker stores no price, but MAC-01 stores the AAPL close and averages. Whether a private record counts is not stated.
- Veytrix must stay personal. Using it for DekuWorks business would change the owner's status and the terms.

The Basic plan is free for paper accounts and allows 200 historical calls a minute: https://docs.alpaca.markets/us/docs/about-market-data-api. The worker makes two calls every 15 minutes.

**Owner to do:** check which agreement the account accepted. If it is the second, declare automated personal use.

## SEC EDGAR

- **Reuse:** public filings are "free to access and reuse", https://www.sec.gov/about/webmaster-frequently-asked-questions. Information "may be copied or further distributed by users of the web site without the SEC's permission", https://www.sec.gov/about/privacy-information. The SEC asks to be cited as the source, and each stored event links to the filing.
- **Rate:** "Current max request rate: 10 requests/second", https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data. The worker makes three requests every six hours.
- **Identity:** "Please declare your user agent in request headers", with a name and a contact address. The worker sends `Veytrix research` and the address in `VEYTRIX_SEC_CONTACT`. Without a valid address it requests nothing. Use a real address that the owner reads.
- **Endpoint:** `data.sec.gov/submissions` needs no key, https://www.sec.gov/search-filings/edgar-application-programming-interfaces.
- **Names:** do not use the SEC seal, or put "SEC" or "EDGAR" in a product name.

## What could not be confirmed

- Which Alpaca agreement the owner accepted, and what it says in the account today.
- Any Alpaca product terms for the IEX feed, and IEX's own data terms.
- Coinbase's other developer terms.
- Anthropic's data retention terms. They matter if a market price is ever sent to Claude.
- The Alpaca Terms and Conditions carry no date. The file on Alpaca's server was last changed on 15 September 2021, and Alpaca's site still links to it as its Terms of Service.

## Sources not in use

| Source | Permission note | Confidence |
| --- | --- | --- |
| FRED | St. Louis Fed API. An API key and the FRED terms are required before any call | Medium; terms not re-read |
| NOAA | Public weather and climate data, with agency disclaimers. Confirm the specific product's terms before storing it | Medium |
| Quiver | Commercial dataset. No key is stored. Terms were not reviewed | Low |
| TradingView Charting Library | Proprietary. Not installed | High |
| God's Eye data | Not MIT. Upstream cites TeleGeography CC BY-NC-SA 3.0, some CC BY-NC material, ODbL, and provider terms. See the upstream data file | High that the carve-out exists; the files were not downloaded again |
| Liquid.trade | Unverified candidate only. No client, no account, and no credential. Do not integrate it from this note | Low |

## God's Eye data

Code and data are different grants. The MIT licence on the God's Eye repository does not let Veytrix redistribute TeleGeography or other third-party datasets. The fork, if it happens, starts by deleting or replacing anything the data file does not allow. Upstream data notes: https://github.com/bilawalsidhu/gods-eye-view/blob/main/DATA_SOURCES.md

## Liquid.trade

Recorded only so a later session does not treat the name as an approved integration. The legal entity, the data licence, and the trading permissions were not verified. No endpoint is configured.

## References

Alpaca. (n.d.). *About Market Data API*. Retrieved 23 December 2026, from https://docs.alpaca.markets/us/docs/about-market-data-api

Alpaca. (n.d.). *Alpaca Terms and Conditions*. Retrieved 23 December 2026, from https://files.alpaca.markets/disclosures/library/TermsAndConditions.pdf

Alpaca Securities LLC. (n.d.). *Alpaca Customer Agreement*. Retrieved 23 December 2026, from https://files.alpaca.markets/disclosures/library/AcctAppMarginAndCustAgmt.pdf

AlpacaDB, Inc. (2026, October 19). *Alpaca Master Market Data Services User Agreement*. https://files.alpaca.markets/disclosures/library/Alpaca+-+Market+Data+-+Master+Services+Agreement.pdf

Coinbase. (2026, August 7). *Market Data Terms of Use*. https://www.coinbase.com/legal/market_data

Coinbase. (n.d.). *REST rate limits overview*. Retrieved 23 December 2026, from https://docs.cdp.coinbase.com/exchange/rest-api/rate-limits

U.S. Securities and Exchange Commission. (2026, November 20). *Accessing EDGAR data*. https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data

U.S. Securities and Exchange Commission. (2025, April 8). *EDGAR application programming interfaces (APIs)*. https://www.sec.gov/search-filings/edgar-application-programming-interfaces

U.S. Securities and Exchange Commission. (2026, December 7). *Privacy information*. https://www.sec.gov/about/privacy-information

U.S. Securities and Exchange Commission. (2026, November 20). *Webmaster frequently asked questions*. https://www.sec.gov/about/webmaster-frequently-asked-questions

Sidhu, B. (n.d.). *DATA_SOURCES.md*. GitHub. https://github.com/bilawalsidhu/gods-eye-view/blob/main/DATA_SOURCES.md

Federal Reserve Bank of St. Louis. (n.d.). *FRED API*. https://fred.stlouisfed.org/docs/api/fred/

National Oceanic and Atmospheric Administration. (n.d.). *Disclaimer*. https://www.noaa.gov/disclaimer
