# Demo script (about 7 minutes)

Follows the timing in the project guide. Everything shown is fictional.

**Before you start:** `python build_demo.py`, then `uvicorn app:app --port 8810`, with Ollama running `gemma3:1b`.
Open http://127.0.0.1:8810 in a private window.

| Time | Do this | Say this |
|---|---|---|
| 0:00–0:40 | Sign-in page | "Customer facts are spread over the CRM, the ERP and inboxes. This workspace brings the approved parts together for sales, support and managers. All data here is synthetic and the CRM is simulated." |
| 0:40–1:30 | Click **Ben (sales manager)**. Then sign out, sign in as **Chen (support agent)** and open Customers. | "The server checks a signed token, then reads Ben's role and organization from its own records. Chen sees only the 28 customers assigned to him. Changing the customer ID in the URL to someone else's gives 'not found', and the attempt is logged." |
| 1:30–2:30 | As Ben: Customers → search **A0099** → open the profile. Point at orders, opportunities, cases, the timeline, and the **CRM record** links. | "One page combines the CRM account, opportunities, cases and activities with ERP orders. Every record links back to its source." |
| 2:30–3:30 | Click **Generate customer brief**. Click a source chip. Open **AI insights**. | "Numbers in the brief are written by code. The local AI only summarises the messages, and each sentence must cite a record of this customer. Labels show their confidence and model version. Anyone can flag a wrong label." Mention the honest result: 20 of 23 AI sentences were accurate when checked by hand. |
| 3:30–4:20 | Profile: churn card. AI insights: churn table and calibration. | "The estimate is the chance of no order in the next 90 days. The model was trained on older months and tested once on later months, and it beats the simple rule score on PR-AUC. It is decision support, not a verdict." |
| 4:20–5:10 | **Executive overview**: open a KPI's *Definition & source*, choose segment **Cafe**, sign in as **Devi (analyst)** and click **Export segment table**. | "Every KPI has a definition, source, window and update time. Analysts see aggregates only, and the export has no customer rows. The export is logged." |
| 5:10–6:00 | Sign in as **Farid (platform admin)** → Integrations → *One table failing* → **Sync now**. Then sign in as **Aisha (org admin)** → **Security & audit**. | "When a CRM table fails, the other tables still sync, the run is marked partial and the overview shows a warning. Aisha sees access failures, alerts and the append-only audit log, and can deactivate a user. That takes effect on the user's next request." |
| 6:00–6:40 | README architecture diagram | "In production, Dynamics is the CRM source with a read-only Entra app user, AWS hosts the API with Secrets Manager, Snowflake holds the governed KPI views, and Firebase handles identity. In this demo those are simulated or replaced, as the README states." |
