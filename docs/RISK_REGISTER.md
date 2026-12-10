# Risk register

| # | Risk | Likelihood | Impact | What is in place | What a pilot still needs |
|---|---|---|---|---|---|
| 1 | A user sees another organization's customers | Low | High | `org_id` filter on every query; membership is checked per request; tests for cross-tenant IDs, two-org users and exports | Security review; row-level policies in the warehouse |
| 2 | A support agent opens customers they are not assigned to | Low | Medium | Assignment check; same 404 as "not found"; denials audited and alerted | Assignment sync from the CRM (teams/queues) |
| 3 | AI brief states something false | Medium | Medium | Number facts written by code; AI sentences must cite a record of this customer and use only its numbers; source links; "AI" or "code" tag on each line; flag button | A user study on grounding and trust; a larger hand-checked sample (current: 20 of 23 accurate) |
| 4 | Sentiment or intent labels are wrong | Medium | Medium | Measured per class on held-out templates (intent F1 0.75); confidence shown; "low" marker under 50%; flags | Train and evaluate on labelled real messages. Template data overstates quality. |
| 5 | Churn estimate is trusted too much | Medium | High | Labelled "estimate"; reasons shown; time-split evaluation and calibration published; humans decide actions | Re-validate on real history; monitor drift monthly |
| 6 | Prompt injection in customer messages | Medium | Medium | Messages passed as data; one record per AI call; AI never receives other customers or contact emails; output checks | Red-team with more attack texts |
| 7 | CRM throttling or outages | Medium | Medium | Retries with backoff and Retry-After; per-table checkpoints; partial status; stale-data banner after 24 h | Scheduled sync with alerting to an on-call contact |
| 8 | CRM credentials leak | Low | High | Secret only on the server, never logged (tested); adapter is read-only; AWS staging keeps secrets in Secrets Manager (template written, not deployed) | Rotation schedule; least-privilege Dataverse app user |
| 9 | Unusual data export | Low | Medium | Aggregate-only export; audited; alert above 3 per user per day | Download limits; DLP review |
| 10 | Audit log is changed to hide actions | Low | High | SQLite triggers refuse UPDATE, and DELETE of rows younger than 365 days (tested) | Write-once storage (for example S3 Object Lock) and log shipping |
| 11 | Personal data kept too long | Medium | Medium | Retention purge job per organization (briefs 90 days, audit 365 days, tested), scheduled daily on AWS; records deleted in the CRM are removed at the next sync | A privacy/PDPA review |
| 12 | Cloud cost overrun | Low (demo is local) | Medium | Written, not yet deployed: AWS budget alert (USD 5) and API throttling; Snowflake 5-credit cap that suspends, 60 s auto-suspend | Turn them on in real accounts; review monthly |
| 13 | Data loss | Low | High | `backup.py` (verified backups, 14 kept, restore refuses broken files and keeps the current copy); runbook in [OPERATIONS.md](OPERATIONS.md) | Managed database with automatic backups for production; a monthly restore drill |
