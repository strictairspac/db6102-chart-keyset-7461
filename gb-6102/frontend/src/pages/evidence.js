import { api } from "../api/workbench.js";
import { errorText, field } from "../components/common/fields.js";
import { sourceBadge, sourceCaption } from "../components/common/read-source.js";
import { topologyPanel } from "../components/common/topology-panel.js";
import { empty, pageHeading, section } from "../components/common/panel.js";
import { resultTable } from "../components/common/table.js";
import { submit } from "../hooks/submit.js";
import { el } from "../utils/dom.js";
import { cell, download, time } from "../utils/format.js";

function reviewForm(id, onSigned) {
  const form = el("form", {id: "review-form"},
    field("复核意见", el("textarea", {name: "note", required: true, minlength: 3, maxlength: 500, rows: 3})),
    errorText(), el("button", {type: "submit"}, "签署复核"));
  submit(form, async values => {
    await api.submitReview(id, {note: values.get("note")});
    await onSigned();
  });
  return form;
}

function signature(review) {
  return el("div", {"data-testid": "reviewed", class: "signature"},
    el("strong", {}, `已签署 · ${review.actor}`), el("p", {}, review.note), el("time", {}, time(review.created_at)));
}

function loading(text) {
  return el("p", {class: "empty", "data-testid": "docket-loading", "aria-busy": "true"}, text);
}

function unavailableBlock(error, onRetry) {
  return el("section", {
    class: "panel read-unavailable",
    role: "alert",
    "data-testid": "read-unavailable",
  },
    el("h2", {}, "当前暂不可查"),
    el("p", {}, error?.message?.includes("暂不可查")
      ? error.message
      : "备库还不能确认您见过的完工状态或签字没有倒退，请稍后再试。"),
    el("div", {class: "topo-actions"},
      el("button", {type: "button", "data-testid": "read-retry", onclick: onRetry}, "重新查询")));
}

function loadErrorBlock(error, onRetry) {
  return el("section", {class: "panel", role: "alert"},
    el("h2", {}, "核收单加载失败"),
    el("p", {class: "feedback"}, error.message),
    el("button", {type: "button", onclick: onRetry}, "重试"));
}

export async function evidencePage(config, user, route) {
  const runs = (await api.runs()).filter(item => item.status === "done");
  const selectedId = route.id ?? runs[0]?.id ?? null;

  const issue = errorText();
  const sourceBar = el("div", {class: "read-source-bar", "data-testid": "read-source-bar"});
  const stage = el("div", {class: "stack", "data-testid": "docket-stage"}, loading("核收单加载中…"));

  const options = el("select", {
    "aria-label": "选择已完成的批次",
    onchange: event => { location.hash = `evidence/${event.target.value}`; },
  }, runs.map(item => el("option", {value: item.id, selected: item.id === selectedId},
    `#${item.id} ${item.case_title}`)));

  const refreshButton = el("button", {
    type: "button", class: "quiet", "data-testid": "read-refresh",
    onclick: () => load(),
  }, "重新查询");

  const exportButton = el("button", {type: "button", "data-testid": "evidence-export", onclick: async () => {
    exportButton.disabled = true;
    issue.textContent = "";
    try {
      await download(await api.export(selectedId), `evidence-${selectedId}.json`);
    } catch (error) {
      issue.textContent = error.message;
    } finally {
      exportButton.disabled = false;
    }
  }}, "导出证据");

  const actions = el("div", {class: "heading-actions"},
    refreshButton, selectedId == null ? null : exportButton);

  async function load() {
    if (selectedId == null) {
      sourceBar.replaceChildren();
      stage.replaceChildren(el("div", {class: "page"},
        empty("成功执行一个批次后可以查看、签核和下载证据。"),
        el("a", {href: "#runs"}, config.modules[2])));
      return;
    }
    sourceBar.replaceChildren();
    stage.replaceChildren(loading("正在从主库或备库读取同一时点的证据与签字…"));
    try {
      const docket = await api.docket(selectedId);
      sourceBar.replaceChildren(sourceBadge(docket.source, {reason: docket.routing_reason}), sourceCaption(docket));
      stage.replaceChildren(renderDocket(docket));
    } catch (error) {
      if (error.status === 503) {
        sourceBar.replaceChildren(sourceBadge("none"));
        stage.replaceChildren(unavailableBlock(error, () => load()));
      } else {
        sourceBar.replaceChildren();
        stage.replaceChildren(loadErrorBlock(error, () => load()));
      }
    }
  }

  function renderDocket(run) {
    if (!run?.result) {
      return el("div", {},
        empty("该批次尚未成功完工，暂时没有可核收的证据。"),
        el("p", {}, el("a", {href: "#runs"}, `返回${config.modules[2]}`)));
    }
    const signing = el("div", {"data-testid": "signing-area"});
    signing.append(run.review ? signature(run.review) : user.role === "reviewer"
      ? reviewForm(run.id, load)
      : empty("待复核员签署。"));

    return el("div", {class: "stack"},
      el("section", {class: "feature evidence-summary"},
        el("div", {}, el("h2", {}, "批次判定"), el("p", {}, run.result.summary)),
        el("details", {}, el("summary", {}, "证据摘要"), el("code", {}, run.digest))),
      el("dl", {class: "metrics"}, Object.entries(run.result.metrics || {}).map(([label, value]) =>
        el("div", {}, el("dt", {}, label), el("dd", {}, cell(value))))),
      section("业务结果明细", run.result.rows?.length ? resultTable(run.result.rows) : empty("此批次无明细。")),
      section("复核签署", signing));
  }

  const panel = topologyPanel({onChange: () => load()});

  const page = el("div", {class: "page evidence", "data-page": "evidence"},
    pageHeading(config.modules[3], selectedId ? `核收单 #${selectedId} · 证据与签字来自同一时点` : null, actions),
    issue,
    runs.length ? options : null,
    sourceBar,
    stage,
    panel);

  load();
  return page;
}
