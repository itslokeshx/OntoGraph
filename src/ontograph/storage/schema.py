"""Versioned SQLite schema v1 definitions (WAL + external-content FTS5)."""

from __future__ import annotations

import sqlite3

from ontograph.config import SCHEMA_VERSION

FTS5_SUPPORTS_CONTENTLESS_DELETE: bool = sqlite3.sqlite_version_info >= (3, 43, 0)
_FTS5_CONTENT_CLAUSE = (
    "content='',\n        contentless_delete=1,"
    if FTS5_SUPPORTS_CONTENTLESS_DELETE
    else "content='fts_docs',\n        content_rowid='file_id',"
)

BULK_SECONDARY_INDEXES: tuple[tuple[str, str], ...] = (
    ("idx_files_sha256", "CREATE INDEX IF NOT EXISTS idx_files_sha256 ON files(sha256)"),
    (
        "idx_inventory_status",
        "CREATE INDEX IF NOT EXISTS idx_inventory_status ON inventory(status)",
    ),
    ("idx_nodes_file_id", "CREATE INDEX IF NOT EXISTS idx_nodes_file_id ON nodes(file_id)"),
    ("idx_nodes_qualname", "CREATE INDEX IF NOT EXISTS idx_nodes_qualname ON nodes(qualname)"),
    (
        "idx_nodes_short_name",
        "CREATE INDEX IF NOT EXISTS idx_nodes_short_name ON nodes(short_name)",
    ),
    ("idx_nodes_kind", "CREATE INDEX IF NOT EXISTS idx_nodes_kind ON nodes(kind, subtype)"),
    (
        "idx_refs_source_file",
        "CREATE INDEX IF NOT EXISTS idx_refs_source_file ON refs(source_file_id)",
    ),
    ("idx_refs_owner", "CREATE INDEX IF NOT EXISTS idx_refs_owner ON refs(owner_node_id)"),
    ("idx_refs_target", "CREATE INDEX IF NOT EXISTS idx_refs_target ON refs(target_node_id)"),
    ("idx_refs_status", "CREATE INDEX IF NOT EXISTS idx_refs_status ON refs(resolution_status)"),
    (
        "idx_edges_src_family",
        "CREATE INDEX IF NOT EXISTS idx_edges_src_family ON edges(src_id, family)",
    ),
    (
        "idx_edges_dst_family",
        "CREATE INDEX IF NOT EXISTS idx_edges_dst_family ON edges(dst_id, family)",
    ),
    (
        "idx_edges_family_trusted",
        "CREATE INDEX IF NOT EXISTS idx_edges_family_trusted ON edges(family, trusted)",
    ),
    (
        "idx_edges_source_file",
        "CREATE INDEX IF NOT EXISTS idx_edges_source_file ON edges(source_file)",
    ),
    (
        "idx_lookup_deps_key",
        "CREATE INDEX IF NOT EXISTS idx_lookup_deps_key ON lookup_deps(dep_key)",
    ),
)

DDL_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS metadata (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workspaces (
        workspace_id TEXT PRIMARY KEY,
        canonical_root TEXT NOT NULL UNIQUE,
        schema_version INTEGER NOT NULL,
        ready_gen INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL,
        lexical_ready INTEGER NOT NULL DEFAULT 0,
        structural_ready INTEGER NOT NULL DEFAULT 0,
        provider_state TEXT NOT NULL DEFAULT 'disabled',
        freshness TEXT NOT NULL DEFAULT 'verified',
        source_scope TEXT NOT NULL DEFAULT 'saved_files',
        dirty_count INTEGER NOT NULL DEFAULT 0,
        last_reconcile TEXT,
        degraded_reasons TEXT NOT NULL DEFAULT '[]'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS generations (
        gen INTEGER PRIMARY KEY,
        workspace_id TEXT NOT NULL,
        parent_gen INTEGER NOT NULL DEFAULT 0,
        state TEXT NOT NULL,
        graph_dir TEXT,
        manifest_sha256 TEXT,
        policy_fingerprint TEXT,
        base_commit TEXT,
        created_at TEXT NOT NULL,
        capabilities_json TEXT NOT NULL DEFAULT '{"lexical":true,"structural":true,"scip":false}',
        FOREIGN KEY (workspace_id) REFERENCES workspaces(workspace_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS source_blobs (
        sha256 TEXT PRIMARY KEY,
        size INTEGER NOT NULL,
        compressed_size INTEGER NOT NULL,
        encoding TEXT NOT NULL,
        encoding_reliable INTEGER NOT NULL,
        line_ending TEXT NOT NULL,
        bom TEXT,
        ref_count INTEGER NOT NULL DEFAULT 0,
        created_gen INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS generation_sources (
        gen INTEGER NOT NULL,
        path TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        PRIMARY KEY (gen, path),
        FOREIGN KEY (gen) REFERENCES generations(gen) ON DELETE CASCADE,
        FOREIGN KEY (sha256) REFERENCES source_blobs(sha256)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS inventory (
        path TEXT PRIMARY KEY,
        entry_kind TEXT NOT NULL,
        status TEXT NOT NULL,
        reason TEXT,
        language TEXT,
        support_level TEXT,
        size INTEGER NOT NULL DEFAULT 0,
        mtime_ns INTEGER NOT NULL DEFAULT 0,
        sha256 TEXT,
        parse_status TEXT NOT NULL,
        git_tracked INTEGER NOT NULL DEFAULT 0,
        is_binary INTEGER NOT NULL DEFAULT 0,
        encoding TEXT,
        encoding_reliable INTEGER NOT NULL DEFAULT 0,
        line_ending TEXT,
        generation INTEGER NOT NULL,
        policy_version TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS files (
        file_id INTEGER PRIMARY KEY AUTOINCREMENT,
        path TEXT NOT NULL UNIQUE,
        language TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        size INTEGER NOT NULL,
        mtime_ns INTEGER NOT NULL,
        parse_status TEXT NOT NULL,
        generation INTEGER NOT NULL,
        encoding TEXT NOT NULL,
        encoding_reliable INTEGER NOT NULL,
        line_ending TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS nodes (
        node_id INTEGER PRIMARY KEY AUTOINCREMENT,
        symbol_key TEXT NOT NULL UNIQUE,
        file_id INTEGER,
        file_path TEXT,
        kind INTEGER NOT NULL,
        subtype TEXT NOT NULL,
        qualname TEXT NOT NULL,
        short_name TEXT NOT NULL,
        signature TEXT NOT NULL DEFAULT '',
        byte_start INTEGER NOT NULL DEFAULT 0,
        byte_end INTEGER NOT NULL DEFAULT 0,
        line_start INTEGER NOT NULL DEFAULT 0,
        line_end INTEGER NOT NULL DEFAULT 0,
        metadata_json TEXT DEFAULT NULL,
        FOREIGN KEY (file_id) REFERENCES files(file_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS refs (
        ref_id INTEGER PRIMARY KEY AUTOINCREMENT,
        ref_key TEXT NOT NULL UNIQUE,
        owner_node_id INTEGER,
        owner_key TEXT NOT NULL,
        source_file_id INTEGER NOT NULL,
        source_file TEXT NOT NULL,
        raw_name TEXT NOT NULL,
        kind TEXT NOT NULL,
        byte_start INTEGER NOT NULL,
        byte_end INTEGER NOT NULL,
        line_start INTEGER NOT NULL,
        line_end INTEGER NOT NULL,
        receiver_expr TEXT,
        arity INTEGER,
        resolution_status TEXT NOT NULL,
        target_node_id INTEGER,
        target_key TEXT,
        confidence REAL NOT NULL DEFAULT 0.0,
        provenance TEXT NOT NULL,
        evidence_json TEXT DEFAULT NULL,
        FOREIGN KEY (source_file_id) REFERENCES files(file_id) ON DELETE CASCADE,
        FOREIGN KEY (owner_node_id) REFERENCES nodes(node_id) ON DELETE CASCADE,
        FOREIGN KEY (target_node_id) REFERENCES nodes(node_id) ON DELETE SET NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS edges (
        edge_id INTEGER PRIMARY KEY AUTOINCREMENT,
        edge_key TEXT NOT NULL UNIQUE,
        src_id INTEGER NOT NULL,
        dst_id INTEGER NOT NULL,
        family INTEGER NOT NULL,
        subtype TEXT NOT NULL,
        confidence REAL NOT NULL,
        provenance TEXT NOT NULL,
        resolution_tier TEXT NOT NULL,
        trusted INTEGER NOT NULL,
        source_file TEXT,
        byte_start INTEGER NOT NULL DEFAULT 0,
        byte_end INTEGER NOT NULL DEFAULT 0,
        line_start INTEGER NOT NULL DEFAULT 0,
        line_end INTEGER NOT NULL DEFAULT 0,
        source_sha256 TEXT,
        generation INTEGER NOT NULL,
        metadata_json TEXT DEFAULT NULL,
        FOREIGN KEY (src_id) REFERENCES nodes(node_id) ON DELETE CASCADE,
        FOREIGN KEY (dst_id) REFERENCES nodes(node_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS fts_docs (
        file_id INTEGER PRIMARY KEY,
        path TEXT NOT NULL,
        identifiers TEXT NOT NULL,
        literals TEXT NOT NULL,
        body TEXT NOT NULL,
        FOREIGN KEY (file_id) REFERENCES files(file_id) ON DELETE CASCADE
    )
    """,
    f"""
    CREATE VIRTUAL TABLE IF NOT EXISTS fts_files USING fts5(
        path,
        identifiers,
        literals,
        body,
        {_FTS5_CONTENT_CLAUSE}
        tokenize='unicode61 tokenchars _'
    )
    """,
    f"""
    CREATE VIRTUAL TABLE IF NOT EXISTS fts_doc_files USING fts5(
        path,
        identifiers,
        literals,
        body,
        {_FTS5_CONTENT_CLAUSE}
        tokenize='unicode61 tokenchars _'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cards (
        node_id INTEGER PRIMARY KEY,
        card_schema TEXT NOT NULL,
        text_hash TEXT NOT NULL,
        model_revision TEXT NOT NULL,
        vector_ref TEXT,
        FOREIGN KEY (node_id) REFERENCES nodes(node_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS extraction_cache (
        path TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        language TEXT NOT NULL,
        parser_version TEXT NOT NULL,
        payload BLOB NOT NULL,
        PRIMARY KEY (path, sha256, language, parser_version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lookup_deps (
        file_path TEXT NOT NULL,
        dep_key TEXT NOT NULL,
        PRIMARY KEY (file_path, dep_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS file_surfaces (
        file_path TEXT PRIMARY KEY,
        exports_digest TEXT NOT NULL,
        decl_lines_digest TEXT NOT NULL,
        free_names_json TEXT NOT NULL,
        routes_json TEXT NOT NULL,
        data_keys_json TEXT NOT NULL,
        cfg_dir TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS scip_evidence (
        evidence_id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_path TEXT NOT NULL,
        source_sha256 TEXT NOT NULL,
        provider_version TEXT NOT NULL,
        ref_key TEXT NOT NULL,
        symbol_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        byte_start INTEGER NOT NULL,
        byte_end INTEGER NOT NULL,
        target_symbol_id TEXT,
        status TEXT NOT NULL,
        provenance TEXT NOT NULL,
        detail_json TEXT NOT NULL DEFAULT '{}'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cas_pack_entries (
        sha256 TEXT PRIMARY KEY,
        pack_name TEXT NOT NULL,
        offset INTEGER NOT NULL,
        compressed_len INTEGER NOT NULL,
        raw_size INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dir_merkle (
        rel_dir TEXT PRIMARY KEY,
        mtime_ns INTEGER NOT NULL,
        child_count INTEGER NOT NULL,
        subtree_hash TEXT NOT NULL,
        generation INTEGER NOT NULL
    )
    """,
    # Non-redundant lookup indexes
    "CREATE INDEX IF NOT EXISTS idx_files_sha256 ON files(sha256)",
    "CREATE INDEX IF NOT EXISTS idx_inventory_status ON inventory(status)",
    "CREATE INDEX IF NOT EXISTS idx_nodes_file_id ON nodes(file_id)",
    "CREATE INDEX IF NOT EXISTS idx_nodes_qualname ON nodes(qualname)",
    "CREATE INDEX IF NOT EXISTS idx_nodes_short_name ON nodes(short_name)",
    "CREATE INDEX IF NOT EXISTS idx_nodes_kind ON nodes(kind, subtype)",
    "CREATE INDEX IF NOT EXISTS idx_refs_source_file ON refs(source_file_id)",
    "CREATE INDEX IF NOT EXISTS idx_refs_owner ON refs(owner_node_id)",
    "CREATE INDEX IF NOT EXISTS idx_refs_target ON refs(target_node_id)",
    "CREATE INDEX IF NOT EXISTS idx_refs_status ON refs(resolution_status)",
    "CREATE INDEX IF NOT EXISTS idx_edges_src_family ON edges(src_id, family)",
    "CREATE INDEX IF NOT EXISTS idx_edges_dst_family ON edges(dst_id, family)",
    "CREATE INDEX IF NOT EXISTS idx_edges_family_trusted ON edges(family, trusted)",
    "CREATE INDEX IF NOT EXISTS idx_edges_source_file ON edges(source_file)",
    "CREATE INDEX IF NOT EXISTS idx_lookup_deps_key ON lookup_deps(dep_key)",
    "CREATE INDEX IF NOT EXISTS idx_scip_file ON scip_evidence(file_path)",
    f"PRAGMA user_version = {SCHEMA_VERSION}",
)
