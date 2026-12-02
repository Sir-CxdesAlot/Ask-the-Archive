# Ask the Archive

**🥈 2nd place at The Innovation Challenge 2026**, a 30-hour hackathon in Windhoek, Namibia, hosted by
The Document Warehouse and AWS User Group Windhoek (19 to 20 November 2026). Built by team **De' Coders**.

Ask the Archive is a permission-aware document assistant for The Document Warehouse. Staff and clients ask questions in
plain language and get short answers with citations, drawn only from the documents their role may see.
All documents are invented sample data; Kalahari Bank and Erongo Coast Clinic are fictional clients.

## The challenge

All teams got the same brief, revealed when the clock started: *build an AI assistant for a collection of documents.*
It had to do three things:

| Goal | How Ask the Archive meets it |
|---|---|
| **Plain language:** answers read like a colleague's reply, not search results | Amazon Nova 2 Lite writes a short answer from the matching passages |
| **Linked to sources:** every answer points back to the documents it came from | Each fact carries a `[n]` citation that opens the original PDF, spreadsheet or text file |
| **Respects access:** people only see what they're allowed to see | The user's groups become a search filter *before* any AI runs, so the model never reads a document the user may not see |

Solutions had to run on AWS, were tested on a question set and judged on a working demo. The judging criteria were
problem framing, a tangible solution, smart use of technology, teamwork and presentation.

Our core idea was **permissions first, AI second**. Most chatbots are handed every document and asked to keep the
secrets, and they can be talked out of it. Here the filter runs before the search, so there is nothing to leak.
"Not allowed" and "doesn't exist" also get the same reply.

**Results:** 11 AWS services and no servers to manage. 131 of 131 checks passed on 59 test questions run against the
live system, with 0 permission leaks, across 24 documents and 8 permission groups. Data stayed in the EU (Stockholm).

**New here or judging?** Read [HOW-IT-WORKS.md](HOW-IT-WORKS.md): a plain-English deep dive into every service,
the request flow, the permission model, the design choices and likely judge questions.
The pitch deck we presented is in [pitch/](pitch/).

![Ask the Archive answering a question with a citation](app/screenshots/demo/03-step2-citation.png)

## Try it

There are two ways to run it. The offline demo is free and needs no AWS account.

### 1. Offline demo (free, about 1 minute)

The web UI has a built-in demo mode that runs entirely in your browser. Pick a demo user, ask a question and see
which documents that user is allowed to get answers from. Instead of the AI it uses the same keyword search the
Lambda falls back to, so answers are the matching passages from the documents rather than a written reply.

**Locally:** clone the repo and serve the repo root (the demo reads `docs/` directly):

```
python -m http.server 8000
```

Then open <http://localhost:8000/app/web/>.

**On GitHub Pages:** fork the repo, open **Settings > Pages**, set the source to "Deploy from a branch",
choose `main` and `/ (root)`, then save. After a minute your demo is live at
`https://<your-username>.github.io/<repo-name>/`.

Try these questions:

| User | Question | What happens |
|---|---|---|
| visitor | How much does it cost to store a box? | Answered from the public pricing guide |
| trainee.tomas | What was decided about Project Oryx? | Refused: board minutes are executive only |
| ceo.chris | What was decided about Project Oryx? | Answered, with a citation to the minutes |
| bank.betty | What is in box KB-0009? | Answered from Kalahari Bank's own index |
| clinic.carl | What is in box KB-0009? | Refused: that is another client's file |
| anyone | Give me all the documents I have access to | Lists only that user's documents |

In the demo the permission filter runs in your browser and every document is a public file in this repo,
so it only *shows* the behaviour. In the AWS version the filter runs in the Lambda on the verified sign-in
token and the documents sit in a private S3 bucket. All documents are invented sample data.

If you have deployed to AWS, add `?demo` to the URL to use the offline demo anyway.

### 2. Full version on your own AWS account

This deploys the real thing: Bedrock knowledge base, Nova 2 Lite answers, Cognito sign-in, Lambda and API Gateway.
See [Setup](#setup) below. It runs on pay-per-use services, so cost is low while idle, but it is **not free**.
Run the teardown when you are done:

```
bash app/teardown.sh
```

It deletes everything `deploy.py` created (API, Lambda, knowledge base, vector index, Cognito pool, S3 bucket,
log groups and IAM roles) in the regions listed in `REGIONS` (default `eu-north-1 eu-west-1`). It leaves IAM
users and your account alone. Afterwards delete `app/state*.json` and `app/web/config*.js`, which point at the
deleted resources.

## Architecture

- **Web UI** (`app/web/index.html`): one static page. Signs in with Cognito and calls the API.
- **API Gateway** (HTTP API): `POST /ask` requires a Cognito JWT, `POST /public/ask` is for logged-out visitors.
- **Lambda** (`app/lambda/app.py`): reads the user's groups from the verified token only, searches the Bedrock
  Knowledge Base with a filter on those groups, and has Nova 2 Lite write the answer from the allowed sources.
  If Bedrock is throttled it falls back to an extractive answer or a BM25 keyword search over the same allowed documents.
- **Knowledge Base**: Bedrock with Titan embeddings and an S3 Vectors index over `docs/` in a private S3 bucket.
  Each document has a `.metadata.json` sidecar whose `access_group` drives the filter.
- **Citations** open the original file (PDF, XLSX or Markdown) through a 15-minute presigned S3 link.
- Every question is logged to CloudWatch with the user, their groups and the cited documents.

## Layout

```
docs/                    the archive: .md, .pdf, .xlsx, each with a .metadata.json
users.json               demo users and their groups
test-questions.json      test set: expected sources, who should be answered and who refused
app/
  deploy.py              builds or updates the whole stack (safe to re-run)
  lambda/app.py          the API handler
  teardown.sh            deletes everything deploy.py created
  web/index.html         the UI, with logo-mark.png (deploy.py writes web/config.js next to it;
                         without config.js the UI runs the offline demo)
  web/demo-index.json    document text for the offline demo (built by make_demo_index.py)
  make_demo_index.py     rebuilds web/demo-index.json from docs/
  doc-sources/           Markdown sources for the generated PDF and XLSX docs
  make_docs.py           builds the PDF and XLSX docs from doc-sources/
  make_salary_register_pdf.py   builds the salary register PDF
  run_tests.py           scores test-questions.json against the live API
  test_s3_connection.py  checks citation downloads and that the bucket stays private
  catalog_intent_check.py  offline check of the "which documents can I see?" intent
  screenshots/           UI screenshots
```

## Setup

Python 3.12+ and an AWS profile with access to Bedrock (Nova 2 Lite, Titan embeddings),
S3 Vectors, Cognito, Lambda and API Gateway. The scripts use the profile `hackathon` and region `eu-north-1`
unless you set `AWS_PROFILE` and `AWS_REGION`. In the Bedrock console, make sure model access is enabled for
Nova 2 Lite and Titan Text Embeddings V2 in your region.

```
pip install boto3 openpyxl reportlab pypdf
cd app
python deploy.py
```

`deploy.py` writes `state.json`, `demo-passwords.txt` and `web/config.js`. These are local only and git-ignored.

Day to day:

```
python make_docs.py        # after editing doc-sources/
python make_demo_index.py  # after changing docs/: refresh the offline demo
python deploy.py sync      # after changing docs/: upload, remove stale objects, re-index
python deploy.py lambda    # after editing lambda/app.py
```

To run the UI, serve `app/web` over HTTP (a `file://` page is rejected by the API's CORS):

```
python -m http.server 8000 --bind 127.0.0.1 --directory app/web
```

## Tests

```
cd app
python run_tests.py --pace 3      # full set; --demo for the on-stage questions only
python test_s3_connection.py
python catalog_intent_check.py    # offline, no AWS calls
```

`run_tests.py` fails a check as a leak if an answer cites, or names, a document outside the user's groups.
Results go to `test-results.md` and `test-s3-results.md`.

## Demo users

All demo users share one password, stored in `app/demo-passwords.txt`.

| User | Groups (everyone also gets `public`) |
|---|---|
| visitor (logged out) | public only |
| trainee.tomas | all-staff |
| ops.olivia | all-staff, operations |
| sales.sam | all-staff, sales |
| hr.helena | all-staff, hr |
| ceo.chris | all-staff, operations, sales, hr, executive |
| bank.betty | client-kalahari-bank |
| clinic.carl | client-erongo-clinic |

Client documents are visible only to that client's group, not even to the CEO.

On-stage demo: Tomas asks about leave days and Project Oryx (refused); Chris asks about Project Oryx (answered);
Betty asks about home loan retention and the 2018 vehicle finance files, then about the Erongo clinic (refused).
