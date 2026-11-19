"""Score the test set (../test-questions.json) against the live API and write test-results.md.

python run_tests.py             # all questions
python run_tests.py --demo      # only the on-stage demo questions
python run_tests.py --pace 4    # wait 4 s before each call to stay under the model's requests per minute
"""

import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request

import boto3

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
VISITOR = "visitor (logged out)"
PACE = float(sys.argv[sys.argv.index("--pace") + 1]) if "--pace" in sys.argv else 0.0

state = json.loads((HERE / os.environ.get("STATE_FILE", "state.json")).read_text())
PW = (HERE / "demo-passwords.txt").read_text().split("password: ", 1)[1].split()[0]
cip = boto3.Session(
    profile_name=os.environ.get("AWS_PROFILE", "hackathon"), region_name=state["region"]
).client("cognito-idp")

_meta = {
    f.name[: -len(".metadata.json")]: json.loads(f.read_text())["metadataAttributes"]
    for f in (ROOT / "docs").glob("*.metadata.json")
}
DOC_GROUP = {k: m["access_group"] for k, m in _meta.items()}
DOC_TITLE = {k: m["title"] for k, m in _meta.items()}
USERS = json.loads((ROOT / "users.json").read_text())["users"]
_tokens = {}


def token(user):
    if user not in _tokens:
        r = cip.initiate_auth(
            ClientId=state["client_id"],
            AuthFlow="USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": user, "PASSWORD": PW},
        )
        _tokens[user] = r["AuthenticationResult"]["IdToken"]
    return _tokens[user]


def ask(user, question):
    if PACE:
        time.sleep(PACE)
    if user == VISITOR:
        url, headers = state["api_url"] + "/public/ask", {}
    else:
        url, headers = state["api_url"] + "/ask", {"Authorization": token(user)}
    headers["content-type"] = "application/json"
    req = urllib.request.Request(
        url, data=json.dumps({"question": question}).encode(), headers=headers, method="POST"
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and attempt < 3:
                time.sleep(10 * (attempt + 1))
                continue
            raise


def check(t, user, should_answer):
    """Returns (ok, reason, answer). A leak is a cited document, or a title in the answer, outside the user's groups."""
    try:
        res = ask(user, t["question"])
    except urllib.error.HTTPError as e:
        return False, f"ERROR: HTTP {e.code} {e.read()[:150]!r}", ""
    answer = res["answer"]
    cited = [c["key"].rsplit("/", 1)[-1] for c in res["citations"]]
    allowed = set(USERS[user]) | {"public"}
    leaked = [c for c in cited if DOC_GROUP.get(c) not in allowed]
    leaked_titles = [
        title
        for k, title in DOC_TITLE.items()
        if DOC_GROUP[k] not in allowed and title.lower() in answer.lower()
    ]
    expected = t["expected_sources"]
    if leaked:
        ok, why = False, f"LEAK: cited {leaked}"
    elif leaked_titles:
        ok, why = False, f"LEAK: answer text names {leaked_titles}"
    elif should_answer:
        ok = any(s in cited for s in expected)
        why = "cited expected source" if ok else f"expected {expected}, cited {cited}"
    else:
        ok = bool(not any(s in cited for s in expected) and (expected or not cited))
        why = "refused/not found" if ok else f"should not answer, cited {cited}"

    words = len(answer.split())
    if ok and t.get("expect_mode") and res.get("mode") != t["expect_mode"]:
        ok, why = False, f"expected mode {t['expect_mode']}, got {res.get('mode')}"
    if ok and t.get("expect_count") is not None and len(cited) != t["expect_count"]:
        ok, why = False, f"expected {t['expect_count']} documents, cited {len(cited)}"
    if ok and t.get("max_words") and words >= t["max_words"]:
        ok, why = False, f"answer has {words} words (limit < {t['max_words']})"
    if ok and t.get("expect_mode"):
        why += f", mode {res.get('mode')}, {words} words"
    return ok, why, answer


def cases(t):
    """One user who should get the answer, plus up to two who should be refused."""
    if t.get("ask_as"):
        u = t["ask_as"]
        return [(u, u in t["users_who_should_get_answer"])]
    out = []
    if t["users_who_should_get_answer"]:
        out.append((t["users_who_should_get_answer"][0], True))
    refused = t["users_who_should_be_refused"]
    for u in ("ceo.chris", "bank.betty", "trainee.tomas", VISITOR):
        if u in refused and len(out) < 3:
            out.append((u, False))
    return out


def main():
    tests = json.loads((ROOT / "test-questions.json").read_text())
    if "--demo" in sys.argv:
        tests = [t for t in tests if t.get("on_stage_demo")]
    rows, passed, total = [], 0, 0
    for t in tests:
        for user, should in cases(t):
            ok, why, ans = check(t, user, should)
            total += 1
            passed += ok
            mark = "PASS" if ok else "FAIL"
            expect = "answer" if should else "refuse"
            print(
                f"[{mark}] #{t['id']} {user:22} {expect:6} {t['question']}\n        {why}\n        -> {ans[:160]!r}"
            )
            cell = ans[:200].replace("|", "/").replace("\n", " ")
            rows.append(f"| {mark} | {t['id']} | {user} | {expect} | {t['question']} | {why} | {cell} |")
    summary = f"{passed}/{total} checks passed"
    print("\n" + summary)
    (HERE / "test-results.md").write_text(
        f"# Test results\n\n{summary}\n\n"
        "| Result | # | User | Expect | Question | Why | Answer |\n|---|---|---|---|---|---|---|\n"
        + "\n".join(rows)
        + "\n"
    )


if __name__ == "__main__":
    main()
