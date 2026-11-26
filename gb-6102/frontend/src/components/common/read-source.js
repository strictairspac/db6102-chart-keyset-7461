import { el } from "../../utils/dom.js";

const COPY = {
  replica: {text: "本次从备库查询", short: "备库", cls: "source-replica"},
  primary: {text: "本次从主库查询", short: "主库", cls: "source-primary"},
  none: {text: "当前暂不可查", short: "不可查", cls: "source-none"},
};

/**
 * 核收页面“这次从哪边查”的显式标识。
 * 同时给出 data-testid / data-source，方便 DOM 与端到端验收定位。
 */
export function sourceBadge(source, extra = {}) {
  const key = COPY[source] ? source : "none";
  const copy = COPY[key];
  return el("span", {
    class: `read-source-badge ${copy.cls}`,
    "data-testid": "read-source",
    "data-source": key,
    "data-read-source": key,
    role: "status",
    "aria-live": "polite",
    title: extra.reason ? `路由原因：${extra.reason}` : copy.text,
  },
    el("span", {class: "read-source-dot", "aria-hidden": "true"}),
    el("strong", {class: "read-source-side", "data-testid": "read-source-side"}, copy.short),
    el("span", {class: "read-source-text"}, copy.text),
  );
}

export function sourceCaption(docket) {
  if (!docket?.source) return null;
  const parts = [];
  parts.push(`同一快照版本 v${docket.snapshot_version ?? docket.version ?? 0}`);
  if (docket.from_replica && docket.replica) {
    parts.push(`备库已回放 v${docket.replica.applied_version}`);
    if (docket.replica.lag > 0) parts.push(`延迟 ${docket.replica.lag} 个版本`);
  }
  if (docket.routing_reason) parts.push(docket.routing_reason);
  return el("p", {class: "read-source-meta", "data-testid": "read-source-meta"}, parts.join(" · "));
}
