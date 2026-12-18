---
doc_id: std-pkce
title: PKCE Requirement (SYNTHETIC)
version: 1.0
source: synthetic
access: all-authenticated
topics: pkce
---
# PKCE Requirement

## Scope of the requirement
All clients using the authorization_code grant must use Proof Key for Code Exchange (PKCE) with the S256 code challenge method. This applies to confidential clients as well as public clients.

## Disallowed methods
The plain code challenge method is not permitted. The implicit grant and the resource owner password grant are not supported.
