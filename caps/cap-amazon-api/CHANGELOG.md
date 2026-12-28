# Changelog

## [0.2.1] - 2026-12-25

- The addresses inside the pack are the ones a host can open, and the pack is made on engine 0.13.0. What the verbs read, hand over and answer is unchanged.

Host action: upgrade

## [0.2.0] - 2026-12-24

- This pack only reads now. `apply` is gone: changing ads is the pack `cap-amazon-ads-write`. Real writing was never open here.
- `pull account`, `export amazon.ads/1` and `doctor` are unchanged.
- A role's release can carry this pack.

Host action: upgrade. Changing ads needs `cap-amazon-ads-write`, which has no release yet

## [0.1.3] - 2026-12-24

- Reads go through the OpenMax platform's connector when none of the three keys is set (`AMAZONAPI_APP`, default `amazon_ads`); the platform's application does not have the six reads in `connector/actions.json` yet, so until it does `pull account` answers `connector_no_action` that way and needs the three keys. With the three keys everything is as before. New refusals: `connector_*`. Nothing is written through the connector.

Host action: upgrade (engine 0.10.0 first if the host is still on 0.9.0)

## [0.1.2] - 2026-12-22

- `host.json` gets a capability card (`card.needs`, `card.not`) and the pack is made on engine 0.10.0 and protocol 0.8.57; what the verbs read, hand over and answer is unchanged. The host must upgrade the engine to 0.10.0 first.

Host action: upgrade

## [0.1.1] - 2026-12-21

What the verbs read, hand over and answer is unchanged.

- Made on engine 0.9.0: the data folder is copied before an upgrade, and `python3 scripts/host.py feedback` reports a problem with this pack.
- `README.md` says how to install and set the pack up; `SKILL.md` says what to do for each refusal and what not to do.
- Writing to accounts stays closed.

Host action: upgrade

## [0.1.0] - 2026-12-20

First version: `pull account`, `export amazon.ads/1`, `apply` for `amazon.changes/1` (dry run only: writing is closed), `doctor`.

Host action: install
