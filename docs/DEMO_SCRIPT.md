# Demo script (about 7 minutes)

Follows the timing in the project guide. Everything shown is fictional.

**Before you start**

1. Start Ollama (model `gemma3:1b`) and run `python run_demo.py` (demo sign-in, overview charts from Snowflake,
   http://127.0.0.1:8813). Without a Snowflake account use `python run_demo.py --local`.
2. Open two tabs in a full-size browser window: the AWS staging URL (signed out) and http://127.0.0.1:8813.
3. Record with the Windows Snipping Tool (**Win + Shift + R**, choose the browser window, microphone on).
4. The AI brief takes up to a minute on a laptop: keep talking, or pause the recording and resume.

| Time | Do this | Say this |
|---|---|---|
| 0:00–0:40 | **AWS tab.** Sign-in page, then **Continue with Google**, land on the Executive overview. | "Customer facts are spread over the CRM, the ERP and inboxes. This workspace brings the approved parts together for sales, support and managers. This copy runs on AWS Lambda in Singapore and I signed in with Firebase. The data is synthetic and the CRM is simulated." |
| 0:40–1:30 | **Local tab.** Click **Ben (sales manager)**. Sign out, click **Chen (support agent)**, open Customers. | "The server checks a signed token, then reads the role and organization from its own records, not from the sign-in provider. Chen sees only the customers assigned to him. Typing another customer's number in the URL gives 'not found', and the attempt is logged." |
| 1:30–2:30 | Sign in as **Ben**. Customers → search **A0099** → open the profile. Point at orders, opportunities, cases, the timeline and the **CRM record** links. | "One page combines the CRM account, opportunities, cases and activities with ERP orders. Every record links back to its source." |
| 2:30–3:30 | Click **Generate customer brief** (wait). Click a source chip. Open **AI insights**. | "Numbers in the brief are written by code. The local AI only summarises the messages, and each sentence must cite a record of this customer, or it is dropped. Labels show confidence and model version, and anyone can flag a wrong one. When I checked by hand, 20 of 23 AI sentences were accurate." |
| 3:30–4:20 | Profile: churn card. AI insights: churn table and calibration. | "The estimate is the chance of no order in the next 90 days. The model was trained on older months and tested once on later months, and it beats the simple rule score on PR-AUC, 0.93 against 0.90. It is decision support, not a verdict." |
| 4:20–5:10 | **Executive overview**: open a KPI's *Definition & source*, choose segment **Cafe**. Sign in as **Devi (analyst)** and click **Export segment table**. | "Every KPI has a definition, source, window and update time. These charts come from Snowflake views through a read-only role that cannot see the raw tables. Analysts see aggregates only, and the export is logged." |
| 5:10–6:10 | Sign in as **Farid (platform admin)** → **Integrations**. Point at *Analytics warehouse*. Choose **One table failing** → **Sync now**, then **A customer is deleted in the CRM** → **Sync now**. Then sign in as **Aisha (org admin)** → **Security & audit**. | "Snowflake shows the role and the credits used against a hard monthly cap. When a CRM table fails, the others still sync and the run is marked partial. When a customer is deleted in the CRM, the next sync removes it here too, with its scores. Aisha sees access failures, alerts and the append-only audit log." |
| 6:10–7:00 | README: architecture and the *Real vs simulated* table. | "Firebase handles sign-in, FastAPI runs on AWS Lambda with Secrets Manager, a budget alarm and a nightly retention job, and Snowflake holds the governed KPI views. Only Dynamics 365 is simulated: connecting the real one needs a Microsoft tenant and a read-only Entra app user." |

Reset afterwards: `python build_demo.py` rebuilds the local demo data (the deleted customer comes back).
