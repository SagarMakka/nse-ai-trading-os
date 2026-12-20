# V5 capture architecture

`nse_v5.collector.ReadOnlyCollector` connects only to the Dhan market-data
WebSocket. Each binary frame is persisted as base64 with byte length,
connection identity, local wall-clock and monotonic receipt times, parser
version, reconnect generation, and local packet index before normalization.

The fixed twenty-security universe is loaded from the accepted CP5 universe
artifact and checked against its immutable hash. The context instrument NIFTY
is observational only. Development ledgers, PAPER ledgers, V2 runtime state,
sealed data, and order authority are outside the V5 namespace.

A session is finalized only by a separate service after reconciliation and hash
creation. Corrections are amendments, never rewrites.
