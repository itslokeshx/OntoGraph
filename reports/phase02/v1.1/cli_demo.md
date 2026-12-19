# Phase 2 CLI Demo (Captured Live Outputs)

## 1. Symptom query with explicit path protection
```json
{
  "schema": "retrieval-v1.1",
  "ws": "fd231fd3ebd78c6e",
  "gen": 1,
  "snap": "gen:1:9f5d0160ffcc",
  "req": "b3d922fb271b",
  "profile": "default",
  "regime": "verified_path_or_trace",
  "policy": "c1-v1.1.0",
  "status": "OK",
  "evidence": "strong",
  "next": "Inspect cited lines in the top protected files; verify root cause before editing.",
  "degraded": [],
  "results": [
    {
      "rank": 1,
      "file_id": 2,
      "path": "backend/late_refund.py",
      "lang": "python",
      "score": 1.0,
      "sha": "c50f4743e041",
      "ch": [
        "exact",
        "lexical"
      ],
      "prot": "direct_anchor",
      "reasons": [
        {
          "code": "exact_explicit_path",
          "detail": "backend/late_refund.py",
          "channel": "exact"
        },
        {
          "code": "bm25_match",
          "detail": "bm25#21 [body] pending",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 2,
      "file_id": 3,
      "path": "backend/orders.js",
      "lang": "javascript",
      "score": 1.0,
      "sha": "df25b2c5df41",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#1 [path,identifiers,literals] order,payment,pending,succeeds",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 3,
      "file_id": 7,
      "path": "frontend/apiClient.js",
      "lang": "javascript",
      "score": 1e-06,
      "sha": "58195c225f26",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#2 [identifiers,body] order,payment",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 4,
      "file_id": 13,
      "path": "services/svc_0/handler_00000.py",
      "lang": "python",
      "score": 1e-06,
      "sha": "1ccc41fc310b",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#3 [body] order,payment,pending",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 5,
      "file_id": 14,
      "path": "services/svc_0/handler_00001.py",
      "lang": "python",
      "score": 1e-06,
      "sha": "4a7293dfdbca",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#4 [body] order,payment,pending",
          "channel": "lexical"
        }
      ]
    }
  ],
  "protected": [
    {
      "rank": 1,
      "file_id": 2,
      "path": "backend/late_refund.py",
      "lang": "python",
      "score": 1.0,
      "sha": "c50f4743e041",
      "ch": [
        "exact",
        "lexical"
      ],
      "prot": "direct_anchor",
      "reasons": [
        {
          "code": "exact_explicit_path",
          "detail": "backend/late_refund.py",
          "channel": "exact"
        }
      ]
    }
  ],
  "page": {
    "off": 0,
    "size": 5,
    "total": 22,
    "vis": 5,
    "rem_prot": 0,
    "more": true,
    "cursor": "cur_WZRC034rzivyBiM4",
    "broaden": true,
    "btok": "brd_HCze_URIPnM3DI1P"
  },
  "counts": {
    "pool": 22,
    "exact": 1,
    "lex": 21,
    "prot": 9,
    "graph_add": 1,
    "sem_add": 0,
    "rec_add": 0,
    "proj_files": 22,
    "omit_ctx": 0,
    "origins": {
      "exact": 1,
      "lexical": 20,
      "graph": 1
    }
  },
  "bytes": 2285
}
```

## 2. Full-stack checkout trace
```json
{
  "schema": "retrieval-v1.1",
  "ws": "fd231fd3ebd78c6e",
  "gen": 1,
  "snap": "gen:1:9f5d0160ffcc",
  "req": "5a52c10bf171",
  "profile": "default",
  "regime": "strong_error_or_lexical",
  "policy": "c1-v1.1.0",
  "status": "OK",
  "evidence": "moderate",
  "next": "Review top ranked candidates; use page/broaden if the relevant module is absent.",
  "degraded": [],
  "results": [
    {
      "rank": 1,
      "file_id": 6,
      "path": "frontend/CheckoutPage.jsx",
      "lang": "jsx",
      "score": 1.0,
      "sha": "26a14ec6157d",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#1 [path,identifiers,literals] checkout,checkoutpage,order,page",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 2,
      "file_id": 7,
      "path": "frontend/apiClient.js",
      "lang": "javascript",
      "score": 0.650662,
      "sha": "58195c225f26",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#2 [identifiers,literals,body] checkout,order,payment,submit",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 3,
      "file_id": 3,
      "path": "backend/orders.js",
      "lang": "javascript",
      "score": 0.645352,
      "sha": "df25b2c5df41",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#3 [path,identifiers,body] order,payment,settle,settleorder",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 4,
      "file_id": 4,
      "path": "backend/server.js",
      "lang": "javascript",
      "score": 0.20965,
      "sha": "82da560ab0e4",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#4 [identifiers,literals,body] checkout,order,settle,settleorder",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 5,
      "file_id": 13,
      "path": "services/svc_0/handler_00000.py",
      "lang": "python",
      "score": 0.015737,
      "sha": "1ccc41fc310b",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#5 [body] checkout,order,payment",
          "channel": "lexical"
        }
      ]
    }
  ],
  "protected": [],
  "page": {
    "off": 0,
    "size": 5,
    "total": 21,
    "vis": 5,
    "rem_prot": 0,
    "more": true,
    "cursor": "cur_iM3r9edIntP9we-o",
    "broaden": true,
    "btok": "brd_fp38mpejZhOAInVL"
  },
  "counts": {
    "pool": 21,
    "exact": 0,
    "lex": 21,
    "prot": 8,
    "graph_add": 0,
    "sem_add": 0,
    "rec_add": 0,
    "proj_files": 21,
    "omit_ctx": 0,
    "origins": {
      "lexical": 21
    }
  },
  "bytes": 2035
}
```

## 3. Honest NO_MATCH failure case
```json
{
  "schema": "retrieval-v1.1",
  "ws": "fd231fd3ebd78c6e",
  "gen": 1,
  "snap": "gen:1:9f5d0160ffcc",
  "req": "1850fec4f480",
  "profile": "default",
  "regime": "vague_or_zero_overlap",
  "policy": "c1-v1.1.0",
  "status": "WEAK_EVIDENCE",
  "evidence": "weak",
  "next": "Provide a stack trace, HTTP route, exact identifier, or local error log path.",
  "degraded": [
    "auto_broadened:small_candidate_pool",
    "low_lexical_confidence"
  ],
  "results": [
    {
      "rank": 1,
      "file_id": 12,
      "path": "scripts/billing_sync.rb",
      "lang": "ruby",
      "score": 0.016393,
      "sha": "4ba9e3cd187b",
      "ch": [
        "lexical",
        "recovery"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#1 [path,body] billing",
          "channel": "lexical"
        }
      ],
      "parse": "SKIPPED"
    }
  ],
  "protected": [],
  "page": {
    "off": 0,
    "size": 5,
    "total": 1,
    "vis": 1,
    "rem_prot": 0,
    "more": false,
    "cursor": null,
    "broaden": true,
    "btok": "brd__xQCCR4Jp7EaTIrf"
  },
  "counts": {
    "pool": 1,
    "exact": 0,
    "lex": 1,
    "prot": 1,
    "graph_add": 0,
    "sem_add": 0,
    "rec_add": 0,
    "proj_files": 1,
    "omit_ctx": 0,
    "origins": {
      "lexical": 1
    }
  },
  "bytes": 964
}
```

## 4. Snapshot-bound page 2 cursor
```json
{
  "status": "OK",
  "gen": 1,
  "offset": 5,
  "total": 21,
  "more": true,
  "results": [
    {
      "rank": 6,
      "file_id": 14,
      "path": "services/svc_0/handler_00001.py",
      "lang": "python",
      "score": 0.015737,
      "sha": "4a7293dfdbca",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#6 [body] checkout,order,payment",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 7,
      "file_id": 15,
      "path": "services/svc_0/handler_00002.py",
      "lang": "python",
      "score": 0.015737,
      "sha": "3662c6423e48",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#7 [body] checkout,order,payment",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 8,
      "file_id": 16,
      "path": "services/svc_0/handler_00003.py",
      "lang": "python",
      "score": 0.015737,
      "sha": "97aeb2f259b9",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#8 [body] checkout,order,payment",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 9,
      "file_id": 17,
      "path": "services/svc_0/handler_00010.py",
      "lang": "python",
      "score": 0.015737,
      "sha": "6131c308f206",
      "ch": [
        "lexical"
      ],
      "prot": "none",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#9 [body] checkout,order,payment",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 10,
      "file_id": 18,
      "path": "services/svc_0/handler_00011.py",
      "lang": "python",
      "score": 0.015737,
      "sha": "be496a09e02a",
      "ch": [
        "lexical"
      ],
      "prot": "none",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#10 [body] checkout,order,payment",
          "channel": "lexical"
        }
      ]
    }
  ]
}
```
