---
doc_id: std-scopes
title: Scope Catalogue (SYNTHETIC)
version: 3.1
source: synthetic
access: all-authenticated
topics: scopes
---
# Scope Catalogue

## Standard user scopes
openid is required for every authorization_code client. profile and email are available to all user-facing applications. phone and address are available only to customer applications.

## Restricted scopes
The groups scope exposes workforce group membership and requires a security review before approval.

## Service scopes
Machine-to-machine service applications request the internal_api scope and must not request user scopes such as openid or profile.
