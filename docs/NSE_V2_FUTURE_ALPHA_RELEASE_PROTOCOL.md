# Future alpha release protocol

No future strategy may enable autonomous entries by configuration flag,
environment variable, database edit, or model artifact alone.

The release must be a separately preregistered research program with frozen
hypothesis, corpus, features, model, policy, code, development result, and
sealed authorization. After the one-shot sealed evaluation, create an
immutable `ALPHA_RELEASE_MANIFEST` containing:

- research generation and hypothesis hash;
- corpus, feature-dataset, model, and policy hashes;
- source commit and development result hash;
- sealed authorization and sealed result hashes;
- `sealed_unseal_count=1`; and
- `edge_proven=true`.

The runtime validates every field and fails closed if the manifest is absent,
malformed, unproven, or not sealed-authorized. A new research program never
inherits release authority from an earlier generation.
