"use strict";

const content = document.querySelector("#content");
const nav = document.querySelector("#nav");
const dialog = document.querySelector("#editor");
let user = null;
let currentPage = "events";
let events = [];
let busy = false;
let messageTimer;
const labels = {
  participant: "参与者",
  organizer: "组织者",
  checker: "检票人员",
  admin: "平台管理员",
  draft: "草稿",
  pending: "待审核",
  rejected: "审核驳回",
  published: "已发布",
  cancelled: "已取消",
  ended: "已结束",
  registered: "已报名",
  waiting: "候补中",
  checked: "已签到",
  absent: "缺席",
  event_cancelled: "活动取消",
  expired: "候补失效",
  delivered: "已投递",
  failed: "发送失败",
};
const escapeHtml = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (char) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      })[char],
  );
const tag = (status) =>
  `<span class="tag ${escapeHtml(status)}">${labels[status] || escapeHtml(status)}</span>`;
const date = (timestamp) =>
  new Date(timestamp * 1000).toLocaleString("zh-CN", { hour12: false });
const empty = (text) => `<div class="empty">${escapeHtml(text)}</div>`;
const button = (text, action, id = "", style = "secondary") =>
  `<button type="button" class="${style}" data-action="${action}" data-id="${id}">${text}</button>`;

function message(text, error = false) {
  const box = document.querySelector("#message");
  box.textContent = text;
  box.className = error ? "error" : "";
  box.hidden = false;
  clearTimeout(messageTimer);
  messageTimer = setTimeout(() => {
    box.hidden = true;
  }, 8000);
}

async function api(action, data = {}) {
  let response;
  try {
    response = await fetch("/api", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-Ticketing-Client": "local-ui",
      },
      body: JSON.stringify({ action, data }),
    });
  } catch {
    throw new Error("连接中断，请确认本机服务仍在运行。报名可重试同一次请求。");
  }
  const result = await response.json();
  if (!result.ok) {
    if (response.status === 401 && user) {
      user = null;
      renderIdentity();
      renderLogin();
    }
    const error = new Error(result.error);
    error.status = response.status;
    throw error;
  }
  return result;
}

function renderIdentity() {
  document.querySelector("#identity").innerHTML = user
    ? `<span>${escapeHtml(user.account)} · ${labels[user.role]}</span>${button("退出登录", "logout", "", "ghost")}`
    : "欢迎来到集会";
  const pages = !user
    ? []
    : user.role === "participant"
      ? [
          ["events", "发现活动"],
          ["registrations", "我的报名与凭证"],
          ["notifications", "通知中心"],
        ]
      : user.role === "organizer"
        ? [
            ["events", "我的活动"],
            ["roster", "名单与统计"],
          ]
        : user.role === "admin"
          ? [
              ["events", "活动审核"],
              ["summary", "平台汇总"],
              ["logs", "操作日志"],
            ]
          : [
              ["checkin", "凭证核验"],
              ["events", "活动与授权"],
            ];
  nav.innerHTML = pages
    .map(
      ([page, title]) =>
        `<button data-page="${page}" class="${page === currentPage ? "active" : ""}">${title}</button>`,
    )
    .join("");
}

function pageHead(title, description, action = "") {
  return `<div class="page-head"><div><div class="eyebrow">CAMPUS TOGETHER</div><h1>${title}</h1><p class="muted">${description}</p></div>${action}</div>`;
}

function renderLogin() {
  content.innerHTML = `<div class="login-wrap"><div class="intro"><div class="eyebrow">每一场活动，都值得期待</div>
    <h1>把相聚的事，<br>安排得刚刚好。</h1><p>发现活动、预约席位、按序候补。<br>从报名到入场，在这里完成。</p><div class="number">01 / 04</div></div>
    <div class="panel login-panel"><h2>登录集会</h2><p class="muted">使用你的账号，进入对应工作台。</p>
      <form id="login-form"><label>账号<input name="account" autocomplete="username" required maxlength="64" placeholder="请输入账号"></label>
      <label>密码<input name="password" type="password" autocomplete="current-password" required maxlength="128" placeholder="请输入密码"></label>
      <div class="actions"><button type="submit">登录工作台 →</button>${button("注册参与者账号", "signup", "", "ghost")}</div></form>
      <div class="demo-note">本机演示账号：alice / organizer / checker / admin<br>另有 bob、carol、other_org、other_checker 可测试候补与越权。<br>统一密码：<code>Lab3-demo-2026</code><br>需先以 <code>python run.py --demo</code> 初始化。</div>
    </div></div>`;
}

async function renderPage(page = currentPage) {
  currentPage = page;
  renderIdentity();
  if (!user) {
    renderLogin();
    return;
  }
  content.innerHTML = empty("正在读取…");
  if (page === "events") await renderEvents();
  if (page === "registrations") await renderRegistrations();
  if (page === "roster") await renderRoster();
  if (page === "checkin") await renderCheckin();
  if (page === "notifications") await renderNotifications();
  if (page === "summary") await renderSummary();
  if (page === "logs") await renderLogs();
}

function queryForm() {
  return `<form id="search-form" class="filters"><label>关键词<input name="keyword" placeholder="活动名称"></label>
    <label>城市<input name="city" placeholder="例如：南京"></label><label>类别<input name="category" placeholder="例如：文化交流"></label>
    <label>开始时间不早于<input name="from" type="datetime-local"></label><label>开始时间不晚于<input name="to" type="datetime-local"></label><button>查询</button></form>`;
}

async function renderEvents(filters = {}) {
  events = (await api("events", filters)).events;
  const isOrg = user.role === "organizer";
  content.innerHTML =
    pageHead(
      isOrg
        ? "我的活动"
        : user.role === "admin"
          ? "活动审核"
          : "发现下一场相聚",
      isOrg
        ? "从草稿到现场，管理每一个环节。已发布内容修改后须重新审核。"
        : "名额由服务端实时核对；满额后可选择候补。",
      isOrg ? button("＋ 创建活动", "new-event", "", "") : "",
    ) +
    queryForm() +
    `<p class="muted">共显示 ${events.length} 个活动 · 每次最多100条，支持组合筛选</p><div class="cards">` +
    (events.map(eventCard).join("") || empty("没有符合条件的活动")) +
    "</div>";
  for (const [key, value] of Object.entries(filters)) {
    const field = document.querySelector(`#search-form [name="${key}"]`);
    if (field)
      field.value = ["from", "to"].includes(key) ? localDate(value) : value;
  }
}

function eventCard(event) {
  const isOrg = user.role === "organizer";
  const editable = isOrg && !["cancelled", "ended"].includes(event.status);
  let actions = "";
  if (editable) {
    actions +=
      button("编辑活动", "edit-event", event.id) +
      button("添加场次", "new-session", event.id);
    if (["draft", "rejected"].includes(event.status))
      actions += button("提交审核", "submit", event.id, "");
  }
  if (user.role === "admin" && event.status === "pending") {
    actions +=
      button("审核通过", "approve", event.id, "") +
      button("驳回", "reject", event.id);
  }
  if (
    (isOrg || user.role === "admin") &&
    !["cancelled", "ended"].includes(event.status)
  ) {
    actions += button("取消活动", "cancel-event", event.id, "danger");
  }
  return `<article class="card"><div class="card-title"><span class="eyebrow">${escapeHtml(event.city)} / ${escapeHtml(event.category)}</span>${tag(event.status)}</div>
    <h2>${escapeHtml(event.title)}</h2><p class="muted">${escapeHtml(event.description)}</p>
    ${event.sessions
      .map(
        (
          session,
        ) => `<div class="ticket"><div class="ticket-top"><strong>${escapeHtml(session.name)} <small>#${session.id}</small></strong>
    ${editable ? button("编辑时间", "edit-session", session.id, "ghost") : ""}</div><p><small>活动：${date(session.starts)} — ${date(session.ends)}</small></p>
    <p><small>报名：${date(session.opens)} — ${date(session.closes)}（不含截止时刻）</small></p>
    ${session.tickets.map((ticket) => `<div class="ticket-top ticket"><div><strong>${escapeHtml(ticket.name)}</strong><p class="capacity"><b>${ticket.capacity - ticket.occupied}</b> / ${ticket.capacity} 席可用 · 免费</p></div><div class="actions">${user.role === "participant" ? button(ticket.occupied < ticket.capacity ? "立即报名" : "登记候补", "register", ticket.id, "") : ""}${editable ? button("调整票种", "edit-ticket", ticket.id, "ghost") : ""}</div></div>`).join("")}
    ${editable ? `<div class="actions">${button("添加票种", "new-ticket", session.id, "ghost")}${button("检票授权", "grant", session.id, "ghost")}</div>` : ""}</div>`,
      )
      .join("")}
    <div class="actions">${actions}</div></article>`;
}

async function renderRegistrations() {
  const result = await api("registrations");
  content.innerHTML =
    pageHead(
      "我的报名与凭证",
      "检票时出示凭证码。取消报名后名额将在截止前按候补顺序释放。",
    ) +
    `<div class="cards">${
      result.registrations
        .map(
          (
            row,
          ) => `<article class="card"><div class="card-title"><h2>${escapeHtml(row.title)}</h2>${tag(row.status)}</div>
      <p>${escapeHtml(row.session_name)} · ${escapeHtml(row.ticket_name)}<br><small>${date(row.starts)} — ${date(row.ends)}</small></p>
      <small>报名 #${row.id} · 凭证码（仅已报名状态可首次检票）</small><div class="credential">${escapeHtml(row.credential)}</div>
      <div class="actions">${row.status === "registered" ? button("取消报名", "cancel-registration", row.id, "danger") : ""}</div></article>`,
        )
        .join("") || empty("还没有报名，去发现活动吧")
    }</div>`;
}

function table(headers, data) {
  return `<div class="table-wrap"><table><thead><tr>${headers.map((x) => `<th>${escapeHtml(x)}</th>`).join("")}</tr></thead><tbody>${data.map((row) => `<tr>${row.map((value) => `<td>${value}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}

async function renderRoster() {
  events = (await api("events")).events;
  content.innerHTML =
    pageHead(
      "名单与统计",
      "仅显示自己活动的数据，按场次、票种与状态筛选后可导出完整 CSV。",
    ) +
    `<form id="roster-form" class="filters"><label>活动<select name="event_id" aria-label="活动" required><option value="">请选择</option>${events.map((event) => `<option value="${event.id}">${escapeHtml(event.title)}</option>`).join("")}</select></label>
    <label>场次<select name="session_id" aria-label="场次"><option value="">全部场次</option></select></label>
    <label>票种<select name="ticket_id" aria-label="票种"><option value="">全部票种</option></select></label>
    <label>状态<select name="status" aria-label="状态"><option value="">全部状态</option>${["registered", "waiting", "cancelled", "checked", "absent", "event_cancelled", "expired"].map((status) => `<option value="${status}">${labels[status]}</option>`).join("")}</select></label><button>查看</button>${button("导出 CSV", "export")}</form><div id="roster-result">${empty("选择活动后查看名单与实时统计")}</div>`;
}

function rosterSelection() {
  const data = Object.fromEntries(
    new FormData(document.querySelector("#roster-form")),
  );
  for (const key of ["event_id", "session_id", "ticket_id"]) {
    if (data[key]) data[key] = Number(data[key]);
    else delete data[key];
  }
  if (!data.event_id) throw new Error("请先选择活动");
  return data;
}

async function loadRoster() {
  const data = rosterSelection();
  const result = await api("roster", data);
  const stats = await api("statistics", { event_id: data.event_id });
  document.querySelector("#roster-result").innerHTML =
    `<div class="panel"><h2>场次与票种统计</h2>` +
    table(
      [
        "场次 / 票种",
        "容量",
        "已报名",
        "已签到",
        "候补中",
        "剩余",
        "结束后签到率",
      ],
      stats.tickets.map((ticket) => [
        escapeHtml(`${ticket.session_name} / ${ticket.name}`),
        ticket.capacity,
        ticket.counts.registered || 0,
        ticket.counts.checked || 0,
        ticket.counts.waiting || 0,
        ticket.remaining,
        ticket.attendance === null
          ? "暂无数据"
          : `${(ticket.attendance * 100).toFixed(1)}%`,
      ]),
    ) +
    `</div><div class="panel"><h2>报名名单 · ${result.registrations.length} 条</h2>` +
    table(
      ["编号", "账号", "场次", "票种", "状态", "报名时间"],
      result.registrations.map((row) => [
        row.id,
        escapeHtml(row.account),
        escapeHtml(row.session_name),
        escapeHtml(row.ticket_name),
        tag(row.status),
        date(row.created),
      ]),
    ) +
    "</div>";
}

async function renderCheckin() {
  const me = await api("me");
  content.innerHTML =
    pageHead("凭证核验", "核验仅对授权场次生效，同一凭证重复核验不重复计数。") +
    `<div class="panel checkin"><h2>输入报名凭证码</h2><p class="muted">检票时间为场次开始至结束，不含结束时刻。</p><form id="checkin-form"><label>凭证码<input name="credential" required maxlength="100" placeholder="粘贴参与者的凭证码" autocomplete="off"></label><br><button>核验签到 →</button></form><div id="check-result"></div>
    <div class="subsection"><small>当前授权场次编号：${me.grants.map((grant) => `#${grant.session_id}`).join("、") || "暂无授权，请联系活动组织者"}</small></div></div>`;
}

async function renderNotifications() {
  const result = await api("notifications");
  content.innerHTML =
    pageHead(
      "通知中心",
      "站内通知与报名分开处理。模拟投递失败后，可以补发，报名保持有效。",
    ) +
    `<div class="cards">${result.notifications.map((notice) => `<article class="card"><div class="card-title"><strong>报名 #${notice.registration_id}</strong>${tag(notice.status)}</div><p>${escapeHtml(notice.message)}</p><small>投递尝试 ${notice.attempts} 次 ${escapeHtml(notice.error)}</small><div class="actions">${notice.status !== "delivered" ? button(notice.status === "failed" ? "补发站内信" : "投递站内信", "deliver", notice.id, "") + button("模拟发送失败", "fail-delivery", notice.id, "ghost") : ""}</div></article>`).join("") || empty("暂无通知")}</div>`;
}

async function renderSummary() {
  const result = await api("summary");
  content.innerHTML =
    pageHead("平台汇总", "汇总来自当前数据库，报名总数含所有历史状态。") +
    `<div class="stats">${[
      ["活动总数", result.events],
      ["报名记录", result.registrations],
      ["成功检票", result.checkins],
    ]
      .map(
        ([label, count]) =>
          `<div class="stat"><span>${label}</span><strong>${count}</strong></div>`,
      )
      .join(
        "",
      )}</div><div class="panel"><h2>管理提示</h2><p>审核活动前可在活动审核页查看场次、票种和时间。关键业务操作及拒绝结果可在操作日志中检索。</p></div>`;
}

async function renderLogs(filters = {}) {
  const result = await api("logs", filters);
  content.innerHTML =
    pageHead(
      "操作日志",
      "按操作人、操作名称或对象编号查询；显示最近200条匹配结果。",
    ) +
    `<form id="logs-form" class="filters"><label>操作人编号<input name="actor_id" type="number" min="1"></label><label>操作名称<input name="operation" placeholder="例如 register / export"></label><label>对象编号<input name="object_ref"></label><button>查询日志</button></form>` +
    table(
      ["编号", "操作人", "操作", "对象", "结果", "时间"],
      result.logs.map((row) => [
        row.id,
        row.actor_id ?? "系统",
        escapeHtml(row.operation),
        escapeHtml(row.object_ref),
        escapeHtml(row.result),
        date(row.created),
      ]),
    );
  for (const [key, value] of Object.entries(filters))
    document.querySelector(`#logs-form [name="${key}"]`).value = value;
}

function localDate(timestamp) {
  const value = new Date(timestamp * 1000);
  return new Date(value.getTime() - value.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 16);
}

function inputField(name, label, value = "", type = "text", wide = false) {
  return `<label class="${wide ? "wide" : ""}">${label}<input name="${name}" type="${type}" value="${escapeHtml(value)}" required ${type === "number" ? 'min="1" step="1"' : ""}></label>`;
}

function openEditor(title, fields, submit) {
  document.querySelector("#dialog-title").textContent = title;
  const form = document.querySelector("#edit-form");
  form.innerHTML = `<div class="form-grid">${fields}</div><br><button>保存</button>`;
  form.onsubmit = (event) => {
    event.preventDefault();
    guarded(async () => {
      await submit(Object.fromEntries(new FormData(form)));
      dialog.close();
      message("保存成功");
      await renderPage();
    });
  };
  dialog.showModal();
}

function findSession(id) {
  return events
    .flatMap((event) => event.sessions)
    .find((session) => session.id === Number(id));
}

function findTicket(id) {
  return events
    .flatMap((event) => event.sessions.flatMap((session) => session.tickets))
    .find((ticket) => ticket.id === Number(id));
}

async function act(action, id) {
  id = Number(id);
  if (action === "logout") {
    await api("logout");
    user = null;
    await renderPage();
  }
  if (action === "signup") {
    openEditor(
      "注册参与者账号",
      inputField("account", "账号") +
        inputField("password", "密码（至少8位）", "", "password"),
      async (data) => {
        await api("signup", data);
        message("注册成功，请登录");
      },
    );
  }
  if (["new-event", "edit-event"].includes(action)) {
    const event = events.find((item) => item.id === id) || {};
    openEditor(
      action === "new-event" ? "创建活动草稿" : "编辑活动 · 发布后须复审",
      inputField("title", "活动名称", event.title) +
        inputField("city", "城市", event.city) +
        inputField("category", "类别", event.category) +
        `<label class="wide">活动介绍<textarea name="description" required maxlength="2000">${escapeHtml(event.description)}</textarea></label>`,
      (data) => api("save_event", { ...data, ...(id ? { id } : {}) }),
    );
  }
  if (["new-session", "edit-session"].includes(action)) {
    const now = Math.floor(Date.now() / 1000);
    const session =
      action === "edit-session"
        ? findSession(id)
        : {
            event_id: id,
            opens: now,
            closes: now + 86400,
            starts: now + 90000,
            ends: now + 97200,
          };
    openEditor(
      "场次与报名时间",
      inputField("name", "场次名称", session.name) +
        [
          ["opens", "报名开放"],
          ["closes", "报名截止"],
          ["starts", "场次开始"],
          ["ends", "场次结束"],
        ]
          .map(([key, label]) =>
            inputField(key, label, localDate(session[key]), "datetime-local"),
          )
          .join(""),
      async (data) => {
        for (const key of ["opens", "closes", "starts", "ends"])
          data[key] = Math.floor(new Date(data[key]).getTime() / 1000);
        await api("save_session", {
          ...data,
          event_id: session.event_id,
          ...(action === "edit-session" ? { id } : {}),
        });
      },
    );
  }
  if (["new-ticket", "edit-ticket"].includes(action)) {
    const ticket =
      action === "edit-ticket"
        ? findTicket(id)
        : { session_id: id, capacity: 30 };
    openEditor(
      "票种与容量 · 免费票",
      inputField("name", "票种名称", ticket.name) +
        inputField("capacity", "容量", ticket.capacity, "number"),
      (data) =>
        api("save_ticket", {
          ...data,
          capacity: Number(data.capacity),
          session_id: ticket.session_id,
          ...(action === "edit-ticket" ? { id } : {}),
        }),
    );
  }
  if (action === "grant") {
    openEditor(
      "场次检票授权",
      inputField("account", "检票人员账号", "checker") +
        `<label>操作<select name="revoke"><option value="no">授予权限</option><option value="yes">撤销权限</option></select></label>`,
      (data) =>
        api("grant", {
          session_id: id,
          account: data.account,
          revoke: data.revoke === "yes",
        }),
    );
  }
  if (action === "register") {
    const ticket = findTicket(id);
    const full = ticket.occupied >= ticket.capacity;
    if (!confirm(full ? "当前名额已满，是否登记候补？" : "确认报名此场次？"))
      return;
    // Keep the key after network/technical failure so a retry resolves a lost response.
    const storageKey = `registration:${user.id}:${id}`;
    const request = JSON.parse(
      sessionStorage.getItem(storageKey) || "null",
    ) || { ticket_id: id, waitlist: full, request_key: crypto.randomUUID() };
    sessionStorage.setItem(storageKey, JSON.stringify(request));
    let result;
    try {
      result = await api("register", request);
    } catch (error) {
      if (error.status && error.status < 500)
        sessionStorage.removeItem(storageKey);
      throw error;
    }
    sessionStorage.removeItem(storageKey);
    message(labels[result.registration.status] + "，可在“我的报名与凭证”查看");
    await renderPage();
  }
  if (
    [
      "submit",
      "approve",
      "reject",
      "cancel-event",
      "cancel-registration",
    ].includes(action)
  ) {
    if (
      !confirm(
        `确认${{ submit: "提交审核", approve: "审核通过", reject: "驳回活动", "cancel-event": "取消活动并停止报名、候补和检票", "cancel-registration": "取消这条报名" }[action]}？`,
      )
    )
      return;
    if (["approve", "reject"].includes(action)) {
      const reason = prompt(
        "请填写审核意见",
        action === "approve" ? "审核通过" : "请补充活动信息",
      );
      if (!reason) return;
      await api("review", {
        id,
        decision: action === "approve" ? "approve" : "reject",
        reason,
      });
    } else
      await api(
        {
          "cancel-event": "cancel_event",
          "cancel-registration": "cancel_registration",
          submit: "submit",
        }[action],
        { id },
      );
    message("操作成功");
    await renderPage();
  }
  if (["deliver", "fail-delivery"].includes(action)) {
    const result = await api("deliver", {
      id,
      simulate_failure: action === "fail-delivery",
    });
    message(
      result.delivery_status === "failed"
        ? "已记录模拟失败，报名保持有效，可继续补发"
        : "站内信投递成功",
    );
    await renderPage();
  }
  if (action === "export") {
    const result = await api("export", rosterSelection());
    const url = URL.createObjectURL(
      new Blob([result.csv], { type: "text/csv;charset=utf-8" }),
    );
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "报名名单.csv";
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    message(`已完整生成 ${result.count} 条记录的 CSV`);
  }
}

async function guarded(work) {
  if (busy) return;
  busy = true;
  document.querySelectorAll("button").forEach((element) => {
    element.disabled = true;
  });
  try {
    await work();
  } catch (error) {
    message(error.message, true);
  } finally {
    busy = false;
    document.querySelectorAll("button").forEach((element) => {
      element.disabled = false;
    });
  }
}

document.addEventListener("click", (event) => {
  const element = event.target.closest("button");
  if (!element) return;
  if (element.dataset.page) guarded(() => renderPage(element.dataset.page));
  if (element.dataset.action)
    guarded(() => act(element.dataset.action, element.dataset.id, element));
});
document.querySelector("#close-dialog").onclick = () => dialog.close();
document.addEventListener("submit", (event) => {
  const form = event.target;
  if (form.id === "edit-form") return;
  event.preventDefault();
  const data = Object.fromEntries(new FormData(form));
  guarded(async () => {
    if (form.id === "login-form") {
      user = (await api("login", data)).user;
      document.querySelector("#message").hidden = true;
      currentPage = user.role === "checker" ? "checkin" : "events";
      await renderPage();
    }
    if (form.id === "search-form") {
      for (const key of ["from", "to"])
        if (data[key])
          data[key] = Math.floor(new Date(data[key]).getTime() / 1000);
        else delete data[key];
      await renderEvents(data);
    }
    if (form.id === "roster-form") await loadRoster();
    if (form.id === "checkin-form") {
      const result = await api("checkin", data);
      document.querySelector("#check-result").innerHTML =
        `<div class="check-result">${escapeHtml(result.message)}<br><small>${result.counted ? "本次记入签到数" : "未重复计数"}</small></div>`;
    }
    if (form.id === "logs-form") await renderLogs(data);
  });
});
document.addEventListener("change", (event) => {
  const form = event.target.closest("#roster-form");
  if (!form) return;
  const fields = form.elements;
  const selectedEvent = events.find(
    (item) => item.id === Number(fields.event_id.value),
  );
  if (event.target.name === "event_id") {
    fields.session_id.innerHTML =
      '<option value="">全部场次</option>' +
      (selectedEvent?.sessions || [])
        .map(
          (session) =>
            `<option value="${session.id}">${escapeHtml(session.name)}</option>`,
        )
        .join("");
  }
  if (["event_id", "session_id"].includes(event.target.name)) {
    const sessions = (selectedEvent?.sessions || []).filter(
      (session) =>
        !fields.session_id.value ||
        session.id === Number(fields.session_id.value),
    );
    fields.ticket_id.innerHTML =
      '<option value="">全部票种</option>' +
      sessions
        .flatMap((session) =>
          session.tickets.map(
            (ticket) =>
              `<option value="${ticket.id}">${escapeHtml(session.name)} / ${escapeHtml(ticket.name)}</option>`,
          ),
        )
        .join("");
  }
});

guarded(async () => {
  try {
    user = (await api("me")).user;
    currentPage = user.role === "checker" ? "checkin" : "events";
  } catch {
    user = null;
  }
  await renderPage();
});
