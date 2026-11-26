import { api } from "../../api/workbench.js";
import { el } from "../../utils/dom.js";

const REPLICATION_COPY = {
  streaming: "同步正常/接单中",
  interrupted: "同步已中断",
  catching_up: "恢复后追赶中",
};

function signature(state) {
  if (!state) return "";
  return [
    state.primary_available, state.replication, state.applied_version,
    state.primary_version, state.caught_up,
  ].join("|");
}

/**
 * 备库路由演练台：制造延迟、主库断开、同步中断/恢复/追平。
 * 状态变化后通过 onChange 通知核收页重新查询，从而直接看到来源徽标变化。
 */
export function topologyPanel({onChange} = {}) {
  const status = el("p", {"data-testid": "topology-status", class: "topology-status"}, "拓扑加载中…");
  const feedback = el("p", {class: "feedback", role: "alert", "data-testid": "topology-feedback"});
  const versionLine = el("p", {class: "topology-versions", "data-testid": "topology-versions"});

  let lastSignature = "";
  let current = null;

  async function refresh(notify = false) {
    try {
      const state = await api.topology();
      current = state;
      render(state);
      const next = signature(state);
      if (notify || (lastSignature && next !== lastSignature)) onChange?.(state);
      lastSignature = next;
    } catch (error) {
      status.textContent = `拓扑状态不可用：${error.message}`;
    }
  }

  function render(state) {
    const primaryText = state.primary_available ? "主库正常" : "主库已断开";
    const replica = state.replica || {};
    const replicaText = [
      `备库 ${replica.name || "replica-1"}`,
      REPLICATION_COPY[state.replication] || state.replication,
      `回放 v${state.applied_version ?? 0}/${state.primary_version ?? 0}`,
      state.lag > 0 ? `落后 ${state.lag}` : "已追平",
    ].join(" · ");
    status.replaceChildren(
      el("span", {
        class: `topo-dot ${state.primary_available ? "is-on" : "is-off"}`,
        "data-testid": "topology-primary-dot",
      }),
      el("strong", {"data-testid": "topology-primary-state"}, primaryText),
      el("span", {class: "topology-sep"}, "｜"),
      el("span", {
        class: `topo-dot ${state.caught_up ? "is-on" : "is-warn"}`,
        "data-testid": "topology-replica-dot",
      }),
      el("span", {"data-testid": "topology-replica-state"}, replicaText),
    );
    versionLine.textContent = `账号水位按“账号 + 核收单”保存在服务端；换电脑登录同一账号，见过的版本不会倒退。`;
  }

  async function act(action, event) {
    const button = event.currentTarget;
    button.disabled = true;
    feedback.textContent = "";
    try {
      const state = await action();
      render(state);
      lastSignature = signature(state);
      onChange?.(state);
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      button.disabled = false;
      refresh();
    }
  }

  const buttons = [
    ["topo-primary-toggle", () => current?.primary_available ? api.topologyPrimaryDown() : api.topologyPrimaryUp(),
      () => current?.primary_available ? "断开主库" : "恢复主库"],
    ["topo-lag", () => api.topologyLag(1), () => "备库落后 1 版"],
    ["topo-interrupt", () => api.topologyInterrupt(), () => "中断同步"],
    ["topo-resume", () => api.topologyResume(), () => "恢复同步"],
    ["topo-catchup", () => api.topologyCatchUp(), () => "备库追平并接单"],
    ["topo-reset", () => api.topologyReset(), () => "复位拓扑"],
  ].map(([testid, action, label]) => {
    const button = el("button", {
      type: "button", class: "quiet topo-button", "data-testid": testid,
      onclick: event => act(action, event),
    }, label());
    // 主库通断按钮文案随状态刷新。
    if (testid === "topo-primary-toggle") {
      const timer = setInterval(() => {
        if (!button.isConnected) return clearInterval(timer);
        button.textContent = current?.primary_available ? "断开主库" : "恢复主库";
      }, 300);
    }
    return button;
  });

  const panel = el("section", {class: "panel topology-panel", "data-testid": "topology-panel"},
    el("h2", {}, "备库路由与故障演练"),
    el("p", {class: "empty"}, "核收查询默认走备库；延迟时仅受影响的单转主库。可用下面的开关复演断主库、同步中断与追平恢复。"),
    status,
    el("div", {class: "topo-actions"}, buttons),
    versionLine,
    feedback,
  );

  refresh();
  const timer = setInterval(() => {
    if (!panel.isConnected) {
      clearInterval(timer);
      return;
    }
    // 追赶中后端会在短延迟后自动追平；轮询把“重新接单”的结果反映到徽标。
    refresh();
  }, 1200);

  return panel;
}
