# Operations runbook: AI Customer 360

What to back up, how to restore, and what to do when something goes wrong. Written for the demo and staging set-up;
the contact list uses roles, because a real client fills in its own people.

## Contacts and roles

| Role | Who (demo) | Responsible for |
|---|---|---|
| Incident lead | Project owner (Fatima Shiraz) | Decides severity, coordinates, writes the incident note |
| Client security contact | Client fills in | Told within 24 hours of a Severity 1 incident; decides on notifying customers or the regulator |
| CRM admin (Dynamics 365) | Client fills in | Rotates the Entra app secret, checks the Dataverse application user's roles |
| Cloud account owner (AWS, Snowflake, Firebase) | Project owner | Rotates keys, checks budgets and alarms |

Malaysia's PDPA applies to real customer data. If personal data may have leaked, the client decides on notification;
this project's job is to give them the facts quickly (what, which org, which records, when, from the audit log).

## Severity

| Level | Examples | First response |
|---|---|---|
| 1 | One organization's data visible to another; a leaked key or token; audit log tampering | Within 1 hour |
| 2 | Sync failing for more than 24 hours; AI showing wrong facts to users; cost alarm | Same working day |
| 3 | One page broken; slow pages; a single failed sync | Next working day |

## Backups

| What | How | Kept |
|---|---|---|
| App database (local / single server) | `python backup.py` (SQLite online backup, verified with an integrity check and row counts) | Newest 14 copies in `backups/` (git-ignored) |
| App database (AWS staging) | Rebuilt from the bundled fictional data on each cold start; nothing to back up. Production needs a managed database with automatic backups | n/a |
| Snowflake | RAW tables can be reloaded from the app at any time (`python snowflake_load.py`); Snowflake Time Travel keeps 1 day on Standard edition | 1 day |
| Secrets | Secrets Manager keeps versions; Firebase and Snowflake keys can be re-issued | per service |
| Code | GitHub | always |

Restore: `python backup.py --restore backups/c360-<time>.db`, then restart the API. The restore checks the file first
and keeps a copy of the current database next to it. Test it once a month on a copy.

## Playbooks

**Cross-organization data exposure (Sev 1).** Turn the API off (stop the server, or set the Lambda's reserved concurrency
to 0). Search the audit log for the user and time (Security page, or `audit_events` table). Note which org and which
records were returned. Fix, add a test that reproduces it, then turn the API back on. Tell the client security contact.

**Leaked key or token (Sev 1).** Rotate it: Firebase (disable the user, revoke refresh tokens), the app session key
(new value in Secrets Manager, then redeploy: every session ends), Snowflake (`ALTER USER C360_APP_SVC SET RSA_PUBLIC_KEY_2`,
then unset the old key), Dynamics (new Entra client secret). Check the audit log for use of the old key.

**CRM sync failing (Sev 2 after 24 hours).** The Integrations page shows the error per table and the data-freshness
banner warns users. Throttling retries on its own. "change tracking is not enabled" means a Dataverse table needs
change tracking switched on. A wrong secret fails the whole run cleanly; nothing is half-written.

**AI showing a wrong fact (Sev 2).** Users can flag it (AI insights page). Check the brief's sources; if the checks let
a wrong reading through, add the case to the brief evaluation (`eval_brief.py`) and tell users to rely on the
linked source records until it is fixed.

**Cost alarm (Sev 2).** AWS budget email or Snowflake resource monitor. Snowflake suspends its warehouse at the
5-credit cap by itself. On AWS, check the API's request count (API Gateway is throttled to 10/second) and the Lambda
error alarm.

## Routine checks

| When | Check |
|---|---|
| Daily (automatic) | Retention purge (AWS: EventBridge at 03:00 Malaysia time; locally: `python -m c360.retention`), sync freshness banner |
| Weekly | Security page alerts (denied requests, exports), failed syncs, flagged AI insights |
| Monthly | Restore a backup on a copy; review members and roles; Snowflake credits and AWS bill |
