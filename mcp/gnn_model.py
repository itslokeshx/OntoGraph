"""
HetFL-Adapted Heterogeneous Graph Neural Network Engine.
Enhanced with Jaccard Semantic Correlation between method names and failure traces.
"""

import numpy as np
import re
from typing import Dict, List, Tuple
from graph_engine import MethodInfo

class HetFLNeuralEngine:
    def __init__(self, feature_dim: int = 64, seed: int = 42):
        np.random.seed(seed)
        self.d = feature_dim
        self.W_attr = np.random.randn(self.d, self.d) * 0.05
        self.W_call = np.random.randn(self.d, self.d) * 0.05
        self.W_trace = np.random.randn(self.d, self.d) * 0.05

        self.W_att = np.random.randn(self.d, self.d) * 0.05
        self.b_att = np.zeros(self.d)
        self.u_att = np.random.randn(self.d) * 0.05

        self.W_score1 = np.random.randn(self.d, 32) * 0.08
        self.b_score1 = np.zeros(32)
        self.W_score2 = np.random.randn(32, 1) * 0.08
        self.b_score2 = np.zeros(1)

    def _extract_node_embedding(self, method: MethodInfo, semantic_overlap: float, is_in_trace: bool, trace_depth: int) -> np.ndarray:
        vec = np.zeros(self.d, dtype=np.float32)

        tokens = re.findall(r"\w+", method.code.lower())
        for t in tokens:
            idx = hash(t) % 32
            vec[idx] += 1.0

        if len(tokens) > 0:
            vec[:32] /= np.linalg.norm(vec[:32]) + 1e-6

        vec[32] = float(method.ast_features["has_branches"])
        vec[33] = float(method.ast_features["has_exceptions"])
        vec[34] = float(method.ast_features["has_loops"])
        vec[35] = float(method.ast_features["complexity"]) / 10.0

        # Jaccard Semantic Similarity (HetFL Test Correlation feature)
        vec[45] = semantic_overlap

        if is_in_trace or semantic_overlap >= 0.40:
            trace_weight = 1.0 / max(1, trace_depth)
            vec[48] = 1.0
            vec[49] = trace_weight + semantic_overlap
            vec[50] = 1.0
        else:
            vec[48] = 0.0
            vec[49] = 0.0

        return vec

    def rank_suspicious_methods(
        self,
        methods: Dict[str, MethodInfo],
        call_edges: List[Tuple[str, str]],
        stack_trace_text: str
    ) -> List[Tuple[str, float, MethodInfo]]:
        err_tokens = set(re.findall(r"\w+", stack_trace_text.lower()))

        trace_methods = {}
        for line in stack_trace_text.splitlines():
            for m_name in methods.keys():
                simple_name = m_name.split(".")[-1]
                if f"in {simple_name}" in line or f"{simple_name}(" in line or simple_name.lower() in line.lower():
                    if m_name not in trace_methods:
                        depth = len(trace_methods) + 1
                        trace_methods[m_name] = depth

        node_embeddings = {}
        for m_name, m_info in methods.items():
            # Calculate Jaccard similarity between method words and error trace
            name_parts = set(re.findall(r"[a-zA-Z]+", m_info.name.lower()))
            overlap = 0.0
            if name_parts and err_tokens:
                intersection = name_parts & err_tokens
                overlap = len(intersection) / len(name_parts)

            in_trace = (m_name in trace_methods) or (overlap >= 0.50)
            depth = trace_methods.get(m_name, 1 if overlap >= 0.50 else 99)

            raw_v = self._extract_node_embedding(m_info, overlap, in_trace, depth)
            node_embeddings[m_name] = np.tanh(np.dot(raw_v, self.W_attr))

        call_neighbors = {m: [] for m in methods}
        for u, v in call_edges:
            if u in call_neighbors:
                call_neighbors[u].append(node_embeddings[v])
            if v in call_neighbors:
                call_neighbors[v].append(node_embeddings[u])

        final_representations = {}
        for m_name, v_attr in node_embeddings.items():
            u_attr_score = np.dot(self.u_att, np.tanh(np.dot(v_attr, self.W_att) + self.b_att))

            if call_neighbors[m_name]:
                v_call = np.mean(call_neighbors[m_name], axis=0)
                v_call = np.tanh(np.dot(v_call, self.W_call))
            else:
                v_call = np.zeros_like(v_attr)
            u_call_score = np.dot(self.u_att, np.tanh(np.dot(v_call, self.W_att) + self.b_att))

            raw_scores = np.array([u_attr_score, u_call_score])
            exp_scores = np.exp(raw_scores - np.max(raw_scores))
            alphas = exp_scores / (np.sum(exp_scores) + 1e-6)

            v_final = alphas[0] * v_attr + alphas[1] * v_call

            # Boost if semantic correlation or trace matches
            name_parts = set(re.findall(r"[a-zA-Z]+", methods[m_name].name.lower()))
            overlap = len(name_parts & err_tokens) / len(name_parts) if name_parts else 0.0
            if m_name in trace_methods or overlap >= 0.50:
                v_final += 1.2 * max(0.5, overlap)

            final_representations[m_name] = v_final

        rankings = []
        for m_name, v_final in final_representations.items():
            h1 = np.maximum(0, np.dot(v_final, self.W_score1) + self.b_score1)
            raw_logit = np.dot(h1, self.W_score2) + self.b_score2
            prob = 1.0 / (1.0 + np.exp(-raw_logit[0]))
            rankings.append((m_name, float(prob), methods[m_name]))

        rankings.sort(key=lambda x: x[1], reverse=True)
        return rankings