# Agent Instructions

This repository is intended to be published as a public GitHub project.

- Do not commit or document local absolute filesystem paths, private hostnames, internal IP addresses, credentials, tokens, cookies, certificates, database dumps, local SQLite files, or generated runtime artifacts.
- Keep real deployment configuration in local `.env` files only. Only `.env.example` with placeholder values may be committed.
- Use generic example domains such as `example.com` in documentation and tests.
- Before publishing or committing, run a sensitive-content scan and verify that `.gitignore` excludes local runtime outputs, virtual environments, caches, and secret files.
