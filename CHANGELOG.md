# Changelog

## [0.2.0] - 2026-12-25

The numbers of the advice (bids, budgets, stock) are now worked out by our calculation service instead of by code inside the pack. It needs its own
key for this install, `UG_MCP_KEY_AMAZON_CONSULT`: without it every process waits at its first calculation and the operator is told. The shop and ad
readings a calculation needs are sent to that service.

A client who used the pack before this one keeps what they confirmed: `openmax-amazon-consult import client.facts/1 <file> --json` takes it over, and
at the first opening of a marketplace only what is not confirmed yet is asked. An opening begun before an update goes on after it.

A new keyword that is bid at the most that still breaks even is no longer called a small test.

Host action: upgrade; right after it, store the key: in the pack's folder, `python3 scripts/host.py connections set UG_MCP_KEY_AMAZON_CONSULT --stdin`
(the engine is new, so the pack's environment is set up again once). A new install is asked for the key while installing.

## [0.1.0] - 2026-12-24

First version. A read-only adviser for a client's Amazon ads: it reads the shop and the ad account and says what to change; the client's people do
it. Five processes: opening a marketplace, stock and listing alerts, the day's advice, the weekly review, and competitors with new targets.

It hands the lists the client got (`amazon.advice/1`) and what the client confirmed (`client.facts/1`) to the other roles on the host. Where the amazon-execute pack is installed the list says how the client has a line done for them.

One command installs it: the runner and the three capability packs it reads through come with it.

It reads the ratings of our own products through the competitor data provider: each week for the listings without ads yet, so that the client is asked
to begin when there are enough; and in the plan of new targets, side by side with the competitors'. A listing that has just begun gets its first plan
without a campaign of its own. The default limit is 110 calls a marketplace and month.

A new keyword from the competitors is first bid at the lower of what breaks even and the price the third party suggests; the plan shows both.

Host action: install
