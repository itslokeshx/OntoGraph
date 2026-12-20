# Phase 1 Security & Threat Model

## Trust Boundary

All workspace files, filenames, configurations (`tsconfig.json`, `package.json`), symlinks, and Git commit messages are treated as **untrusted input**.

## Enforced Controls

1. **Workspace Containment (`WorkspaceJail`):** Rejects traversal (`..`), NUL bytes, backslashes, absolute out-of-root paths, and symlinks leaving `realpath(workspace_root)`. Uses `O_NOFOLLOW | O_NONBLOCK` and `fstat` invariance checks so special files (FIFOs, sockets, devices) cannot block indexing and symlink swaps fail safely.
2. **Zero Code Execution:** Indexing never executes `python`, `node`, `npm` lifecycle scripts, build scripts, or compiler binaries from target repositories.
3. **Sensitive-File Exclusion:** Excludes `.env`, `.env.*` (except explicit allowlisted templates `.env.example`, `.env.sample`, `.env.template`), `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`, `*.keystore`, `*.kdbx`, `id_rsa*`, `id_ed25519*`, `*credentials*.json`, `.npmrc`, `.pypirc`, `.netrc`. Static config extractors record key names only, never secret values.
4. **Private Local Storage:** Cache directory defaults outside the repository (`~/.cache/ontograph/<workspace_id>/`) with `0o700` directory and `0o600` file permissions; cache dirs inside the workspace are automatically pruned (`ontograph_cache_dir`).
5. **Deserialization & Resource Bounds:** Zero `pickle` deserialization (`extraction_cache` uses `zlib` + JSON; OGCSR uses fixed little-endian numeric arrays with SHA-256 verification). Per-file size caps (`max_file_bytes`, 2 MiB default) and traversal node/edge caps prevent unbounded memory allocation.

## Residual Limitations

- Pattern-based exclusion of sensitive credential files cannot guarantee detection of arbitrary hardcoded secrets embedded inside ordinary source files (e.g., an API key pasted into a `.ts` file).
- Local source snapshots (`CAS`) and SQLite databases store recovered source text locally in compressed form; host filesystem access controls protect that local cache.
