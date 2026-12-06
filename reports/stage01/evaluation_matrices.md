# Stage 01 evaluation matrices

This records the `ca33909` baseline. See the [semantic follow-up](semantic_followup.md) for updated recall, validation and remaining gate work.

## D. Repository evaluation

The Git-tree reconciliation covered 5,580 committed entries. 3,446 of 3,446 in-scope source files matched their archived bytes.

| Repository | Pinned commit | Target | Target source files | Acceptance count¹ | Total Git entries | Projected | Excluded | Unsupported | Read errors | Parser error nodes | Byte exact (all languages) |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [anyhow](real/anyhow.json) | `c89c9b82b155f701a20eb4a9d3609ad09df5a62f` | rust | 37 | 37 | 54 | 54 | 0 | 7 | 0 | 0 | 37/37 |
| [catch2](real/catch2.json) | `35d98071b9871d8be82c136e7e4f223be5261ffc` | cpp | 417 | 417 | 589 | 588 | 1 | 41 | 0 | 2585 | 451/451 |
| [clap](real/clap.json) | `275db34ea9ac56b0f07bba784ab77a535bb492cc` | rust | 335 | 331 | 645 | 629 | 16 | 173 | 0 | 188 | 336/336 |
| [click](real/click.json) | `08b803cf32ceb2ae6a772c62d5da42757a897d44` | python | 91 | 87 | 179 | 177 | 2 | 6 | 0 | 0 | 91/91 |
| [cmdk](real/cmdk.json) | `dd2250ed608443e8f32bafc5fa2d1d07a3746aa3` | tsx | 21 | 21 | 75 | 70 | 5 | 13 | 0 | 0 | 37/37 |
| [cobra](real/cobra.json) | `adbc8813901bba65827259daa8e22ff94ec1f30e` | go | 36 | 36 | 66 | 65 | 1 | 2 | 0 | 0 | 36/36 |
| [echo](real/echo.json) | `59aacddc4a13904b8a80a76f1ec838c495b5feca` | go | 115 | 115 | 165 | 150 | 15 | 5 | 0 | 0 | 117/117 |
| [express](real/express.json) | `43fca52d28a422c8be48fd489cbd4f2d6152bab6` | javascript | 142 | 142 | 216 | 216 | 0 | 32 | 0 | 24 | 154/154 |
| [fmt](real/fmt.json) | `7914b746bb826c605291868bee77d9c53b115b4e` | cpp | 74 | 74 | 148 | 148 | 0 | 18 | 0 | 1731 | 82/82 |
| [gin](real/gin.json) | `eb4d4b52e5a0cf794e915ac2a62f0b0e3c631fa8` | go | 99 | 98 | 130 | 130 | 0 | 6 | 0 | 0 | 99/99 |
| [gson](real/gson.json) | `33f760fa9e8de65ea0baebd017bb16074025f9b5` | java | 271 | 271 | 320 | 319 | 1 | 10 | 0 | 0 | 271/271 |
| [mocha](real/mocha.json) | `2bf2b2c2a3886264f41fca4f832ff04c17ed881d` | javascript | 471 | 463 | 699 | 674 | 25 | 103 | 0 | 3 | 487/487 |
| [primitives](real/primitives.json) | `25b1c1f207a7b19afb78864ede88ca09a54b8552` | tsx | 197 | 196 | 781 | 777 | 4 | 4 | 0 | 19 | 378/378 |
| [pytest](real/pytest.json) | `02ecfece773b697ba448ba6be0b762428e066f4b` | python | 282 | 261 | 666 | 656 | 10 | 20 | 0 | 0 | 284/284 |
| [zod](real/zod.json) | `9758cb66f47e82328f80ca59974dad0707f9ed48` | typescript | 483 | 482 | 746 | 689 | 57 | 67 | 0 | 25 | 529/529 |
| [zustand](real/zustand.json) | `e76346b36c1e29e4de747996748fda3b22cda6d9` | typescript | 23 | 23 | 101 | 89 | 12 | 2 | 0 | 9 | 57/57 |

¹ Unique preserved target-language source digests after excluding obvious generated, vendored and derived paths or prefixes. This is a reproducible conservative count. Unsupported entries can overlap the excluded column.

## E. Controlled structural completeness

| Language | Pinned generated fixture | Source files | Expected / extracted symbols¹ | Extra / missing symbols | Expected / extracted call sites | Extra / missing call sites | Symbol F1 | Call-site F1 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [cpp](controlled/cpp.json) | `01a932959ea8848a58cbf6c7c3c1d638f3d27b97` | 112 | 336 / 336 | 0 / 0 | 192 / 192 | 0 / 0 | 100.00% | 100.00% |
| [go](controlled/go.json) | `87b984d93db163cac3c72a215122e4ce7fbfea15` | 112 | 336 / 336 | 0 / 0 | 192 / 192 | 0 / 0 | 100.00% | 100.00% |
| [java](controlled/java.json) | `652be2842257ba25835640d8f2666e08d747456a` | 112 | 448 / 448 | 0 / 0 | 192 / 192 | 0 / 0 | 100.00% | 100.00% |
| [javascript](controlled/javascript.json) | `ae339ba087dc78de6b425bca6b0adfb15d8f4950` | 112 | 336 / 336 | 0 / 0 | 192 / 192 | 0 / 0 | 100.00% | 100.00% |
| [python](controlled/python.json) | `27b2022e4b97bd82047450a5f2f6fdf41d511e1d` | 112 | 336 / 336 | 0 / 0 | 192 / 192 | 0 / 0 | 100.00% | 100.00% |
| [rust](controlled/rust.json) | `4e68888a8f5dfc7d3955bb8de42f7fa9d70703c4` | 115 | 336 / 336 | 0 / 0 | 192 / 192 | 0 / 0 | 100.00% | 100.00% |
| [tsx](controlled/tsx.json) | `b496c877282546a854e0738639f4ff3c678bc094` | 112 | 336 / 336 | 0 / 0 | 192 / 192 | 0 / 0 | 100.00% | 100.00% |
| [typescript](controlled/typescript.json) | `6bd318290608ab630ef99a93e9de880976360af9` | 112 | 336 / 336 | 0 / 0 | 192 / 192 | 0 / 0 | 100.00% | 100.00% |

¹ Combined named callables, types and parameters enumerated by the generator. Per-class precision and recall appear in the linked reports.

## F. Real-world oracle comparison

| Language | Repository | Oracle population | TP | FP | FN | Conditional precision | Conditional recall | Unresolved | Ambiguous | External | Dynamic |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [python](oracles/python.json) | pytest | CPython ast unshadowed module functions | 1007 | 0 | 10 | 100.00% | 99.02% | 11348 | 1969 | 2612 | 277 |
| [javascript](oracles/javascript.json) | mocha | TypeScript Compiler API | 718 | 0 | 1709 | 100.00% | 29.58% | 13815 | 192 | 182 | 352 |
| [typescript](oracles/typescript.json) | zod | TypeScript Compiler API | 2601 | 0 | 4697 | 100.00% | 35.64% | 50308 | 1155 | 817 | 399 |
| [tsx](oracles/tsx.json) | primitives | TypeScript Compiler API | 219 | 0 | 517 | 100.00% | 29.76% | 17545 | 2 | 785 | 507 |
| [java](oracles/java.json) | gson | JDK javac Trees | 5798 | 0 | 5617 | 100.00% | 50.79% | 6590 | 5217 | 6962 | 35 |
| [go](oracles/go.json) | echo | go/types package-local | 2245 | 0 | 1624 | 100.00% | 58.03% | 2123 | 1936 | 5975 | 377 |
| [cpp](oracles/cpp.json) | catch2 | libclang 18.1.1, 40 sampled translation units | 54 | 0 | 174 | 100.00% | 23.68% | 12922 | 2501 | 1028 | 203 |
| [rust](oracles/rust.json) | clap | syn 2.0.117 module-local free functions | 425 | 0 | 0 | 100.00% | 100.00% | 23608 | 1660 | 928 | 86 |

The oracle rows condition on a positive internal declaration established by independent analysis. Outcome columns cover all canonical syntax sites in the named target language. The populations omit constructs the oracle cannot judge. See [methodology](semantic_backend_comparison.md).

## G. Performance

| Source files | Full ms | No-op ms | Edit ms | Rename ms | Delete ms | Reconstruct ms | Lookup ms | Neighbors ms | Export ms | Peak MiB | DB MiB |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [100](scale/100.json) | 280.61 | 35.91 | 53.14 | 70.19 | 66.98 | 0.84 | 0.18 | 0.13 | 8.96 | 42.2 | 0.9 |
| [250](scale/250.json) | 536.97 | 80.76 | 126.84 | 220.64 | 169.72 | 1.92 | 0.28 | 0.14 | 22.64 | 42.1 | 2.2 |
| [500](scale/500.json) | 1098.33 | 158.67 | 246.31 | 326.89 | 314.52 | 3.87 | 0.53 | 0.25 | 45.71 | 42.1 | 4.3 |
| [1000](scale/1000.json) | 1890.74 | 373.20 | 492.88 | 633.89 | 604.66 | 7.14 | 0.90 | 0.17 | 66.47 | 47.0 | 8.5 |
| [5000](scale/5000.json) | 10458.15 | 1647.69 | 2402.98 | 3401.08 | 3336.98 | 53.01 | 5.23 | 0.35 | 473.45 | 93.8 | 42.4 |
