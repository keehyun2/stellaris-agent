// Minimal stdio MCP client for checking the stellaris MCP server.
//   node mcp_call.mjs list                 -> tool names (and read-only hints)
//   node mcp_call.mjs <tool> [<tool> ...]  -> call read tools without arguments
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { homedir } from "node:os";
import { join } from "node:path";

const server = join(homedir(), "Documents", "Paradox Interactive", "Stellaris",
  "plugins", "stellaris-mcp", "mcp-server", "dist", "index.js");
const child = spawn(process.execPath, [server], { stdio: ["pipe", "pipe", "inherit"] });
const pending = new Map();
let nextId = 1;

createInterface({ input: child.stdout }).on("line", (line) => {
  let msg;
  try { msg = JSON.parse(line); } catch { return; }
  pending.get(msg.id)?.(msg);
  pending.delete(msg.id);
});

const send = (msg) => child.stdin.write(JSON.stringify({ jsonrpc: "2.0", ...msg }) + "\n");
const request = (method, params) => new Promise((resolve, reject) => {
  const id = nextId++;
  const timer = setTimeout(() => reject(new Error(`timeout: ${method}`)), 30000);
  pending.set(id, (msg) => { clearTimeout(timer); resolve(msg); });
  send({ id, method, params });
});

await request("initialize", {
  protocolVersion: "2024-11-05", capabilities: {},
  clientInfo: { name: "mcp-check", version: "0" },
});
send({ method: "notifications/initialized" });

const args = process.argv.slice(2);
if (args[0] === "list") {
  const { result } = await request("tools/list", {});
  for (const t of result.tools) console.log(t.name, t.annotations?.readOnlyHint ?? "");
  console.log(`total ${result.tools.length}`);
} else {
  for (const name of args) {
    // Only read tools may be called from this checker.
    if (!/^stellaris_(get|list)_/.test(name)) { console.log(`refused: ${name}`); continue; }
    const res = await request("tools/call", { name, arguments: {} });
    console.log(`=== ${name}`);
    console.log(res.error ? JSON.stringify(res.error) : res.result.content.map((c) => c.text).join("\n"));
  }
}
child.kill();
process.exit(0);
