"use strict";
const $ = (id) => document.getElementById(id);
const paths = {
  external: "M14 4h6v6M20 4 10 14M10 5H5a1 1 0 0 0-1 1v13a1 1 0 0 0 1 1h13a1 1 0 0 0 1-1v-5",
  desktop: "M4 4h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V6q0-2 2-2M12 18v3M8 21h8",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2",
  user: "M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21a8 7 0 0 1 16 0",
  layers: "m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5",
  qr: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h3v3h4v4M14 19v2M21 14v1",
  folder: "M3 7v12q0 1 2 1h15q1 0 1-2V8q0-1-2-1h-8L9 4H4Q3 4 3 5zM3 10h18",
  radar: "M12 3a9 9 0 1 0 9 9M12 7a5 5 0 1 0 5 5M12 12l8-8M13 12a1 1 0 1 1-2 0 1 1 0 1 1 2 0",
  tune: "M3 6h4m4 0h10M7 4h4v4H7zM3 12h10m4 0h4m-8-2h4v4h-4zM3 18h4m4 0h10M7 16h4v4H7z",
  down: "m6 9 6 6 6-6",
  up: "m6 15 6-6 6 6",
  right: "m9 6 6 6-6 6",
  x: "m6 6 12 12M6 18 18 6",
  stack: "M3 5a9 3 0 1 0 18 0 9 3 0 1 0-18 0M3 5v14a9 3 0 1 0 18 0V5M3 12a9 3 0 1 0 18 0",
  download: "M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
  log: "M5 3h14v18H5zM9 8h6M9 12h6M9 16h4",
  reload: "M20 10a8 8 0 1 0 0 5M20 4v6h-6",
  edit: "m4 16 12-12q1-1 2 0l2 2q1 1 0 2L8 20H4zM14 6l4 4",
  empty: "m3 13 4-8h10l4 8v6H3zM3 13h5l2 3h4l2-3h5M9 2h6",
  stop: "M6 6h12v12H6z",
};
function icon(k) {
  return (
    '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linejoin="round" stroke-linecap="round" stroke-width="1.8"><path d="' +
    paths[k] +
    '"/></svg>'
  );
}
document.querySelectorAll("[data-i]").forEach((el) => (el.outerHTML = icon(el.dataset.i)));
const dialog = document.querySelector("dialog");
const escapeText = (v) =>
  String(v ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const date = (t) => (t ? t.slice(0, 16).replace("T", " ") : "—");
const bytes = (x) =>
  x > 1073741824 ? (x / 1073741824).toFixed(2) + " GB" : (x / 1048576).toFixed(1) + " MB";
let state,
  draft,
  page = 1,
  tab,
  dirty = false,
  pollId = 0,
  noticeTimer,
  searchTimer,
  lastQuery = 0;
async function api(name, data) {
  const opts =
    data === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Shicang": "1" },
          body: JSON.stringify(data),
        };
  const resp = await fetch("/api/" + name, opts);
  const result = await resp.json();
  if (!resp.ok) throw Error(result.error || "请求失败");
  return result;
}
function toast(msg) {
  $("toast").textContent = msg;
  $("toast").hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => ($("toast").hidden = true), 4200);
}
function modal(title, html) {
  $("dialogTitle").textContent = title;
  $("content").innerHTML = html;
  if (!dialog.open) dialog.showModal();
}
function action(fn) {
  return async () => {
    try {
      await fn();
    } catch (err) {
      toast(err.message);
    }
  };
}
$("close").onclick = () => dialog.close();
dialog.onclose = () => {
  if (dialog.open) return;
  pollId++;
  $("content").replaceChildren();
};
const compact = window.matchMedia("(max-width: 510px)");
compact.addEventListener("change", () => {
  if (draft) orderText("quality");
});
function orderText(key) {
  const shown = key === "quality" && compact.matches ? 2 : 3;
  const list = draft[key];
  $(key).innerHTML =
    list
      .slice(0, shown)
      .map((s) => "<span>" + escapeText(s) + "</span>")
      .join("") +
    (list.length > shown ? "<small>+" + (list.length - shown) + "</small>" : "") +
    icon("edit");
  $(key).title = list.join(" → ") + "（点击调整）";
}
let lastReviews = "",
  catalog = [];
function drawTransfer(t) {
  const fmt = (n) => (n >= 1048576 ? bytes(n) : n >= 1024 ? (n / 1024).toFixed(1) + " KB" : n + " B");
  const percent = t?.total ? Math.min(100, (t.received / t.total) * 100) : 0;
  $("transferState").textContent = !t
    ? "空闲"
    : t.active
      ? "下载中" + (t.total ? " · " + percent.toFixed(1) + "%" : "")
      : t.success
        ? "传输完成"
        : "已中断";
  $("transferTitle").textContent = t?.label || "等待下载任务";
  if (t?.active && !t.total) $("transferBar").removeAttribute("value");
  else $("transferBar").value = percent;
  $("received").textContent = t ? fmt(t.received) : "—";
  $("size").textContent = t?.total ? (t.estimated ? "约 " : "") + fmt(t.total) : t ? "大小未知" : "—";
  for (const id of ["speed", "average"]) $(id).textContent = t ? fmt(t[id]) + "/s" : "—";
}
function drawCreators() {
  lastReviews = JSON.stringify(state.reviews);
  $("creatorCount").textContent = draft.creators.length + " 位";
  $("creators").innerHTML = draft.creators
    .map((sub, i) => {
      const info = state.reviews[sub.uid];
      const next =
        info?.next && state.cfg.enabled
          ? new Date(info.next * 1000).toLocaleString("zh-CN", {
              month: "2-digit",
              day: "2-digit",
              hour: "2-digit",
              minute: "2-digit",
            })
          : "";
      return (
        '<div class="creator"><div><b>' +
        escapeText(info?.name || "UP 主") +
        "</b> <small>UID " +
        escapeText(sub.uid) +
        "</small><div>" +
        (sub.custom === false
          ? "评论跟随视频更新方案"
          : sub.maximum
            ? "每 " + sub.minutes + " 分钟更新评论 · 每个视频最多 " + sub.maximum + " 次"
            : "仅保存初始评论") +
        "</div>" +
        (info?.completed || info?.pending
          ? "<small>已更新 " +
            info.completed +
            " 次 · " +
            info.pending +
            " 个视频待更新" +
            (next ? " · 下次 " + next : "") +
            "</small>"
          : "") +
        '</div><button data-edit="' +
        i +
        '">设置</button><button class="link" data-remove="' +
        i +
        '">移除</button></div>'
      );
    })
    .join("");
}
$("creators").onclick = (e) => {
  if (e.target.hasAttribute("data-edit")) creatorForm(Number(e.target.dataset.edit));
  if (e.target.hasAttribute("data-remove")) {
    draft.creators.splice(Number(e.target.dataset.remove), 1);
    changed();
  }
};
$("addCreator").onclick = () => creatorForm(-1);
function creatorForm(i) {
  const sub = draft.creators[i] || { uid: "", minutes: 60, maximum: 5, custom: false };
  modal(
    i < 0 ? "添加 UP 主" : "更新评论设置",
    '<form id="creatorForm"><label>UID 或 B 站个人主页链接<input required id="creatorUID" placeholder="UID 或 https://space.bilibili.com/…" value="' +
      escapeText(sub.uid) +
      '" ' +
      (i >= 0 ? "readonly" : "") +
      '></label><label>评论更新方式<select id="creatorMode"><option value="plan">跟随视频更新方案</option><option value="custom">单独设置间隔和次数</option></select></label><div id="creatorCustom"><label>评论更新间隔（分钟）<input required id="reviewInterval" type="number" min="1" max="43200" value="' +
      sub.minutes +
      '"></label><label>每个视频最多更新次数<input required id="reviewMax" type="number" min="0" max="10000" value="' +
      sub.maximum +
      '"></label><small>此设置替代方案中的评论周期，需开启方案中的评论开关及自动扫描。填 0 只保存初始评论。</small></div><p id="creatorError" role="alert"></p><button class="primary">确定</button></form>',
  );
  $("creatorMode").value = sub.custom === false ? "plan" : "custom";
  $("creatorMode").onchange = () => {
    const follow = $("creatorMode").value === "plan";
    $("creatorCustom").hidden = follow;
    $("reviewInterval").disabled = $("reviewMax").disabled = follow;
  };
  $("creatorMode").onchange();
  $("creatorForm").onsubmit = async (e) => {
    e.preventDefault();
    const error = $("creatorError");
    try {
      const { uid } = await api("creator-id", { input: $("creatorUID").value.trim() });
      if (!error.isConnected) return;
      if (draft.creators.some((item, j) => j !== i && item.uid === uid)) throw Error("已添加该 UP 主");
      draft.creators[i < 0 ? draft.creators.length : i] = {
        uid,
        custom: $("creatorMode").value === "custom",
        minutes: Number($("reviewInterval").value) || 60,
        maximum: Number($("reviewMax").value),
      };
      changed();
      dialog.close();
    } catch (err) {
      error.textContent = err.message;
    }
  };
}
const updateKinds = { comments: "评论区", danmaku: "弹幕", metadata: "视频信息" };
const updateUnits = { minute: "分钟", hour: "小时", day: "天", week: "周", month: "个月", year: "年" };
const pointMinutes = { minute: 1, hour: 60, day: 1440, week: 10080, month: 43200, year: 518400 };
const pointLabel = ([n, u]) => n + " " + updateUnits[u];
const pointRank = ([n, u]) => n * pointMinutes[u];
const nextLabel = (seconds) =>
  new Date(seconds * 1000).toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
let planDraft, lastPresets;
function choosePlan(name) {
  const p = state.updates.presets.find((p) => p.name === name);
  planDraft = structuredClone(p);
  $("updateSelect").value = name;
  for (const key of Object.keys(updateKinds)) $("update-" + key).checked = p[key];
  showPlan();
}
function showPlan() {
  const info = state.updates;
  const current = info.presets.find((p) => p.name === info.active);
  const modified = JSON.stringify(current) !== JSON.stringify(planDraft);
  $("updatePoints").innerHTML = planDraft.points.map((p) => "<span>" + pointLabel(p) + "</span>").join("");
  $("editPlan").textContent = planDraft.name === "默认方案" ? "复制并编辑" : "编辑方案";
  $("deletePlan").hidden = planDraft.name === info.active || planDraft.name === "默认方案";
  $("undoPlan").hidden = !modified;
  $("activePlan").textContent = "新缓存使用「" + info.active + "」" + (modified ? " · 更改尚未应用" : "");
  $("applyPlan").textContent = modified ? "保存并应用" : "应用方案";
  $("formatNote").hidden = !planDraft.danmaku || state.cfg.danmaku_xml || state.cfg.danmaku_ass;
}
function paintUpdates() {
  const info = state.updates;
  const stamp = JSON.stringify([info.active, info.presets]);
  if (stamp !== lastPresets) {
    lastPresets = stamp;
    $("updateSelect").replaceChildren(...info.presets.map((p) => new Option(p.name, p.name)));
    choosePlan(info.active);
  }
  $("updateNext").textContent = !state.user
    ? "登录后自动执行"
    : info.next
      ? info.pending + " 个视频待更新 · 下次 " + nextLabel(info.next)
      : "暂无待执行的时间点";
  $("formatNote").hidden = !planDraft.danmaku || state.cfg.danmaku_xml || state.cfg.danmaku_ass;
  for (const id of ["applyPlan", "deletePlan", "createPlan", "editPlan"]) $(id).disabled = state.busy;
}
$("updateSelect").onchange = () => choosePlan($("updateSelect").value);
$("undoPlan").onclick = () => choosePlan(state.updates.active);
for (const key of Object.keys(updateKinds)) {
  $("update-" + key).onchange = (e) => {
    planDraft[key] = e.target.checked;
    showPlan();
  };
}
async function applyUpdatePlan(plan, scope) {
  const all = scope !== "new";
  const paths = [...document.querySelectorAll("#targetDisks input:checked")].map((c) => c.value);
  await api("set-updates", { plan, apply_existing: all, scope: all ? scope : "all", paths });
  dialog.close();
  lastPresets = "";
  await refresh();
  toast(all ? "已应用到新缓存和已有视频" : "已保存，仅应用到今后的新缓存");
}
function askScope(plan) {
  const labels = Object.keys(updateKinds)
    .filter((k) => plan[k])
    .map((k) => updateKinds[k]);
  modal(
    "选择方案应用范围",
    `<div id="updateScope">
    <b>${escapeText(plan.name)}</b>
    <p>${labels.length ? labels.join("、") + " · 共 " + plan.points.length + " 个时间点" : "三项定期更新全部关闭"}</p>
    <label><input type="radio" name="scope" value="new"><span>仅应用到新缓存
    <small>已有的 ${state.count} 个视频继续使用各自的原方案。</small></span></label>
    <label><input type="radio" name="scope" value="online"><span>新缓存及所有在线可写库</span></label>
    <label><input type="radio" name="scope" value="all"><span>新缓存及全部已登记库（含离线库）
    <small>按每个视频的首次缓存时间重新计算，跳过已过去的节点，保留归档数据。</small></span></label>
    <label><input type="radio" name="scope" value="selected"><span>新缓存及指定缓存库</span></label>
    <div id="targetDisks" hidden>${state.libraries
      .filter((r) => r.status !== "removed")
      .map(
        (r) =>
          `<label><input type="checkbox" value="${escapeText(r.path)}">${escapeText(r.name)} · ${r.label}</label>`,
      )
      .join("")}</div>
    <small>离线和只读库在恢复可写后应用。已移除库不参与。</small>
    <p class="planError" role="alert"></p>
    <div class="planRow"><button id="cancelScope">取消</button><button class="primary" id="confirmScope" disabled>确认应用</button></div>
  </div>`,
  );
  const confirmButton = $("confirmScope");
  $("cancelScope").onclick = () => dialog.close();
  $("updateScope").onchange = () => {
    const scope = document.querySelector('input[name="scope"]:checked');
    $("targetDisks").hidden = scope?.value !== "selected";
    confirmButton.disabled =
      !scope || (scope.value === "selected" && !document.querySelector("#targetDisks input:checked"));
  };
  confirmButton.onclick = async () => {
    const scope = document.querySelector('input[name="scope"]:checked');
    if (!scope) return;
    confirmButton.disabled = true;
    try {
      await applyUpdatePlan(plan, scope.value);
    } catch (e) {
      if (confirmButton.isConnected) {
        document.querySelector(".planError").textContent = e.message;
        confirmButton.disabled = false;
      } else toast(e.message);
    }
  };
}
$("applyPlan").onclick = () => askScope(planDraft);
$("createPlan").onclick = () => editUpdatePlan(true);
$("editPlan").onclick = () => editUpdatePlan(planDraft.name === "默认方案", true);
$("deletePlan").onclick = action(async () => {
  if (!confirm("删除方案「" + planDraft.name + "」？已使用该方案的视频会保留原有安排。")) return;
  await api("delete-preset", { name: planDraft.name });
  await refresh();
  toast("已删除方案");
});
function editUpdatePlan(create, copy = false) {
  const plan = structuredClone(planDraft);
  if (create && !copy) plan.points = [];
  const active = !create && plan.name === state.updates.active;
  modal(
    create ? "新建更新方案" : "编辑更新方案",
    `<div id="planEditor">
    <label for="planName">方案名称</label>
    <input id="planName" maxlength="40" placeholder="例如，发布后密集更新" value="${create ? "" : escapeText(plan.name)}" ${create ? "" : "readonly"}>
    <div id="editorKinds" class="updateChoices">${Object.entries(updateKinds)
      .map(
        ([k, label]) =>
          `<label class="toggle">${label}<input type="checkbox" value="${k}" ${plan[k] ? "checked" : ""}><span></span></label>`,
      )
      .join("")}</div>
    <div class="head"><b>首次缓存后</b><button id="copyPoints" class="link">载入默认时间点</button></div>
    <div id="editPoints" class="planPoints"></div>
    <form id="addPoint" class="planRow">
      <input type="number" id="pointValue" min="1" step="1" required placeholder="数值" aria-label="时间数值">
      <select id="pointUnit" aria-label="时间单位">${Object.entries(updateUnits)
        .map(([k, label]) => `<option value="${k}" ${k === "hour" ? "selected" : ""}>${label}</option>`)
        .join("")}</select>
      <button>＋ 添加时间点</button>
    </form>
    <small>每个时间点执行一次，可混用不同单位。点击时间点即可移除。</small>
    <p class="planError" role="alert"></p>
    <div class="planRow"><button id="savePreset" ${active ? "hidden" : ""}>仅保存方案</button>
      <button id="saveAndApply" class="primary">保存并应用</button></div>
  </div>`,
  );
  const error = document.querySelector(".planError");
  function chips() {
    $("editPoints").innerHTML =
      plan.points
        .map(
          (p, i) =>
            `<button data-index="${i}" aria-label="移除 ${pointLabel(p)}">${pointLabel(p)} ×</button>`,
        )
        .join("") || "<small>请添加时间点</small>";
  }
  chips();
  $("copyPoints").onclick = () => {
    plan.points = structuredClone(state.updates.presets.find((p) => p.name === "默认方案").points);
    chips();
  };
  $("editPoints").onclick = (e) => {
    const b = e.target.closest("button");
    if (b) {
      plan.points.splice(Number(b.dataset.index), 1);
      chips();
    }
  };
  function add() {
    const input = $("pointValue"),
      p = [Number(input.value), $("pointUnit").value];
    if (!input.checkValidity() || pointRank(p) > 52560000) throw Error("请填写正整数，最长 100 年");
    if (plan.points.length >= 100) throw Error("最多 100 个时间点");
    if (
      plan.points.some(
        (q) =>
          pointRank(q) === pointRank(p) &&
          ["month", "year"].includes(q[1]) === ["month", "year"].includes(p[1]),
      )
    )
      throw Error("该时间点已存在");
    plan.points.push(p);
    plan.points.sort((a, b) => pointRank(a) - pointRank(b));
    input.value = "";
    input.focus();
    error.textContent = "";
    chips();
  }
  $("addPoint").onsubmit = (e) => {
    e.preventDefault();
    try {
      add();
    } catch (e) {
      error.textContent = e.message;
    }
  };
  async function submit(apply) {
    try {
      const name = $("planName").value.trim();
      if (!name) throw Error("请输入方案名称");
      if (create && state.updates.presets.some((p) => p.name === name)) throw Error("方案名称已存在");
      if ($("pointValue").value) add();
      if (!plan.points.length) throw Error("请先添加时间点");
      plan.name = name;
      for (const input of $("editorKinds").querySelectorAll("input")) plan[input.value] = input.checked;
      if (apply) return askScope(plan);
      await api("save-preset", { plan });
      dialog.close();
      await refresh();
      choosePlan(name);
      toast("已保存方案，点击「保存并应用」选择应用范围");
    } catch (e) {
      error.textContent = e.message;
    }
  }
  $("savePreset").onclick = () => submit(false);
  $("saveAndApply").onclick = () => submit(true);
}
function videoUpdateDetails(v) {
  const plan = v.update_plan;
  if (!plan) return "";
  const rows = Object.entries(updateKinds).map(([key, label]) => {
    const task = v.update_tasks[key];
    const next = task && Math.max(task.due, task.retry);
    const text = !task
      ? "关闭"
      : task.paused
        ? v.pause_reason
          ? escapeText(v.pause_reason)
          : key === "comments"
            ? "使用 UP 主单独设置"
            : "未开启弹幕文件"
        : !next
          ? "计划已完成"
          : (task.retry ? "重试 " : "下次 ") + nextLabel(next);
    return `<div class="snapshot">${label}　${text}${task?.last ? "<br><small>上次完成 " + nextLabel(task.last) + "</small>" : ""}</div>`;
  });
  return `<details><summary>定期更新 <small>${escapeText(plan.name)}</small></summary>
    <p>首次缓存后　${plan.points.map(pointLabel).join("、")}</p>${rows.join("")}</details>`;
}

let selecting = false,
  visibleMovies = [];
const selectedMovies = new Set();
function updateSelection() {
  const count = selectedMovies.size;
  const all = $("selectVisible");
  all.disabled = !visibleMovies.length;
  all.checked = count > 0 && count === visibleMovies.length;
  all.indeterminate = count > 0 && !all.checked;
  const size = visibleMovies.reduce((n, v) => n + (selectedMovies.has(v.bvid) ? v.file_bytes || 0 : 0), 0);
  $("selectionCount").textContent = "已选 " + count + " 部" + (size ? " · 视频 " + bytes(size) : "");
  $("deleteCaches").disabled = !count || state?.busy;
  $("catalogHint").textContent = !selecting
    ? "双击封面离线播放，点击标题查看 B 站原视频"
    : state?.busy
      ? "任务进行中，结束后可删除缓存"
      : "点击卡片选择，筛选时自动取消隐藏项";
}
function setSelecting(value) {
  selecting = value;
  selectedMovies.clear();
  $("multiSelect").textContent = value ? "取消多选" : "多选";
  $("multiSelect").setAttribute("aria-pressed", String(value));
  $("selectionBar").hidden = !value;
  drawCatalog();
}
$("multiSelect").onclick = () => setSelecting(!selecting);
$("selectVisible").onchange = (event) => {
  selectedMovies.clear();
  if (event.target.checked) visibleMovies.forEach((v) => selectedMovies.add(v.bvid));
  drawCatalog();
};
const deletionErrors = (rows) =>
  rows.length
    ? '<div class="deleteErrors"><b>未删除 ' +
      rows.length +
      " 部</b>" +
      rows.map((v) => "<div>" + escapeText(v.bvid) + " · " + escapeText(v.error) + "</div>").join("") +
      "</div>"
    : "";
$("deleteCaches").onclick = action(async () => {
  const ids = [...selectedMovies];
  if (!ids.length || state.busy) return;
  modal("删除本地缓存", '<p id="checkingFiles" role="status">正在核对视频目录和文件大小…</p>');
  const checking = $("checkingFiles");
  let preview;
  try {
    preview = await api("preview-delete", { bvids: ids });
  } catch (error) {
    checking.textContent = error.message;
    return;
  }
  if (!checking.isConnected) return;
  const { items, token, skipped } = preview;
  if (!items.length) {
    modal("没有可删除的缓存", deletionErrors(skipped));
    return;
  }
  const size = items.reduce((sum, v) => sum + v.size, 0);
  const trash = state.trash_name === "回收站" ? "回收站" : "废纸篓";
  modal(
    `将 ${items.length} 部视频移到${trash}？`,
    '<div id="deletePreview"><b>归档共 ' +
      bytes(size) +
      `</b><p>所列文件夹中的全部分 P、封面、弹幕、评论和离线网页都会移到系统${trash}。清空${trash}后才会释放空间。</p>` +
      '<div class="deleteList">' +
      items
        .map(
          (v) =>
            "<div><strong>" +
            escapeText(v.title) +
            "</strong><small>" +
            escapeText(v.path) +
            " · " +
            bytes(v.size) +
            "</small></div>",
        )
        .join("") +
      "</div>" +
      deletionErrors(skipped) +
      "<p>同时删除本地缓存记录、统计历史和更新任务。保留 B 站收藏。</p>" +
      '<label class="cacheExclusion"><input id="neverCache" type="checkbox" checked aria-describedby="exclusionHint">以后不再缓存此视频</label>' +
      '<small id="exclusionHint" aria-live="polite"></small>' +
      `<div class="actions"><button id="cancelDelete" autofocus>取消</button><button id="confirmDelete" class="danger">移到${trash}</button></div></div>`,
  );
  const exclude = $("neverCache");
  exclude.onchange = () => {
    $("exclusionHint").textContent =
      (items.length > 1 ? "适用于本次成功删除的所有视频。" : "") +
      (exclude.checked
        ? "收藏夹和 UP 主扫描都会跳过该 BV 号，重新收藏也不会下载。"
        : "仍按扫描设置缓存。若选择了「全部收藏（含历史）」，下次扫描可能重新下载。");
  };
  exclude.onchange();
  $("cancelDelete").focus();
  $("cancelDelete").onclick = () => dialog.close();
  $("confirmDelete").onclick = action(async () => {
    const confirm = $("confirmDelete");
    exclude.disabled = confirm.disabled = $("cancelDelete").disabled = $("close").disabled = true;
    dialog.oncancel = (event) => event.preventDefault();
    confirm.textContent = "正在删除…";
    try {
      const result = await api("delete-caches", { token, never_cache: exclude.checked });
      const message = `已将 ${result.removed.length} 部视频移到${trash}`;
      const removed = new Set(result.removed);
      catalog = catalog.filter((v) => !removed.has(v.bvid));
      if (result.failed.length || skipped.length) {
        drawCatalog();
        modal(message, deletionErrors([...skipped, ...result.failed]));
      } else {
        setSelecting(false);
        dialog.close();
        toast(message);
      }
    } catch (error) {
      modal("删除未完成", "<p>" + escapeText(error.message) + "</p>");
    } finally {
      $("close").disabled = false;
      dialog.oncancel = null;
      await refresh();
    }
  });
});

let descending = true;
for (const [id, labels] of [["sortCounts", videoMetrics.counts], ["sortRatios", videoMetrics.ratios]]) {
  for (const [key, label] of Object.entries(labels)) $(id).append(new Option(label, key));
}

function metricGrid(metrics, order) {
  function group(labels, css) {
    const cells = Object.entries(labels).map(([key, label]) => {
      const value = videoMetrics.format(key, metrics[key]);
      return `<div class="${key === order ? "sorted" : ""}"><dt>${label}</dt>
        <dd class="${value.length > 9 ? "longNumber" : ""}">${value}</dd></div>`;
    });
    return `<dl class="movieStats ${css}">${cells.join("")}</dl>`;
  }
  return group(videoMetrics.counts, "counts") + group(videoMetrics.ratios, "ratios");
}

function drawCatalog() {
  const term = $("catalogSearch").value.trim().toLowerCase();
  const rows = catalog.filter((v) =>
    [
      v.title,
      v.uploader_name,
      v.uploader_uid,
      v.bvid,
      "av" + v.aid,
      v.favorite_folder,
      v.folders,
      v.tags_json,
      v.category,
    ]
      .join(" ")
      .toLowerCase()
      .includes(term),
  );
  const order = $("catalogSort").value;
  videoMetrics.sort(rows, order, descending);
  $("sortDirection").textContent = descending ? "↓ 降序" : "↑ 升序";
  $("catalogTotal").textContent = rows.length + " / " + catalog.length + " 部";
  visibleMovies = rows;
  const shown = new Set(rows.map((v) => v.bvid));
  for (const bv of selectedMovies) if (!shown.has(bv)) selectedMovies.delete(bv);
  updateSelection();
  $("shelf").innerHTML =
    rows
      .map((v) => {
        const cover =
          !v.unmounted && v.cover_path
            ? '<img loading="lazy" src="/media/' +
              escapeText(v.bvid + "/" + v.cover_path.split("/").pop()) +
              '" alt="">'
            : icon("layers");
        const title = escapeText(v.title), author = escapeText(v.uploader_name);
        const bv = escapeText(v.bvid);
        const pick = selecting
          ? `<input type="checkbox" aria-label="选择 ${title}" ${selectedMovies.has(v.bvid) ? "checked" : ""}>`
          : '<button aria-label="播放视频">▶</button>';
        const heading = selecting ? title :
          `<a href="https://www.bilibili.com/video/${encodeURIComponent(v.bvid)}/" target="_blank" rel="noopener noreferrer" title="在 B 站打开原视频">${title}</a>`;
        const uploader = selecting ? author :
          `<a href="https://space.bilibili.com/${encodeURIComponent(v.uploader_uid)}" target="_blank" rel="noopener noreferrer" title="在 B 站打开 UP 主主页">${author}</a>`;
        return `<article class="movie${selecting ? " picking" : ""}" data-bv="${bv}"
            ${selecting ? "" : `tabindex="0" aria-label="离线播放 ${title}"`}>
          <div class="poster">${cover}<span>${escapeText(v.unmounted ? "缓存库未挂载" : v.quality)}</span>${pick}</div>
          <div class="caption">
            <b>${heading}</b><p>${uploader}</p>
            <div class="movieMeta"><small title="缓存时间 ${escapeText(date(v.cached_at))}">${date(v.cached_at).slice(0, 10)}　·　${bytes(v.file_bytes)}</small>
            ${selecting ? "" : '<button class="link movieInfo">详情</button>'}</div>
            ${metricGrid(v.metrics, order)}
          </div></article>`;
      })
      .join("") || empty(catalog.length ? "没有匹配的视频" : "还没有缓存视频", "已缓存的视频会出现在这里");
}
$("catalogSearch").oninput = drawCatalog;
$("catalogSort").onchange = () => {
  descending = $("catalogSort").value !== "author";
  drawCatalog();
};
$("sortDirection").onclick = () => {
  descending = !descending;
  drawCatalog();
};
function playMovie(event) {
  if (selecting || event.target.closest("a,.movieInfo")) return;
  const movie = event.target.closest(".movie");
  if (movie && catalog.find((v) => v.bvid === movie.dataset.bv)?.unmounted)
    return toast("请先连接磁盘或重新添加缓存库");
  if (movie) location.href = "/media/" + encodeURIComponent(movie.dataset.bv) + "/index.html";
}
$("shelf").ondblclick = playMovie;
$("shelf").onclick = (e) => {
  if (selecting) {
    const movie = e.target.closest(".movie");
    if (!movie) return;
    const box = movie.querySelector("input");
    if (e.target !== box) {
      if (e.detail > 1) return;
      box.checked = !box.checked;
    }
    if (box.checked) selectedMovies.add(movie.dataset.bv);
    else selectedMovies.delete(movie.dataset.bv);
    updateSelection();
    return;
  }
  if (e.target.closest(".movieInfo")) {
    const bv = e.target.closest(".movie").dataset.bv;
    action(async () => {
      const data = await api("videos?bvid=" + encodeURIComponent(bv));
      const item = data.items.find((v) => v.bvid === bv);
      if (item) archiveDetail(item);
    })();
  } else if (e.target.closest("button")) playMovie(e);
};
$("shelf").onkeydown = (e) => {
  if (e.key === "Enter" && e.target.matches(".movie")) playMovie(e);
};

function fill() {
  draft = JSON.parse(JSON.stringify(state.cfg));
  for (const key of ["interval", "limit"]) $(key).value = draft[key];
  for (const key of ["enabled", "danmaku_xml", "danmaku_ass"]) $(key).checked = draft[key];
  $("history").value = Number(draft.history);
  orderText("quality");
  orderText("codec");
  changed();
}
function changed() {
  if (!draft) return;
  Object.assign(draft, {
    enabled: $("enabled").checked,
    danmaku_xml: $("danmaku_xml").checked,
    danmaku_ass: $("danmaku_ass").checked,
    history: $("history").value === "1",
    folder: "",
    interval: Number($("interval").value),
    limit: Number($("limit").value),
  });
  $("folderCount").textContent = draft.folders.length
    ? "已选 " + draft.folders.length + " 个，点击修改"
    : "勾选收藏夹";
  $("selectedFolders").innerHTML = draft.folders
    .map((f) => "<span>" + icon("folder") + escapeText(f.name) + "</span>")
    .join("");
  drawCreators();
  $("scopeNote").textContent = draft.history
    ? "扫描时补齐历史视频和所选弹幕文件，已缓存的视频不会重复下载。"
    : "首次扫描只记录已有收藏，之后自动缓存新增视频和所选弹幕文件。";
  dirty = JSON.stringify(state.cfg) !== JSON.stringify(draft);
  $("savebar").hidden = !dirty;
}
document.querySelectorAll(".grid input,.grid select").forEach((x) => (x.oninput = changed));
$("reset").onclick = fill;
function reorder(key) {
  let list = [...draft[key]];
  const resetButton =
    key === "quality" ? '<button id="restoreQuality">' + icon("reload") + "恢复默认排序</button>" : "";
  modal(
    key === "quality" ? "清晰度优先级" : "视频编码优先级",
    '<p>越靠上越优先。先选清晰度，再在该档位选择编码。</p><div id="ranklist"></div>' +
      '<div class="actions rank-actions">' +
      resetButton +
      '<button id="apply" class="primary">确定</button></div>',
  );
  function draw() {
    if (key === "quality") {
      $("restoreQuality").disabled = list.every((item, i) => item === state.default_quality[i]);
    }
    $("ranklist").innerHTML = list
      .map(
        (s, i) =>
          '<div class="rank"><span>' +
          (i + 1) +
          "　" +
          escapeText(s) +
          '</span><button aria-label="上移 ' +
          s +
          '" ' +
          (i === 0 ? "disabled" : "") +
          ">" +
          icon("up") +
          '</button><button aria-label="下移 ' +
          s +
          '" ' +
          (i === list.length - 1 ? "disabled" : "") +
          ">" +
          icon("down") +
          "</button></div>",
      )
      .join("");
    $("ranklist")
      .querySelectorAll("button")
      .forEach(
        (b, n) =>
          (b.onclick = () => {
            const i = Math.floor(n / 2),
              j = i + (n % 2 ? 1 : -1);
            [list[i], list[j]] = [list[j], list[i]];
            draw();
          }),
      );
  }
  draw();
  if (key === "quality") {
    $("restoreQuality").onclick = () => {
      list = [...state.default_quality];
      draw();
      $("ranklist").scrollTop = 0;
    };
  }
  $("apply").onclick = () => {
    draft[key] = list;
    orderText(key);
    changed();
    dialog.close();
  };
}
for (const k of ["quality", "codec"]) $(k).onclick = () => reorder(k);
function monitorBadge(text, tone = "") {
  const badge = $("monitorState");
  if (badge.textContent !== text) badge.textContent = text;
  badge.dataset.tone = tone;
}

function paintRuntime(s) {
  const { enabled, folders, creators, interval } = s.cfg;
  const scheduled = enabled && !!s.user && folders.length + creators.length > 0;
  const paused = scheduled && !s.path_available;
  const watching = scheduled && folders.length > 0 && !paused;
  $("run").classList.remove("disconnected");
  if (!s.user) monitorBadge("未登录");
  else if (paused) monitorBadge("监测暂停", "warning");
  else if (s.scanning) monitorBadge(enabled ? "正在扫描" : "手动扫描中", "on");
  else if (!enabled) monitorBadge("自动监测已关闭");
  else if (watching) monitorBadge("监测中", "on");
  else if (creators.length) monitorBadge("仅监测 UP 主");
  else monitorBadge("未设置监测目标");

  $("monitorInterval").textContent = scheduled ? "每 " + interval + " 分钟" : "";
  $("watchLabel").textContent = watching ? "监测收藏夹" : "目标收藏夹";
  const names = folders.map((f) =>
    `<span>${icon("folder")}<b>${escapeText(f.name)}</b></span>`
  ).join("");
  const list = $("watchedFolders");
  if (list.dataset.stamp !== names) {
    list.innerHTML = names || "<small>未选择收藏夹</small>";
    list.dataset.stamp = names;
  }
  $("lastScan").textContent = s.last_scan ? s.last_scan.slice(0, 19).replace("T", " ") : "尚未扫描";
  let next = "未安排";
  if (paused) next = "等待主库恢复";
  else if (scheduled) {
    if (s.scanning) next = "本轮结束后安排";
    else if (s.due * 1000 <= Date.now()) next = s.busy ? "等待当前任务结束" : "即将扫描";
    else next = new Date(s.due * 1000).toLocaleString("zh-CN", {
      year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
    }).replaceAll("/", "-");
  }
  $("nextScan").textContent = next;

  const active = s.libraries.filter((r) => r.status !== "removed");
  const paths = active.map((r) => {
    const unavailable = r.primary && !s.path_available && r.status === "online";
    const label = unavailable ? "不可写" : r.status === "online" ? "在线" : r.label;
    return `<div class="runtimePath"><span>${r.primary ? "主库" : "副库"}</span>
      <span class="fullPath">${escapeText(r.path)}</span>
      <span class="diskStatus ${unavailable ? "offline" : escapeText(r.status)}">${escapeText(label)}</span></div>`;
  });
  if (!active.some((r) => !r.primary))
    paths.push('<div class="runtimePath"><span>副库</span><small>未添加副库</small></div>');
  // Leave selected path text intact while the dashboard polls.
  const html = paths.join("");
  if ($("activePaths").dataset.stamp !== html) {
    $("activePaths").innerHTML = html;
    $("activePaths").dataset.stamp = html;
  }
  $("manageStorage").disabled = s.busy;
}

function runtimeDisconnected() {
  $("run").classList.add("disconnected");
  monitorBadge("服务连接中断", "warning");
  $("watchLabel").textContent = "目标收藏夹";
  $("monitorInterval").textContent = "";
  $("nextScan").textContent = "等待重新连接";
  $("manageStorage").disabled = true;
  $("summary").textContent = "无法获取实时状态，以下为上次连接时的信息。";
}

const macSettings = window.webkit?.messageHandlers?.macSettings;
if (macSettings) {
  const keys = ["macLogin", "hideDock"];
  let saving = false;
  async function macOptions(request = {}) {
    if (saving) return;
    saving = true;
    for (const id of keys) $(id).disabled = true;
    try {
      const prefs = await macSettings.postMessage(request);
      $("macPanel").hidden = false;
      for (const id of keys) $(id).checked = prefs[id];
      $("macApproval").hidden = !prefs.approval;
      $("macNote").classList.toggle("warn", !!prefs.warning);
      $("macNote").textContent = prefs.warning ||
        "点按菜单栏的归档图标查看下载速度和下次扫描时间。关闭窗口后继续运行，按 ⌘Q 退出。";
      if (request.key && !prefs.warning) toast("启动与菜单栏设置已保存");
    } catch {
      if (request.key) $(request.key).checked = !request.enabled;
      toast("无法访问本机设置，请重新打开主窗口");
    } finally {
      for (const id of keys) $(id).disabled = false;
      saving = false;
    }
  }
  for (const key of keys) $(key).onchange = () => macOptions({ key, enabled: $(key).checked });
  $("macApproval").onclick = () => macOptions({ openApproval: true });
  window.addEventListener("focus", () => macOptions());
  macOptions();
}

if (window.biliDesktop) {
  const keys = ["autostart", "tray"];
  function paintDesktop(options) {
    $("desktopPanel").hidden = false;
    for (const key of keys) $(key).checked = options[key];
    $("desktopNote").textContent = options.warning || [
      options.autostart ? "登录 Windows 后在后台运行，不弹出窗口。" : "",
      options.tray ? "单击托盘图标恢复窗口，右键可退出程序。" : "最小化时保留任务栏窗口。",
    ].join("");
    $("desktopNote").classList.toggle("warn", Boolean(options.warning));
  }
  window.biliDesktop.settings().then(paintDesktop).catch(() => toast("无法读取桌面设置"));
  for (const key of keys) {
    $(key).onchange = action(async () => {
      const enabled = $(key).checked;
      for (const id of keys) $(id).disabled = true;
      try {
        paintDesktop(await window.biliDesktop.settings(key, enabled));
        toast("启动与托盘设置已保存");
      } catch {
        $(key).checked = !enabled;
        toast("无法保存，请检查本机启动项和文件权限");
      } finally {
        for (const id of keys) $(id).disabled = false;
      }
    });
  }
}

function paint() {
  const s = state,
    u = s.user;
  $("version").textContent = "v" + s.version;
  $("checkRelease").disabled = !s.version || checkingRelease;
  $("githubProject").hidden = !s.project;
  if (s.project) $("githubProject").href = s.project;
  $("user").querySelector("span").textContent = u ? u.name : "未登录";
  $("main").innerHTML = s.busy
    ? icon("stop") + (s.maintenance ? "停止任务" : "停止本次扫描")
    : u
      ? icon("reload") + "立即扫描"
      : icon("qr") + "扫码登录 B 站";
  const sources = s.cfg.folders.length + " 个收藏夹 · " + s.cfg.creators.length + " 位 UP 主";
  $("summary").textContent = s.busy
    ? s.progress
    : !u
      ? s.login_warning || "定时检查收藏夹与 UP 主投稿，保存视频、弹幕和评论。"
      : s.status || sources + " · 等待首次扫描";
  drawTransfer(s.transfer);
  paintUpdates();
  if (!dirty && JSON.stringify(s.reviews) !== lastReviews) drawCreators();
  paintRuntime(s);
  $("path").textContent = "打开主库 · " + s.libraries[0].name;
  $("path").title = s.path;
  drawLibraries(s);
  $("rescanPaths").disabled = s.busy || $("rescanPaths").textContent === "识别中…";
  $("libraryPath").textContent = "数据库　" + s.library_path;
  $("pathWarning").hidden = s.path_available;
  $("moveLibraries").disabled = $("editPath").disabled = s.busy;
  $("moveResult").textContent = s.maintenance === "move" ? s.progress : s.move_result;
  $("moveResult").hidden = !$("moveResult").textContent;
  $("editPath").title = s.busy ? "本轮扫描结束后可更改路径" : "";
  $("total").textContent = s.count;
  if (selecting) updateSelection();
  $("save").disabled = s.busy;
  $("metadata").disabled = $("verify").disabled = s.busy || !s.count;
  $("taskNote").textContent = s.maintenance ? s.progress : s.maintenance_result;
  $("taskStop").hidden = !s.maintenance;
  for (const b of dialog.querySelectorAll(".detailActions button")) b.disabled = s.busy;
  $("online").className = "live";
  $("online").textContent = "本地运行中";
}
async function refresh(force = false) {
  const old = state;
  state = await api("state");
  // A menu-bar pause should survive saving unrelated, unsaved dashboard changes.
  if (dirty && old && old.cfg.enabled !== state.cfg.enabled && draft.enabled === old.cfg.enabled) {
    $("enabled").checked = state.cfg.enabled;
    changed();
  }
  if (!old || force || (!dirty && JSON.stringify(old.cfg) !== JSON.stringify(state.cfg))) fill();
  paint();
  if (old?.maintenance && !state.maintenance) toast(state.maintenance_result);
  if (
    !old ||
    old.location_revision !== state.location_revision ||
    old.count !== state.count ||
    old.pending !== state.pending ||
    old.last !== state.last ||
    force
  )
    await render();
}
function validateDraft() {
  if (!$("interval").checkValidity() || !draft.interval) throw Error("扫描周期应为 1 至 43200 分钟的整数");
  if (draft.enabled && !state.user) throw Error("请先扫码登录，再开启自动扫描");
  if (draft.enabled && !draft.folders.length && !draft.creators.length)
    throw Error("请勾选收藏夹或添加 UP 主");
}

async function save() {
  validateDraft();
  if (
    draft.enabled &&
    draft.folders.length &&
    draft.history &&
    !confirm("保存后将立即扫描并下载所选收藏夹中全部未归档的视频，可能占用较多磁盘空间。确定继续？")
  )
    return;
  await api("save", draft);
  await refresh(true);
  toast("设置已保存");
}
$("save").onclick = action(save);
async function login() {
  const id = ++pollId;
  modal("扫码登录 B 站", "<p>正在生成二维码…</p>");
  try {
    const { png } = await api("qr", {});
    if (id !== pollId) return;
    $("content").innerHTML =
      '<div id="qrbox"><img alt="B 站登录二维码"><p id="qrstatus">打开哔哩哔哩 App 扫一扫</p><small>登录信息仅保存在本机系统凭据库中。</small></div>';
    $("qrbox").querySelector("img").src = png;
    while (dialog.open && id === pollId) {
      await new Promise((resolve) => setTimeout(resolve, 2500));
      if (id !== pollId || !dialog.open) return;
      const r = await api("poll", {});
      if (r.state === "ok") {
        dialog.close();
        await refresh();
        toast("已登录，请选择收藏夹并保存设置");
        return;
      }
      if (id !== pollId) return;
      if (r.state === "expired") throw Error("二维码已过期");
      $("qrstatus").textContent =
        r.state === "confirm" ? "已扫码，请在手机上确认" : "打开哔哩哔哩 App 扫一扫";
    }
  } catch (err) {
    if (id === pollId) {
      $("content").innerHTML =
        "<p>" + escapeText(err.message) + '</p><button class="primary" id="retry">重新生成</button>';
      $("retry").onclick = login;
    }
  }
}
let checkingRelease = false;
$("checkRelease").onclick = async () => {
  if (checkingRelease) return;
  checkingRelease = true;
  $("checkRelease").disabled = true;
  modal("检查更新", '<p id="releaseResult" role="status">正在查询 GitHub 最新正式版…</p>');
  const result = $("releaseResult");
  let link = "查看发布记录", href = state.releases;
  try {
    const { latest, available } = await api("check-release", {});
    if (!latest) result.textContent = "暂时没有可用的正式版。";
    else if (available) {
      result.textContent = "GitHub 已发布 v" + latest + "，当前使用 v" + state.version +
        "。请在发布页核对是否有适合本机系统和架构的安装包。";
      link = "查看最新正式版";
      href += "/latest";
    } else if (latest === state.version) {
      result.textContent = "Bili时光机 v" + latest + " 已是最新正式版。";
    } else {
      result.textContent = "当前版本 v" + state.version + " 高于最新正式版 v" + latest + "。";
    }
  } catch (error) {
    result.textContent = error.message;
  } finally {
    checkingRelease = false;
    $("checkRelease").disabled = false;
  }
  if (!result.isConnected || !state.releases) return;
  const page = document.createElement("a");
  page.className = "button primary";
  page.href = href;
  page.target = "_blank";
  page.rel = "noopener noreferrer";
  page.textContent = link;
  result.after(page);
};
$("user").onclick = action(async () => {
  if (!state.user) return login();
  modal(
    "当前账号",
    "<p>" +
      escapeText(state.user.name) +
      " · UID " +
      state.user.uid +
      "</p><p>退出将停止自动扫描并清除本地登录信息，已归档的文件和记录会保留。</p><button id='logout'>退出本机登录</button>",
  );
  $("logout").onclick = action(async () => {
    dialog.close();
    await api("logout", {});
    await refresh(true);
  });
});
$("main").onclick = action(async () => {
  if (state.busy) {
    await api("stop", {});
    toast("已请求停止，等待当前操作结束");
    return;
  }
  if (!state.user) return login();
  if (!draft.folders.length && !draft.creators.length) {
    $("choose").focus();
    return toast("请先选择收藏夹或添加 UP 主");
  }
  if (dirty) validateDraft();
  const cfg = dirty ? draft : undefined;
  async function scan(history) {
    await api("scan", { history, cfg });
    await refresh(true);
  }
  if (!draft.folders.length) return scan(false);

  modal(
    "本次也下载以前的收藏吗？",
    `<p>将扫描 ${draft.folders.length} 个目标收藏夹。缓存库中已有的视频会自动跳过，不会重复下载。</p>
     <p>选择「包含历史收藏」会下载所有尚未缓存的收藏视频，可能占用较多磁盘空间。</p>
     <p>${dirty ? "开始扫描时会保存页面上的设置。" : ""}本次选择不会改变自动扫描的缓存范围。</p>
     <div class="diskOps">
       <button id="cancelScan" class="link">取消</button>
       <button id="scanNew" class="primary" autofocus>仅下载新增</button>
       <button id="scanHistory">包含历史收藏</button>
     </div>`,
  );
  $("cancelScan").onclick = () => dialog.close();
  for (const [id, history] of [["scanNew", false], ["scanHistory", true]]) {
    $(id).onclick = action(async () => {
      dialog.close();
      await scan(history);
    });
  }
});
$("choose").onclick = action(async () => {
  if (!state.user) return login();
  modal("勾选收藏夹", "<p>正在读取收藏夹…</p>");
  const token = pollId;
  try {
    const { folders } = await api("folders", {});
    if (token !== pollId) return;
    const selected = (f) => draft.folders.some((old) => (old.id ? old.id === f.id : old.name === f.name));
    const missing = draft.folders.filter(
      (old) => !folders.some((f) => (old.id ? old.id === f.id : old.name === f.name)),
    );
    const options = folders.concat(missing);
    const controls = options
      .map(
        (f, i) =>
          '<label class="folder-option"><input type="checkbox" ' +
          (selected(f) ? "checked" : "") +
          "><span>" +
          escapeText(f.name) +
          "</span><small>" +
          (i >= folders.length ? "暂不可用" : f.count + " 项") +
          "</small></label>",
      )
      .join("");
    modal(
      "勾选收藏夹",
      '<div id="folderOptions">' +
        (controls || "暂无收藏夹") +
        '</div><div class="head folder-footer"><button id="clearFolders" class="link">全部取消</button><button id="applyFolders" class="primary">确定</button></div>',
    );
    const checks = [...$("folderOptions").querySelectorAll("input")];
    $("clearFolders").onclick = () => checks.forEach((c) => (c.checked = false));
    $("applyFolders").onclick = () => {
      draft.folders = options.filter((f, i) => checks[i].checked).map(({ id, name }) => ({ id, name }));
      changed();
      dialog.close();
    };
  } catch (err) {
    if (token === pollId) modal("读取失败", "<p>" + escapeText(err.message) + "</p>");
  }
});
$("open").onclick = $("path").onclick = action(() => api("open", {}));
function locationResult(result) {
  const parts = ["找回 " + result.moved + " 个", "新增 " + result.added + " 个"];
  if (result.skipped) parts.push("跳过 " + result.skipped + " 个不完整或冲突的目录");
  if (result.offline) parts.push(result.offline + " 个位置不可用");
  $("locationResult").textContent = parts.join(" · ");
  toast("缓存库识别完成 · " + parts.join(" · "));
}
$("rescanPaths").onclick = action(async () => {
  const button = $("rescanPaths");
  button.disabled = true;
  button.textContent = "识别中…";
  try {
    const result = await api("rescan-paths", {});
    await refresh();
    locationResult(result);
  } finally {
    button.textContent = "重新识别";
    button.disabled = state.busy;
  }
});
$("moveLibraries").onclick = () => {
  const roots = state.libraries
    .filter((r) => r.status !== "removed")
    .map((r) => ({ ...r, available: r.status === "online" }));
  modal(
    "迁移缓存库",
    `<div id="moveEditor">
    <div id="moveForm">
      <div class="head"><b>1　勾选要移动的缓存库</b><button class="link" id="moveAll">全选可用库</button></div>
      <div class="moveList">${roots
        .map(
          (r, i) => `<label>
        <input type="checkbox" name="moveRoot" value="${i}" ${r.available ? "" : "disabled"}>
        <span>${i ? "旧缓存库 " + i : "主缓存库"}${r.available ? "" : " · 不可用"}<small>${escapeText(r.path)}</small></span>
      </label>`,
        )
        .join("")}</div>
      <label for="moveTarget"><b>2　选择目标文件夹</b></label>
      <div class="movePath"><input id="moveTarget" placeholder="输入完整路径或选择文件夹" spellcheck="false" autocomplete="off">
        <button id="moveBrowse">${icon("folder")}选择文件夹</button></div>
      <b>3　选择迁移方式</b>
      <div class="moveList">
        <label><input type="radio" name="moveMode" value="merge" checked>
          <span>合并为一个缓存库 <em>推荐</em><small>所选库的视频统一放入目标目录，重复的 BV 号会在预览时提示。</small></span></label>
        <label><input type="radio" name="moveMode" value="separate">
          <span>保持各缓存库独立<small>在目标目录下按原库名称分别创建子目录，名称冲突时自动加序号。</small></span></label>
      </div>
      <small>勾选主库后，新缓存将写入迁移后的主位置。只移动完整的视频文件夹，数据库独立保存在Bili时光机的应用数据目录。</small>
    </div>
    <div id="movePreview" hidden></div>
    <p id="moveError" class="planError" role="alert"></p>
    <div class="actions rank-actions">
      <button id="moveBack">取消</button><button id="moveGo" class="primary">预览迁移</button>
    </div>
  </div>`,
  );
  const editor = $("moveEditor"),
    form = $("moveForm"),
    preview = $("movePreview"),
    field = $("moveTarget"),
    back = $("moveBack"),
    go = $("moveGo"),
    error = $("moveError"),
    browse = $("moveBrowse");
  const checkboxes = [...editor.querySelectorAll('[name="moveRoot"]:enabled')];
  let token = null;
  $("moveAll").onclick = () => {
    const select = checkboxes.some((b) => !b.checked);
    for (const b of checkboxes) b.checked = select;
    $("moveAll").textContent = select ? "取消全选" : "全选可用库";
  };
  browse.onclick = async () => {
    go.disabled = browse.disabled = true;
    error.textContent = "";
    try {
      const result = await api("choose-path", { move: true });
      if (result.path) field.value = result.path;
    } catch (e) {
      error.textContent = e.message;
    } finally {
      go.disabled = browse.disabled = false;
    }
  };
  back.onclick = () => {
    if (!token) return dialog.close();
    token = null;
    go.textContent = "预览迁移";
    back.textContent = "取消";
    preview.hidden = true;
    form.hidden = false;
    error.textContent = "";
  };
  go.onclick = async () => {
    go.disabled = true;
    error.textContent = "";
    try {
      if (token) {
        await api("move-libraries", { token });
        if (editor.isConnected) dialog.close();
        await refresh();
        toast(state.maintenance === "move" ? "正在迁移，请保持磁盘连接" : state.maintenance_result);
        return;
      }
      const sources = checkboxes.filter((b) => b.checked).map((b) => roots[Number(b.value)].path);
      if (!sources.length) throw Error("请至少勾选一个缓存库");
      if (!field.value.trim()) throw Error("请选择目标文件夹");
      const data = await api("preview-move", {
        sources,
        target: field.value.trim(),
        merge: editor.querySelector('[name="moveMode"]:checked').value === "merge",
      });
      if (!editor.isConnected) return;
      token = data.token;
      form.hidden = true;
      preview.hidden = false;
      back.textContent = "上一步";
      go.textContent = "确认迁移";
      preview.innerHTML = `<b>${data.merge ? "合并缓存库" : "保持独立"} · ${data.count} 个视频 · ${bytes(data.size)}</b>
      ${data.layout
        .map(
          (item) => `<div class="snapshot">${escapeText(item.source)}<br>
        <strong>→ ${escapeText(item.dest)}</strong><br><small>${item.dest === item.source ? "作为合并目标" : item.count + " 个视频"}</small></div>`,
        )
        .join("")}
      <b>迁移后的主位置</b><p>${escapeText(data.root)}</p>
      <small>确认后将更新缓存路径并移除源位置中迁移成功的视频文件夹。请勿编辑这些目录、断开磁盘或关闭服务。</small>`;
      dialog.scrollTop = 0;
    } catch (e) {
      error.textContent = e.message;
    } finally {
      go.disabled = false;
    }
  };
};

function drawLibraries(s) {
  const esc = escapeText;
  $("oldCount").textContent = s.libraries.filter((x) => x.status !== "removed").length + " 个";
  const busy = s.busy ? "disabled" : "";
  const btn = (op, name) => `<button class="link" data-op="${op}" ${busy}>${name}</button>`;
  const html = s.libraries
    .map((r, i) => {
      const buttons = [];
      if (r.status === "waiting") buttons.push(btn("merge", "合并补更新"), btn("skip", "跳过过期节点"));
      if (r.status === "readonly") buttons.push(btn("write", "接管写入"));
      if (r.status === "removed") buttons.push(btn("restore", "重新添加"), btn("forget", "清除索引"));
      else {
        if (!r.primary && r.status === "online") buttons.push(btn("read", "设为只读"));
        buttons.push(btn("rename", "改名"));
        if (!r.primary) buttons.push(btn("remove", "移除"));
      }
      return `<div class="disk" data-index="${i}">
     <span class="dot ${r.status}"></span>
     <div class="diskName"><b>${esc(r.name)}</b><small>${r.primary ? "主库" : r.status === "removed" ? "已移除" : "副库"} · ${r.count} 个视频 · ${bytes(r.size || 0)}</small>
      <small title="${esc(r.id || "未写入标识")}">${esc(r.path)}</small></div>
     <span class="diskStatus ${r.status}">${r.label}</span>
     <div class="diskOps">${buttons.join("")}</div></div>`;
    })
    .join("");
  if ($("oldPaths").dataset.stamp !== html) {
    $("oldPaths").innerHTML = html;
    $("oldPaths").dataset.stamp = html;
  }
  $("diskStats").textContent =
    `待更新 ${s.updates.pending} · 已到期 ${s.overdue} · 暂停 ${s.paused_count} · 重试 ${s.retrying} · 多副本 ${s.duplicates}`;
  $("releaseHolds").hidden = !s.held;
  $("releaseHolds").textContent = "解除重复下载保护（" + s.held + "）";
  $("releaseHolds").disabled = $("recovery").disabled = s.busy;
  $("diskAlert").hidden = !s.libraries.some((r) => r.status === "waiting");
}
async function diskChange(endpoint, data) {
  const original = dialog.open && $("content").firstElementChild;
  const result = await api(endpoint, data);
  if (original && original.isConnected) dialog.close();
  await refresh();
  if (result.added !== undefined) locationResult(result);
}
function askRemoval(records, request) {
  modal(
    "移除缓存库",
    `<div id="removeDisks"><p>硬盘上的归档文件会保留。移除后，重新插入硬盘不会自动启用该库。</p>
   ${records
     .map(
       (r, i) => `<fieldset><legend>${escapeText(r.name)}</legend>
   <small>${escapeText(r.path)}</small><p>${r.count} 个视频 · ${bytes(r.size || 0)} · ${r.pending} 个视频共 ${r.tasks} 项定期任务待执行</p>
   <label><input type="radio" name="mode${i}" value="keep" checked>暂时移除，保留索引和进度（推荐）</label>
   <label><input type="radio" name="mode${i}" value="forget">永久移除，清除此库的本机索引和计划</label>
   <label><input type="checkbox" id="protect${i}" checked>避免再次下载库中已有的视频</label></fieldset>`,
     )
     .join("")}
   <p class="planError" role="alert"></p>
   <div class="diskOps"><button id="cancelRemoval">取消</button><button class="primary" id="doRemoval">确认移除</button></div></div>`,
  );
  $("cancelRemoval").onclick = () => dialog.close();
  $("doRemoval").onclick = async () => {
    const removals = Object.fromEntries(
      records.map((r, i) => [
        r.path,
        {
          mode: document.querySelector('input[name="mode' + i + '"]:checked').value,
          protect: $("protect" + i).checked,
        },
      ]),
    );
    const b = $("doRemoval");
    b.disabled = true;
    try {
      await diskChange("set-path", { ...request, removals });
    } catch (e) {
      b.disabled = false;
      if (b.isConnected) $("removeDisks").querySelector(".planError").textContent = e.message;
    }
  };
}
$("oldPaths").onclick = (event) =>
  action(async () => {
    const b = event.target.closest("[data-op]");
    if (!b) return;
    const r = state.libraries[Number(b.closest(".disk").dataset.index)];
    const op = b.dataset.op,
      path = r.path;
    const old = state.old_paths.map((x) => x.path);
    if (op === "remove")
      return askRemoval([r], { path: state.path, old_paths: old.filter((p) => p !== path) });
    if (op === "restore") return diskChange("set-path", { path: state.path, old_paths: [...old, path] });
    if (
      op === "write" &&
      !confirm("由本机接管「" + r.name + "」的更新？请确保其他电脑已停止操作。接管后将允许写入、迁移和删除。")
    )
      return;
    if (
      op === "forget" &&
      !confirm("清除「" + r.name + "」的本机索引及计划？硬盘文件和防重复下载设置将保留。")
    )
      return;
    const data = { op, path, protect: r.protect !== false };
    if (op === "rename") {
      modal(
        "修改本机库名",
        '<form id="renameForm"><input id="diskName" required maxlength="60" aria-label="库名"><button class="primary">保存</button><p role="alert" class="planError"></p></form>',
      );
      $("diskName").value = r.name;
      $("renameForm").onsubmit = async (e) => {
        e.preventDefault();
        try {
          await diskChange("library", { ...data, name: $("diskName").value });
        } catch (err) {
          e.target.querySelector("p").textContent = err.message;
        }
      };
      return;
    }
    await diskChange("library", data);
  })();
$("releaseHolds").onclick = action(async () => {
  if (confirm("解除所有已移除库的防重复下载保护？手动删除时设置的永久排除不会改变。"))
    await diskChange("release-holds", {});
});
$("recovery").onclick = () => {
  const policy = state.recovery;
  modal(
    "离线恢复策略",
    `<form id="resumeForm">
  <p>按首次缓存时间继续排期。离线期间不扣重试或评论更新次数。</p>
  ${[
    ["merge", "合并补更新（推荐）", "每个过期项目补一次，即使已经错过最后一个节点。"],
    ["skip", "跳过过期节点", "只执行未来的更新。"],
    ["ask", "每次重新挂载时询问", "选择处理方式前暂停写入。"],
  ]
    .map(
      ([k, name, note]) =>
        `<label><input type="radio" name="resume" value="${k}" ${k === policy.resume ? "checked" : ""}><span>${name}<small>${note}</small></span></label>`,
    )
    .join("")}
  <hr>
  ${[
    ["batch", "分批补更新，每批最多 60 项定期任务或 20 项 UP 主任务"],
    ["downloads_first", "优先处理已到期的收藏夹和 UP 主下载"],
    ["fallback", "主副本离线时切换到其他可写副本"],
  ]
    .map(
      ([k, text]) =>
        `<label><input id="opt-${k}" type="checkbox" ${policy[k] ? "checked" : ""}><span>${text}</span></label>`,
    )
    .join("")}
  <small>切换副本后按所选副本的进度更新。原副本重新上线后不会自动切回。</small>
  <p role="alert" class="planError"></p><div class="diskOps"><button class="primary">保存设置</button></div></form>`,
  );
  $("resumeForm").onsubmit = async (e) => {
    e.preventDefault();
    const settings = { resume: new FormData(e.target).get("resume") };
    for (const k of ["batch", "downloads_first", "fallback"]) settings[k] = $("opt-" + k).checked;
    try {
      await diskChange("recovery", settings);
    } catch (err) {
      e.target.querySelector("p").textContent = err.message;
    }
  };
};
$("viewTasks").onclick = action(async () => {
  const items = await api("tasks");
  modal(
    "更新任务",
    `<div id="taskPanel"><div class="taskTools"><input id="taskTerm" type="search" placeholder="视频标题或 BV 号"><select id="taskFilter" aria-label="任务状态">
   <option value="">全部状态</option><option>待执行</option><option>已到期</option><option>重试</option><option>暂停</option><option>已完成</option></select></div>
   <small id="taskCount"></small><div id="taskList"></div><button class="link" id="moreTasks">显示更多</button></div>`,
  );
  let limit = 50;
  const rows = items.map((t) => ({
    ...t,
    status: !t.due
      ? "已完成"
      : t.paused
        ? "暂停"
        : t.retry
          ? "重试"
          : t.due * 1000 <= Date.now()
            ? "已到期"
            : "待执行",
  }));
  function show() {
    const filtered = rows.filter(
      (t) =>
        (!$("taskFilter").value || t.status === $("taskFilter").value) &&
        (t.bvid + t.title).toLowerCase().includes($("taskTerm").value.trim().toLowerCase()),
    );
    $("taskCount").textContent = filtered.length + " 项任务";
    $("taskList").innerHTML = filtered
      .slice(0, limit)
      .map((t) => {
        const source = state.libraries.find((l) => l.path === t.storage_root);
        const type = updateKinds[t.kind] || "UP 主评论 " + t.count + "/" + t.limit;
        const note =
          t.reason || (t.paused ? "由其他设置暂停" : t.due ? nextLabel(Math.max(t.due, t.retry)) : "");
        return `<button class="task" data-bv="${escapeText(t.bvid)}"><span>${escapeText(t.title)}<small>${escapeText(source?.name || "已移除")} · ${type} · ${escapeText(note)}${t.pending ? " · 新方案待同步" : ""}</small></span><b>${t.status}</b></button>`;
      })
      .join("");
    $("moreTasks").hidden = filtered.length <= limit;
  }
  $("taskFilter").onchange = $("taskTerm").oninput = () => {
    limit = 50;
    show();
  };
  $("moreTasks").onclick = () => {
    limit += 50;
    show();
  };
  $("taskList").onclick = (e) =>
    action(async () => {
      const bv = e.target.closest("button")?.dataset.bv;
      if (bv) {
        const row = (await api("videos?bvid=" + encodeURIComponent(bv))).items[0];
        if (row) archiveDetail(row);
      }
    })();
  show();
});

$("manageStorage").onclick = $("editPath").onclick = () => {
  modal(
    "缓存保存位置",
    '<div id="pathEditor"><label for="newPath"><b>主位置</b></label><small>新视频、弹幕、封面和评论都保存在这里。</small>' +
      '<input id="newPath" autocomplete="off" spellcheck="false" placeholder="输入完整路径或选择文件夹">' +
      '<div class="head path-tools"><button id="defaultPath" class="link">恢复默认路径</button>' +
      '<button id="browsePath">' +
      icon("folder") +
      "选择文件夹</button></div>" +
      '<label id="keepRow" hidden><input type="checkbox" id="keepOld" checked>将原主位置保留为旧缓存库</label>' +
      '<div class="head"><b>旧缓存库</b><button id="addPath" class="link">＋ 添加旧路径</button></div>' +
      "<small>选择直接包含 BV 文件夹的目录，可添加多个。新副库默认只读。保存后可在缓存库状态中接管写入。</small>" +
      '<div id="oldInputs"></div><p id="pathError" role="alert" hidden></p>' +
      '<div class="actions rank-actions"><button id="cancelPath">取消</button>' +
      '<button class="primary" id="savePath">保存并识别</button></div></div>',
  );
  const input = $("newPath"),
    root = $("pathEditor"),
    save = $("savePath"),
    reset = $("defaultPath"),
    error = $("pathError"),
    list = $("oldInputs"),
    keep = $("keepOld"),
    keepRow = $("keepRow");
  const original = state.path;
  input.value = original;
  const entries = () => [...list.querySelectorAll("input")];
  let waiting = false;
  function update(clear = true) {
    if (clear) error.hidden = true;
    keepRow.hidden = input.value === original || entries().some((item) => item.value === original);
    for (const el of root.querySelectorAll("input, button")) el.disabled = waiting;
    reset.disabled = waiting || input.value === state.default_path;
    save.disabled = waiting || !input.value.trim() || entries().some((item) => !item.value.trim());
  }
  function showError(err) {
    error.textContent = err.message;
    error.hidden = false;
    error.scrollIntoView({ block: "nearest" });
  }
  async function browse(button, field) {
    const label = button.innerHTML;
    waiting = true;
    update();
    button.textContent = "选择中…";
    try {
      const result = await api("choose-path", { old: field !== input });
      if (result.path) field.value = result.path;
    } catch (err) {
      showError(err);
    } finally {
      button.innerHTML = label;
      waiting = false;
      update(false);
    }
  }
  function addRow(value) {
    const row = document.createElement("div");
    row.className = "oldInput";
    row.innerHTML =
      '<input aria-label="旧缓存库路径" placeholder="旧缓存库完整路径" spellcheck="false" autocomplete="off">' +
      '<button class="browseOld" aria-label="选择旧缓存库" title="选择旧缓存库">' +
      icon("folder") +
      "</button>" +
      '<button class="removeOld link" title="移除旧路径" aria-label="移除旧路径">' +
      icon("x") +
      "</button>";
    const field = row.querySelector("input"),
      picker = row.querySelector(".browseOld");
    field.value = value;
    field.oninput = () => update();
    picker.onclick = () => browse(picker, field);
    row.querySelector(".removeOld").onclick = () => {
      row.remove();
      update();
    };
    list.append(row);
    if (!value) field.focus();
  }
  for (const item of state.old_paths) addRow(item.path);
  $("addPath").onclick = () => {
    addRow("");
    update();
  };
  $("browsePath").onclick = () => browse($("browsePath"), input);
  input.oninput = () => update();
  reset.onclick = () => {
    input.value = state.default_path;
    update();
  };
  $("cancelPath").onclick = () => dialog.close();
  save.onclick = async () => {
    waiting = true;
    update();
    const paths = entries().map((field) => field.value);
    if (!keepRow.hidden && keep.checked) paths.unshift(original);
    save.textContent = "正在识别…";
    try {
      const removed = state.libraries.filter(
        (r) => r.status !== "removed" && ![input.value, ...paths].includes(r.path),
      );
      if (removed.length) return askRemoval(removed, { path: input.value, old_paths: paths });
      const result = await api("set-path", { path: input.value, old_paths: paths });
      if (input.isConnected) dialog.close();
      await refresh();
      locationResult(result);
    } catch (err) {
      if (!input.isConnected) return toast(err.message);
      waiting = false;
      save.textContent = "保存并识别";
      update();
      showError(err);
    }
  };
  update();
};
$("more").onclick = () => (location.hash = "library");
$("prev").onclick = () => {
  page--;
  render();
};
$("next").onclick = () => {
  page++;
  render();
};
$("search").oninput = () => {
  clearTimeout(searchTimer);
  page = 1;
  searchTimer = setTimeout(render, 220);
};
$("refresh").onclick = action(() => render());
const empty = (a, b) => '<div class="empty">' + icon("empty") + "<b>" + a + "</b>" + b + "</div>";
async function render() {
  const id = ++lastQuery;
  if (tab === "catalog") {
    const rows = await api("catalog");
    if (id === lastQuery) {
      for (const v of rows) v.metrics = videoMetrics.measure(videoMetrics.latest(v), videoMetrics.cached(v));
      catalog = rows;
      drawCatalog();
    }
    return;
  }
  if (tab === "logs") {
    const logs = await api("logs");
    if (id !== lastQuery) return;
    $("entries").innerHTML =
      logs
        .map(
          (r) =>
            '<div class="logrow"><small>' +
            date(r.date) +
            '</small><span class="' +
            r.level +
            '">' +
            escapeText(r.text) +
            "</span></div>",
        )
        .join("") || empty("还没有运行日志", "登录和扫描后，操作结果将显示在这里");
    return;
  }
  const home = tab === "home";
  const r = await api(
    "videos?page=" + (home ? 1 : page) + "&q=" + encodeURIComponent(home ? "" : $("search").value),
  );
  if (id !== lastQuery) return;
  $("storage").textContent = r.count + " 条记录　·　视频共占用 " + bytes(state.size);
  $("pager").hidden = home || r.count <= 20;
  $("pager").querySelector("span").textContent = page + " / " + Math.ceil(r.count / 20);
  $("prev").disabled = page <= 1;
  $("next").disabled = page * 20 >= r.count;
  $("records").innerHTML =
    r.items
      .slice(0, home ? 5 : 20)
      .map(
        (v) =>
          '<div class="item">' +
          (!v.unmounted && v.cover_path
            ? '<a class="cover" href="/media/' +
              escapeText(v.bvid + "/" + v.cover_path.split("/").pop()) +
              '" target="_blank" rel="noopener" aria-label="查看封面"><img loading="lazy" alt="" src="/media/' +
              escapeText(v.bvid + "/" + v.cover_path.split("/").pop()) +
              '"></a>'
            : "") +
          '<div class="info"><b>' +
          escapeText(v.title) +
          "</b><small>" +
          escapeText(v.uploader_name) +
          "　·　" +
          escapeText(v.bvid) +
          "　·　" +
          date(v.cached_at) +
          '</small></div><span class="tag">' +
          escapeText(v.quality) +
          " · " +
          escapeText(v.codec) +
          '</span><div class="actions"><button class="link detail">' +
          (v.comments_pending ? "评论待补抓" : v.cover_path === null ? "封面待补抓" : "详情") +
          (v.unmounted
            ? "</button><button disabled>未挂载</button></div></div>"
            : '</button><a class="button" target="_blank" rel="noopener" href="/media/' +
              escapeText(v.bvid + "/index.html") +
              '">离线播放</a></div></div>'),
      )
      .join("") ||
    (state.count
      ? empty("没有匹配的记录", "试试其他关键词")
      : empty(
          "还没有归档视频",
          '完成首次缓存后，视频和离线网页将显示在这里。<a class="demo-link" href="/demo/index.html" target="_blank" rel="noopener">体验弹幕播放</a>',
        ));
  document.querySelectorAll(".detail").forEach((button, i) => {
    button.onclick = () => archiveDetail(r.items[i]);
  });
}

async function maintain(name, bv) {
  if (!bv) {
    const prompt =
      name === "verify"
        ? "逐个读取全库 MP4 并校验 SHA-256。旧视频首次检查将建立基准，大型缓存库可能需要较长时间。继续吗？"
        : "逐个向 B 站查询原视频状态、当前统计并补齐资料。保留缓存时的统计数据。继续吗？";
    if (!confirm(prompt)) return;
  }
  await api(name, bv ? { bvid: bv } : { all: true });
  dialog.close();
  toast(name === "verify" ? "已开始校验视频文件" : "正在更新原视频资料");
  await refresh();
}
for (const name of ["verify", "metadata"]) $(name).onclick = action(() => maintain(name));
$("taskStop").onclick = action(() => api("stop", {}));

function archiveDetail(v) {
  const esc = escapeText;
  const count = (n) => (typeof n === "number" ? n.toLocaleString("zh-CN") : "—");
  const time = (s) => esc(date(typeof s === "string" ? s : ""));
  const latest = videoMetrics.latest(v);
  const firstMetrics = videoMetrics.cached(v);
  const lastMetrics = videoMetrics.measure(latest);
  const stats = JSON.parse(v.statistics_json || "[]").reverse();
  const tags = JSON.parse(v.tags_json || "[]");
  const parts = JSON.parse(v.parts_json || "[]");
  const history = JSON.parse(v.history_json || "[]").reverse();
  const columns = [
    ["播放", v.play_count, latest.view],
    ["弹幕", v.danmaku_count, latest.danmaku],
    ["点赞", v.like_count, latest.like],
    ["投币", v.coin_count, latest.coin],
    ["收藏", v.favorite_count, latest.favorite],
    ["分享", v.share_count, latest.share],
    ["评论总数", v.reply_count, latest.reply],
    ["粉丝", v.uploader_followers, latest.followers],
  ];
  const duration =
    v.duration == null
      ? ""
      : [Math.floor(v.duration / 3600), Math.floor(v.duration / 60) % 60, v.duration % 60]
          .map((n) => String(n).padStart(2, "0"))
          .join(":");
  const avatar =
    !v.unmounted && /^assets\/[a-f0-9]{64}\.(jpg|png|gif|webp|avif)$/.test(v.uploader_avatar)
      ? `<img alt="" src="/media/${encodeURIComponent(v.bvid)}/${v.uploader_avatar}">`
      : "";
  const pill = (label) => `<span>${esc(label)}</span>`;
  const folderNames = v.folders.map((f) => esc(f.name) + (f.active ? "" : "（已移出）"));
  modal(
    "归档详情",
    `<div id="archiveDetail">
    <strong>${esc(v.title)}</strong>
    <div class="identity">${esc(v.bvid)}　·　av${esc(v.aid)}　·　${esc(v.quality)} / ${esc(v.codec)}　${bytes(v.file_bytes)}</div>
    <div class="byline">${avatar}<div><a href="https://space.bilibili.com/${encodeURIComponent(v.uploader_uid)}" target="_blank" rel="noopener noreferrer">${esc(v.uploader_name)}</a>
      <small>UID ${esc(v.uploader_uid)}</small>
      ${v.uploader_sign ? "<div>" + esc(v.uploader_sign) + "</div>" : ""}</div></div>
    <div class="pills">${[duration, v.category, { 1: "自制", 2: "转载" }[v.copyright], ...tags].filter(Boolean).map(pill).join("")}</div>
    <p>原视频　<b>${esc(v.video_status || "未检查")}</b>　<small>${time(v.checked_at)}</small><br>
      上传　${time(v.uploaded_at)}　 发布　${time(v.published_at)}<br>
      归档来源　${esc(v.favorite_folder || "—")}${folderNames.length ? "<br>收藏夹记录　" + folderNames.join("、") : ""}</p>
    <table><thead><tr><th>统计</th><th>缓存时<small>${time(v.cached_at)}</small></th>
      <th>最近采集<small>${time(latest.time)}</small></th></tr></thead>
      <tbody>${columns.map(([key, first, last]) => `<tr><td>${key}</td><td>${count(first)}</td><td>${count(last)}</td></tr>`).join("")}
      ${Object.entries(videoMetrics.ratios).map(([key, label]) =>
        `<tr><td>${label}</td><td>${videoMetrics.format(key, firstMetrics[key])}</td><td>${videoMetrics.format(key, lastMetrics[key])}</td></tr>`
      ).join("")}</tbody>
    </table>
    <small>— 表示当时未采集到数据，或比值的分母为零</small>
    ${v.pause_reason ? `<p class="warn">暂停更新 · ${esc(v.pause_reason)}</p>` : ""}
    ${videoUpdateDetails(v)}
    ${
      v.copies?.length
        ? `<details><summary>归档副本 <small>${v.copies.length} 处</small></summary>
      ${v.copies
        .map((path, i) => {
          const rec = state.libraries.find((r) => r.path === path);
          return `<div class="snapshot">${esc(path)} <small>${rec?.label || "已移除"}</small>
        ${path === v.storage_root && !v.pause_reason ? " · 当前更新副本" : rec?.status === "online" ? `<button class="link" data-copy="${i}">设为更新副本</button>` : ""}</div>`;
        })
        .join("")}
    </details>`
        : ""
    }
    <details><summary>视频统计历史 <small>${stats.length} 次采集</small></summary>
      ${
        stats
          .map(
            (
              r,
            ) => `<div class="snapshot"><b>${time(r.time)}</b><br>播放 ${count(r.view)} · 投币 ${count(r.coin)} · 弹幕 ${count(r.danmaku)} · 点赞 ${count(r.like)}
        <br><small>收藏 ${count(r.favorite)} · 分享 ${count(r.share)} · 评论 ${count(r.reply)} · 粉丝 ${count(r.followers)}</small></div>`,
          )
          .join("") || "暂无记录"
      }
    </details>
    <details><summary>视频简介</summary><p class="desc">${esc(v.description || "暂无简介")}</p></details>
    <details><summary>评论更新历史 <small>已保存 ${count(v.comment_count)} 条</small></summary>
      <p>${esc(v.comment_status)}</p>
      ${
        history
          .map(
            (h) => `<div class="snapshot"><b>${esc(h.kind)}</b>　${time(h.time)}<br>
        已存 ${count(h.count)} 条${h.retained != null ? " · 本次获取 " + count(h.fetched) + " 条 · 历史留存 " + count(h.retained) + " 条" : ""}<br>楼中楼 ${count(h.replies)} 条 · 获赞 ${count(h.likes)} · 平台总数 ${count(h.total)}
        <br><small>${esc(h.status)}</small></div>`,
          )
          .join("") || "暂无更新记录"
      }
    </details>
    <details><summary>文件与磁盘 <small>${esc(v.verification || "未校验")}</small></summary>
      <p>缓存目录　${esc(v.storage_root + "/" + (v.html_path || v.bvid).split("/")[0])}<br>
      卷名　${esc(v.volume_name || "—")}<br>卷 UUID　${esc(v.volume_uuid || "—")}<br>检查时间　${time(v.verified_at)}</p>
      ${parts.map((p) => `<div class="snapshot">${esc(p.file)} · ${bytes(p.size)}<code>SHA-256　${esc(p.sha256 || "未建立基准")}</code></div>`).join("")}
      <small>首次校验为旧文件建立基准，后续校验会与该基准比对。</small>
    </details>
    <div class="detailActions">
      <button id="oneMetadata">更新资料</button><button id="oneVerify">校验视频</button>
      <button id="refreshComments">${icon("reload")}更新评论和图片</button>
    </div>
    <small>更新资料保留原始统计。更新评论会保留此前已缓存、本次未获取的评论和楼中楼。</small>
  </div>`,
  );
  dialog.scrollTop = 0;
  for (const b of dialog.querySelectorAll(".detailActions button"))
    b.disabled = state.busy || !!v.pause_reason;
  for (const b of dialog.querySelectorAll("[data-copy]"))
    b.onclick = action(async () => {
      if (!confirm("使用该副本的归档资料和更新进度？当前副本的文件会保留。")) return;
      await diskChange("select-copy", { bvid: v.bvid, path: v.copies[Number(b.dataset.copy)] });
    });
  $("oneMetadata").onclick = action(() => maintain("metadata", v.bvid));
  $("oneVerify").onclick = action(() => maintain("verify", v.bvid));
  $("refreshComments").onclick = action(async () => {
    if (!state.user) return login();
    dialog.close();
    await api("refresh-comments", { bvid: v.bvid });
    toast("正在更新评论，可在运行日志中查看结果");
    await refresh();
  });
}
function route() {
  if (selecting) setSelecting(false);
  tab = ["logs", "library", "catalog"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "home";
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.hash === "#" + tab));
  $("home").hidden = tab !== "home";
  $("library").hidden = tab === "logs" || tab === "catalog";
  $("catalog").hidden = tab !== "catalog";
  $("logs").hidden = tab !== "logs";
  $("more").hidden = tab !== "home";
  $("maintenance").hidden = $("tools").hidden = tab !== "library";
  $("recordTitle").textContent = tab === "home" ? "最近归档" : "缓存记录";
  window.scrollTo(0, 0);
  if (state) render();
}
window.addEventListener("hashchange", route);
route();
async function heartbeat() {
  try {
    await refresh();
  } catch (err) {
    $("online").className = "live off";
    $("online").textContent = "服务连接中断";
    runtimeDisconnected();
  }
  setTimeout(heartbeat, state?.busy ? 750 : 4000);
}
heartbeat();
