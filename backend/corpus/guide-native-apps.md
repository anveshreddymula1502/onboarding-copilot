---
doc_id: guide-native-apps
title: Native Application Guide (SYNTHETIC)
version: 1.1
source: synthetic
access: all-authenticated
topics: native-apps
---
# Native Application Guide

## Redirects for native apps
Native applications use either a loopback redirect (http://127.0.0.1 with a dynamic port) or a private-use URI scheme in reverse-domain form, such as com.example.app:/callback, under an approved domain.

## Public client rules
Native applications are public clients. They use token_endpoint_auth_method none and PKCE with S256, and never embed client secrets.
