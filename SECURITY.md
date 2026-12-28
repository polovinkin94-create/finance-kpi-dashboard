# Security and data boundaries

Export and report-source workflows run locally. API transport is GET-only, tested against loopback fictional reports, not live Intuit; no live integration, writeback, consolidated FX or production performance claim.

Use only fictional generated inputs in repository tests, public discussion and screenshots. Keep actual financial data, exports, databases, credentials, customer and employee details, proprietary policy documents and local reports out of Git. Do not expose a local reporting or workflow server to the public internet.

If you discover a security issue, do not include secrets, private records or an exploit against a real system in a public issue. Disclose the minimum safely reproducible information via an owner-authorized private channel, when one is available. No public security inbox or SLA is represented in this draft.

Validate vendor integrations in an authorized separate test environment, check current provider docs, and review permissions and output before relying on real-world results. The project is a personal demonstration, not a production or compliance certification.
