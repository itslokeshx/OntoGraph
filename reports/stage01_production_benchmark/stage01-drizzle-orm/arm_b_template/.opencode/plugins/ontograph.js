// ontograph-managed-adapter:v2
// Thin OpenCode v2 post-execution adapter delegating to OntoGraph Phase G.
// Preserves native execution, permissions, exit codes, and metadata (zero reruns).
import { spawn } from "child_process";

const OG_CMD = "/home/loki/.local/share/uv/tools/ontograph-mcp/bin/ontograph";
const OG_PREFIX = [];
const MAX_BYTES = 4096;
const BYPASS_BYTES = 2048;
const TIMEOUT_MS = 5000;
const TERM_TOOLS = new Set(["shell", "bash"]);
const SECRET_HINT_RE = new RegExp("(?:-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|eyJ[A-Za-z0-9_-]{8,}\\.eyJ|\\b(?:sk-|sk_(?:live|test)_|rk_(?:live|test)_|xox[bpars]-|glpat-|AIza|(?:gh[pousr]|github_pat)_|(?:AKIA|ASIA)[0-9A-Z]{12,})|(?:authorization|proxy-authorization|set-cookie|cookie|x-(?:api-key|(?:auth|session|access|refresh)-?token)|(?:api|client|access|auth|refresh|session|jwt|secret|db|redis)[-_](?:key|token|secret|pass(?:word|wd)?|pwd))\\s*[:=]|\\bbearer\\s+[A-Za-z0-9._~+/=-]{6,}|[?&](?:token|api[-_]?key|access[-_]?token|secret|password|sig(?:nature)?|key)=|://[^/\\s:@]+:[^/\\s@]+@|\\b[A-Z0-9_]*(?:API_?KEY|TOKEN|SECRET|PASS(?:WORD|WD)?|CREDENTIAL|PWD)\\b[^=\\n]{0,36}[=:])", 'i');
const SKIP_CMD_RE = new RegExp("^\\s*(?:(?:[A-Za-z_][A-Za-z0-9_]*=\\S+\\s+)*(?:env\\s+)*)(?:(?:\\S*/)?(?:ontograph(?:-mcp)?\\s+(?:run|recover|compress)|rtk|context-mode|vim|nvim|nano|vi|less|more|top|htop|ssh|cat|head|tail|base64|xxd|hexdump|od|jq|yq))\\b", 'i');

function runHook(payload) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (v) => { if (!settled) { settled = true; resolve(v); } };
    let child;
    try {
      const args = [
        ...OG_PREFIX, "hook", "--client", "opencode",
        "--max-bytes", String(MAX_BYTES),
      ];
      const opts = { shell: false, stdio: ["pipe", "pipe", "ignore"] };
      child = spawn(OG_CMD, args, opts);
    } catch (_e) {
      return finish(null);
    }
    const timer = setTimeout(() => {
      try { child.kill("SIGKILL"); } catch (_e) {}
      finish(null);
    }, TIMEOUT_MS);
    const chunks = [];
    child.stdout.on("data", (d) => chunks.push(d));
    child.on("error", () => { clearTimeout(timer); finish(null); });
    child.on("close", (code) => {
      clearTimeout(timer);
      if (code !== 0) return finish(null);
      try { finish(JSON.parse(Buffer.concat(chunks).toString("utf8"))); }
      catch (_e) { finish(null); }
    });
    try { child.stdin.end(JSON.stringify(payload)); }
    catch (_e) { clearTimeout(timer); finish(null); }
  });
}

function applyText(event, text, partIdx) {
  const c = event.result.content;
  if (Array.isArray(c) && partIdx >= 0) {
    event.result.content = c.map((p, i) => (i === partIdx ? { ...p, text } : p));
  } else if (typeof c === "string") {
    event.result.content = text;
  }
  const o = event.result.output;
  if (o && typeof o === "object" && "output" in o) {
    event.result.output = { ...o, output: text };
  } else if (typeof o === "string") {
    event.result.output = text;
  }
}

export default {
  id: "ontograph-terminal-adapter",
  async setup(ctx) {
    const loc = (ctx && ctx.location) || {};
    const wsDir = loc.directory || (loc.project && loc.project.canonical) || "";
    const EXP_MASK = process.env.ONTOGRAPH_EXPERIMENTAL_MASKING === "1";
    const sessions = new Map();
    const getSt = (sid) => {
      let st = sessions.get(sid);
      if (!st) {
        if (sessions.size >= 32) sessions.delete(sessions.keys().next().value);
        st = { files: new Set(), edited: new Set(), failedCmds: new Set(),
          pendingMcp: "", pendingMcpTool: "", lastVisSig: "" };
        sessions.set(sid, st);
      }
      return st;
    };
    const EDIT_TOOLS = new Set(["edit", "write", "patch"]);
    const extractText = (res) => {
      const c = res && res.content;
      let raw = "", partIdx = -1;
      if (Array.isArray(c)) {
        partIdx = c.findIndex(
          (p) => p && p.type === "text" && typeof p.text === "string",
        );
        if (partIdx >= 0) raw = c[partIdx].text;
      } else if (typeof c === "string") { raw = c; }
      const o = res && res.output;
      if (!raw && o && typeof o === "object" && typeof o.output === "string") {
        raw = o.output;
      }
      return { raw, partIdx };
    };
    await ctx.tool.hook("execute.after", async (event) => {
      if (!event || event.status !== "completed" || !event.result) return;
      const tool = String(event.tool || "").toLowerCase();
      const sid = String(event.sessionID || "");
      const inp = (event.input && typeof event.input === "object")
        ? event.input : {};
      const m = (event.result.metadata && typeof event.result.metadata === "object")
        ? event.result.metadata : {};
      const st = sid ? getSt(sid) : null;
      if (EDIT_TOOLS.has(tool)) {
        const ep = String(inp.path || inp.filePath || "");
        if (ep && st) {
          st.edited.add(ep);
          await runHook({
            event: "file_mutated", path: ep, workspace: wsDir, session_id: sid,
          });
        }
        return;
      }
      if (tool.startsWith("ontograph_") || tool.startsWith("mcp__ontograph__")) {
        const { raw } = extractText(event.result);
        if (!raw || !st) return;
        if (event.codemode) {
          st.pendingMcp = raw; st.pendingMcpTool = tool; return;
        }
        const r = await runHook({
          event: "mcp_observe", output: raw, call_id: String(event.id || ""),
          indirect: false, tool_name: tool, workspace: wsDir, session_id: sid,
        });
        if (r && Array.isArray(r.paths)) r.paths.forEach((p) => st.files.add(p));
        return;
      }
      if (tool === "execute" && st && st.pendingMcp) {
        const rawMcp = st.pendingMcp;
        const mcpTool = st.pendingMcpTool;
        st.pendingMcp = "";
        st.pendingMcpTool = "";
        const r = await runHook({
          event: "mcp_observe", output: rawMcp, call_id: String(event.id || ""),
          indirect: true, tool_name: mcpTool, workspace: wsDir, session_id: sid,
        });
        if (r && Array.isArray(r.paths)) r.paths.forEach((p) => st.files.add(p));
        return;
      }
      if (tool === "read" && st && !m.ontograph_deduped) {
        const o = event.result.output;
        const fp = String(inp.path || inp.filePath || "");
        if (!fp || !o || typeof o !== "object" || o.type !== "text") return;
        if (typeof o.content !== "string") return;
        const explicitFull = inp.offset === undefined && inp.limit === undefined;
        const ls = typeof o.offset === "number" ? o.offset : 1;
        const linesArr = o.content.split(/\r?\n/);
        const le = (typeof o.next === "number" && o.next > ls)
          ? o.next - 1 : (ls + Math.max(0, linesArr.length - 1));
        const rBytes = Buffer.byteLength(o.content, "utf8");
        const isTracked = Array.from(st.files).some(
          (f) => fp === f || fp.endsWith("/" + f),
        );
        if (!isTracked && rBytes <= BYPASS_BYTES) return;
        const res = await runHook({
          event: "native_read", path: fp, line_start: ls, line_end: le,
          content: o.content, explicit_full: explicitFull,
          call_id: String(event.id || ""), workspace: wsDir, session_id: sid,
        });
        if (res && res.ok && res.path) st.files.add(res.path);
        if (res && res.ok && res.modified && typeof res.output === "string") {
          const { partIdx } = extractText(event.result);
          applyText(event, res.output, partIdx);
          event.result.output = { ...o, content: res.output };
          event.result.metadata = { ...m, ontograph_deduped: true };
        }
        return;
      }
      if (!TERM_TOOLS.has(tool)) return;
      if (m.ontograph_compressed || m.rtk_compressed || m.context_mode_compressed) {
        return;
      }
      const cmd = typeof inp.command === "string" ? inp.command : "";
      if (SKIP_CMD_RE.test(cmd) || cmd.includes("ONTOGRAPH_RAW=1")) return;
      const { raw, partIdx } = extractText(event.result);
      if (!raw) return;
      const rawBytes = Buffer.byteLength(raw, "utf8");
      const hasSecret = SECRET_HINT_RE.test(raw);
      if (rawBytes <= BYPASS_BYTES && !hasSecret) return;
      const o = event.result.output;
      const exitCode = (o && typeof o === "object" && typeof o.exitCode === "number")
        ? o.exitCode : (typeof m.exit === "number" ? m.exit : null);
      const wd = (typeof inp.workdir === "string" && inp.workdir)
        ? inp.workdir : wsDir;
      const res = await runHook({
        tool, command: cmd, output: raw, exit_code: exitCode,
        workspace: wd, session_id: sid, metadata: m, max_bytes: MAX_BYTES,
      });
      if (!res || res.ok !== true) {
        if (hasSecret) {
          const msg = "[OntoGraph adapter error: suspected secret suppressed]";
          applyText(event, msg, partIdx);
        }
        return;
      }
      if (!res.modified || typeof res.output !== "string") return;
      applyText(event, res.output, partIdx);
      event.result.metadata = { ...m, ontograph_compressed: true };
    });
    if (ctx.session && typeof ctx.session.hook === "function") {
      await ctx.session.hook("compaction", async (c) => {
        const sid = String((c && c.sessionID) || "");
        if (!sid) return;
        const st = getSt(sid);
        st.files.clear();
        st.lastVisSig = "";
        await runHook({ event: "compaction", workspace: wsDir, session_id: sid });
      });
      await ctx.session.hook("context", async (c) => {
        const sid = String((c && c.sessionID) || "");
        if (!sid || !Array.isArray(c.messages)) return;
        const st = getSt(sid);
        const trParts = [];
        for (const msg of c.messages) {
          if (msg && msg.role === "tool" && Array.isArray(msg.content)) {
            for (const p of msg.content) {
              if (p && p.type === "tool-result" && p.id) trParts.push(p);
            }
          }
        }
        const ids = trParts.map((p) => String(p.id));
        const sig = ids.join(",");
        const needVis = st.files.size > 0 && sig !== st.lastVisSig;
        const needMask = EXP_MASK && trParts.length >= 4;
        if (!needVis && !needMask) return;
        st.lastVisSig = sig;
        const obs = needMask ? trParts.map((p) => ({
          id: String(p.id), name: String(p.name || ""),
          text: (p.result && typeof p.result.value === "string")
            ? p.result.value : "",
        })) : [];
        const res = await runHook({
          event: "context_sync", workspace: wsDir, session_id: sid,
          retained_call_ids: ids, experimental_masking: EXP_MASK, observations: obs,
        });
        const reps = res && res.masking && res.masking.replacements;
        if (EXP_MASK && reps && typeof reps === "object") {
          for (const p of trParts) {
            const rep = reps[String(p.id)];
            if (typeof rep === "string" && p.result
                && typeof p.result === "object") {
              p.result = { ...p.result, value: rep };
            }
          }
        }
      });
    }
  },
};
