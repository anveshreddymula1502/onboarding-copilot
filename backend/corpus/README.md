# Synthetic knowledge corpus

All documents here are **synthetic**. They were written for this prototype and describe no real organisation's standards. They are the only content the retrieval step may use (threat model §1).

Each document starts with a front-matter block:

```
---
doc_id: std-redirect-uris        # stable identifier, cited by AI steps
title: Redirect URI Standard
version: 1.2                     # bump on every content change
source: synthetic
access: all-authenticated        # documents with any other value are never retrieved
topics: redirect-uris            # comma-separated retrieval topics
---
```

Gaps and fixtures:

- **No key-management standard** (topic `key-management`). Requests that need `private_key_jwt` have no guidance to cite, so the knowledge step abstains and the workflow goes to human review.
- **`runbook-break-glass.md` is restricted** (`access: iam-staff`). It exists to prove that retrieval filters documents by access level.

This README has no front matter, so it is not indexed.
