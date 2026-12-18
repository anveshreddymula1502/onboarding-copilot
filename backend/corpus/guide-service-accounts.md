---
doc_id: guide-service-accounts
title: Service Application Onboarding Guide (SYNTHETIC)
version: 1.0
source: synthetic
access: all-authenticated
topics: service-accounts
---
# Service Application Onboarding Guide

## Grant type
Service applications use only the client_credentials grant. They have no redirect URIs and no interactive login.

## Scopes and ownership
Service applications request the internal_api scope. A named technical owner is responsible for credential rotation.
