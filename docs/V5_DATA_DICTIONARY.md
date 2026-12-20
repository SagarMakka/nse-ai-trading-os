# V5 data dictionary

V5 is an observation-only program. Raw frames are authoritative and are
append-only. Normalized records are parser outputs and never replace raw bytes.

| Field | Meaning |
|---|---|
| `capture_session_id` | idempotent capture session identity |
| `connection_id` | one WebSocket connection generation |
| `packet_index` | local receive-order index, not provider sequence |
| `received_utc_ns` | local wall-clock receipt time |
| `received_monotonic_ns` | local monotonic receipt time |
| `exchange_security_id` | provider instrument identity when present |
| `packet_type` | documented Dhan response code |
| `ltp`, `ltt_epoch` | fields documented for ticker/quote/full packets |
| `last_quantity`, `cumulative_volume` | populated only by quote/full packets |
| `depth` | populated only when a documented full-depth payload is decoded |

Null means the selected provider packet did not carry the field; it is not a
zero and is never forward-filled.
