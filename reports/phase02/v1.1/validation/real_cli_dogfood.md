# Real-Repo CLI Dogfood (`expressjs/express`)

## 1. Natural-language symptom query (weighted + graph C1)
```json
{
  "schema": "retrieval-v1.1",
  "ws": "bf88cf89fa9a9044",
  "gen": 1,
  "snap": "gen:1:8d96e5bc3992",
  "req": "8bcc0d9e93cc",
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
      "file_id": 92,
      "path": "lib/response.js",
      "lang": "javascript",
      "score": 1.0,
      "sha": "efe24afe2978",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#1 [path,identifiers,literals] header,invalid,middleware,on",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 2,
      "file_id": 87,
      "path": "examples/web-service/index.js",
      "lang": "javascript",
      "score": 0.847105,
      "sha": "726532ea16b8",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#2 [identifiers,literals,body] invalid,middleware,on",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 3,
      "file_id": 89,
      "path": "lib/application.js",
      "lang": "javascript",
      "score": 0.766692,
      "sha": "6d7e08355025",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#3 [path,identifiers,literals] header,middleware,on,request",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 4,
      "file_id": 90,
      "path": "lib/express.js",
      "lang": "javascript",
      "score": 0.710707,
      "sha": "4f35e8273a5e",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#4 [identifiers,body] middleware,on,request,response",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 5,
      "file_id": 14,
      "path": "examples/content-negotiation/index.js",
      "lang": "javascript",
      "score": 0.61976,
      "sha": "fadf6827e28b",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#5 [path,identifiers,literals] middleware,on,response",
          "channel": "lexical"
        }
      ]
    }
  ],
  "protected": [],
  "page": {
    "off": 0,
    "size": 5,
    "total": 73,
    "vis": 5,
    "rem_prot": 0,
    "more": true,
    "cursor": "cur_OoV3HhNWiOwLlMiM",
    "broaden": true,
    "btok": "brd_hZYDPJcwMxW6RzOh"
  },
  "counts": {
    "pool": 73,
    "exact": 0,
    "lex": 45,
    "prot": 8,
    "graph_add": 28,
    "sem_add": 0,
    "rec_add": 0,
    "proj_files": 73,
    "omit_ctx": 0,
    "origins": {
      "lexical": 45,
      "graph": 28
    }
  },
  "bytes": 2061
}
```

## 2. Streaming local stack-trace log with secret redaction
```json
{
  "schema": "retrieval-v1.1",
  "ws": "bf88cf89fa9a9044",
  "gen": 1,
  "snap": "gen:1:8d96e5bc3992",
  "req": "6daddd8d3ef2",
  "profile": "default",
  "regime": "ordinary_nl",
  "policy": "c1-v1.1.0",
  "status": "OK",
  "evidence": "moderate",
  "next": "Inspect top candidates or run broaden to inspect up to 500-1,000 files.",
  "degraded": [],
  "results": [
    {
      "rank": 1,
      "file_id": 51,
      "path": "examples/mvc/lib/boot.js",
      "lang": "javascript",
      "score": 0.016393,
      "sha": "fd7eb252663f",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#1 [identifiers,body] handler",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 2,
      "file_id": 33,
      "path": "examples/error/index.js",
      "lang": "javascript",
      "score": 0.016129,
      "sha": "a82e4d69a686",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#2 [body] handler",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 3,
      "file_id": 59,
      "path": "examples/route-middleware/index.js",
      "lang": "javascript",
      "score": 0.015873,
      "sha": "8bbd84ce25e3",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#3 [body] handler",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 4,
      "file_id": 87,
      "path": "examples/web-service/index.js",
      "lang": "javascript",
      "score": 0.015625,
      "sha": "726532ea16b8",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#4 [body] handler",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 5,
      "file_id": 89,
      "path": "lib/application.js",
      "lang": "javascript",
      "score": 0.015385,
      "sha": "6d7e08355025",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#5 [body] handler",
          "channel": "lexical"
        }
      ]
    }
  ],
  "protected": [],
  "page": {
    "off": 0,
    "size": 5,
    "total": 33,
    "vis": 5,
    "rem_prot": 0,
    "more": true,
    "cursor": "cur_-CQXWTJPH6odWdAz",
    "broaden": true,
    "btok": "brd_tpt4HFENYgj_6xre"
  },
  "counts": {
    "pool": 33,
    "exact": 0,
    "lex": 5,
    "prot": 5,
    "graph_add": 28,
    "sem_add": 0,
    "rec_add": 0,
    "proj_files": 33,
    "omit_ctx": 0,
    "origins": {
      "lexical": 5,
      "graph": 28
    }
  },
  "diag": {
    "frames": 0,
    "anchors": 0,
    "errors": [],
    "routes": [],
    "bytes": 21475,
    "lines": 502,
    "truncated": false,
    "overlong": 0,
    "redactions": 1,
    "tpl_evicted": 0,
    "rec_evicted": 0,
    "ms": 5.08
  },
  "bytes": 2051
}
```

## 3. Snapshot-bound page 2 cursor
```json
{
  "status": "OK",
  "gen": 1,
  "offset": 5,
  "total": 73,
  "more": true,
  "results": [
    {
      "rank": 6,
      "file_id": 50,
      "path": "examples/mvc/index.js",
      "lang": "javascript",
      "score": 0.545301,
      "sha": "7ee423b13b06",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#6 [identifiers,literals,body] middleware,on,request,response",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 7,
      "file_id": 91,
      "path": "lib/request.js",
      "lang": "javascript",
      "score": 0.525618,
      "sha": "a9fda39c4472",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#7 [path,identifiers,literals] header,invalid,on,request",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 8,
      "file_id": 84,
      "path": "examples/view-locals/index.js",
      "lang": "javascript",
      "score": 0.487967,
      "sha": "a49cdf21100c",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#8 [identifiers,literals,body] middleware,on,request",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 9,
      "file_id": 59,
      "path": "examples/route-middleware/index.js",
      "lang": "javascript",
      "score": 0.468448,
      "sha": "8bbd84ce25e3",
      "ch": [
        "lexical"
      ],
      "prot": "none",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#9 [path,identifiers,literals] exception,middleware,on,request",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 10,
      "file_id": 33,
      "path": "examples/error/index.js",
      "lang": "javascript",
      "score": 0.459858,
      "sha": "a82e4d69a686",
      "ch": [
        "lexical"
      ],
      "prot": "none",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#10 [identifiers,literals,body] exception,middleware,on,request",
          "channel": "lexical"
        }
      ]
    }
  ]
}
```

## 4. Snapshot-bound broaden (500-file expansion)
```json
{
  "schema": "retrieval-v1.1",
  "ws": "bf88cf89fa9a9044",
  "gen": 1,
  "snap": "gen:1:8d96e5bc3992",
  "req": "8a5782130c29",
  "profile": "default",
  "regime": "broaden",
  "policy": "c1-v1.1.0",
  "status": "OK",
  "evidence": "moderate",
  "next": "Review top ranked candidates; use page/broaden if the relevant module is absent.",
  "degraded": [],
  "results": [
    {
      "rank": 1,
      "file_id": 92,
      "path": "lib/response.js",
      "lang": "javascript",
      "score": 0.016393,
      "sha": "efe24afe2978",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#1 [path,identifiers,literals] header,invalid,middleware,on",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 2,
      "file_id": 87,
      "path": "examples/web-service/index.js",
      "lang": "javascript",
      "score": 0.016129,
      "sha": "726532ea16b8",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#2 [identifiers,literals,body] invalid,middleware,on",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 3,
      "file_id": 89,
      "path": "lib/application.js",
      "lang": "javascript",
      "score": 0.015873,
      "sha": "6d7e08355025",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#3 [path,identifiers,literals] header,middleware,on,request",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 4,
      "file_id": 90,
      "path": "lib/express.js",
      "lang": "javascript",
      "score": 0.015625,
      "sha": "4f35e8273a5e",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#4 [identifiers,body] middleware,on,request,response",
          "channel": "lexical"
        }
      ]
    },
    {
      "rank": 5,
      "file_id": 14,
      "path": "examples/content-negotiation/index.js",
      "lang": "javascript",
      "score": 0.015385,
      "sha": "fadf6827e28b",
      "ch": [
        "lexical"
      ],
      "prot": "lexical_leader",
      "reasons": [
        {
          "code": "bm25_match",
          "detail": "bm25#5 [path,identifiers,literals] middleware,on,response",
          "channel": "lexical"
        }
      ]
    }
  ],
  "protected": [],
  "page": {
    "off": 0,
    "size": 5,
    "total": 73,
    "vis": 5,
    "rem_prot": 0,
    "more": true,
    "cursor": "cur_qkHHG_9_MA1E4CS3",
    "broaden": true,
    "btok": "brd_O2V7biwSlzkYtLcI"
  },
  "counts": {
    "pool": 73,
    "exact": 0,
    "lex": 45,
    "prot": 8,
    "graph_add": 28,
    "sem_add": 0,
    "rec_add": 0,
    "proj_files": 73,
    "omit_ctx": 0,
    "origins": {
      "lexical": 45,
      "graph": 28
    }
  },
  "bytes": 2051
}
```
