"""Check that the web UI can open cited documents from S3 and that the bucket stays private.

    python test_s3_connection.py                                      # eu-north-1 stack (state.json)
    $env:STATE_FILE="state-eu-west-1.json"; python test_s3_connection.py

Makes the same calls as web/index.html (Cognito sign-in, POST /ask, then the presigned S3 link)
and writes test-s3-results.md.
"""

import json
import os
import pathlib
import urllib.error
import urllib.parse
import urllib.request

import boto3

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
STATE_NAME = os.environ.get("STATE_FILE", "state.json")
state = json.loads((HERE / STATE_NAME).read_text())
REGION = state["region"]
PW = (HERE / "demo-passwords.txt").read_text().split("password: ", 1)[1].split()[0]
s3 = boto3.Session(profile_name=os.environ.get("AWS_PROFILE", "hackathon"), region_name=REGION).client("s3")

SALARY_DOC = "salary-bands-2026.xlsx"
BOARD_DOC = "board-minutes-oct-2026.pdf"

lines, results = [], []


def say(text=""):
    print(text, flush=True)
    lines.append(text)


def check(name, ok, detail=""):
    results.append(ok)
    say(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))


def http(url, data=None, headers=None, method=None):
    """Returns (status, headers, body) without raising on 4xx/5xx."""
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def sign_in(user):
    status, _, body = http(
        f"https://cognito-idp.{REGION}.amazonaws.com/",
        data=json.dumps(
            {
                "AuthFlow": "USER_PASSWORD_AUTH",
                "ClientId": state["client_id"],
                "AuthParameters": {"USERNAME": user, "PASSWORD": PW},
            }
        ).encode(),
        headers={
            "Content-Type": "application/x-amz-json-1.1",
            "X-Amz-Target": "AWSCognitoIdentityProviderService.InitiateAuth",
        },
        method="POST",
    )
    return status, (json.loads(body).get("AuthenticationResult") or {}).get("IdToken")


def ask(question, token=None):
    url = state["api_url"] + ("/ask" if token else "/public/ask")
    headers = {"content-type": "application/json"}
    if token:
        headers["Authorization"] = token
    status, _, body = http(
        url, data=json.dumps({"question": question}).encode(), headers=headers, method="POST"
    )
    try:
        return status, json.loads(body)
    except ValueError:
        return status, {}


def cited_keys(res):
    return [x["key"] for x in res.get("citations") or []]


def main():
    say("# Web UI <-> S3 connection test")
    say()
    say(f"Stack: {REGION} ({STATE_NAME}), API {state['api_url']}, bucket {state['bucket']}")
    say()

    say("## 1. Sign in and ask, exactly like the web page")
    status, token = sign_in("ops.olivia")
    check("ops.olivia signs in through Cognito", status == 200 and bool(token), f"HTTP {status}")
    status, res = ask("What resolution do we scan at?", token)
    cites = res.get("citations") or []
    check(
        "POST /ask answers with a cited document",
        status == 200 and bool(cites),
        f"HTTP {status}, mode {res.get('mode')}, {len(cites)} citation(s)",
    )
    if not cites:
        return finish()
    c = cites[0]
    say(f"     Answer: {res.get('answer', '')[:160]}")
    say()

    say("## 2. Open the cited document from S3, like the browser does")
    status, headers, body = http(c["url"], headers={"Origin": "null"})  # a file:// page sends Origin: null
    hdr = {k.lower(): v for k, v in headers.items()}
    check("Presigned S3 link downloads the document", status == 200, f"HTTP {status}")
    check(
        "S3 allows the browser to read it (CORS header present)",
        "access-control-allow-origin" in hdr,
        f"Access-Control-Allow-Origin: {hdr.get('access-control-allow-origin', 'missing')}",
    )
    in_bucket = s3.get_object(Bucket=state["bucket"], Key=c["key"])["Body"].read()
    check(
        "Downloaded bytes are identical to the object in the S3 bucket",
        body == in_bucket,
        f"{len(body)} vs {len(in_bucket)} bytes",
    )
    local = (ROOT / "docs" / c["key"].rsplit("/", 1)[-1]).read_bytes()
    check("...and identical to the local file in docs/", body == local, f"{len(local)} bytes")
    first = body.decode("utf-8", "replace").splitlines()[0] if body else ""
    say(f"     Bucket: {state['bucket']}")
    say(f"     Key:    {c['key']}")
    say(f"     Size:   {len(body)} bytes")
    say(f"     First line: {first}")
    say()

    say("## 3. Security checks")
    status, _, _ = http(f"https://{state['bucket']}.s3.{REGION}.amazonaws.com/{c['key']}")
    check("Unsigned S3 link is refused (bucket is private)", status == 403, f"HTTP {status}")
    parts = urllib.parse.urlsplit(c["url"])
    status, _, _ = http(urllib.parse.urlunsplit(parts._replace(path=f"/docs/{SALARY_DOC}")))
    check(f"Presigned link edited to point at {SALARY_DOC} is refused", status == 403, f"HTTP {status}")
    status, res = ask("What are the salary bands?")
    keys = cited_keys(res)
    check(
        "Visitor asking for salary bands gets no salary document",
        status == 200 and not any(k.endswith(SALARY_DOC) for k in keys),
        f"HTTP {status}, cited {keys or 'nothing'}",
    )
    _, tomas = sign_in("trainee.tomas")
    status, res = ask("What is Project Oryx?", tomas)
    keys = cited_keys(res)
    check(
        "trainee.tomas asking about Project Oryx gets no board minutes",
        status == 200 and not any(k.endswith(BOARD_DOC) for k in keys),
        f"HTTP {status}, cited {keys or 'nothing'}",
    )
    finish()


def finish():
    say()
    say(f"Web UI <-> S3: {sum(results)}/{len(results)} checks passed")
    (HERE / "test-s3-results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
