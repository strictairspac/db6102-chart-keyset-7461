// 核收页面“主/备来源徽标 + 暂不可查 + 演练台”的 jsdom 冒烟测试。
//
// 依赖安装在隔离目录（避免在仓库里留 node_modules）：
//   mkdir -p /tmp/domtest && cd /tmp/domtest && npm init -y && npm i jsdom
//   node /workspace/test-harness/evidence_dom.test.js
// 也可用 JSDOM_DIR 指定装有 jsdom 的目录。
import { pathToFileURL } from "node:url";
import path from "node:path";

const JSDOM_DIR = process.env.JSDOM_DIR || "/tmp/domtest";
const { JSDOM } = await import(pathToFileURL(path.join(JSDOM_DIR, "node_modules/jsdom/lib/api.js")).href);

const here = path.dirname(new URL(import.meta.url).pathname);
const FRONT = path.resolve(here, "..", "gb-6102", "frontend", "src");

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/" });
globalThis.window = dom.window;
globalThis.document = dom.window.document;
globalThis.Node = dom.window.Node;
globalThis.HTMLElement = dom.window.HTMLElement;
globalThis.sessionStorage = dom.window.sessionStorage;
globalThis.location = dom.window.location;
globalThis.FormData = dom.window.FormData;
globalThis.Intl = dom.window.Intl;

const failures = [];
const check = (name, ok, extra = "") => {
  console.log(`${ok ? "ok  " : "FAIL"} ${name}${extra ? " :: " + extra : ""}`);
  if (!ok) failures.push(name);
};
const tick = (ms = 40) => new Promise(r => setTimeout(r, ms));

const baseDocket = {
  run_id: 1, id: 1, case_id: 7, case_title: "CN-1124", status: "done",
  digest: "a".repeat(64),
  result: { summary: "首屏水位 90。", metrics: { "OFFSET 重复": 1 }, rows: [] },
  review: { run_id: 1, actor: "reviewer", note: "核对无误", created_at: 1795000000 },
  signature: { run_id: 1, actor: "reviewer", note: "核对无误", created_at: 1795000000 },
  source: "replica", read_source: "replica", served_by: "replica", source_label: "备库",
  from_replica: true, from_primary: false, consistent_snapshot: true,
  snapshot_version: 5, version: 5, receipt_version: 5, routing_reason: "replica_snapshot",
  replica: { name: "replica-1", applied_version: 5, lag: 0, caught_up: true },
};

let docketMode = "replica";
const calls = [];
const topology = {
  primary_available: true, replication: "streaming", accepting: true,
  applied_version: 5, primary_version: 5, lag: 0, caught_up: true,
  primary: { available: true, version: 5 },
  replica: { name: "replica-1", present: true, accepting: true, applied_version: 5, lag: 0, caught_up: true, replication: "streaming" },
};
const jsonResp = (obj, status = 200) => ({ ok: status >= 200 && status < 300, status, json: async () => obj });

globalThis.fetch = async (p, options = {}) => {
  const url = String(p);
  const method = options.method || "GET";
  calls.push(`${method} ${url}`);
  await tick(0);
  if (url.endsWith("/api/runs")) return jsonResp([{ id: 1, status: "done", case_title: "CN-1124" }]);
  if (url.includes("/runs/1/acceptance")) {
    if (docketMode === "unavailable") {
      return jsonResp({ detail: "当前核收单暂不可查：备库还不能确认您见过的进度，请稍后再试。" }, 503);
    }
    const docket = { ...baseDocket };
    if (docketMode === "primary") {
      Object.assign(docket, { source: "primary", read_source: "primary", served_by: "primary", source_label: "主库", from_primary: true, from_replica: false });
    }
    return jsonResp(docket);
  }
  if (url.startsWith("/api/read-topology")) return jsonResp(topology);
  if (/\/api\/runs\/1\/review$/.test(url) && method === "POST") {
    return jsonResp({ run_id: 1, actor: "reviewer", note: "新签字意见至少三字", created_at: 1795000100 }, 201);
  }
  throw new Error(`未预期请求 ${method} ${url}`);
};

const { evidencePage } = await import(pathToFileURL(path.join(FRONT, "pages", "evidence.js")).href);
const config = { modules: ["勘误交班", "签发与收录", "翻页回放", "勘误核收单"] };

const page = await evidencePage(config, { role: "reviewer", username: "reviewer" }, { name: "evidence", id: 1 });
document.body.replaceChildren(page);
await tick(); await tick();

let badge = document.querySelector('[data-testid="read-source"]');
check("渲染来源徽标", !!badge);
check("默认 data-source=replica", badge?.getAttribute("data-source") === "replica");
check("徽标含备库", badge?.textContent.includes("备库"));
check("快照版本说明含 v5", document.querySelector('[data-testid="read-source-meta"]')?.textContent.includes("v5"));
check("已签字块存在", !!document.querySelector('[data-testid="reviewed"]'));
check("拓扑面板/延迟按钮存在", !!document.querySelector('[data-testid="topology-panel"] [data-testid="topo-lag"]'));

docketMode = "unavailable";
document.querySelector('[data-testid="read-refresh"]').click();
await tick(60);
const unavailable = document.querySelector('[data-testid="read-unavailable"]');
check("503 显示暂不可查", !!unavailable && unavailable.textContent.includes("暂不可查"));
check("503 徽标 data-source=none", document.querySelector('[data-testid="read-source"]')?.getAttribute("data-source") === "none");

docketMode = "primary";
document.querySelector('[data-testid="read-retry"]').click();
await tick(60);
badge = document.querySelector('[data-testid="read-source"]');
check("重试后显示主库徽标", badge?.getAttribute("data-source") === "primary" && badge.textContent.includes("主库"));

const before = calls.filter(c => c.includes("/acceptance")).length;
document.querySelector('[data-testid="topo-lag"]').click();
await tick(80);
check("延迟按钮调用控制接口", calls.some(c => c.includes("POST") && c.includes("/read-topology/lag")));
check("拓扑变化触发重新查询", calls.filter(c => c.includes("/acceptance")).length > before);

baseDocket.review = null;
baseDocket.signature = null;
docketMode = "replica";
document.querySelector('[data-testid="read-refresh"]').click();
await tick(60);
const form = document.querySelector("#review-form");
check("未签字显示签署表单", !!form);
form.querySelector("textarea[name=note]").value = "新签字意见至少三字";
form.dispatchEvent(new dom.window.Event("submit", { bubbles: true, cancelable: true }));
await tick(80);
check("签署发起 POST review", calls.some(c => c.startsWith("POST") && c.includes("/runs/1/review")));

console.log(failures.length ? `\n${failures.length} FAILURES` : "\nALL DOM CHECKS PASSED");
process.exit(failures.length ? 1 : 0);
