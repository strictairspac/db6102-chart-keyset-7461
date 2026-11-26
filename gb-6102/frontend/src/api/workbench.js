import { request } from "./http.js";

export const api = {
  config: () => request("/workbench"),
  login: data => request("/auth/login", {method: "POST", data}),
  cases: () => request("/cases"),
  createCase: data => request("/cases", {method: "POST", data}),
  runs: () => request("/runs"),
  run: (id, signal) => request(`/runs/${id}`, {signal}),
  enqueue: (id, data) => request(`/cases/${id}/runs`, {method: "POST", data}),
  review: id => request(`/runs/${id}/review`),
  submitReview: (id, data) => request(`/runs/${id}/review`, {method: "POST", data}),
  export: id => request(`/runs/${id}/export`, {raw: true}),
  audit: () => request("/audit", {signal: AbortSignal.timeout(5000)}),

  // 核收单：证据与签字同一时点，响应体与 X-Read-Source 头都带来源。
  docket: id => request(`/runs/${id}/acceptance`),

  // 备库读取拓扑演练控制面。
  topology: () => request("/read-topology"),
  topologyPrimary: available => request("/read-topology/primary", {method: "POST", data: {available}}),
  topologyPrimaryDown: () => request("/read-topology/primary/down", {method: "POST"}),
  topologyPrimaryUp: () => request("/read-topology/primary/up", {method: "POST"}),
  topologyLag: (behind = 1) => request("/read-topology/lag", {method: "POST", data: {behind}}),
  topologyInterrupt: () => request("/read-topology/interrupt", {method: "POST"}),
  topologyResume: () => request("/read-topology/resume", {method: "POST"}),
  topologyCatchUp: () => request("/read-topology/catch-up", {method: "POST"}),
  topologyReset: () => request("/read-topology/reset", {method: "POST"}),
};
