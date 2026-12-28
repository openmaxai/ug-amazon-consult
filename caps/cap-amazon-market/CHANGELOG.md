# Changelog

## [0.1.4] - 2026-12-25

- The addresses inside the pack are the ones a host can open, and the pack is made on engine 0.13.0. What the verbs read, hand over and answer is unchanged.

Host action: upgrade

## [0.1.3] - 2026-12-24

- `export competitor.asins/1 --asins <your products>` also takes a product that was only read with `competitor_lookup`: its price, rating and number of ratings, with no candidates.
- `pull sellersprite --tool competitor_lookup --asins <products> --for <one product of yours>`: the other products are exported as its candidates. What was read that day is not read again.

Host action: upgrade

## [0.1.2] - 2026-12-24

`competitor.asins/1` also says the price, rating and number of ratings of your own product, when an answer that was kept has them. `pull sellersprite --tool competitor_lookup --asins <your products>` reads them. A role's release can carry this pack.

Host action: upgrade

## [0.1.1] - 2026-12-24

`pull sellersprite` reads through the OpenMax platform's SellerSprite connector when no key is set on the host (`AMAZON_MARKET_SELLERSPRITE_APP`, default `sellersprite`). A key that is set is used as before. New refusals: `connector_*`.

Host action: upgrade; without a key, have SellerSprite connected on the platform and authorized for the agent.

## [0.1.0] - 2026-12-22

The pack's first version: `pull sellersprite`, `export competitor.asins/1` and `doctor`, moved from competitor-research. The settings are `AMAZON_MARKET_*`; data kept by competitor-research is not read.

Host action: install
