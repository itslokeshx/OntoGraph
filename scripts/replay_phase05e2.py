import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mcp import Client, StdioServerParameters

DATA = Path(__file__).resolve().parents[1] / "eval/phase05e2"


async def replay(repo, cache, disabled):
    gold = json.loads((DATA / "expected.json").read_text())
    assert (
        subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
        == gold["commit"]
    )
    source = repo / gold["path"]
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    lines = source.read_text().splitlines()
    cases = json.loads((DATA / "queries.json").read_text())
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "ontograph.cli",
            "serve",
            "--workspace",
            str(repo),
            "--cache-dir",
            cache,
            "--no-live-sync",
        ]
        + (["--no-auto-index"] if disabled else []),
    )
    t = time.perf_counter()
    async with Client(params, mode="auto") as client:
        out = {"init_ms": round((time.perf_counter() - t) * 1000, 2)}

        async def run(key, budget):
            start = time.perf_counter()
            res = await client.call_tool(
                "locate_bug", {"query": cases[key]["query"], "budget": budget}
            )
            doc = res.structured_content or json.loads(res.content[0].text)
            raw = json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode()
            tok = doc["tok"]
            assert tok["b"] == len(raw) <= tok["bcap"] and tok["t"] <= tok["tcap"]
            if doc.get("items"):
                assert doc["untrusted"] is True
            root_leak = str(repo).encode() in raw
            items = doc.get("items", [])
            target = next((i for i in items if doc["paths"][i["p"]] == gold["path"]), {})
            ls, le = target.get("ls", 0), target.get("le", 0)
            return dict(
                id=key,
                budget=budget,
                ms=round(1000 * (time.perf_counter() - start), 2),
                status=doc.get("st"),
                error=res.is_error,
                ranker=doc.get("ranker"),
                pool=doc.get("pool"),
                rank=target.get("rk"),
                c1=target.get("c1"),
                span=[ls, le],
                primary=target.get("primary", False),
                handles=len(doc.get("cont", [])),
                complete=target.get("complete", False),
                coverage=sum(
                    ls <= n <= le
                    and n - ls < len(target.get("ex", "").splitlines())
                    and target["ex"].splitlines()[n - ls] == lines[n - 1]
                    for n in gold["critical"]
                ),
                count=sum("ex" in i for i in items),
                size=len(raw),
                tokens=doc.get("tok", {}).get("t"),
                envelope=len(res.model_dump_json(by_alias=True, exclude_none=True).encode()),
                root_leak=root_leak,
                cache_leak=cache.encode() in raw,
                warnings=len(doc.get("warn", [])),
                truncated=doc.get("trunc"),
            )

        out["first"] = await run("G2-2", "deep")
        if disabled:
            return out
        tools = await client.list_tools()
        out["catalog"] = len(tools.model_dump_json(by_alias=True, exclude_none=True).encode())
        assert len(tools.tools) == 7
        for _ in range(120):
            st = await client.call_tool("get_index_status", {})
            if (st.structured_content or {}).get("snapshot_id") or (
                st.structured_content or {}
            ).get("snap"):
                break
            await asyncio.sleep(0.1)
        out["runs"] = [
            await run(k, b) for b in ["balanced", "deep", "minimal", 1400, 128] for k in cases
        ]
        assert hashlib.sha256(source.read_bytes()).hexdigest() == digest
        out["source_sha256"] = digest
        return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("--disabled", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as cache:
        print(json.dumps(asyncio.run(replay(args.repo.resolve(), cache, args.disabled)), indent=2))
