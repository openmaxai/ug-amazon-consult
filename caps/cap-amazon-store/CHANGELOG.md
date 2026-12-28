# Changelog

## [0.1.5] - 2026-12-25

- The addresses inside the pack are the ones a host can open, and the pack is made on engine 0.13.0. What the verbs read, hand over and answer is unchanged.

Host action: upgrade

## [0.1.4] - 2026-12-24

- A role's release can carry this pack.

Host action: upgrade; nothing else to do

## [0.1.3] - 2026-12-24

- Reads through the OpenMax platform's `amazon_spapi` connector when none of the three keys is set; then no key is on the host. With the three keys it reads as before. What the verbs read, hand over and answer is unchanged.
- New refusals: `connector_not_authorized`, `connector_needs_reauth`, `connector_needs_selection`, `connector_needs_yes`, `connector_unavailable`, `connector_error`. `SKILL.md` says whom to ask.

Host action: upgrade (engine 0.10.0 first if the host is still on 0.9.0)

## [0.1.2] - 2026-12-22

- Capability card (protocol 12.25): `host.json` now says what must be in place first (`card.needs`) and what the pack does not do (`card.not`). The pack is built on engine 0.10.0, which is the first engine that accepts `card`: a host must upgrade the engine to 0.10.0 before it takes the version that ships this. What the verbs read, hand over and answer is unchanged.

Host action: upgrade the engine to 0.10.0 first, then upgrade the pack

## [0.1.1] - 2026-12-21

What the verbs read, hand over and answer is unchanged.

- Made on engine 0.9.0: the data folder is copied before an upgrade, and `python3 scripts/host.py feedback` reports a problem with this pack.
- `README.md` says how to install and set the pack up; `SKILL.md` says what to do for each refusal and what not to do.

Host action: upgrade

## [0.1.0] - 2026-12-20

First version, read only: `pull catalog|orders|fees|terms`, `export` of `catalog/1`, `shop.orders/1`, `amazon.fees/1` and `amazon.search_terms/1`, `doctor`.

Host action: install
