# Development issue review

These 20 pre-fix issue receipts support manual inspection of the frozen development selection. They use exact canonical path matches against patch-derived eligible gold.

Rank is measured through 300 returned files. Traceback denotes detected stack frames. The notes identify observed behavior and leave unsupported causes open.

| Issue | Traceback | First gold rank | Gold files in 10-seed graph |
| --- | --- | ---: | ---: |
| `expressjs__express-5555` | No | 1 | 2/2 |
| `expressjs__express-3870` | No | 2 | 1/1 |
| `expressjs__express-3695` | No | 4 | 1/1 |
| `expressjs__express-3495` | No | 1 | 2/2 |
| `iamkun__dayjs-2532` | No | 8 | 1/1 |
| `iamkun__dayjs-2420` | No | 1 | 1/1 |
| `iamkun__dayjs-2377` | No | 1 | 1/1 |
| `iamkun__dayjs-2367` | No | 2 | 1/1 |
| `iamkun__dayjs-2231` | No | 11 | 1/1 |
| `iamkun__dayjs-2175` | Yes | 11 | 1/1 |
| `iamkun__dayjs-1964` | No | 5 | 1/3 |
| `iamkun__dayjs-1954` | No | 2 | 7/7 |
| `iamkun__dayjs-1725` | No | 5 | 1/1 |
| `iamkun__dayjs-1611` | No | 3 | 1/1 |
| `iamkun__dayjs-1567` | No | 30 | 1/1 |
| `iamkun__dayjs-1502` | No | 5 | 1/1 |
| `iamkun__dayjs-1470` | No | 1 | 1/1 |
| `iamkun__dayjs-1414` | No | 5 | 3/4 |
| `iamkun__dayjs-1321` | No | 22 | 1/1 |
| `iamkun__dayjs-1319` | No | 93 | 1/1 |

### expressjs__express-5555

- Pre-fix commit `a1fa90fcea7d8e844e1c9938ad095d62669c3abd`.
- Top five paths. `lib/response.js`, `lib/router/index.js`, `Contributing.md`, `History.md`, `lib/request.js`.
- Eligible gold. `History.md`, `lib/response.js`.
- Gold in graph. `History.md`, `lib/response.js`.
- First gold rank for BM25 and MiniLM max pooling. 2, 1.
- The top five contain gold.

### expressjs__express-3870

- Pre-fix commit `dc538f6e810bd462c98ee7e6aae24c64d4b1da93`.
- Top five paths. `lib/response.js`, `lib/application.js`, `History.md`, `examples/view-locals/index.js`, `examples/ejs/index.js`.
- Eligible gold. `lib/application.js`.
- Gold in graph. `lib/application.js`.
- First gold rank for BM25 and MiniLM max pooling. 6, 4.
- The top five contain gold.

### expressjs__express-3695

- Pre-fix commit `3ed5090ca91f6a387e66370d57ead94d886275e1`.
- Top five paths. `examples/error/index.js`, `lib/router/index.js`, `examples/error-pages/index.js`, `lib/router/layer.js`, `lib/router/route.js`.
- Eligible gold. `lib/router/layer.js`.
- Gold in graph. `lib/router/layer.js`.
- First gold rank for BM25 and MiniLM max pooling. 14, 9.
- The top five contain gold.

### expressjs__express-3495

- Pre-fix commit `8da51108e7bb501344c537d3f1f846a7477ae329`.
- Top five paths. `lib/request.js`, `test/req.hostname.js`, `test/req.host.js`, `lib/application.js`, `History.md`.
- Eligible gold. `History.md`, `lib/request.js`.
- Gold in graph. `History.md`, `lib/request.js`.
- First gold rank for BM25 and MiniLM max pooling. 1, 3.
- The top five contain gold.

### iamkun__dayjs-2532

- Pre-fix commit `f4cb2cfd77246116cb4151c74ca2f600a17cd951`.
- Top five paths. `src/plugin/timezone/index.js`, `CHANGELOG.md`, `test/plugin/timezone.test.js`, `test/plugin/customParseFormat.test.js`, `src/plugin/utc/index.js`.
- Eligible gold. `src/index.js`.
- Gold in graph. `src/index.js`.
- First gold rank for BM25 and MiniLM max pooling. 4, 46.
- The top five miss gold. The available evidence does not isolate the cause.

### iamkun__dayjs-2420

- Pre-fix commit `a9d7d0398d22ebd4bfc3812ca0134a97606d54d9`.
- Top five paths. `src/plugin/timezone/index.js`, `CHANGELOG.md`, `test/plugin/timezone.test.js`, `types/index.d.ts`, `README.md`.
- Eligible gold. `src/plugin/timezone/index.js`.
- Gold in graph. `src/plugin/timezone/index.js`.
- First gold rank for BM25 and MiniLM max pooling. 2, 130.
- The top five contain gold.

### iamkun__dayjs-2377

- Pre-fix commit `f0a0b546b074b3b511c2319a1ce83d412894b91f`.
- Top five paths. `src/plugin/duration/index.js`, `src/index.js`, `.github/ISSUE_TEMPLATE/--bug-report.md`, `test/plugin/duration.test.js`, `types/index.d.ts`.
- Eligible gold. `src/plugin/duration/index.js`.
- Gold in graph. `src/plugin/duration/index.js`.
- First gold rank for BM25 and MiniLM max pooling. 2, 1.
- The top five contain gold.

### iamkun__dayjs-2367

- Pre-fix commit `1fe1b1d9a214d3b8c9f267b432801424a493f1c4`.
- Top five paths. `test/plugin/duration.test.js`, `src/plugin/duration/index.js`, `CHANGELOG.md`, `types/index.d.ts`, `src/plugin/customParseFormat/index.js`.
- Eligible gold. `src/plugin/duration/index.js`.
- Gold in graph. `src/plugin/duration/index.js`.
- First gold rank for BM25 and MiniLM max pooling. 7, 1.
- The top five contain gold.

### iamkun__dayjs-2231

- Pre-fix commit `e70bee7f840c89ec523b9ac997e5ac621a522726`.
- Top five paths. `types/index.d.ts`, `CHANGELOG.md`, `src/plugin/devHelper/index.js`, `test/plugin/customParseFormat.test.js`, `src/plugin/customParseFormat/index.js`.
- Eligible gold. `src/index.js`.
- Gold in graph. `src/index.js`.
- First gold rank for BM25 and MiniLM max pooling. 9, 94.
- Expansion recovered gold outside the initial seeds.

### iamkun__dayjs-2175

- Pre-fix commit `e4468a46de423e7590f045a9e0f4b4a7251298e0`.
- Top five paths. `src/index.js`, `types/index.d.ts`, `CHANGELOG.md`, `test/plugin/preParsePostFormat.test.js`, `.github/ISSUE_TEMPLATE/--bug-report.md`.
- Eligible gold. `src/plugin/objectSupport/index.js`.
- Gold in graph. `src/plugin/objectSupport/index.js`.
- First gold rank for BM25 and MiniLM max pooling. 19, 20.
- Expansion recovered gold outside the initial seeds.

### iamkun__dayjs-1964

- Pre-fix commit `3d316117f04362d31f4e8bd349620b8414ce5d0c`.
- Top five paths. `CHANGELOG.md`, `test/locale/de.test.js`, `test/locale/en.test.js`, `test/locale/it-ch.test.js`, `src/locale/ar-ly.js`.
- Eligible gold. `src/locale/ar-ly.js`, `src/locale/mr.js`, `src/locale/sl.js`.
- Gold in graph. `src/locale/ar-ly.js`.
- First gold rank for BM25 and MiniLM max pooling. 10, 22.
- The two-hop expansion left at least one gold file outside the graph.

### iamkun__dayjs-1954

- Pre-fix commit `74e82b9da5ec8b90361fc27ac7c8b63faf354502`.
- Top five paths. `CHANGELOG.md`, `src/locale/ar-ly.js`, `src/locale/ar-kw.js`, `src/locale/ar-dz.js`, `src/locale/ar-ma.js`.
- Eligible gold. `src/locale/ar-dz.js`, `src/locale/ar-iq.js`, `src/locale/ar-kw.js`, `src/locale/ar-ly.js`, `src/locale/ar-ma.js`, `src/locale/ar-sa.js`, `src/locale/ar-tn.js`.
- Gold in graph. `src/locale/ar-dz.js`, `src/locale/ar-iq.js`, `src/locale/ar-kw.js`, `src/locale/ar-ly.js`, `src/locale/ar-ma.js`, `src/locale/ar-sa.js`, `src/locale/ar-tn.js`.
- First gold rank for BM25 and MiniLM max pooling. 50, 1.
- The top five contain gold.

### iamkun__dayjs-1725

- Pre-fix commit `5a108ff3159c53fd270ea7638f33c35c934d6457`.
- Top five paths. `CHANGELOG.md`, `docs/es-es/I18n.md`, `docs/en/I18n.md`, `docs/ko/I18n.md`, `src/locale/ku.js`.
- Eligible gold. `src/locale/ku.js`.
- Gold in graph. `src/locale/ku.js`.
- First gold rank for BM25 and MiniLM max pooling. 30, 9.
- The top five contain gold.

### iamkun__dayjs-1611

- Pre-fix commit `f68e4b1a29fc33542f74cde10ec6d9fb045ca37e`.
- Top five paths. `test/plugin/duration.test.js`, `CHANGELOG.md`, `src/plugin/duration/index.js`, `docs/pt-br/API-reference.md`, `docs/en/API-reference.md`.
- Eligible gold. `src/plugin/duration/index.js`.
- Gold in graph. `src/plugin/duration/index.js`.
- First gold rank for BM25 and MiniLM max pooling. 20, 2.
- The top five contain gold.

### iamkun__dayjs-1567

- Pre-fix commit `b5e40e6f16abeaea6a0facfa466d20aefaa8a444`.
- Top five paths. `docs/en/Plugin.md`, `docs/pt-br/Plugin.md`, `test/plugin/devHelper.test.js`, `docs/en/API-reference.md`, `docs/ja/Plugin.md`.
- Eligible gold. `src/plugin/customParseFormat/index.js`.
- Gold in graph. `src/plugin/customParseFormat/index.js`.
- First gold rank for BM25 and MiniLM max pooling. 46, 32.
- Expansion recovered gold outside the initial seeds.

### iamkun__dayjs-1502

- Pre-fix commit `06f88f425828b1ce96b737332d25145a95a4ee9d`.
- Top five paths. `docs/en/Plugin.md`, `docs/pt-br/Plugin.md`, `CHANGELOG.md`, `docs/ko/Plugin.md`, `src/locale/bg.js`.
- Eligible gold. `src/locale/bg.js`.
- Gold in graph. `src/locale/bg.js`.
- First gold rank for BM25 and MiniLM max pooling. 45, 1.
- The top five contain gold.

### iamkun__dayjs-1470

- Pre-fix commit `0fdac93ff2531542301b76952be9b084b2e2dfa0`.
- Top five paths. `src/index.js`, `types/index.d.ts`, `docs/en/API-reference.md`, `docs/en/Plugin.md`, `docs/ja/Plugin.md`.
- Eligible gold. `src/index.js`.
- Gold in graph. `src/index.js`.
- First gold rank for BM25 and MiniLM max pooling. 26, 14.
- The top five contain gold.

### iamkun__dayjs-1414

- Pre-fix commit `b1abdc40ee6c9d18ff46c311a114e0755677ea6f`.
- Top five paths. `test/plugin/localizedFormat.test.js`, `docs/en/I18n.md`, `docs/ko/I18n.md`, `docs/ja/I18n.md`, `src/locale/es.js`.
- Eligible gold. `src/locale/es-do.js`, `src/locale/es-pr.js`, `src/locale/es-us.js`, `src/locale/es.js`.
- Gold in graph. `src/locale/es-do.js`, `src/locale/es-pr.js`, `src/locale/es.js`.
- First gold rank for BM25 and MiniLM max pooling. 28, 5.
- Expansion recovered gold outside the initial seeds.

### iamkun__dayjs-1321

- Pre-fix commit `344bdc0eed6843edb05723dc7853a41833d88f08`.
- Top five paths. `types/index.d.ts`, `docs/en/API-reference.md`, `test/parse.test.js`, `docs/pt-br/API-reference.md`, `docs/ja/API-reference.md`.
- Eligible gold. `src/plugin/customParseFormat/index.js`.
- Gold in graph. `src/plugin/customParseFormat/index.js`.
- First gold rank for BM25 and MiniLM max pooling. 24, 40.
- Expansion recovered gold outside the initial seeds.

### iamkun__dayjs-1319

- Pre-fix commit `cc993f0a8d18d33c0137616b80adc86127ba3424`.
- Top five paths. `docs/en/Plugin.md`, `docs/pt-br/Plugin.md`, `docs/es-es/Plugin.md`, `docs/ko/Plugin.md`, `test/plugin/weekOfYear.test.js`.
- Eligible gold. `src/plugin/weekYear/index.js`.
- Gold in graph. `src/plugin/weekYear/index.js`.
- First gold rank for BM25 and MiniLM max pooling. 88, 183.
- Expansion recovered gold outside the initial seeds.
