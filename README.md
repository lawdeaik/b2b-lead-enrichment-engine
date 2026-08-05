# B2B Lead Enrichment & Outbound Engine

Production Python pipeline for multi-source B2B contact enrichment, deliverability verification, and lightweight campaign orchestration.

## Core Modules
- **API Key Rotation (`getleads_keys.py`):** Dynamic env-var scanner and automatic key rotator when credit limits are hit.
- **Decision-Maker Sourcing (`getleads_sourcing.py`, `email_enricher.py`):** Company-constrained lookup and caching for executive contacts.
- **Lead Scoring & Routing (`closer.py`):** Title/industry scoring, DNS/MX email validation, and campaign routing.
- **Deliverability Monitoring (`domain_health.py`):** Automated SPF, DKIM, DMARC, MX, and DNSBL blacklist checks.
- **Lightweight Mailer & Queue (`oracle_mailer_app.py`, `send_freelance_outreach.py`, `build_send_queue_html.py`):** Zero-dependency HTTP mailer service with daily caps, jittered delays, and offline HTML send-queue generation.

*Sanitized public release from internal AIKON production tooling. All credentials, IPs, and contact datasets are excluded.*
