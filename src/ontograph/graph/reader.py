"""Memory-mapped read-only OGCSR v1 graph reader."""

from __future__ import annotations

import mmap
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.graph.validation import load_and_validate_manifest, resolve_array_path


class GraphReader:
    """Read-only memory-mapped accessor for immutable OGCSR v1 graph generations."""

    def __init__(self, graph_dir: Path, *, validate_checksums: bool = True) -> None:
        self.graph_dir = graph_dir
        self.manifest: dict[str, Any] = load_and_validate_manifest(
            graph_dir, verify_checksums=validate_checksums
        )
        self.node_count = int(self.manifest["node_count"])
        self.canonical_edge_count = int(self.manifest["canonical_edge_count"])
        self.generation = int(self.manifest["generation"])
        self._closed = False
        self._mmaps: list[mmap.mmap] = []
        self._files: list[Any] = []

        arrays = self.manifest["arrays"]
        try:
            self.node_ids = self._map_array(
                resolve_array_path(graph_dir, self.manifest, arrays["node_ids"]["filename"]), "<u8"
            )
            self.indptr = self._map_array(
                resolve_array_path(graph_dir, self.manifest, arrays["indptr"]["filename"]), "<u8"
            )
            self.indices = self._map_array(
                resolve_array_path(graph_dir, self.manifest, arrays["indices"]["filename"]), "<u4"
            )
            self.edge_type = self._map_array(
                resolve_array_path(graph_dir, self.manifest, arrays["edge_type"]["filename"]), "u1"
            )
            self.conf = self._map_array(
                resolve_array_path(graph_dir, self.manifest, arrays["conf"]["filename"]), "<f4"
            )

            self.rev_indptr = self._map_array(
                resolve_array_path(graph_dir, self.manifest, arrays["reverse_indptr"]["filename"]),
                "<u8",
            )
            self.rev_indices = self._map_array(
                resolve_array_path(graph_dir, self.manifest, arrays["reverse_indices"]["filename"]),
                "<u4",
            )
            self.rev_edge_type = self._map_array(
                resolve_array_path(
                    graph_dir, self.manifest, arrays["reverse_edge_type"]["filename"]
                ),
                "u1",
            )
            self.rev_conf = self._map_array(
                resolve_array_path(graph_dir, self.manifest, arrays["reverse_conf"]["filename"]),
                "<f4",
            )

            self._db_to_dense: dict[int, int] = {
                int(nid): idx for idx, nid in enumerate(self.node_ids.tolist())
            }
        except BaseException:
            self.close()
            raise

    def _map_array(self, path: Path, dtype: str) -> np.ndarray[Any, Any]:
        size = path.stat().st_size
        if size == 0:
            return np.empty(0, dtype=dtype)
        fh = path.open("rb")
        self._files.append(fh)
        mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        self._mmaps.append(mm)
        return np.frombuffer(mm, dtype=dtype)

    def dense_index(self, db_node_id: int) -> int | None:
        return self._db_to_dense.get(db_node_id)

    def db_node_id(self, dense_idx: int) -> int:
        return int(self.node_ids[dense_idx])

    def out_degree(self, dense_idx: int) -> int:
        return int(self.indptr[dense_idx + 1] - self.indptr[dense_idx])

    def in_degree(self, dense_idx: int) -> int:
        return int(self.rev_indptr[dense_idx + 1] - self.rev_indptr[dense_idx])

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        # Release NumPy buffer views before closing mmaps
        self.node_ids = np.empty(0, dtype="<u8")
        self.indptr = np.empty(0, dtype="<u8")
        self.indices = np.empty(0, dtype="<u4")
        self.edge_type = np.empty(0, dtype="u1")
        self.conf = np.empty(0, dtype="<f4")
        self.rev_indptr = np.empty(0, dtype="<u8")
        self.rev_indices = np.empty(0, dtype="<u4")
        self.rev_edge_type = np.empty(0, dtype="u1")
        self.rev_conf = np.empty(0, dtype="<f4")
        for mm in self._mmaps:
            mm.close()
        for fh in self._files:
            fh.close()
        self._mmaps.clear()
        self._files.clear()

    def __enter__(self) -> GraphReader:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
