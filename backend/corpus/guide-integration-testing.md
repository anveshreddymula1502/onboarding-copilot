---
doc_id: guide-integration-testing
title: Integration Testing Checklist (SYNTHETIC)
version: 1.0
source: synthetic
access: all-authenticated
topics: testing
---
# Integration Testing Checklist

## Before requesting prod
Test the login flow, token refresh and logout in staging before requesting a prod client. Verify that redirect URIs match exactly.

## Negative tests
Confirm that the application rejects tampered state parameters and mismatched redirect URIs.
