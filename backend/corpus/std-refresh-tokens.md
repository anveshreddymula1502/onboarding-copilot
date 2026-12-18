---
doc_id: std-refresh-tokens
title: Refresh Token Standard (SYNTHETIC)
version: 1.1
source: synthetic
access: all-authenticated
topics: refresh-tokens
---
# Refresh Token Standard

## When refresh tokens are issued
Refresh tokens are issued only to clients that request the offline_access scope and are registered for the refresh_token grant alongside authorization_code.

## Rotation
Refresh tokens are rotated on every use. Public clients receive refresh tokens with a shorter maximum lifetime than confidential clients.
