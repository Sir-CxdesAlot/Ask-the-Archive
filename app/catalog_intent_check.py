"""Offline check of the catalog intent (no AWS calls): python catalog_intent_check.py"""

import os
import sys

os.environ.setdefault("KB_ID", "offline")
os.environ.setdefault("MODEL_ID", "offline")
os.environ.setdefault("DOCS_BUCKET", "offline")
os.environ.setdefault("AWS_DEFAULT_REGION", "eu-north-1")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "lambda"))
from app import _is_catalog  # noqa: E402

CATALOG = [
    "give me all the documents i have acess to",
    "Give me all the documents I have access to",
    "what documents do I have access to?",
    "what files do I have",
    "list all my documents",
    "list all my documnets",
    "show me every file I can see",
    "what documents can I open",
    "which docs are available to me?",
    "do I have access to",
    "what do i have access to",
    "what can I see",
    "what's in the archive?",
    "my files",
    "list documents",
    "show all records we can access",
    "what fiels can i acces",
    "which documents am I allowed to see",
    "hey what documents do i have acess to?",
]
CONTENT = [
    "what documents do I need to onboard a client",
    "which file has the fire procedure",
    "show me the salary bands",
    "list the boxes in the Kalahari index",
    "What is Project Oryx?",
    "how many leave days do I get?",
    "can I see the salary register",
    "what files does Kalahari Bank have?",
    "do I have access to the board minutes?",
    "what can you do?",
    "hello",
    "show me the documents for box KB-0009",
]

failures = [q for q in CATALOG if not _is_catalog(q)] + [q for q in CONTENT if _is_catalog(q)]
for q in failures:
    print("FAIL:", q)
print(f"{len(CATALOG)} catalog + {len(CONTENT)} content phrases, {len(failures)} failures")
sys.exit(1 if failures else 0)
