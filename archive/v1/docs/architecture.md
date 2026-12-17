# Indexer architecture

The production entry point is `indexer.indexer.index_repo`. Both `ontograph` and `python -m indexer` call the same CLI. The pipeline publishes source, syntax, and graph evidence in SQLite.

```mermaid
flowchart LR
    A[Working tree] --> B[Inventory and source capture]
    B --> C[Tree-sitter parsing]
    C --> D[Archive syntax and extract facts]
    D --> E[Resolve graph relationships]
    D --> F[Optional compiler evidence]
    E --> G[Published SQLite snapshot]
    F --> G
    G --> H[Query, audit, and export]
```

## Implementation map

| Responsibility | Modules |
| --- | --- |
| Orchestrate indexing and transactions | [`indexer.py`](../indexer/indexer.py) |
| Discover paths, archive content, and identify changes | [`inventory.py`](../indexer/inventory.py), [`snapshots.py`](../indexer/snapshots.py), [`merkle_sync.py`](../indexer/merkle_sync.py) |
| Parse and extract source facts | [`languages.py`](../indexer/languages.py), [`parsing.py`](../indexer/parsing.py), [`syntax.py`](../indexer/syntax.py), [`structure.py`](../indexer/structure.py), [`extractor.py`](../indexer/extractor.py) |
| Resolve imports, calls, and web edges | [`resolver.py`](../indexer/resolver.py), [`web.py`](../indexer/web.py) |
| Record compiler declarations and Git co-change | [`providers.py`](../indexer/providers.py), [`git_cochange.py`](../indexer/git_cochange.py) |
| Persist, audit, and export | [`graph_store.py`](../indexer/graph_store.py), [`audit.py`](../indexer/audit.py), [`export.py`](../indexer/export.py) |
| Expose commands and review workflows | [`cli.py`](../indexer/cli.py), [`handcheck.py`](../indexer/handcheck.py), [`inspect_trees.py`](../indexer/inspect_trees.py) |

The source archive stores exact bytes by digest. The syntax archive stores the available concrete syntax tree, gaps, and diagnostics. The compact graph is derived from these inputs and stores file, function, and UI element nodes with source evidence. A projected function body can be truncated for display. Use `ontograph source` to recover complete bytes.

Incremental indexing compares the working tree with its archived inputs, reparses changed content, and re-resolves affected relationships. Additions, deletions, and relevant configuration changes can widen the resolution scope. The equivalence fixtures compare canonical results from incremental and full builds.

## Schema 8 and graph relationships

| Forward edge | Inverse | Endpoints |
| --- | --- | --- |
| `DEFINES` | `DEFINED_BY` | File → Function |
| `IMPORTS` | `IMPORTED_BY` | File → File |
| `CALLS` | `CALLED_BY` | Function → Function |
| `GIT_CO_CHANGE` | `GIT_CO_CHANGE` | File ↔ File |
| `RENDERS` | `RENDERED_BY` | Function → Function |
| `UI_BINDS_HANDLER` | `HANDLER_BOUND_BY` | UI element → Function |
| `FETCHES_API_ROUTE` | `HANDLES_ROUTE` | Function → Function |

`web_facts` stores extracted module and site facts. `web_edge_sites` stores source receipts for the web relationships. HTTP edges also carry the method, normalized path, and backend registration span. Optional compiler declarations are recorded in `compiler_sites`.

Trusted call queries default to confidence of at least 0.5. Confidence expresses the resolution rule's weight. Site counts and distinct edge counts describe different quantities, since multiple calls can connect the same endpoints. [Ontology contract and historical schema details](../reports/stage01/ontology_contract.md)

Schema 7 upgrades to schema 8 in place while retaining source and syntax archives. Supported older schemas 2–6 can be rebuilt with `ontograph index --force` against the original checkout. The rebuild creates a SQLite backup. [CLI reference](cli.md)
