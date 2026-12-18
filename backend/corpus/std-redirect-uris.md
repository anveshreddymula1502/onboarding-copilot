---
doc_id: std-redirect-uris
title: Redirect URI Standard (SYNTHETIC)
version: 1.2
source: synthetic
access: all-authenticated
topics: redirect-uris
---
# Redirect URI Standard

## Exact matching
Redirect URIs are matched exactly. Wildcards are not permitted in any part of the URI, and fragments are not permitted.

## Transport
Redirect URIs use https. Plain http is permitted only for loopback redirects (localhost, 127.0.0.1, [::1]) in dev and staging, and for native applications using the loopback redirect pattern.

## Approved domains in prod
In prod, redirect URI hosts must be an approved corporate domain or one of its subdomains. Look-alike domains are rejected.

## Post-logout redirects
Post-logout redirect URIs follow the same rules as redirect URIs.
