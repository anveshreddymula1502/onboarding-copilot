---
doc_id: std-client-registration
title: OIDC Client Registration Standard (SYNTHETIC)
version: 2.0
source: synthetic
access: all-authenticated
topics: client-registration
---
# OIDC Client Registration Standard

## Registration request
Every OIDC client is registered through the onboarding workflow. The registration record names the client_id, the realm, the authentication tree, the grant types, the scopes and the redirect URIs. Application teams never register clients directly in the identity platform.

## Client types by application type
Server-rendered web applications and service (machine-to-machine) applications are confidential clients. Single-page applications (spa) and native mobile or desktop applications are public clients because they cannot keep a secret.

## Naming
The client_id is lowercase, uses hyphens between words, and is unique within the realm.

## Environments
Register separate clients for dev, staging and prod. Prod clients must not share configuration or credentials with lower environments.
