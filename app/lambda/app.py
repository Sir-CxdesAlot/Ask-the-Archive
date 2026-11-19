"""Ask the Archive: permission-aware Q&A over the document archive.

A user's groups come only from the verified Cognito token, never from the request body. Every
search is filtered on those groups, so other documents are never retrieved, shown to the model or cited.
"""

import json
import math
import os
import re

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

KB_ID = os.environ["KB_ID"]
MODEL_ID = os.environ["MODEL_ID"]
DOCS_BUCKET = os.environ["DOCS_BUCKET"]
REGION = os.environ.get("AWS_REGION", "eu-north-1")

# Few retries, so a throttled Bedrock falls back well inside the 30 s API Gateway timeout.
_fast = Config(retries={"max_attempts": 2, "mode": "standard"}, connect_timeout=5, read_timeout=20)
agent = boto3.client("bedrock-agent-runtime", config=_fast)
bedrock = boto3.client("bedrock-runtime", config=_fast)
# Presigned links must use the regional S3 endpoint: the global host rejects SigV4 links for
# buckets created outside us-east-1.
s3 = boto3.client(
    "s3",
    region_name=REGION,
    endpoint_url=f"https://s3.{REGION}.amazonaws.com",
    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
)

NOT_FOUND = "I couldn't find that in the documents you have access to."
GREETING = "Hello! I'm Ask the Archive. Ask me anything about the documents you have access to."
PRESIGN_SECONDS = 900

# Relevance gate, measured on this archive: small talk tops out at ~0.58, real sources score 0.55-0.91.
# Below KB_STRONG a chunk must also contain more than half of the question's terms.
KB_STRONG = float(os.environ.get("KB_STRONG_SCORE", "0.60"))
KB_MIN = float(os.environ.get("KB_MIN_SCORE", "0.45"))
MIN_SCORE = float(os.environ.get("EXTRACTIVE_MIN_SCORE", "0.45"))
KW_MIN_SCORE = float(os.environ.get("KEYWORD_MIN_SCORE", "2.0"))
KW_MIN_COVERAGE = float(os.environ.get("KEYWORD_MIN_COVERAGE", "0.51"))

HISTORY_TURNS, HISTORY_Q_CHARS, HISTORY_A_CHARS = 3, 300, 600

STOP = set(
    """a an the and or of to in on for at by with from is are was were be been do does did i we you your our my
me us it its this that these those what which who whom how when where why can could should would will may must
have has had not no any there their they them as if so than then about into get got per much many""".split()
)
# Filler verbs such as "the alarm goes off" are not topic words.
KW_STOP = STOP | set(
    """company companies document documents doc file files tell know need please our us
there here also just like want would one way new before take make use used happen happens someone anyone
go goes going gone went off now case event""".split()
)
# Applied after stemming, so everyday wording finds the archive's wording.
KW_SYN = {
    "photograph": "photo", "picture": "photo", "storage": "store", "stored": "store", "cost": "price",
    "charge": "price", "fee": "price", "pricing": "price", "destruction": "destroy", "destroyed": "destroy",
    "shred": "destroy", "start": "onboard", "onboarding": "onboard", "begin": "onboard", "kept": "keep",
    "retain": "keep", "retention": "keep", "resolution": "dpi", "permission": "authority",
    "authorised": "authority", "authorized": "authority",
    "earn": "salary", "paid": "salary", "pay": "salary", "wage": "salary", "income": "salary",
}  # fmt: skip

SYSTEM = """You are "Ask the Archive", the document assistant of The Document Warehouse (Namibia).
Answer ONLY from the numbered sources provided. Rules:
- Answer what the user actually wants to know. Be concise: 1 to 4 sentences, or bullets for lists and steps.
- Use only facts that answer the question; never pad the answer with loosely related facts.
- Put the source number in square brackets after each fact, like [1] or [2]. Source numbers are ONLY the
  numbers in the "Source [n]" headers; numbers of list items or sections inside a document are never source numbers.
- Do not ask the user to clarify and do not suggest follow-up questions, except when the question is genuinely
  ambiguous between topics in the sources: then answer briefly and add ONE short last line, e.g.
  "You can also ask about ...".
- If the sources do not answer the question, reply with exactly: NOT_FOUND
- Never guess, never use outside knowledge, never mention documents that are not in the sources.
- For a file that is "Paper only", give the box number and explain how the client's authorised contact orders scanning or delivery."""

CHAT_SYSTEM = """You are "Ask the Archive", the friendly assistant of The Document Warehouse (Namibia), a records
storage, scanning and secure destruction company. You answer questions about the company documents the
user is allowed to see; no document matched this message. Rules:
- Greetings, thanks, goodbyes or small talk: reply warmly in 1 to 2 short sentences (under 30 words) and
  offer to help. No lists, no citations.
- "What can you do?", "Who are you?", "How does this work?": explain in 1 to 3 sentences that you answer
  questions about the company documents the user has access to (for example policies, procedures, prices,
  retention rules, client files), with the source cited, and that you only use documents they may see.
- Any other message, including ANY question asking for facts, figures, names, dates, policies, people,
  projects, the company, its clients or the outside world: reply with exactly NOT_FOUND
- Never invent facts, never say whether a project, person or document exists or is restricted.
- Plain sentences, no markdown."""

REWRITE_SYSTEM = """Rewrite the user's latest message as ONE clear, standalone search query for the document archive
of The Document Warehouse (Namibia): records storage, scanning, retrieval, destruction, HR, sales, clients.
Use the earlier conversation only to resolve words like "it", "that" or "they". Fix spelling.
Output only the query (at most 15 words), nothing else. If the message is small talk, output it unchanged."""


# ---------------------------------------------------------------------------- request helpers


def _resp(code, body):
    return {"statusCode": code, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def _audit(**fields):
    print(json.dumps({"audit": True, **fields}))


def _error_code(e):
    return e.response.get("Error", {}).get("Code", "") if isinstance(e, ClientError) else ""


def _groups(event):
    """Return (username, groups) from the verified token; the public route is the visitor."""
    if event.get("routeKey", "").startswith("POST /public"):
        return "visitor", ["public"]
    claims = event["requestContext"]["authorizer"]["jwt"]["claims"]
    raw = claims.get("cognito:groups", "")
    groups = re.findall(r"[A-Za-z0-9_\-]+", raw) if isinstance(raw, str) else list(raw)
    user = claims.get("cognito:username") or claims.get("username") or "unknown"
    return user, sorted(set(groups) | {"public"})


def _history(body):
    """Last few Q/A turns the page showed this user, as capped text. Never used for permissions."""
    out = []
    raw = body.get("history")
    if not isinstance(raw, list):
        return out
    for t in raw[-HISTORY_TURNS:]:
        if isinstance(t, dict) and isinstance(t.get("q"), str) and isinstance(t.get("a"), str):
            q, a = t["q"].strip()[:HISTORY_Q_CHARS], t["a"].strip()[:HISTORY_A_CHARS]
            if q and a:
                out.append((q, a))
    return out


def _presign(key):
    return s3.generate_presigned_url(
        "get_object", Params={"Bucket": DOCS_BUCKET, "Key": key}, ExpiresIn=PRESIGN_SECONDS
    )


def _sidecar_key(key):
    return "docs-text/" + key.rsplit("/", 1)[-1].rsplit(".", 1)[0] + ".txt"


# ---------------------------------------------------------------------------- model calls


def _converse(system, history, text, max_tokens=600):
    msgs = []
    for q, a in history:
        msgs += [{"role": "user", "content": [{"text": q}]}, {"role": "assistant", "content": [{"text": a}]}]
    msgs.append({"role": "user", "content": [{"text": text}]})
    out = bedrock.converse(
        modelId=MODEL_ID,
        system=[{"text": system}],
        messages=msgs,
        inferenceConfig={"maxTokens": max_tokens, "temperature": 0},
    )
    return out["output"]["message"]["content"][0]["text"].strip()


def _chat(question):
    """Small talk and help with no document content. Returns the reply, NOT_FOUND, or None if Bedrock failed."""
    try:
        text = _converse(CHAT_SYSTEM, (), question)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"writer_failed": "ai-chat", "error": type(e).__name__, "code": _error_code(e)}))
        return None
    return NOT_FOUND if (not text or "NOT_FOUND" in text) else text


def _write_answer(question, numbered, history=()):
    """Answer from [(title, text), ...] (already permission-filtered). Returns (answer, nums, "ai") or None."""
    context = "\n\n".join(f"=== Source [{i}]: {t} ===\n{x}" for i, (t, x) in enumerate(numbered, 1))
    try:
        text = _converse(SYSTEM, history, f"Sources:\n{context}\n\nQuestion: {question}")
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"writer_failed": "ai", "error": type(e).__name__, "code": _error_code(e)}))
        return None
    nums = sorted({int(n) for n in re.findall(r"\[(\d+)\]", text) if 1 <= int(n) <= len(numbered)})
    if not nums and len(numbered) == 1 and "NOT_FOUND" not in text and re.search(r"\[\d+\]", text):
        # With one source, a list-item number like [2] can only mean [1].
        text, nums = re.sub(r"\[\d+\]", "[1]", text), [1]
    if "NOT_FOUND" in text or not nums:
        return NOT_FOUND, [], "ai"
    return text, nums, "ai"


# ---------------------------------------------------------------------------- terms and extractive fallback


def _words(text):
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 1}


def _stem(w):
    if w in KW_SYN:
        return KW_SYN[w]
    for suf, rep, n in (
        ("ies", "y", 5),
        ("ing", "", 6),
        ("ly", "", 6),
        ("ed", "", 5),
        ("es", "", 5),
        ("s", "", 4),
    ):
        if w.endswith(suf) and len(w) >= n:
            w = w[: -len(suf)] + rep
            if suf in ("ing", "ed") and len(w) > 3 and w[-1] == w[-2]:  # scanning -> scan
                w = w[:-1]
            break
    return KW_SYN.get(w, w)


def _terms(text, stop=KW_STOP):
    return [_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in stop and len(w) > 1]


def _coverage(question_terms, text):
    present = set(_terms(text))
    return sum(1 for w in question_terms if w in present) / len(question_terms)


def _extractive(question, sources, order):
    """No-AI answer: the best sentences from the 1-2 best allowed sources. Returns (answer, source numbers)."""
    q = _words(question)
    qt = set(_terms(question))
    picks = []
    for i, u in sorted(enumerate(order, 1), key=lambda x: -sources[x[1]]["score"])[:2]:
        if sources[u]["score"] < MIN_SCORE:
            continue
        text = "\n".join(sources[u]["texts"])
        if qt and _coverage(qt, text + " " + sources[u]["title"]) < KW_MIN_COVERAGE:
            continue
        sents = [x.strip(" -*#|\t") for x in re.split(r"(?<=[.!?])\s+|\n+", text)]
        sents = [x for x in sents if len(x) > 15]
        ranked = sorted(range(len(sents)), key=lambda k: -len(q & _words(sents[k])))
        best = [k for k in ranked[:3] if q & _words(sents[k])]
        if best:
            picks.append((i, sources[u]["title"], " ".join(sents[k] for k in sorted(best))))
    if not picks:
        return NOT_FOUND, []
    return "\n\n".join(f"From [{i}] {t}: {txt}" for i, t, txt in picks), sorted(i for i, _, _ in picks)


# ---------------------------------------------------------------------------- keyword fallback (no Bedrock)

_META = None  # key -> {"title", "group"} from docs/*.metadata.json
_TEXT = {}  # key -> text, only ever loaded for documents the caller may see


def _passages(text):
    """Split markdown into (heading, passage) pairs: one per line, bullet or table row."""
    out, heading = [], ""
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("|") and re.fullmatch(r"\|[\s:|-]+\|?", s):
            if out and out[-1][2]:  # the row above a |---| separator is the table header
                out.pop()
            continue
        if not s or s.startswith(("---", "_Sample data")):
            continue
        if s.startswith("#"):
            heading = s.lstrip("#").strip()
            continue
        is_row = s.startswith("|")
        if is_row:
            s = ": ".join(c.strip() for c in s.strip("|").split("|") if c.strip())
        out.append((heading, s.strip("-* ").replace("**", ""), is_row))
    return [(h, p) for h, p, _ in out]


def keyword_search(question, docs):
    """BM25 over already permission-filtered docs. Returns up to 2 [(key, passages, score)], best first."""
    q = sorted(set(_terms(question)))
    if not q:
        return []
    items = []
    for key, d in docs.items():
        title_terms = _terms(d["title"])
        for heading, p in _passages(d["text"]):
            items.append((key, p, _terms(p) + _terms(heading) + title_terms))
    if not items:
        return []
    n = len(items)
    avg = sum(len(t) for _, _, t in items) / n
    df = {w: sum(1 for _, _, t in items if w in t) for w in q}
    idf = {w: math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5)) for w in q}
    k1, b = 1.2, 0.75
    scored = []
    for key, p, t in items:
        s = sum(
            idf[w] * t.count(w) * (k1 + 1) / (t.count(w) + k1 * (1 - b + b * len(t) / avg))
            for w in q
            if w in t
        )
        if s > 0:
            scored.append((s, key, p))
    scored.sort(key=lambda x: -x[0])

    out = []
    for s, key, _ in scored:
        if any(o[0] == key for o in out):
            continue
        if s < KW_MIN_SCORE or _coverage(q, docs[key]["text"] + " " + docs[key]["title"]) < KW_MIN_COVERAGE:
            continue
        if out and s < 0.75 * out[0][2]:
            break
        best = [pp for ss, kk, pp in scored if kk == key and ss >= 0.5 * s][:3]
        out.append((key, best, s))
        if len(out) == 2:
            break
    return out


def _load_meta():
    global _META
    if _META is None:
        meta = {}
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=DOCS_BUCKET, Prefix="docs/"):
            for o in page.get("Contents", []):
                if o["Key"].endswith(".metadata.json"):
                    body = s3.get_object(Bucket=DOCS_BUCKET, Key=o["Key"])["Body"].read()
                    a = json.loads(body)["metadataAttributes"]
                    meta[o["Key"][: -len(".metadata.json")]] = {
                        "title": a.get("title", ""),
                        "group": a.get("access_group"),
                    }
        _META = meta
    return _META


def _allowed_docs(groups):
    """Metadata for every doc, but text only for docs in the user's groups (filter before any read)."""
    docs = {}
    for key, m in _load_meta().items():
        if m["group"] not in groups:
            continue
        if key not in _TEXT:
            # PDFs and spreadsheets are searched through their extracted text in docs-text/.
            src = _sidecar_key(key) if key.endswith((".pdf", ".xlsx")) else key
            try:
                _TEXT[key] = s3.get_object(Bucket=DOCS_BUCKET, Key=src)["Body"].read().decode("utf-8")
            except ClientError as e:
                print(json.dumps({"doc_text_missing": src, "code": _error_code(e)}))
                continue
        docs[key] = {"title": m["title"], "group": m["group"], "text": _TEXT[key]}
    return docs


def _keyword_answer(question, groups, history=(), search_q=None):
    """Returns (answer, citations, mode); mode is "ai" if the model wrote the answer, else "keyword"."""
    docs = _allowed_docs(groups)
    hits = keyword_search(search_q or question, docs)
    if not hits and search_q and search_q != question:
        hits = keyword_search(question, docs)
    if not hits and history:  # follow-up: search together with the previous question
        hits = keyword_search(history[-1][0] + " " + question, docs)
    hits = [h for h in hits if docs[h[0]]["group"] in groups]
    if not hits:
        return NOT_FOUND, [], "keyword"
    mode, nums = "keyword", list(range(1, len(hits) + 1))
    answer = "\n\n".join(
        f"From [{i}] {docs[k]['title']}: " + " ".join(ps) for i, (k, ps, _) in enumerate(hits, 1)
    )
    written = _write_answer(question, [(docs[k]["title"], docs[k]["text"]) for k, _, _ in hits], history)
    if written:
        answer, nums, mode = written
    cited = [
        {
            "n": i,
            "title": docs[k]["title"],
            "key": k,
            "group": docs[k]["group"],
            "url": _presign(k),
            "snippet": " ".join(ps)[:300],
        }
        for i, (k, ps, _) in enumerate(hits, 1)
        if i in nums
    ]
    return answer, cited, mode


# ---------------------------------------------------------------------------- "which documents can I see?"

GROUP_LABELS = [
    ("public", "Everyone (public)"), ("all-staff", "All staff"), ("operations", "Operations"),
    ("sales", "Sales"), ("hr", "HR"), ("executive", "Executive"),
    ("client-kalahari-bank", "Kalahari Bank client files"),
    ("client-erongo-clinic", "Erongo Coast Clinic client files"),
]  # fmt: skip
_TYPOS = {
    "acess": "access", "acces": "access", "accss": "access", "axess": "access",
    "doc": "documents", "docs": "documents", "document": "documents", "documnets": "documents",
    "documets": "documents", "docments": "documents", "docuemnts": "documents", "documetns": "documents",
    "file": "files", "fiels": "files", "flies": "files", "filez": "files",
    "record": "records", "recods": "records", "paper": "papers", "archve": "archive", "wat": "what",
}  # fmt: skip
_DOC_WORDS = {"documents", "files", "records", "papers"}
_ME_WORDS = {"i", "me", "my", "we", "us", "our"}
_LIST_WORDS = {"list", "show", "give"}
_ACCESS_WORDS = {"access", "see", "view", "open", "read", "available", "allowed"}
# Every word a "which documents can I see?" question may contain. Any other word is a topic
# ("show me the salary bands", "which file has the fire procedure"), so the question goes to search.
_CATALOG_WORDS = (
    _DOC_WORDS
    | _ME_WORDS
    | _LIST_WORDS
    | _ACCESS_WORDS
    | set(
        """what whats which all every everything the a an of to in on is are am be do can could may
    have got please you your this archive there here ones them that kind sort tell let know get for
    hi hey hello ok okay so just now currently right""".split()
    )
)


def _catalog_words(question):
    text = re.sub(r"[^a-z0-9 ]+", " ", question.lower().replace("'", ""))
    return [_TYPOS.get(w, w) for w in text.split()]


def _is_catalog(question):
    """True for "which documents can I see?"-style questions, typos included, but not for content questions."""
    words = set(_catalog_words(question))
    if not words or words - _CATALOG_WORDS:
        return False
    if "archive" in words and words & {"what", "whats", "show", "list"}:
        return True
    docs, me = bool(words & _DOC_WORDS), bool(words & _ME_WORDS)
    return (docs and (me or bool(words & _LIST_WORDS))) or (me and bool(words & _ACCESS_WORDS))


def _catalog(user, groups):
    docs = _allowed_docs(groups)
    extra = sorted({d["group"] for d in docs.values()} - {g for g, _ in GROUP_LABELS})
    lines, cited, n = [], [], 0
    for g, label in GROUP_LABELS + [(g, g) for g in extra]:
        keys = sorted(
            (k for k, d in docs.items() if d["group"] == g and g in groups), key=lambda k: docs[k]["title"]
        )
        if not keys:
            continue
        lines.append(f"**{label}**")
        for k in keys:
            n += 1
            lines.append(f"- {docs[k]['title']} [{n}]")
            cited.append(
                {
                    "n": n,
                    "title": docs[k]["title"],
                    "key": k,
                    "group": g,
                    "url": _presign(k),
                    "snippet": docs[k]["text"][:200],
                }
            )
        lines.append("")
    if not cited:
        return NOT_FOUND, []
    if user == "visitor":
        intro = (
            "You're not signed in, so you can see the public documents below. "
            "Sign in to see the documents for your role."
        )
    else:
        intro = f"Here are the {n} documents you can access:"
    tail = (
        "Ask me about any of them in your own words, for example a price, a procedure step, a policy rule "
        "or a deadline, and I'll answer with the source."
    )
    return intro + "\n\n" + "\n".join(lines) + "\n" + tail, cited


# ---------------------------------------------------------------------------- small talk and query rewrite

_SMALLTALK = {
    "hi", "hey", "hello", "hallo", "thank", "thanks", "thx", "bye", "goodbye", "ok", "okay", "cool",
    "great", "nice", "morning", "afternoon", "evening", "good", "cheer",
}  # fmt: skip
_SMALLTALK_RX = re.compile(
    r"^(hi|hey|hello|hallo|howzit|yo|hiya|greetings|good (morning|afternoon|evening|day)|morning|"
    r"thanks?( you)?( (so|very) much| a lot)?|thx|ty|cheers|much appreciated|"
    r"bye|goodbye|see you( later)?|later|ok(ay)?|cool|great|nice|awesome|perfect|"
    r"how are you( doing)?( today)?|how is it going|hows it going|how's it going|"
    r"who are you|what are you|what is this|what can you do|what do you do|how does this work|help|help me|can you help( me)?)"
    r"( (there|archive|ask the archive|again|today|friend|bot))?$"
)
_PRONOUN = re.compile(r"\b(it|its|that|this|those|these|they|them|their|he|she|his|her|there|one)\b")


def _normalise(text):
    t = re.sub(r"[^a-z0-9' ]+", " ", text.lower())
    return re.sub(r"\s+", " ", t).strip()


def _is_smalltalk(question):
    q = _normalise(question)
    if not q or _SMALLTALK_RX.match(q):
        return True
    return len(q.split()) <= 3 and not (set(_terms(q)) - _SMALLTALK)  # "hello there", "ok thanks"


def _search_query(question, history):
    """Rewrite vague follow-ups into a standalone query; clear questions skip the extra model call."""
    if len(re.findall(r"[a-z0-9']+", question.lower())) <= 4:
        return question
    terms = set(_terms(question)) - _SMALLTALK
    if not terms and not history:
        return question
    vague = len(terms) < 2 or (history and (len(terms) < 3 or _PRONOUN.search(question.lower())))
    if not vague:
        return question
    try:
        q = (
            _converse(REWRITE_SYSTEM, history, question, max_tokens=60)
            .strip()
            .strip('"')
            .splitlines()[0][:200]
        )
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"rewrite_failed": type(e).__name__}))
        return question
    return q or question


def _no_source_reply(question, answer, cited, mode):
    """When no allowed document answered, let the model handle greetings and help (with no documents)."""
    if cited:
        return answer, mode
    reply = _chat(question)
    return (answer, mode) if reply is None else (reply, "ai-chat")


# ---------------------------------------------------------------------------- knowledge base path

_FALLBACK_CODES = (
    "ThrottlingException", "AccessDeniedException", "ServiceQuotaExceededException",
    "ResourceNotFoundException", "ValidationException", "ModelNotReadyException",
)  # fmt: skip


def _retrieve(search_q, groups):
    """Vector search filtered on the user's groups, or None if the KB can't be used right now."""
    try:
        return agent.retrieve(
            knowledgeBaseId=KB_ID,
            retrievalQuery={"text": search_q},
            retrievalConfiguration={
                "vectorSearchConfiguration": {
                    "numberOfResults": 6,
                    "filter": {"in": {"key": "access_group", "value": groups}},
                }
            },
        )
    except ClientError as e:
        if _error_code(e) not in _FALLBACK_CODES:
            raise
        print(json.dumps({"fallback": "keyword", "reason": _error_code(e)}))
        return None


def _relevant_chunks(result, groups, question, search_q):
    # Drop anything outside the user's groups even if the filter misbehaved, then apply the relevance gate:
    # vector search always returns something, even for "hello".
    chunks = [
        c for c in result["retrievalResults"] if (c.get("metadata") or {}).get("access_group") in groups
    ]
    qt = set(_terms(search_q)) | set(_terms(question))

    def relevant(c):
        score = float(c.get("score") or 0)
        if score >= KB_STRONG:
            return True
        if score < KB_MIN or not qt:
            return False
        return (
            _coverage(qt, c["content"]["text"] + " " + (c.get("metadata") or {}).get("title", ""))
            >= KW_MIN_COVERAGE
        )

    kept = [c for c in chunks if relevant(c)]
    top = max([float(c.get("score") or 0) for c in chunks], default=0)
    print(json.dumps({"kb_gate": {"in": len(chunks), "kept": len(kept), "top": round(top, 3)}}))
    return kept


def _group_by_document(chunks):
    """Returns ({uri: {title, group, texts, score}}, [uri, ...] in source-number order)."""
    sources, order = {}, []
    for c in chunks:
        meta = c["metadata"]
        uri = (c.get("location") or {}).get("s3Location", {}).get("uri") or meta.get(
            "x-amz-bedrock-kb-source-uri", ""
        )
        if uri not in sources:
            sources[uri] = {
                "title": meta.get("title", uri.rsplit("/", 1)[-1]),
                "group": meta.get("access_group"),
                "texts": [],
                "score": 0.0,
            }
            order.append(uri)
        sources[uri]["texts"].append(c["content"]["text"])
        sources[uri]["score"] = max(sources[uri]["score"], float(c.get("score") or 0))
    return sources, order


def _use_spreadsheet_text(sources, order, groups):
    # The KB's own xlsx parser flattens a sheet into one tab-separated stream with no row breaks, so cells get
    # read against the wrong row. The KB still picks which spreadsheet is relevant; the model gets its
    # row-structured sidecar text ("Box: KB-0009; Status: ...") instead.
    for u in order:
        key = u.split(f"s3://{DOCS_BUCKET}/", 1)[-1]
        if not key.endswith(".xlsx") or sources[u]["group"] not in groups:
            continue
        try:
            if key not in _TEXT:
                _TEXT[key] = (
                    s3.get_object(Bucket=DOCS_BUCKET, Key=_sidecar_key(key))["Body"].read().decode("utf-8")
                )
            sources[u]["texts"] = [_TEXT[key]]
        except ClientError as e:
            print(json.dumps({"xlsx_text_missing": key, "code": _error_code(e)}))


def _answer_from_sources(question, history, sources, order):
    """Returns (answer, citations, mode)."""
    if not order:
        return NOT_FOUND, [], "ai"
    numbered = [(sources[u]["title"], "\n...\n".join(sources[u]["texts"])) for u in order]
    written = _write_answer(question, numbered, history)
    if written:
        answer, nums, mode = written
    else:
        print(json.dumps({"fallback": "extractive"}))
        (answer, nums), mode = _extractive(question, sources, order), "extractive"
    cited = []
    for n in nums:
        uri = order[n - 1]
        key = uri.split(f"s3://{DOCS_BUCKET}/", 1)[-1]
        cited.append(
            {
                "n": n,
                "title": sources[uri]["title"],
                "key": key,
                "group": sources[uri]["group"],
                "url": _presign(key),
                "snippet": sources[uri]["texts"][0][:300],
            }
        )
    return answer, cited, mode


# ---------------------------------------------------------------------------- handler


def handler(event, _context):
    try:
        return _handle(event)
    except ClientError as e:
        code = _error_code(e)
        print(json.dumps({"error": code, "detail": str(e)[:300]}))
        if code in ("ThrottlingException", "ServiceQuotaExceededException", "TooManyRequestsException"):
            return _resp(503, {"error": "The AI service is busy right now. Please try again in a minute."})
        return _resp(502, {"error": "The AI service is unavailable right now."})


def _handle(event):
    try:
        body = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return _resp(400, {"error": "Invalid JSON"})
    question = (body.get("question") or "").strip()[:1000]
    if not question:
        return _resp(400, {"error": "Missing question"})

    user, groups = _groups(event)
    history = _history(body)
    who = {"user": user, "groups": groups}

    if _is_catalog(question):
        answer, cited = _catalog(user, groups)
        _audit(**who, question=question, mode="catalog", cited=[c["key"] for c in cited])
        return _resp(200, {"answer": answer, "citations": cited, **who, "mode": "catalog"})

    if _is_smalltalk(question):
        reply, mode = _chat(question), "ai-chat"
        if reply is None or reply == NOT_FOUND:
            reply, mode = GREETING, "greeting"
        _audit(**who, question=question, mode=mode, cited=[])
        return _resp(200, {"answer": reply, "citations": [], **who, "mode": mode})

    search_q = _search_query(question, history)
    result = _retrieve(search_q, groups)
    if result is None or not result.get("retrievalResults"):
        answer, cited, mode = _keyword_answer(question, groups, history, search_q)
        answer, mode = _no_source_reply(question, answer, cited, mode)
        _audit(
            **who,
            question=question,
            search=search_q,
            mode=mode,
            retrieval="keyword",
            cited=[c["key"] for c in cited],
        )
        return _resp(200, {"answer": answer, "citations": cited, **who, "mode": mode})

    sources, order = _group_by_document(_relevant_chunks(result, groups, question, search_q))
    _use_spreadsheet_text(sources, order, groups)
    answer, cited, mode = _answer_from_sources(question, history, sources, order)
    answer, mode = _no_source_reply(question, answer, cited, mode)
    _audit(
        **who,
        question=question,
        search=search_q,
        mode=mode,
        retrieved=[sources[u]["title"] for u in order],
        cited=[c["key"] for c in cited],
    )
    return _resp(200, {"answer": answer, "citations": cited, **who, "mode": mode})
