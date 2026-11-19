"""Deploy Ask the Archive to AWS. Safe to re-run: finished steps are recorded in state.json and skipped.

python deploy.py           # everything (profile "hackathon", region eu-north-1)
python deploy.py sync      # re-upload docs/ and re-index the knowledge base
python deploy.py lambda    # redeploy lambda/app.py
"""

import io
import json
import os
import pathlib
import secrets
import string
import sys
import time
import zipfile

import boto3
from botocore.exceptions import ClientError

PROFILE = os.environ.get("AWS_PROFILE", "hackathon")
REGION = os.environ.get("AWS_REGION", "eu-north-1")
# Nova 2 Lite through the EU cross-region inference profile; the bare model ID has no on-demand throughput.
MODEL_ID = os.environ.get("MODEL_ID", "eu.amazon.nova-2-lite-v1:0")
EMBED_MODEL = "amazon.titan-embed-text-v2:0"
P = "ask-archive"
RSUF = "" if REGION == "eu-north-1" else f"-{REGION}"  # IAM roles are global: one set per region
TEXTRACT_FALLBACK_REGION = "eu-west-1"  # no Textract endpoint in eu-north-1; stay inside the EU
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
DOCS = ROOT / "docs"
STATE_FILE = HERE / os.environ.get("STATE_FILE", "state.json")
PW_FILE = HERE / "demo-passwords.txt"

sess = boto3.Session(profile_name=PROFILE, region_name=REGION)
ACCT = sess.client("sts").get_caller_identity()["Account"]
iam = sess.client("iam")
s3 = sess.client("s3")
state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
state["region"] = REGION


def save():
    STATE_FILE.write_text(json.dumps(state, indent=2))


def step(name):
    print(f"\n=== {name} ===", flush=True)


def role(name, service, policy):
    """Create or update an IAM role for `service` with one inline policy."""
    try:
        arn = iam.get_role(RoleName=name)["Role"]["Arn"]
    except iam.exceptions.NoSuchEntityException:
        trust = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"Service": service},
                    "Action": "sts:AssumeRole",
                    "Condition": {"StringEquals": {"aws:SourceAccount": ACCT}},
                }
            ],
        }
        arn = iam.create_role(RoleName=name, AssumeRolePolicyDocument=json.dumps(trust))["Role"]["Arn"]
        time.sleep(10)
    iam.put_role_policy(RoleName=name, PolicyName="inline", PolicyDocument=json.dumps(policy))
    return arn


def retry_on_role_propagation(create):
    for attempt in range(6):
        try:
            return create()
        except ClientError as e:
            if "role" in str(e).lower() and attempt < 5:
                print("waiting for IAM role to propagate...")
                time.sleep(10)
                continue
            raise


def access_group(doc):
    return json.loads((DOCS / f"{doc.name}.metadata.json").read_text())["metadataAttributes"]["access_group"]


def demo_password():
    return PW_FILE.read_text().split("password: ", 1)[1].split()[0]


# ---------------------------------------------------------------------------- preflight


def preflight():
    step(f"Preflight in {REGION} (account {ACCT}, profile {PROFILE})")
    br = sess.client("bedrock")
    ids = {m["modelId"] for m in br.list_foundation_models()["modelSummaries"]}
    ok = True
    if EMBED_MODEL not in ids:
        print(f"!! {EMBED_MODEL} is not available in {REGION}")
        ok = False
    try:
        summaries = br.list_inference_profiles(maxResults=1000)["inferenceProfileSummaries"]
        profiles = {p["inferenceProfileId"] for p in summaries}
    except ClientError:
        profiles = set()
    if MODEL_ID not in profiles and MODEL_ID not in ids:
        options = sorted(p for p in profiles | ids if "claude" in p)
        print(f"!! Model {MODEL_ID} not found in {REGION}. Claude-like options:", options)
        ok = False
    try:
        sess.client("s3vectors").list_vector_buckets()
    except Exception as e:  # noqa: BLE001
        print(f"!! S3 Vectors not usable in {REGION}: {e}")
        ok = False
    if not ok:
        sys.exit("Preflight failed. Fix the above (or set AWS_REGION=eu-west-1 / MODEL_ID=...) and re-run.")
    print("OK")


# ---------------------------------------------------------------------------- documents


def content_type(name):
    if name.endswith(".json"):
        return "application/json"
    if name.endswith(".pdf"):
        return "application/pdf"
    if name.endswith(".xlsx"):
        return XLSX_TYPE
    if name.endswith(".md"):
        return "text/markdown; charset=utf-8"
    return "text/plain; charset=utf-8"


def docs_bucket():
    step("S3 docs bucket + upload")
    b = state.get("bucket") or f"{P}-docs-{ACCT}-{REGION}"
    try:
        s3.head_bucket(Bucket=b)
    except ClientError:
        kw = {} if REGION == "us-east-1" else {"CreateBucketConfiguration": {"LocationConstraint": REGION}}
        s3.create_bucket(Bucket=b, **kw)
        s3.put_public_access_block(
            Bucket=b,
            PublicAccessBlockConfiguration={
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            },
        )
    # The browser opens citations through short-lived presigned links.
    s3.put_bucket_cors(
        Bucket=b,
        CORSConfiguration={
            "CORSRules": [
                {
                    "AllowedMethods": ["GET"],
                    "AllowedOrigins": ["*"],
                    "AllowedHeaders": ["*"],
                    "MaxAgeSeconds": 3000,
                }
            ]
        },
    )
    local = set()
    for f in sorted(DOCS.iterdir()):
        if f.is_file():
            s3.upload_file(str(f), b, f"docs/{f.name}", ExtraArgs={"ContentType": content_type(f.name)})
            local.add(f"docs/{f.name}")
    state["bucket"] = b
    save()
    print(f"{b}: uploaded {len(local)} files")
    remove_stale(b, local)
    pdf_text()
    xlsx_text()


def remove_stale(bucket, local):
    """Delete docs (and their text sidecars) that no longer exist locally, so the next sync drops them."""
    sidecars = {
        f"docs-text/{k[len('docs/') :].rsplit('.', 1)[0]}.txt" for k in local if k.endswith((".pdf", ".xlsx"))
    }
    for prefix, keep in (("docs/", local), ("docs-text/", sidecars)):
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
            for o in page.get("Contents", []):
                if o["Key"] not in keep:
                    s3.delete_object(Bucket=bucket, Key=o["Key"])
                    print(f"removed stale s3://{bucket}/{o['Key']}")


def upload_text(doc, text, how):
    """Store extracted text as docs-text/<name>.txt; the Lambda's keyword search reads it."""
    group = access_group(doc)
    key = f"docs-text/{doc.stem}.txt"
    s3.put_object(
        Bucket=state["bucket"],
        Key=key,
        Body=text.encode("utf-8"),
        ContentType="text/plain; charset=utf-8",
        Metadata={"access-group": group, "source": f"docs/{doc.name}"},
    )
    print(f"{doc.name}: {len(text)} chars via {how} -> s3://{state['bucket']}/{key} (group {group})")


def xlsx_lines(path):
    """Flatten each sheet: one header row, then table rows as "Column: value; ..."; single cells stay plain."""
    from openpyxl import load_workbook

    wb = load_workbook(str(path), read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        header = None
        for row in ws.iter_rows(values_only=True):
            cells = ["" if v is None else str(v).strip() for v in row]
            filled = [c for c in cells if c]
            if not filled:
                continue
            if len(filled) == 1:
                out.append(filled[0])
            elif header is None:
                header = cells
            else:
                out.append(
                    "; ".join(
                        f"{header[i] or f'Column {i + 1}'}: {c}"
                        for i, c in enumerate(cells)
                        if c and i < len(header)
                    )
                )
    return "\n".join(out)


def xlsx_text():
    for f in sorted(DOCS.glob("*.xlsx")):
        upload_text(f, xlsx_lines(f), "openpyxl")


def textract_rows(blocks):
    """Textract LINE blocks to text; lines on the same visual row are joined with " | "."""
    lines = sorted(
        (b for b in blocks if b["BlockType"] == "LINE"),
        key=lambda b: (b["Geometry"]["BoundingBox"]["Top"], b["Geometry"]["BoundingBox"]["Left"]),
    )
    rows = []
    for ln in lines:
        box = ln["Geometry"]["BoundingBox"]
        mid = box["Top"] + box["Height"] / 2
        if rows and abs(rows[-1][0] - mid) < 0.006:
            rows[-1][1].append((box["Left"], ln["Text"]))
        else:
            rows.append([mid, [(box["Left"], ln["Text"])]])
    return "\n".join(" | ".join(t for _, t in sorted(cells)) for _, cells in rows)


def pdf_lines(f):
    """Returns (text, how): Textract in-region, else the EU fallback region, else local pypdf."""
    try:
        try:
            tx = sess.client("textract")
            doc = {"S3Object": {"Bucket": state["bucket"], "Name": f"docs/{f.name}"}}
            blocks = tx.detect_document_text(Document=doc)["Blocks"]
            how = f"Textract ({REGION}, S3 object)"
        except Exception as e:  # noqa: BLE001
            if "Could not connect" not in str(e) and "EndpointConnectionError" not in type(e).__name__:
                raise
            tx = sess.client("textract", region_name=TEXTRACT_FALLBACK_REGION)
            blocks = tx.detect_document_text(Document={"Bytes": f.read_bytes()})["Blocks"]
            how = f"Textract ({TEXTRACT_FALLBACK_REGION}, bytes; no Textract in {REGION})"
        return textract_rows(blocks), how
    except Exception as e:  # noqa: BLE001
        from pypdf import PdfReader

        text = "\n".join(p.extract_text(extraction_mode="layout") for p in PdfReader(str(f)).pages)
        text = "\n".join(
            " | ".join(c for c in ln.split("  ") if c.strip()) for ln in text.splitlines() if ln.strip()
        )
        return text, f"pypdf (local; Textract failed: {type(e).__name__})"


def pdf_text():
    for f in sorted(DOCS.glob("*.pdf")):
        upload_text(f, *pdf_lines(f))


# ---------------------------------------------------------------------------- knowledge base


def vectors():
    step("S3 Vectors index")
    sv = sess.client("s3vectors")
    vb = f"{P}-vectors-{ACCT}"
    try:
        sv.get_vector_bucket(vectorBucketName=vb)
    except ClientError:
        sv.create_vector_bucket(vectorBucketName=vb)
    try:
        idx = sv.get_index(vectorBucketName=vb, indexName="docs")["index"]
    except ClientError:
        sv.create_index(
            vectorBucketName=vb,
            indexName="docs",
            dataType="float32",
            dimension=1024,
            distanceMetric="cosine",
            metadataConfiguration={
                "nonFilterableMetadataKeys": ["AMAZON_BEDROCK_TEXT", "AMAZON_BEDROCK_METADATA"]
            },
        )
        idx = sv.get_index(vectorBucketName=vb, indexName="docs")["index"]
    state["vector_bucket"] = vb
    state["index_arn"] = idx["indexArn"]
    save()
    print(idx["indexArn"])


def knowledge_base():
    step("Bedrock Knowledge Base")
    ba = sess.client("bedrock-agent")
    embed_arn = f"arn:aws:bedrock:{REGION}::foundation-model/{EMBED_MODEL}"
    bucket_arn = f"arn:aws:s3:::{state['bucket']}"
    kb_role = role(
        f"{P}-kb-role{RSUF}",
        "bedrock.amazonaws.com",
        {
            "Version": "2012-10-17",
            "Statement": [
                {"Effect": "Allow", "Action": "bedrock:InvokeModel", "Resource": embed_arn},
                {
                    "Effect": "Allow",
                    "Action": ["s3:GetObject", "s3:ListBucket"],
                    "Resource": [bucket_arn, f"{bucket_arn}/*"],
                },
                {
                    "Effect": "Allow",
                    "Action": "s3vectors:*",
                    "Resource": [state["index_arn"], state["index_arn"].rsplit("/index/", 1)[0]],
                },
            ],
        },
    )
    if "kb_id" not in state:
        kb = retry_on_role_propagation(
            lambda: ba.create_knowledge_base(
                name=f"{P}-kb",
                roleArn=kb_role,
                knowledgeBaseConfiguration={
                    "type": "VECTOR",
                    "vectorKnowledgeBaseConfiguration": {
                        "embeddingModelArn": embed_arn,
                        "embeddingModelConfiguration": {
                            "bedrockEmbeddingModelConfiguration": {
                                "dimensions": 1024,
                                "embeddingDataType": "FLOAT32",
                            }
                        },
                    },
                },
                storageConfiguration={
                    "type": "S3_VECTORS",
                    "s3VectorsConfiguration": {"indexArn": state["index_arn"]},
                },
            )["knowledgeBase"]
        )
        state["kb_id"] = kb["knowledgeBaseId"]
        save()
    kb_id = state["kb_id"]
    while ba.get_knowledge_base(knowledgeBaseId=kb_id)["knowledgeBase"]["status"] == "CREATING":
        time.sleep(5)
    if "ds_id" not in state:
        ds = ba.create_data_source(
            knowledgeBaseId=kb_id,
            name="docs",
            dataSourceConfiguration={
                "type": "S3",
                "s3Configuration": {"bucketArn": bucket_arn, "inclusionPrefixes": ["docs/"]},
            },
            vectorIngestionConfiguration={
                "chunkingConfiguration": {
                    "chunkingStrategy": "FIXED_SIZE",
                    "fixedSizeChunkingConfiguration": {"maxTokens": 300, "overlapPercentage": 15},
                }
            },
        )["dataSource"]
        state["ds_id"] = ds["dataSourceId"]
        save()
    if os.environ.get("SKIP_SYNC"):
        print("SKIP_SYNC set: not ingesting now. Run `python deploy.py sync` once Bedrock access is open.")
        return
    sync()


def sync():
    step("Ingest documents into the knowledge base")
    ba = sess.client("bedrock-agent")
    ids = {"knowledgeBaseId": state["kb_id"], "dataSourceId": state["ds_id"]}
    job = ba.start_ingestion_job(**ids)["ingestionJob"]
    while True:
        j = ba.get_ingestion_job(**ids, ingestionJobId=job["ingestionJobId"])["ingestionJob"]
        if j["status"] in ("COMPLETE", "FAILED", "STOPPED"):
            break
        time.sleep(5)
    print(j["status"], j.get("statistics"), j.get("failureReasons", ""))
    if j["status"] != "COMPLETE":
        sys.exit("Ingestion failed")


# ---------------------------------------------------------------------------- users, Lambda, API


def cognito():
    step("Cognito users and groups")
    cip = sess.client("cognito-idp")
    users = json.loads((ROOT / "users.json").read_text())["users"]
    if "pool_id" not in state:
        state["pool_id"] = cip.create_user_pool(
            PoolName=f"{P}-users",
            Policies={
                "PasswordPolicy": {
                    "MinimumLength": 12,
                    "RequireUppercase": True,
                    "RequireLowercase": True,
                    "RequireNumbers": True,
                    "RequireSymbols": False,
                }
            },
            AdminCreateUserConfig={"AllowAdminCreateUserOnly": True},
        )["UserPool"]["Id"]
        save()
    pool = state["pool_id"]
    if "client_id" not in state:
        state["client_id"] = cip.create_user_pool_client(
            UserPoolId=pool,
            ClientName="web",
            GenerateSecret=False,
            ExplicitAuthFlows=["ALLOW_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"],
        )["UserPoolClient"]["ClientId"]
        save()
    if PW_FILE.exists():
        pw = demo_password()
    else:
        alphabet = string.ascii_letters + string.digits
        pw = "Archive-" + "".join(secrets.choice(alphabet) for _ in range(8)) + "7Aa"
        PW_FILE.write_text(
            f"Shared demo password for all demo users (keep private, do not commit)\npassword: {pw}\n"
        )
    groups = sorted({g for gs in users.values() for g in gs if g != "public"})
    for g in groups:
        try:
            cip.create_group(UserPoolId=pool, GroupName=g)
        except cip.exceptions.GroupExistsException:
            pass
    for u, gs in users.items():
        if " " in u:  # the logged-out visitor is not a Cognito user
            continue
        try:
            cip.admin_create_user(UserPoolId=pool, Username=u, MessageAction="SUPPRESS")
        except cip.exceptions.UsernameExistsException:
            pass
        cip.admin_set_user_password(UserPoolId=pool, Username=u, Password=pw, Permanent=True)
        for g in gs:
            if g != "public":
                cip.admin_add_user_to_group(UserPoolId=pool, Username=u, GroupName=g)
    print(f"pool {pool}, client {state['client_id']}, {len(groups)} groups; password in {PW_FILE.name}")


def lambda_fn():
    step("Lambda")
    lam = sess.client("lambda")
    name = f"{P}-ask"
    bucket_arn = f"arn:aws:s3:::{state['bucket']}"
    arn = role(
        f"{P}-lambda-role{RSUF}",
        "lambda.amazonaws.com",
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
                    "Resource": "*",
                },
                {
                    "Effect": "Allow",
                    "Action": "bedrock:Retrieve",
                    "Resource": f"arn:aws:bedrock:{REGION}:{ACCT}:knowledge-base/{state['kb_id']}",
                },
                {
                    "Effect": "Allow",
                    "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                    "Resource": "*",
                },
                {
                    "Effect": "Allow",
                    "Action": "s3:GetObject",
                    "Resource": [f"{bucket_arn}/docs/*", f"{bucket_arn}/docs-text/*"],
                },
                # The keyword fallback lists docs/*.metadata.json to apply the group filter without Bedrock.
                {
                    "Effect": "Allow",
                    "Action": "s3:ListBucket",
                    "Resource": bucket_arn,
                    "Condition": {"StringLike": {"s3:prefix": ["docs/*"]}},
                },
            ],
        },
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.write(HERE / "lambda" / "app.py", "app.py")
    code = buf.getvalue()
    env = {"Variables": {"KB_ID": state["kb_id"], "MODEL_ID": MODEL_ID, "DOCS_BUCKET": state["bucket"]}}
    try:
        lam.get_function(FunctionName=name)
        lam.update_function_code(FunctionName=name, ZipFile=code)
        lam.get_waiter("function_updated_v2").wait(FunctionName=name)
        lam.update_function_configuration(FunctionName=name, Environment=env)
    except lam.exceptions.ResourceNotFoundException:
        retry_on_role_propagation(
            lambda: lam.create_function(
                FunctionName=name,
                Runtime="python3.12",
                Role=arn,
                Handler="app.handler",
                Code={"ZipFile": code},
                Timeout=30,
                MemorySize=512,
                Environment=env,
            )
        )
    lam.get_waiter("function_active_v2").wait(FunctionName=name)
    state["lambda_arn"] = lam.get_function(FunctionName=name)["Configuration"]["FunctionArn"]
    save()
    print(state["lambda_arn"])


def api():
    step("HTTP API (POST /ask with Cognito JWT, POST /public/ask for visitors)")
    gw = sess.client("apigatewayv2")
    if "api_id" not in state:
        a = gw.create_api(
            Name=f"{P}-api",
            ProtocolType="HTTP",
            CorsConfiguration={
                "AllowOrigins": ["*"],
                "AllowMethods": ["POST", "OPTIONS"],
                "AllowHeaders": ["authorization", "content-type"],
            },
        )
        api_id = a["ApiId"]
        auth = gw.create_authorizer(
            ApiId=api_id,
            AuthorizerType="JWT",
            Name="cognito",
            IdentitySource=["$request.header.Authorization"],
            JwtConfiguration={
                "Audience": [state["client_id"]],
                "Issuer": f"https://cognito-idp.{REGION}.amazonaws.com/{state['pool_id']}",
            },
        )
        integ = gw.create_integration(
            ApiId=api_id,
            IntegrationType="AWS_PROXY",
            IntegrationUri=state["lambda_arn"],
            PayloadFormatVersion="2.0",
        )
        target = f"integrations/{integ['IntegrationId']}"
        gw.create_route(
            ApiId=api_id,
            RouteKey="POST /ask",
            AuthorizationType="JWT",
            AuthorizerId=auth["AuthorizerId"],
            Target=target,
        )
        gw.create_route(ApiId=api_id, RouteKey="POST /public/ask", Target=target)
        gw.create_stage(ApiId=api_id, StageName="$default", AutoDeploy=True)
        sess.client("lambda").add_permission(
            FunctionName=state["lambda_arn"],
            StatementId="apigw",
            Action="lambda:InvokeFunction",
            Principal="apigateway.amazonaws.com",
            SourceArn=f"arn:aws:execute-api:{REGION}:{ACCT}:{api_id}/*",
        )
        state["api_id"] = api_id
        state["api_url"] = a["ApiEndpoint"]
        save()
    print(state["api_url"])


def web_config():
    step("Web config")
    users = [u for u in json.loads((ROOT / "users.json").read_text())["users"] if " " not in u]
    cfg = {
        "apiUrl": state["api_url"],
        "region": REGION,
        "clientId": state["client_id"],
        "users": users,
        "demoPassword": demo_password(),
    }
    (HERE / "web" / "config.js").write_text("window.ARCHIVE_CONFIG = " + json.dumps(cfg, indent=2) + ";\n")
    print("Wrote web/config.js. Open web/index.html in a browser.")


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "sync":
        docs_bucket()
        if os.environ.get("SKIP_SYNC"):
            print("SKIP_SYNC set: uploaded only, no knowledge base ingestion.")
            return
        sync()
        return
    if command == "lambda":
        lambda_fn()
        return
    preflight()
    docs_bucket()
    vectors()
    knowledge_base()
    cognito()
    lambda_fn()
    api()
    web_config()
    print("\nDone. Next: python run_tests.py")


if __name__ == "__main__":
    main()
