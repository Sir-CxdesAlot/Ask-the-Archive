# How Ask the Archive works

A plain-English deep dive into every part of the system: what each piece is, why it exists, how it is set up,
and how the pieces talk to each other. Written for junior developers and for judges.

Everything here is taken from the code in this repository and from the live AWS resources it creates.
Where something is *not* used, this document says so. Resource IDs, the account number and URLs are deliberately
left out; the team keeps clickable console links in a separate, git-ignored file (`CONSOLE-LINKS.md`).

**Contents**

1. [What Ask the Archive is](#1-what-ask-the-archive-is)
2. [Glossary](#2-glossary)
3. [The big picture](#3-the-big-picture)
4. [The AWS services, one by one](#4-the-aws-services-one-by-one)
5. [Inside the Lambda function](#5-inside-the-lambda-function)
6. [Permissions in depth](#6-permissions-in-depth)
7. [The web UI](#7-the-web-ui)
8. [The documents and the generator](#8-the-documents-and-the-generator)
9. [Deploying](#9-deploying)
10. [Testing](#10-testing)
11. [Security choices and known limits](#11-security-choices-and-known-limits)
12. [Troubleshooting FAQ](#12-troubleshooting-faq)
13. [Tough technical questions from judges](#13-tough-technical-questions-from-judges)
14. [Links](#14-links)

---

## 1. What Ask the Archive is

**The problem.** A records company holds thousands of documents for itself and for its clients: HR policies,
price lists, board minutes, a bank's box inventory, a clinic's storage agreement. People need answers from those
documents ("how many leave days do I get?", "which box holds our 2018 vehicle finance files?"), but every person may
only see some of them. A trainee must not see salaries. One client must never see another client's files. Even the
CEO has no business reading a client's records.

Ordinary chatbots get this wrong in one of two ways. Either they are given everything and asked politely not to
reveal some of it (the model can be talked out of that), or they are given nothing useful at all.

**The scenario.** The Document Warehouse (Namibia) stores, scans, retrieves and destroys records, with branches in
Windhoek, Ongwediva and Walvis Bay. All 24 documents in `docs/` are invented sample data. Kalahari Bank and Erongo
Coast Clinic are fictional clients.

**What a user sees.** A dark-red chat page. On the left, a sidebar with the logo, a *New chat* button, recent chats and
a list of demo users. Click a user (for example `trainee.tomas`), type a question, and within a second or two an
answer appears with numbered citations like `[1]`. Each citation is a link to the source document, tagged PDF, XLSX
or MD. Clicking it opens the original file in a resizable panel on the right: a PDF viewer, a spreadsheet table or
formatted text. Ask something you are not allowed to know and you get *"I couldn't find that in the documents you
have access to."* — the same reply as for something that does not exist, so nothing leaks by omission either.

**The core idea in one sentence:** the system decides *which documents a person may see* before any AI is involved,
using the identity in their sign-in token, and the AI only ever reads those documents.

---

## 2. Glossary

| Word | Plain-English meaning |
|---|---|
| **AWS** | Amazon Web Services, the cloud platform everything runs on. |
| **Region** | A physical AWS location. We use `eu-north-1` (Stockholm) and keep a backup copy in `eu-west-1` (Ireland). Data stays in the region you put it in. |
| **Serverless** | You upload code or config; AWS runs it when needed and bills per use. No servers to patch. |
| **S3 / bucket / object / key** | Amazon S3 stores files ("objects") in containers ("buckets"). An object's full path is its "key", e.g. `docs/client-faq.md`. |
| **Prefix** | The folder-like start of a key, e.g. `docs/` or `docs-text/`. |
| **Presigned link** | A temporary URL to a private S3 object, signed with AWS credentials. Anyone holding it can download that one object until it expires (15 minutes here). |
| **Sidecar file** | A small file that sits next to a document and describes it. Ours are `X.metadata.json` (who may see X) and `docs-text/X.txt` (extracted text of a PDF or spreadsheet). |
| **Metadata** | Data about data: a document's title and its access group. |
| **Cognito** | AWS's sign-in service. It stores users, passwords and groups, and issues tokens. |
| **User pool / group / app client** | A Cognito user directory; a named set of users in it; and a registered application allowed to sign users in. |
| **Token / JWT** | After sign-in Cognito returns a JSON Web Token: a signed text blob listing who you are and your groups. Anyone can read it, nobody can alter it without breaking the signature. |
| **ID token** | The JWT that describes the user (username, groups). Ours is sent with every question. |
| **Authorizer** | A gatekeeper in API Gateway that checks the token's signature, issuer, audience and expiry before the request reaches our code. |
| **API Gateway / route** | The managed front door for the API. A route is a method plus path, e.g. `POST /ask`. |
| **HTTP API** | The lighter, cheaper flavour of API Gateway (vs. "REST API"). |
| **CORS** | Browser rule that a page from one website may only call another website's API if that API says it's allowed. "CORS star" (`*`) means any website may call it. |
| **Origin / null origin** | The website a request comes from. A page opened as a local file (`file://`) has origin `null`. |
| **Lambda / handler / cold start** | AWS Lambda runs a function on demand. The handler is the entry point. A cold start is the extra start-up time when a fresh copy is created (about 0.4–0.7 s for ours). |
| **IAM / role / policy / least privilege** | AWS's permission system. A role is an identity a service can take on; a policy lists exactly what it may do. Least privilege means granting only what is needed. |
| **Bedrock** | AWS's service for using AI models without hosting them. |
| **Foundation model / LLM** | A large pre-trained AI model. Nova 2 Lite writes our answers. |
| **Inference profile** | A Bedrock routing name that sends model calls to one of several regions. Our `eu.` profile only uses EU regions. |
| **Embedding / vector** | A list of numbers (1,024 here) that captures a text's meaning. Similar meaning → similar numbers. |
| **Titan Text Embeddings V2** | The Amazon model that turns text into those vectors. |
| **Vector index / S3 Vectors** | A store that can quickly find the vectors closest to a query vector. S3 Vectors is S3's native version. |
| **Cosine similarity / score** | How close two vectors point. Bedrock returns it as a relevance score (higher is closer). |
| **Chunk / chunking / overlap** | Documents are cut into pieces (≤300 tokens each) before embedding; each piece shares 15% with its neighbour so sentences are not cut off. |
| **Token (in AI)** | A word-piece the model counts. Roughly ¾ of an English word. Different from a sign-in token. |
| **Knowledge Base (KB)** | Bedrock's managed retrieval: it chunks documents, embeds them, stores the vectors and searches them. |
| **Ingestion / sync** | The KB job that reads the S3 bucket and (re)indexes new, changed and deleted documents. |
| **RAG** | Retrieval-augmented generation: find relevant text first, then let the model answer only from it. That is what this app does. |
| **Top-k** | How many best-matching chunks the search returns. Ours is 6. |
| **Relevance gate** | Our rule that throws away weak matches before the model sees them. |
| **Hallucination** | A model inventing facts. Our prompt, gate and citations are there to stop it. |
| **Prompt / system prompt** | The instructions sent with the question. The system prompt sets the rules. |
| **Temperature** | Randomness in the model's wording. We use 0 (most predictable). |
| **BM25** | A classic keyword-ranking formula (used by search engines before AI). Our offline fallback. |
| **Extractive answer** | An answer made of sentences copied from the source, no AI writing. Our second fallback. |
| **Stemming / stop words** | Reducing words to a base form ("scanning" → "scan"); ignoring filler words ("the", "of"). |
| **Throttling / quota** | AWS refusing calls above a rate limit. We saw a Nova limit of about 20 requests per minute on this account. |
| **Textract** | AWS's OCR service that reads text out of PDFs and images. |
| **CloudWatch Logs** | Where Lambda's printed output goes; our audit trail. |
| **SSE-S3 / TLS** | Encryption at rest with S3-managed keys (AES-256); encryption in transit (HTTPS). |
| **SheetJS / marked** | Two browser libraries, loaded from a CDN, that render spreadsheets and Markdown. |
| **CDN** | Content delivery network; we load those libraries from cdnjs.cloudflare.com. |

---

## 3. The big picture

```mermaid
flowchart LR
    subgraph Laptop["Presenter's laptop"]
        B["Browser<br/>web/index.html + config.js"]
    end
    subgraph AWS["AWS eu-north-1"]
        C["Amazon Cognito<br/>user pool + groups"]
        G["API Gateway HTTP API<br/>POST /ask (JWT) · POST /public/ask"]
        L["AWS Lambda<br/>ask-archive-ask (app.py)"]
        KB["Bedrock Knowledge Base<br/>ask-archive-kb"]
        T["Titan Text Embeddings V2"]
        V["S3 Vectors index<br/>(1,024-dim, cosine)"]
        N["Nova 2 Lite<br/>via EU inference profile"]
        S3["S3 docs bucket<br/>docs/ + docs-text/"]
        CW["CloudWatch Logs<br/>audit trail"]
    end
    TX["Textract<br/>(eu-west-1, deploy time only)"]

    B -- "1 sign in (username + password)" --> C
    C -- "2 ID token (JWT with groups)" --> B
    B -- "3 question + token" --> G
    G -- "4 verified request + claims" --> L
    L -- "5 search text + group filter" --> KB
    KB -- "embed query" --> T
    KB -- "nearest vectors" --> V
    KB -- "6 top 6 chunks" --> L
    L -- "spreadsheet text / metadata" --> S3
    L -- "7 allowed sources + question" --> N
    N -- "8 answer with [n]" --> L
    L -- "audit line" --> CW
    L -- "9 answer + presigned links" --> B
    B -- "10 open citation (presigned GET)" --> S3
    S3 -. "ingestion reads docs/" .-> KB
    TX -. "PDF text → docs-text/" .-> S3
```

### Walkthrough A: a signed-in user asks a question

Example: `trainee.tomas` asks *"What do I do if the fire alarm goes off?"*

1. **Browser → Cognito (sign-in).** When Tomas is clicked, the page sends one HTTPS request straight to Cognito's
   `InitiateAuth` endpoint with `AuthFlow: USER_PASSWORD_AUTH`, the app client ID, the username and the shared demo
   password from `config.js`. No AWS SDK is used in the browser; it is a plain `fetch`.
2. **Cognito → Browser.** Cognito checks the password and returns tokens. The page keeps only the **ID token** in a
   JavaScript variable (not in storage). That token contains `cognito:username = trainee.tomas` and
   `cognito:groups = [all-staff]`, signed by Cognito.
3. **Browser → API Gateway.** The question is POSTed to `POST /ask` as JSON `{"question": ..., "history": [...]}` with
   header `Authorization: <ID token>`. `history` holds up to the last 3 question/answer pairs of *this* chat.
4. **API Gateway (JWT authorizer).** Before anything else runs, the authorizer checks the token's signature against
   the user pool's public keys, that the issuer is our user pool, that the audience is our app client, and that it
   hasn't expired. If any check fails the request stops with 401 and our code never runs. If it passes, the verified
   claims are attached to the event and Lambda is invoked.
5. **Lambda reads the groups.** `app.py` takes the groups *only* from those verified claims and adds `public`:
   Tomas becomes `["all-staff", "public"]`. Anything the browser says about groups is ignored.
6. **Lambda → Knowledge Base.** It calls Bedrock `Retrieve` with the question text, `numberOfResults: 6`, and a
   filter `access_group IN ["all-staff", "public"]`. The KB embeds the question with **Titan V2**, asks **S3 Vectors**
   for the closest chunks *among those whose metadata matches the filter*, and returns up to 6 chunks with scores.
7. **Lambda checks again and filters for relevance.** It drops any chunk whose group is not in Tomas's groups
   (belt and braces), then applies the relevance gate (section 5). The fire procedure scores about 0.55 and contains
   both "fire" and "alarm", so it survives.
8. **Lambda → Nova 2 Lite.** It sends Nova only the surviving chunks, numbered `Source [1]…`, plus the question and
   strict rules ("answer only from the sources, cite [n], else reply NOT_FOUND"). Temperature 0, max 600 tokens.
   The call goes to the `eu.amazon.nova-2-lite-v1:0` inference profile, which runs in an EU region.
9. **Lambda builds citations.** For each `[n]` Nova used, it creates a 15-minute presigned S3 link to the original
   file (`docs/warehouse-health-safety-fire.md`), writes one audit line to CloudWatch (user, groups, question, what
   was retrieved and cited), and returns `{answer, citations, user, groups, mode: "ai"}`.
10. **Browser renders.** The answer is turned from Markdown into HTML (`marked`), `[1]` becomes a clickable superscript,
    and a citation button with an `MD` badge appears.
11. **Browser → S3 (click the source).** Clicking the citation fetches the presigned URL directly from S3 (no Lambda
    involved), and shows the file in the right-hand panel. After 15 minutes that link stops working.

### Walkthrough B: a logged-out visitor

1. The visitor never signs in, so the page has no token.
2. It calls `POST /public/ask` instead. This route has **no authorizer**.
3. In Lambda, `_groups()` sees the route name and hard-sets the groups to `["public"]`. There is no way for a visitor
   to claim more: the route itself decides.
4. Retrieval is filtered to `access_group = public`, so only the three public documents (client FAQ, services and
   pricing guide, preparing boxes for collection) can ever be found. Everything else works exactly as in walkthrough A.

### Walkthrough C: "what documents can I see?"

1. Tomas types *"give me all the documents i have acess to"* (typo included).
2. Lambda's `_is_catalog()` normalises it ("acess" → "access", "docs" → "documents"), sees only "list my documents"
   vocabulary and no topic word, and decides this is a catalogue request. No AI is involved.
3. Lambda lists `docs/*.metadata.json` from S3 (cached after the first call), keeps the documents whose
   `access_group` is in Tomas's groups, and builds a grouped list ("Everyone (public)", "All staff") with a presigned
   link for each.
4. The browser shows *"Here are the 7 documents you can access:"* with a PDF/XLSX/MD badge next to each item.
   The CEO gets 19, Bank Betty gets 5.

---

## 4. The AWS services, one by one

Costs below are described the way AWS prices them; we did not measure a bill for this project. Check the linked
pricing pages for current rates.

### 4.1 Amazon S3 — the document store

* **What it is.** Object storage: put a file in, get a key back, read it later. Extremely durable and cheap.
* **What we use it for.** One private bucket per region, named `ask-archive-docs-<account-id>-<region>`:
  * `docs/` — the 24 original documents (Markdown, PDF, XLSX) and their 24 `.metadata.json` sidecars (48 objects).
    This is what the Knowledge Base indexes and what citations open.
  * `docs-text/` — 13 plain-text sidecars: extracted text for each of the 7 PDFs and 6 spreadsheets. The Lambda reads
    these for the keyword fallback, the catalogue snippets, and to give the model clean spreadsheet rows.
* **How it's configured** (`deploy.py docs_bucket()`):
  * Block Public Access fully on (all four settings). The bucket cannot be made public by accident.
  * Default encryption at rest: SSE-S3 (AES-256).
  * CORS: `GET` from any origin, all headers, cached 3000 s — so the browser may read presigned links.
  * Each upload sets the right `Content-Type` (`application/pdf`, the XLSX type, `text/markdown`, `application/json`)
    so browsers display or download files properly.
  * Each sync deletes S3 objects whose local file no longer exists (and their text sidecars) so deleted documents
    disappear from search too. Only the `docs/` and `docs-text/` prefixes of this bucket are touched.
* **Why S3.** It is the default source for Bedrock Knowledge Bases, it supports per-object presigned links (so the
  browser can open the *original* file without us building a file server), and it costs very little for small data.
* **Alternatives not used.** A database or file server would add something to run and secure for no gain.
* **Cost model.** Pay per GB stored per month, per request, and for data transfer out. Tiny for ~5 MB of documents.

### 4.2 Amazon Textract — reading the PDFs (deploy time only)

* **What it is.** OCR as a service: it reads text and layout out of PDFs and images.
* **What we use it for.** When `deploy.py` uploads documents, `pdf_text()` sends each PDF to Textract
  `DetectDocumentText`, groups the returned lines into visual rows (so table rows stay together, joined with ` | `),
  and stores the result as `docs-text/<name>.txt`.
* **How it's configured.** Textract has **no endpoint in eu-north-1**, so the script first tries the local region and
  on a connection error falls back to **eu-west-1** (Ireland), sending the PDF bytes directly. The data stays in the EU.
  If Textract fails entirely (for example throttled on a new account), it falls back to `pypdf` on the laptop.
* **Why.** Our own PDFs are generated, but the pipeline should also cope with scanned paper — the company's core
  business is scanning. Textract handles both.
* **Not used at query time.** The Lambda never calls Textract; it reads the stored text.
* **Cost model.** Per page processed. Seven one-page PDFs per deploy.

### 4.3 Amazon Bedrock Knowledge Bases — managed retrieval

* **What it is.** A managed RAG pipeline: point it at an S3 prefix, pick an embedding model and a vector store, and
  it chunks, embeds, stores and searches for you. It also understands `.metadata.json` sidecars and lets you filter
  searches on those fields.
* **What we use it for.** Knowledge base `ask-archive-kb` with one data source, `docs`, reading `docs/` in the bucket.
  The Lambda calls its `Retrieve` API (not `RetrieveAndGenerate`): we want the chunks back so we can filter, gate and
  control the prompt ourselves.
* **How it's configured** (`deploy.py knowledge_base()`, confirmed live):
  * Type `VECTOR`, embedding model **Titan Text Embeddings V2**, 1,024 dimensions, FLOAT32.
  * Storage: **S3 Vectors** (section 4.5).
  * Chunking: **FIXED_SIZE, max 300 tokens, 15% overlap**. Our documents are short; 300-token chunks keep a whole
    policy section or a block of table rows together, and the overlap avoids cutting a sentence in half.
  * Parsing: Bedrock's default parser (no custom parsing configuration).
  * Service role `ask-archive-kb-role` (section 4.11).
  * Last sync: 24 documents scanned, 13 new, 10 deleted (the old Markdown versions), 0 failed.
* **Why.** It removes the most error-prone plumbing (chunking, embedding, keeping the index in step with S3) and it
  supports **metadata filtering at search time**, which is the heart of our permission model.
* **Known quirk.** The default parser flattens an XLSX sheet into one tab-separated stream with no row breaks, so a
  cell can be read against the wrong row. We work around it in the Lambda (section 5, step 9).
* **Cost model.** You pay for the underlying pieces: embedding tokens at ingestion and per query (Titan), vector
  storage and queries (S3 Vectors), and the model you generate with (Nova).

### 4.4 Amazon Titan Text Embeddings V2 — meaning as numbers

* **What it is.** Amazon's embedding model. It turns a piece of text into a vector so that texts with similar
  meaning end up close together.
* **What we use it for.** The KB uses it twice: once per chunk at ingestion, and once per question at search time.
* **How it's configured.** `amazon.titan-embed-text-v2:0`, 1,024 dimensions, float32 (the index must match).
* **Why.** Native to Bedrock, available in eu-north-1 (the deploy preflight checks this), multilingual, and the
  largest dimension option gives the best recall for a small corpus where storage is not a concern.
* **Cost model.** Per input token embedded.

### 4.5 Amazon S3 Vectors — the vector index

* **What it is.** A vector store built into S3: a "vector bucket" holds "indexes" of vectors with metadata, queried
  by similarity. You pay for what you store and query, with no cluster to keep running.
* **What we use it for.** Vector bucket `ask-archive-vectors-<account-id>`, index `docs`: the KB writes every chunk's
  vector plus its metadata (including `access_group` and `title`) here and queries it with the group filter.
* **How it's configured.** float32, 1,024 dimensions, **cosine** distance. `AMAZON_BEDROCK_TEXT` and
  `AMAZON_BEDROCK_METADATA` are marked non-filterable (they are large blobs Bedrock stores for itself); our own
  fields such as `access_group` stay filterable.
* **Why we chose it over OpenSearch Serverless.** OpenSearch Serverless is the classic Bedrock KB vector store, but it
  bills for provisioned capacity units for as long as the collection exists, even when idle. For a hackathon-sized,
  mostly idle demo, a pay-per-use store is far more sensible. S3 Vectors also keeps everything in S3, which we already use.
* **Trade-off.** S3 Vectors is optimised for cost, not ultra-low latency. Our measured end-to-end answers were around
  1–2 s, so this has not mattered.
* **Cost model.** Per GB of vectors stored, per PUT, and per query.

### 4.6 Amazon Bedrock — Nova 2 Lite (the writer)

* **What it is.** Amazon's own fast, low-cost text model family. Nova 2 Lite is the light general-purpose model.
* **What we use it for.** Three small jobs, all through the Bedrock **Converse** API with temperature 0:
  1. **Writing the answer** from the numbered, permission-filtered sources (max 600 output tokens).
  2. **Small talk** ("hello", "what can you do?") with *no documents at all* in the prompt.
  3. **Rewriting vague follow-ups** ("and in Ongwediva?") into a standalone search query (max 60 tokens), only when needed.
* **How it's configured.** Model ID `eu.amazon.nova-2-lite-v1:0`, set on the Lambda as the `MODEL_ID` environment
  variable. That ID is the **EU cross-region inference profile**: the bare model ID has no on-demand throughput in our
  region, and the `eu.` profile routes each call to one of six EU regions (eu-central-1, eu-north-1, eu-south-1,
  eu-south-2, eu-west-1, eu-west-3). Requests never leave the EU.
* **Why Nova 2 Lite.** Lower cost per token than the alternatives, fast, good at following "answer only from these
  sources and cite them" instructions, inside the EU, and it worked on our account from 19 November afternoon onward
  through the `eu.` inference profile.
* **Alternatives and what happened.** Anthropic Claude Haiku 4.5 on Bedrock was the first choice (the deploy
  preflight still lists "Claude-like" options). But on 19 November the new AWS account had a **zero daily Bedrock token
  quota for every text model** — Claude, Nova and Cohere alike — while Titan embeddings worked. That is why the
  keyword (BM25) and extractive fallbacks were built first: the app had to answer without any text model. Google Gemini
  was tried briefly as a workaround outside AWS and then dropped, because the challenge requires AWS. Once Nova became
  usable, we chose Amazon Nova 2 Lite for its lower cost.
* **Limit we hit.** On this account Nova allowed about 20 requests per minute. That is why clear questions skip the
  rewrite call, small talk is detected without the model where possible, and the Lambda has non-AI fallbacks.
* **Cost model.** Per 1,000 input and output tokens. Each answer sends the question, rules and up to 6 short chunks.

### 4.7 Amazon Cognito — who is signing in

* **What it is.** A managed user directory and token issuer.
* **What we use it for.** User pool `ask-archive-users` with 7 users and 7 groups (the 8th access group, `public`, is
  not a Cognito group: it is added by the Lambda to everyone).
* **How it's configured** (`deploy.py cognito()`, confirmed live):
  * Users can only be created by an admin (no self sign-up).
  * Password policy: at least 12 characters, upper, lower and digits.
  * MFA: off (demo).
  * App client `web`: **no client secret** (a browser cannot keep one) and auth flows `ALLOW_USER_PASSWORD_AUTH` and
    `ALLOW_REFRESH_TOKEN_AUTH`. ID tokens use Cognito's default 1-hour lifetime; refresh tokens 30 days (the page does
    not use refresh tokens).
  * Users and group memberships come from `users.json`. All demo users share one generated password, kept in the
    git-ignored `app/demo-passwords.txt`.
* **Why Cognito.** It is the AWS-native way to issue signed tokens with group claims, and API Gateway can verify those
  tokens with no code. That gives us identity we can trust inside the Lambda.
* **Why `USER_PASSWORD_AUTH`.** It is one HTTPS call from the browser, which keeps the demo page a single static file.
  Production would use the hosted login page (section 11).
* **Cost model.** Monthly active users, with a free tier that easily covers a demo.

### 4.8 Amazon API Gateway (HTTP API) — the front door

* **What it is.** A managed HTTPS endpoint that authenticates requests and forwards them to a backend.
* **What we use it for.** API `ask-archive-api`, type **HTTP**, two routes, both sent to the same Lambda
  (`AWS_PROXY` integration, payload format 2.0):
  * `POST /ask` — protected by a **JWT authorizer** named `cognito`: identity source `$request.header.Authorization`,
    audience = our app client, issuer = our user pool.
  * `POST /public/ask` — no authorizer, for logged-out visitors.
* **Other settings.** One `$default` stage with auto-deploy. CORS: origins `*`, methods `POST, OPTIONS`, headers
  `authorization, content-type`. No custom throttling (AWS account defaults apply).
* **Why an HTTP API rather than a REST API.** It has a built-in JWT authorizer (no custom auth code), is simpler to
  set up and is the cheaper API Gateway option. We don't need REST-only features (usage plans, API keys, request
  validation, WAF on the API).
* **Cost model.** Per million requests.

### 4.9 AWS Lambda — the brain

* **What it is.** Runs our Python function on demand; no server to manage.
* **What we use it for.** Function `ask-archive-ask`, one file (`app/lambda/app.py`), handler `app.handler`.
* **How it's configured** (confirmed live): Python 3.12, x86_64, **512 MB memory, 30 s timeout**, zip package.
  Environment variables `KB_ID`, `MODEL_ID`, `DOCS_BUCKET` (optional tuning variables are listed in section 5).
  The zip contains only `app.py`; `boto3` comes with the Lambda runtime, so there are no packaged dependencies.
* **Why one Lambda.** Both routes need the same logic, and the only difference (who the caller is) is decided from
  the event. One small function is easy to read, test and redeploy (`python deploy.py lambda`).
* **Why 512 MB / 30 s.** More memory also means more CPU, which shortens cold starts. 30 s matches API Gateway's
  maximum integration time; the Bedrock clients use short timeouts (5 s connect, 20 s read, 2 attempts) so a stuck
  model call falls back well before that.
* **Measured.** Cold starts in CloudWatch: 0.39–0.69 s of initialisation; full first requests ≈1.5 s worst case.
* **Cost model.** Per request plus per GB-second of run time; free tier covers a demo comfortably.

### 4.10 Amazon CloudWatch Logs — the audit trail

* **What it is.** Central log storage. Anything a Lambda prints lands here.
* **What we use it for.** Log group `/aws/lambda/ask-archive-ask`. Every question produces one JSON line with
  `"audit": true`, the user, their groups, the question, the search text, the mode, the documents retrieved and the
  documents cited. There are also diagnostic lines such as `kb_gate` (how many chunks passed the gate and the top
  score) and `fallback` / `writer_failed` when something degrades.
* **Configured.** Retention is currently "never expire" (the default). A production system would set a retention period.
* **Why.** Who asked what, and which documents they were shown, is exactly what a records company must be able to
  prove. It also makes debugging possible (the fire-alarm fix in section 12 was found from these lines).
* **Cost model.** Per GB ingested and stored.

### 4.11 AWS IAM — who may do what

* **Lambda role `ask-archive-lambda-role`** (trusted by `lambda.amazonaws.com`, one inline policy):
  * write its own logs;
  * `bedrock:Retrieve` on **our knowledge base only**;
  * `bedrock:InvokeModel` (for Nova; inference profiles route across regions, so this is not narrowed to one ARN);
  * `s3:GetObject` on `docs/*` and `docs-text/*` of our bucket only — read-only, no write or delete;
  * `s3:ListBucket` on our bucket, limited to the `docs/` prefix (to list metadata files for the keyword fallback and catalogue).
* **Knowledge base role `ask-archive-kb-role`** (trusted by `bedrock.amazonaws.com`): invoke the Titan embedding
  model, read our bucket, and manage our vector index.
* Both trust policies include an `aws:SourceAccount` condition so only our own account's services can assume them.
* **Presigned links** are signed by the Lambda's role, so a link can only ever open something under `docs/` — the
  role cannot read anything else.
* The deploy script itself runs as a normal IAM user through the `hackathon` CLI profile.
* **Not used:** AWS Secrets Manager, KMS customer-managed keys, Amplify, CloudFront, WAF, DynamoDB, VPCs. None
  were needed for a demo with no stored user data and one static page; section 11 says where a production version
  would add them.

### 4.12 Regions

* **eu-north-1 (Stockholm)** is the live stack. Every service we need — Bedrock Knowledge Bases, S3 Vectors, Titan V2,
  the Nova EU inference profile — is available there, which `deploy.py preflight()` checks before creating anything.
* **eu-west-1 (Ireland)** holds a second, complete copy created earlier (same names, its own `state-eu-west-1.json`).
  It is **stale**: it still has the original 21 Markdown/PDF documents (no spreadsheets) and an older Lambda. It is a
  fallback only and would need `AWS_REGION=eu-west-1 python deploy.py` to catch up.
* **Textract** is the only service missing in eu-north-1; deploy-time PDF text extraction uses eu-west-1.

---

## 5. Inside the Lambda function

`app/lambda/app.py` is about 700 lines of plain Python using only `boto3`. Here is what happens to one request, in order.

1. **Entry and errors.** `handler()` calls `_handle()`. Any AWS error that escapes becomes a JSON error:
   503 *"The AI service is busy"* for throttling/quota errors, 502 otherwise. The details go to the log, never to the user.
2. **Input checks.** The body must be JSON with a non-empty `question` (cut to 1,000 characters), else 400.
3. **Who is asking.** `_groups()`:
   * route `POST /public/...` → user `visitor`, groups `["public"]`;
   * otherwise the verified JWT claims from the authorizer: `cognito:username` and `cognito:groups`, plus `public`.
4. **Conversation history.** `_history()` keeps at most 3 previous turns from the request, each question cut to 300 and
   each answer to 600 characters. It is only used to understand follow-ups — never for permissions.
5. **Intent routing**, cheapest first:
   * **Catalogue** (`_is_catalog`): "what documents can I see?" in any wording, typos tolerated. Answered from S3
     metadata (section 3, walkthrough C). Any topic word ("salary bands", "fire procedure") sends it to search instead.
   * **Small talk** (`_is_smalltalk`): greetings, thanks, "who are you", "what can you do". Nova replies under the
     `CHAT_SYSTEM` rules with **no documents**; if Nova is unavailable a fixed friendly greeting is used.
   * Everything else is a **document question**.
6. **Query rewrite** (`_search_query`). Only for vague follow-ups (pronouns like "it"/"they", or very few topic words,
   and more than 4 words). Nova turns it into a standalone query using the chat history. Clear questions skip this to
   save model calls.
7. **Retrieval** (`_retrieve`). Bedrock `Retrieve`, top 6, filter `access_group IN <groups>`. If the KB is throttled,
   denied, not found, not ready or rejects the request, the code falls back to keyword search (step 12).
8. **Second check and relevance gate** (`_relevant_chunks`).
   * Drop any chunk whose `access_group` is not in the user's groups (in case a filter ever misbehaved).
   * Vector search always returns *something*, even for "hello", so weak matches are removed:
     * score **≥ 0.60** (`KB_STRONG_SCORE`) → keep;
     * score **< 0.45** (`KB_MIN_SCORE`) → drop;
     * in between → keep only if the chunk (plus its title) contains **more than half** of the question's topic terms
       (`KEYWORD_MIN_COVERAGE` = 0.51).
   * These numbers were measured on this archive: small talk and off-topic questions top out around 0.58, real
     sources score 0.55–0.91. Topic terms come from a small stemmer, a stop-word list (including filler verbs such as
     "goes off") and a synonym map ("fee" → "price", "shred" → "destroy", "wage" → "salary").
9. **Group by document and fix spreadsheets.** Chunks are grouped into numbered sources by S3 URI. For **XLSX** sources the
   chunk text is replaced by that spreadsheet's row-structured sidecar (`Box: KB-0009; Location: …; Status: Paper only`),
   because the KB's own parser loses row boundaries. The KB still decides *which* spreadsheet is relevant.
10. **Write the answer** (`_write_answer`). Nova gets `Source [1]: <title>` blocks and the `SYSTEM` rules: answer only
    from the sources, be concise, cite `[n]` after each fact, never use outside knowledge, reply exactly `NOT_FOUND`
    if the sources don't answer, and for "Paper only" files explain how to order scanning or delivery.
    The code then keeps only citation numbers that really exist. If there is a single source and the model cited a
    list-item number by mistake, it is corrected to `[1]`. `NOT_FOUND` or no valid citation → "I couldn't find that…".
11. **Citations.** For each cited source: number, title, S3 key, group, a **900-second presigned link**, and a snippet.
12. **Fallbacks** — so the demo survives a throttled or broken AI:
    * **Extractive** (Nova fails after retrieval worked): pick the 1–2 best allowed sources (score ≥ 0.45 and the
      same >50% term coverage) and return their most relevant sentences, marked *"Sorry, I couldn't reach the AI.
      Here are the source passages."* No AI writing involved.
    * **Keyword BM25** (KB unavailable or returned nothing): load metadata, **filter by group before reading any
      text**, split allowed documents into passages, rank with BM25 (k1 = 1.2, b = 0.75), require a minimum score (2.0)
      and >50% term coverage, take up to 2 documents, then still try Nova to write the answer from them.
13. **No source found.** If nothing was cited, the message goes to the small-talk path (with no documents). If that
    also says `NOT_FOUND`, the user sees *"I couldn't find that in the documents you have access to."* — the same
    message whether the answer doesn't exist or is forbidden.
14. **Audit and reply.** One audit JSON line is printed, then `{answer, citations, user, groups, mode}` is returned.
    `mode` is one of `ai`, `catalog`, `ai-chat`, `greeting`, `extractive`, `keyword`.

**Tunable without code changes** (Lambda environment variables, all optional): `KB_STRONG_SCORE`, `KB_MIN_SCORE`,
`EXTRACTIVE_MIN_SCORE`, `KEYWORD_MIN_SCORE`, `KEYWORD_MIN_COVERAGE`. Required: `KB_ID`, `MODEL_ID`, `DOCS_BUCKET`.

---

## 6. Permissions in depth

### The 8 access groups

| Group | Who | Documents |
|---|---|---|
| `public` | everyone, including logged-out visitors | 3 |
| `all-staff` | every employee | 4 |
| `operations` | warehouse, scanning, retrieval, destruction staff | 5 |
| `sales` | sales consultants | 2 |
| `hr` | Human Resources | 3 |
| `executive` | CEO and directors | 2 |
| `client-kalahari-bank` | Kalahari Bank's own users only | 2 |
| `client-erongo-clinic` | Erongo Coast Clinic's own users only | 3 |

### Demo users (`users.json` → Cognito)

| User | Groups (plus `public`) | Documents visible |
|---|---|---|
| visitor (logged out) | — | 3 |
| trainee.tomas | all-staff | 7 |
| ops.olivia | all-staff, operations | 12 |
| sales.sam | all-staff, sales | 9 |
| hr.helena | all-staff, hr | 10 |
| ceo.chris | all-staff, operations, sales, hr, executive | 19 |
| bank.betty | client-kalahari-bank | 5 |
| clinic.carl | client-erongo-clinic | 6 |

`users.json` is the single source of truth: `deploy.py` creates the Cognito users and groups from it, and
`run_tests.py` uses it to decide what each user may see.

### How a document gets its group

Every document `X` has `X.metadata.json` next to it, in the Bedrock Knowledge Base format:

```json
{ "metadataAttributes": { "access_group": "hr", "allowed_groups": ["hr"], "title": "Salary Bands 2026 - CONFIDENTIAL" } }
```

The KB copies `access_group` onto every chunk's vector, so the search filter works chunk by chunk. A document has
exactly one access group (see section 13 for how we would support several).

### Two layers of checks

1. **At search time:** Bedrock only returns chunks whose `access_group` is in the user's groups. Forbidden text is
   never retrieved, never sent to Nova, and never cited.
2. **After search:** the Lambda re-checks the group of every returned chunk (and every keyword-fallback hit) and drops
   anything that doesn't match.

The catalogue and keyword fallback apply the same filter **before reading any document text**.

### Why not in the browser or in the prompt

* **Not the browser:** anything in the page can be edited by the user. The browser only sends a question and a
  Cognito-signed token; groups are read server-side from the verified token.
* **Not the prompt:** telling a model "don't reveal HR documents" while giving it those documents is not security —
  prompts can be talked around ("ignore previous instructions…"). Here the model simply never receives forbidden text,
  so there is nothing to leak.

### Visitors and clients

A visitor can only use `/public/ask`, whose groups are fixed to `public` by the route. Client groups are separate from
every staff group, including `executive`: the CEO has no client groups, so client files are invisible to him. That
mirrors the real business rule that a client's records belong to the client and only the staff assigned to that job
may handle them.

---

## 7. The web UI

* **Files.** `app/web/index.html` (one file: HTML, CSS and JavaScript), `app/web/logo-mark.png`, and
  `app/web/config.js`, which `deploy.py` writes. Two libraries load from cdnjs: `marked` 12.0.2 (Markdown) and, only
  when a spreadsheet is opened, SheetJS `xlsx` 0.18.5.
* **`config.js`** defines `window.ARCHIVE_CONFIG` with fields `apiUrl`, `region`, `clientId`, `users` and `demoPassword`.
  It is git-ignored because it holds account-specific values and the shared demo password.
* **Signing in.** Clicking a user calls Cognito `InitiateAuth` (`USER_PASSWORD_AUTH`) directly over HTTPS with the
  app client ID. Only the ID token is kept, in memory. Clicking the visitor clears it.
* **Asking.** `fetch(apiUrl + "/ask" or "/public/ask")`, `POST`, headers `content-type: application/json` and, if signed
  in, `Authorization: <ID token>`. Body: the question plus up to 3 earlier turns of the current chat.
* **Rendering.** Markdown → HTML with `marked` (after escaping, so model output cannot inject HTML), `[n]` → clickable
  superscript, a citation button per source with a PDF/XLSX/MD badge, an "AI answer · Nova 2 Lite" label for AI
  answers, an amber notice for fallback answers, and amber text for "couldn't find that".
* **Source panel.** PDFs open in an `<iframe>` viewer plus "Open PDF in a new tab"; XLSX files are fetched, parsed by
  SheetJS and shown as a tidy table (title and note rows span the table, long text columns wrap); Markdown is rendered.
  The panel is resizable by dragging its left edge (320 px to 70% of the window; double-click resets) and its width is
  remembered in `localStorage`.
* **Sidebar and chats.** Collapsible (state remembered in `localStorage`). *Recent chats* are kept **in memory only**,
  per user, and are lost on reload — deliberately, because the demo laptop is shared and one person's questions must
  not be visible to the next person.
* **Why a local web server and not double-clicking the file.** A page opened as `file://` sends `Origin: null`, which
  the API's CORS handling rejects. So the page is served from `http://127.0.0.1:8000` with
  `python -m http.server 8000 --bind 127.0.0.1 --directory app/web` (bound to the laptop only).

---

## 8. The documents and the generator

* **24 documents** in `docs/`: 11 Markdown (procedures, FAQs, how-tos), 7 PDF (formal or signed documents: policies,
  agreements, minutes, the salary register), 6 XLSX (tables: price list, salary bands, financial summary, box
  inventories, retrieval log). Each has a `.metadata.json`.
* **`app/make_docs.py`** builds 12 of the PDFs and spreadsheets from Markdown sources in `app/doc-sources/`, so every fact
  stays identical across formats. PDFs get a letterhead with the logo and the sample-data footer (reportlab); spreadsheets
  get a title row, a red header row, frozen headers, sensible column widths and the footer note (openpyxl). The table
  `DOCS_SPEC` sets each document's format and access group, and the script writes the matching `.metadata.json`.
* **`app/make_salary_register_pdf.py`** builds the one-page salary register PDF, which has its own table layout.
* **Text sidecars** (`docs-text/`) are created by `deploy.py` at upload time: Textract for PDFs, openpyxl for
  spreadsheets (each row becomes `Column: value; Column: value`).

**Adding a document, end to end**

1. Markdown: create `docs/my-doc.md`. PDF/XLSX: add `app/doc-sources/my-doc.md` and an entry in `DOCS_SPEC`, then run
   `python make_docs.py`.
2. For Markdown, create `docs/my-doc.md.metadata.json` with `access_group`, `allowed_groups` and `title`
   (make_docs.py does this for generated files).
3. `cd app && python deploy.py sync` — uploads, removes stale objects, writes text sidecars, re-indexes and waits.
4. Add a question to `test-questions.json` (who should get it, who should be refused) and run `python run_tests.py`.

---

## 9. Deploying

`python deploy.py` (profile `hackathon`, region `eu-north-1` unless `AWS_REGION` is set). Every step checks whether its
resource already exists, so re-running is safe.

| Step | Function | Creates / updates |
|---|---|---|
| 1 | `preflight()` | Checks Titan V2, the Nova model and S3 Vectors are available in the region; stops if not. |
| 2 | `docs_bucket()` | Private bucket, CORS, uploads `docs/` with content types, removes stale objects, writes PDF and XLSX text sidecars. |
| 3 | `vectors()` | Vector bucket and the `docs` index (1,024-dim, cosine). |
| 4 | `knowledge_base()` | KB role, the knowledge base, the `docs` data source (300 tokens / 15%), then a sync. |
| 5 | `cognito()` | User pool, `web` app client, groups and users from `users.json`, the shared demo password. |
| 6 | `lambda_fn()` | Lambda role and policy, then creates or updates the function code and environment. |
| 7 | `api()` | HTTP API, JWT authorizer, the two routes, the `$default` stage, permission for API Gateway to call Lambda. |
| 8 | `web_config()` | Writes `web/config.js`. |

* **`state.json`** (git-ignored) remembers what was created so later runs skip it. Fields: `region`, `bucket`,
  `vector_bucket`, `index_arn`, `kb_id`, `ds_id`, `pool_id`, `client_id`, `lambda_arn`, `api_id`, `api_url`.
  `state-eu-west-1.json` is the same for the backup region.
* **Shortcuts:** `python deploy.py sync` (documents only) and `python deploy.py lambda` (code only).

---

## 10. Testing

| Tool | What it checks | Latest result |
|---|---|---|
| `app/run_tests.py --pace 3` | Every question in `test-questions.json` against the live API: the right user gets an answer citing an expected source; up to two users who should be refused don't get it; small-talk mode and length; exact document counts for catalogue questions. | **131/131 passed, 0 leaks** |
| `app/test_s3_connection.py` | Exactly what the browser does: sign in, ask, download the cited file through its presigned link with a browser `Origin` header, bytes match S3 and the local file; an unsigned link is refused (403); a presigned link edited to point at the salary bands file is refused (403); a visitor asking about salaries and Tomas asking about Project Oryx get nothing. | **10/10 passed** |
| `app/catalog_intent_check.py` | Offline: 19 "which documents can I see" phrasings (with typos) are recognised and 12 content questions are not. | **31/31 passed** |

**How leaks are detected.** For every answer, `run_tests.py` fails the check as a **LEAK** if any cited document's
group is outside the user's groups, *or* if the title of any forbidden document appears anywhere in the answer text.
The test set has 59 questions covering every group, cross-client refusals, unanswerable questions, small talk,
catalogue requests and follow-ups; results are written to `app/test-results.md`.

There is also a headless-browser demo dry run (13 screenshots of the on-stage script in `app/screenshots/demo/`):
every step answered in under 2 seconds.

---

## 11. Security choices and known limits

| Topic | Today | Production would… |
|---|---|---|
| **Shared demo password** | One generated password for all 7 demo users, written into `config.js`, which the browser downloads. Anyone with the page can sign in as any demo user. | Use the Cognito hosted login (OAuth code + PKCE) with per-user passwords and MFA, or SSO with the company directory (for example Microsoft Entra ID via SAML/OIDC). No password in the page. |
| **CORS `*`** | API and bucket accept requests from any origin. Safe-ish because every call still needs a valid token or presigned signature, but broader than needed. | Restrict to the real site's domain. |
| **Hosting** | The page runs from the presenter's laptop. | Host on S3 + CloudFront (or Amplify Hosting) with HTTPS and a custom domain. |
| **Presigned links** | Valid 15 minutes for anyone who has the URL. | Shorter expiry, or stream files through the API with a fresh token check. |
| **MFA** | Off. | On. |
| **Log retention** | Never expires. | A defined retention period that matches the records policy. |
| **Encryption** | S3 encrypted at rest (SSE-S3); all traffic is HTTPS. | Customer-managed KMS keys if required by clients. |
| **IAM** | Narrow, per-resource policies, except `bedrock:InvokeModel` on `*`. | Pin InvokeModel to the specific inference profile and model ARNs. |
| **Rate limiting** | AWS defaults only. | Per-user throttling at API Gateway or WAF. |

---

## 12. Troubleshooting FAQ

**The page shows "couldn't reach the archive service" / a CORS error.** You probably opened `index.html` by
double-clicking (origin `null`). Serve it: `python -m http.server 8000 --bind 127.0.0.1 --directory app/web` and open
`http://127.0.0.1:8000`.

**The first question is slow.** A fresh Lambda copy starts (≈0.4–0.7 s) and the first Bedrock calls warm up. Ask one
throwaway question a few minutes before a demo.

**"The AI service is busy right now."** Bedrock throttled the call (Nova allowed about 20 requests per minute on this
account). Wait a minute. Many questions still answer through the extractive or keyword fallbacks.

**Clicking an old citation gives an error page from S3.** Presigned links expire after 15 minutes. Ask the question
again to get fresh links.

**"I couldn't find that…" for something that *is* in a document you may see.** Check the `kb_gate` line in CloudWatch
for that request: if `kept` is 0 the relevance gate dropped it. That is exactly how we found the fire-alarm bug:
"What do I do if the fire alarm goes off?" scored 0.553 and the words "goes off" diluted the term coverage to 50%.
Filler verbs were added to the stop-word list and it now answers. Rephrasing with the document's own words also helps.

**After editing documents nothing changed.** Run `python deploy.py sync` and wait for `COMPLETE`.

**Wrong region or stale answers.** `run_tests.py` and `test_s3_connection.py` use `state.json` (eu-north-1) unless
`STATE_FILE` says otherwise.

---

## 13. Tough technical questions from judges

### Scaling

**What happens with 1,000 users at once?**
Every part is serverless and scales out by itself: API Gateway, Lambda (one copy per concurrent request), Cognito and
the Knowledge Base. The first real limit would be the **Bedrock model quota** — we saw about 20 requests per minute for
Nova on this new account. For real traffic we would request a quota increase (or use provisioned throughput), and the
Lambda's fallbacks would keep answering from sources while throttled.

**A million documents?**
The design doesn't change: S3 and S3 Vectors are built for very large scale, and the KB indexes incrementally. What
changes is ingestion time and cost (every chunk is embedded once), and the catalogue feature, which lists metadata
with S3 `List` calls and would need an index (for example a small DynamoDB table) instead. The keyword fallback reads
all allowed documents into memory and would also need a real search index at that size.

**Lambda concurrency and cold starts?**
Lambda's default regional concurrency limit is shared across the account; for production we would reserve concurrency
for this function. Measured cold starts were 0.4–0.7 s; provisioned concurrency would remove them if needed.

**Knowledge Base limits?**
Bedrock KBs have service quotas (documents per sync, file size, queries per second). We didn't approach them with 24
documents; at scale we would check the quotas page for our region and split ingestion or request increases.

### Cost at scale

**What grows with usage?**
Per document: Titan embedding tokens at ingestion, S3 and S3 Vectors storage. Per question: one Titan query
embedding, one S3 Vectors query, Nova input tokens (rules + up to 6 chunks + question) and output tokens (≤600),
one Lambda run, one API Gateway request and a log line. We did not measure a bill; the estimate is
`questions × (Nova input + output tokens × Nova price + small fixed per-request costs)` from the public price pages.

**Why S3 Vectors instead of OpenSearch Serverless?**
OpenSearch Serverless charges for capacity units for as long as the collection exists, even when nobody is asking
anything. S3 Vectors charges per stored GB and per query, which suits a small, bursty workload. If we needed
hybrid keyword+vector search or very low latency at high volume, OpenSearch would become worth it.

### Reliability

**What if Bedrock or Nova is down or throttled?**
The Bedrock clients retry twice with short timeouts. If retrieval fails, the Lambda runs a BM25 keyword search over the
user's allowed documents; if Nova fails, it returns extractive sentences from the sources with a clear notice. Small
talk falls back to a fixed greeting. Permissions are enforced the same way on every path.

**Is there a multi-region backup?**
Yes, a full second stack in eu-west-1 — but it is **stale** (older documents and Lambda). Switching is a config change
plus `AWS_REGION=eu-west-1 python deploy.py` to bring it up to date. There is no automatic failover.

### Re-indexing

**What happens when a document changes or is deleted?**
`python deploy.py sync` uploads changes, deletes S3 objects whose local file is gone (with their text sidecars) and
runs a KB ingestion job that adds, updates and removes vectors. For our 24 documents it completed within a few minutes
in our runs (not formally timed). Until the job finishes, answers use the previous version.

**How would you automate it?**
We didn't build it. We would trigger a small Lambda from S3 event notifications (or EventBridge) on `docs/` changes that
starts an ingestion job, debounced so a batch upload causes one sync.

### Permissions model

**Why groups and not per-user lists?**
Access in a records business follows roles and clients, not individuals. Groups keep the metadata small, map directly
to Cognito groups in the token, and make "who can see this?" auditable. Per-user exceptions could be added as extra
groups.

**Can a document belong to several groups?**
Not today: each document has one `access_group`. The metadata already carries an `allowed_groups` list; we would switch
the KB filter to a list-membership filter on that field and update the second check — a small change we haven't built.

**Departments, hierarchies, per-section access?**
Hierarchies can be expressed by giving senior roles more groups (the CEO already has five). Per-section access would mean
splitting a document into separately tagged documents, because the filter works at chunk level from document metadata.

**What if someone's access is revoked mid-session?**
Group changes take effect at the next sign-in; an existing ID token stays valid until it expires (Cognito default:
1 hour). For faster revocation we would shorten token lifetime and/or check group membership in the Lambda on each request.

**Why is the filter in retrieval and not in the prompt?**
Because the model never sees forbidden text, there is nothing to leak, no matter how the question is phrased.
Prompt instructions alone can be bypassed.

### Security

**The demo password is in config.js. Isn't that a hole?**
For the demo, yes: anyone with the page can sign in as any demo user. It is a deliberate shortcut for a shared laptop.
Real use would be per-user accounts through the Cognito hosted login with MFA, or SSO with the client's identity
provider (for example Entra ID), and no password in the page.

**Prompt injection and adversarial questions?**
A user can try to trick the model, but the model only receives documents the user is already allowed to read, so the
worst case is a badly worded answer about permitted content. Model output is HTML-escaped before display, and the
documents themselves are written by the company, not by users.

**Can a presigned link leak?**
Someone who gets a link can open that one file for up to 15 minutes. The link can't be edited to reach another file
(our test confirms a 403), and the signing role can only read `docs/`. Shorter expiry or proxying downloads would reduce this.

**CORS star?**
It allows any website to *call* the API, but every call still needs a valid Cognito token (or only gets public
documents). We would restrict it to the real domain in production.

**Audit and least privilege?**
Every question is logged with user, groups and cited documents. The Lambda role is read-only on two S3 prefixes and can
query only our knowledge base; the one broad permission is `bedrock:InvokeModel`, which we would pin to the model ARNs.

**Encryption?**
At rest: S3 SSE-S3 (AES-256); Bedrock and S3 Vectors encrypt stored data by default. In transit: every hop is HTTPS.

### Data residency and privacy

**Where does the data live, and why eu-north-1?**
All storage and compute are in eu-north-1; Textract (deploy time only) uses eu-west-1. Nova is called through the
`eu.` inference profile, which only routes to EU regions. eu-north-1 was chosen because every service we need is there.

**Namibian data protection?**
We haven't done a legal review. A production rollout would need one against Namibian data-protection requirements and
each client's contract. EU hosting, audit logs and strict access control make that conversation easier, but don't
replace it.

**Does the model provider train on our data?**
AWS states that Amazon Bedrock does not use prompts or outputs to train models and does not share them with model
providers (see the Bedrock data protection link in section 14).

### Accuracy

**How do you stop hallucinations?**
Three layers: the relevance gate removes weak matches, the prompt says to answer only from the numbered sources or
reply `NOT_FOUND`, and every fact must carry a citation — answers without a valid citation become "couldn't find that".
Users can click every citation to check.

**Ambiguous questions and multi-document answers?**
The model may combine up to 6 chunks from several documents and cites each. For genuinely ambiguous questions the prompt
allows one short "You can also ask about …" line instead of guessing.

**How did you measure accuracy, and isn't your test set biased?**
59 questions written by the team, scored automatically (right source cited, right refusals, no leaks): 131/131 checks
pass. The bias risk is real — we wrote the questions knowing the documents. An independent evaluation would use
questions written by people who haven't seen the code, real staff phrasing, a held-out set, and human grading of
answer quality, not just of citations.

### Engineering choices

**Why no LangChain or similar framework?**
The flow is short (classify, retrieve, filter, write, cite) and permissions must be obvious to reviewers. Plain
`boto3` keeps it to one readable file with no packaged dependencies.

**Why an HTTP API rather than a REST API?**
Native JWT authorizer, simpler and cheaper; we don't need REST-only features.

**Why Python and one Lambda?**
Python is the most common language for this kind of work and `boto3` ships with the Lambda runtime. One function keeps
every rule in one place; both routes share the same logic.

**Why no database?**
There is no state to keep: documents and metadata live in S3, vectors in S3 Vectors, users in Cognito, and chat
history only in the browser's memory (on purpose, for the shared laptop).

**Why is the page served locally?**
Speed of iteration during a 30-hour hackathon. Production hosting would be S3 + CloudFront with a custom domain.

### Known weaknesses (honest list)

* Shared demo password delivered to the browser.
* One access group per document.
* Hand-tuned thresholds and English-only word lists (stop words, synonyms, small-talk patterns).
* Team-written test set; no independent evaluation.
* eu-west-1 backup is stale and failover is manual.
* No automatic re-indexing on upload.
* Logs never expire; no per-user rate limiting; CORS `*`; MFA off.
* Catalogue and keyword fallback read metadata/text with S3 calls and won't scale to very large archives without an index.
* The "AI answer · Nova 2 Lite" label in the UI is fixed text, not read from the API.

---

## 14. Links

**Project:** GitHub repository — <https://github.com/Sir-CxdesAlot/Ask-the-Arxhive>

**AWS services used**

| Service | Product page | Documentation |
|---|---|---|
| Amazon S3 | <https://aws.amazon.com/s3/> | <https://docs.aws.amazon.com/AmazonS3/latest/userguide/Welcome.html> |
| S3 presigned URLs | | <https://docs.aws.amazon.com/AmazonS3/latest/userguide/ShareObjectPreSignedURL.html> |
| Amazon S3 Vectors | <https://aws.amazon.com/s3/features/vectors/> | <https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors.html> |
| Amazon Bedrock | <https://aws.amazon.com/bedrock/> | <https://docs.aws.amazon.com/bedrock/latest/userguide/what-is-bedrock.html> |
| Bedrock Knowledge Bases | <https://aws.amazon.com/bedrock/knowledge-bases/> | <https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base.html> |
| KB metadata filtering | | <https://docs.aws.amazon.com/bedrock/latest/userguide/kb-test-config.html> |
| Titan Text Embeddings | <https://aws.amazon.com/bedrock/amazon-models/titan/> | <https://docs.aws.amazon.com/bedrock/latest/userguide/titan-embedding-models.html> |
| Amazon Nova | <https://aws.amazon.com/ai/generative-ai/nova/> | <https://docs.aws.amazon.com/nova/latest/userguide/what-is-nova.html> |
| Cross-region inference | | <https://docs.aws.amazon.com/bedrock/latest/userguide/cross-region-inference.html> |
| Bedrock data protection | | <https://docs.aws.amazon.com/bedrock/latest/userguide/data-protection.html> |
| Amazon Textract | <https://aws.amazon.com/textract/> | <https://docs.aws.amazon.com/textract/latest/dg/what-is.html> |
| Amazon Cognito | <https://aws.amazon.com/cognito/> | <https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pools.html> |
| API Gateway HTTP APIs | <https://aws.amazon.com/api-gateway/> | <https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api.html> |
| HTTP API JWT authorizers | | <https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-jwt-authorizer.html> |
| AWS Lambda | <https://aws.amazon.com/lambda/> | <https://docs.aws.amazon.com/lambda/latest/dg/welcome.html> |
| Amazon CloudWatch Logs | <https://aws.amazon.com/cloudwatch/> | <https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/WhatIsCloudWatchLogs.html> |
| AWS IAM | <https://aws.amazon.com/iam/> | <https://docs.aws.amazon.com/IAM/latest/UserGuide/introduction.html> |
| Regional services list | | <https://aws.amazon.com/about-aws/global-infrastructure/regional-product-services/> |

**Pricing pages:** <https://aws.amazon.com/bedrock/pricing/> · <https://aws.amazon.com/s3/pricing/> ·
<https://aws.amazon.com/lambda/pricing/> · <https://aws.amazon.com/api-gateway/pricing/> ·
<https://aws.amazon.com/cognito/pricing/> · <https://aws.amazon.com/textract/pricing/> ·
<https://aws.amazon.com/cloudwatch/pricing/>

**Libraries:** marked — <https://marked.js.org/> · SheetJS — <https://sheetjs.com/> · reportlab —
<https://www.reportlab.com/> · openpyxl — <https://openpyxl.readthedocs.io/> · boto3 —
<https://boto3.amazonaws.com/v1/documentation/api/latest/index.html>

**Console links to our own resources:** see `CONSOLE-LINKS.md` (kept out of git because it contains account-specific IDs).
