---
doc_id: std-client-authentication
title: Client Authentication Standard (SYNTHETIC)
version: 1.3
source: synthetic
access: all-authenticated
topics: client-authentication
---
# Client Authentication Standard

## Confidential clients
Confidential clients authenticate to the token endpoint. client_secret_basic is acceptable for dev and staging, and for prod applications handling public or internal data.

## Client secrets
Client secrets are delivered through the secrets vault after approval and are never sent by email or chat. Secrets are rotated at least every 90 days.

## Stronger authentication
Prod clients handling confidential or restricted data must use private_key_jwt. Key generation, registration and rotation for private_key_jwt are defined in the key management standard.
