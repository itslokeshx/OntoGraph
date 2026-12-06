"""Render the Stage 01 matrices from replayable JSON measurements."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

from scripts.oracle_stage01 import PRIMARY


def load(directory):
    return {file.stem: json.loads(file.read_text()) for file in sorted(directory.glob("*.json"))}


def percent(value):
    return "—" if value is None else f"{value:.2%}"


def render(report_dir: Path):
    real = load(report_dir / "real")
    controlled = load(report_dir / "controlled")
    oracles = load(report_dir / "oracles")
    scale = load(report_dir / "scale")
    real_counts = Counter()
    for report in real.values():
        real_counts.update(report["audit"]["counts"])
    yield "# Stage 01 evaluation matrices"
    yield ""
    yield "## D. Repository evaluation"
    yield ""
    yield (
        f"The Git-tree reconciliation covered {sum(r['git_inventory']['committed_entries'] for r in real.values()):,} "
        f"committed entries. {real_counts['source_exact']:,} of {real_counts['in_scope_source']:,} "
        "in-scope source files matched their archived bytes."
    )
    yield ""
    yield (
        "| Repository | Pinned commit | Target | Target source files | Acceptance count¹ | Total Git entries | "
        "Projected | Excluded | Unsupported | Read errors | Parser error nodes | Byte exact (all languages) |"
    )
    yield "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    for name, report in real.items():
        stats = report["index"]
        counts = report["audit"]["counts"]
        yield (
            f"| [{name}](real/{name}.json) | `{report['commit']}` | {report['language']} | "
            f"{report['target_sources']} | {report['unique_target_after_filters']} | "
            f"{report['git_inventory']['committed_entries']} | {stats['files_total']} | {report['excluded']} | "
            f"{report['unsupported']} | {stats['read_errors']} | {counts.get('parser_error_nodes',0)} | "
            f"{counts['source_exact']}/{counts['in_scope_source']} |"
        )
    yield ""
    yield (
        "¹ Unique preserved target-language source digests after excluding obvious generated, vendored and derived paths "
        "or prefixes. This is a reproducible conservative count. Unsupported entries can overlap the excluded column."
    )
    yield ""
    yield "## E. Controlled structural completeness"
    yield ""
    yield (
        "| Language | Pinned generated fixture | Source files | Expected / extracted symbols¹ | Extra / missing symbols | "
        "Expected / extracted call sites | Extra / missing call sites | Symbol F1 | Call-site F1 |"
    )
    yield "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    for language, report in controlled.items():
        metrics = report["metrics"]
        symbols = Counter()
        for kind in ("types", "callables", "parameters"):
            symbols.update({key: metrics[kind][key] for key in ("tp", "fp", "fn", "expected", "extracted")})
        f1 = 2 * symbols["tp"] / (2 * symbols["tp"] + symbols["fp"] + symbols["fn"])
        sites = metrics["sites"]
        yield (
            f"| [{language}](controlled/{language}.json) | `{report['commit']}` | "
            f"{report['audit']['counts']['source_preserved']} | {symbols['expected']} / {symbols['extracted']} | "
            f"{symbols['fp']} / {symbols['fn']} | {sites['expected']} / {sites['extracted']} | "
            f"{sites['fp']} / {sites['fn']} | {percent(f1)} | {percent(sites['f1'])} |"
        )
    yield ""
    yield "¹ Combined named callables, types and parameters enumerated by the generator. Per-class precision and recall appear in the linked reports."
    yield ""
    yield "## F. Real-world oracle comparison"
    yield ""
    yield (
        "| Language | Repository | Oracle population | TP | FP | FN | Conditional precision | Conditional recall | "
        "Unresolved | Ambiguous | External | Dynamic |"
    )
    yield "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    for name, language in PRIMARY.items():
        oracle = oracles[language]
        outcomes = real[name]["target_outcomes"]
        yield (
            f"| [{language}](oracles/{language}.json) | {name} | {oracle['oracle']} | {oracle['tp']} | "
            f"{oracle['fp']} | {oracle['fn']} | {percent(oracle['conditional_precision'])} | "
            f"{percent(oracle['conditional_recall'])} | {outcomes.get('unresolved',0)} | {outcomes.get('ambiguous',0)} | "
            f"{outcomes.get('external',0)} | {outcomes.get('dynamic',0)} |"
        )
    yield ""
    yield (
        "The oracle rows condition on a positive internal declaration established by independent analysis. "
        "Outcome columns cover all canonical syntax sites in the named target language. "
        "The populations omit constructs the oracle cannot judge. See [methodology](semantic_backend_comparison.md)."
    )
    yield ""
    yield "## G. Performance"
    yield ""
    yield "| Source files | Full ms | No-op ms | Edit ms | Rename ms | Delete ms | Reconstruct ms | Lookup ms | Neighbors ms | Export ms | Peak MiB | DB MiB |"
    yield "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    for label in sorted(scale, key=int):
        row = scale[label]
        keys = (
            "full_ms", "noop_ms", "edit_ms", "rename_file_ms", "delete_ms", "source_verify_ms",
            "symbol_lookup_ms", "neighbors_ms", "export_ms",
        )
        values = " | ".join(f"{row[key]:.2f}" for key in keys)
        yield (
            f"| [{label}](scale/{label}.json) | {values} | "
            f"{row['peak_rss_kib']/1024:.1f} | {row['database_bytes']/(1024**2):.1f} |"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("reports", type=Path, default=Path("reports/stage01"), nargs="?")
    args = parser.parse_args()
    print("\n".join(render(args.reports)))
