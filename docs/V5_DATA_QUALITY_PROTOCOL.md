# V5 data-quality protocol

Every finalized session reports raw packet count, normalized event count,
unknown packet count, parser errors, per-security coverage, first/last receipt,
timestamp reversals, duplicate basis, reconnect generations, connection gaps,
subscription state, clock health, disk health, and immutable hashes.

Missingness is retained as missing. No interpolation, forward fill, synthetic
bar, or silent correction is permitted. Raw bytes remain the authority for any
later parser amendment.
