# Ask the Archive

A permission-aware document assistant for The Document Warehouse (Namibia). Staff and clients ask questions in plain
language and get short answers with citations, drawn only from the documents their role may see.
All documents are invented sample data; Kalahari Bank and Erongo Coast Clinic are fictional clients.

**New here or judging?** Read [HOW-IT-WORKS.md](HOW-IT-WORKS.md): a plain-English deep dive into every service,
the request flow, the permission model, the design choices and likely judge questions.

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
  web/index.html         the UI, with logo-mark.png (deploy.py writes web/config.js next to it)
  doc-sources/           Markdown sources for the generated PDF and XLSX docs
  make_docs.py           builds the PDF and XLSX docs from doc-sources/
  make_salary_register_pdf.py   builds the salary register PDF
  run_tests.py           scores test-questions.json against the live API
  test_s3_connection.py  checks citation downloads and that the bucket stays private
  catalog_intent_check.py  offline check of the "which documents can I see?" intent
  screenshots/           UI screenshots
```

## Setup

Python 3.12+ and an AWS profile named `hackathon` with access to Bedrock (Nova 2 Lite, Titan embeddings),
S3 Vectors, Cognito, Lambda and API Gateway. Default region is `eu-north-1`.

```
pip install boto3 openpyxl reportlab pypdf
cd app
python deploy.py
```

`deploy.py` writes `state.json`, `demo-passwords.txt` and `web/config.js`. These are local only and git-ignored.

Day to day:

```
python make_docs.py        # after editing doc-sources/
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
