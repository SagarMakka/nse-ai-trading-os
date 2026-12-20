# V5 feed semantics

The Dhan v2 WebSocket documentation defines response code 2 as Ticker (LTP and
LTT), code 4 as Quote, code 8 as Full, code 7 as market status, and code 50 as
feed disconnect. Request codes 15, 17, 21 and 23 select documented subscription
modes.

V5 records the provider's documented fields and local receipt metadata. It does
not claim that a received LTP packet is the first exchange trade, does not
claim a provider sequence number where none is documented, and does not claim
complete every-trade delivery. `EVERY_TRADE_FEED_GUARANTEE` therefore remains
`UNVERIFIED` unless a later authoritative provider contract changes that fact.

Official references:

- https://dhanhq.co/docs/v2/live-market-feed/
- https://dhanhq.co/docs/v2/annexure/
- https://dhanhq.co/docs/v2/market-quote/
