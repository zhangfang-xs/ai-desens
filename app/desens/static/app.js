"use strict";
// AI 脫敏助手 小窗口。所有文字都用 textContent 放進頁面，不拼 HTML。

const CAT = { person: "人名", company: "公司/機構", mobile: "手機", phone: "座機", idcard: "身份證",
  account: "銀行卡/賬號", uscc: "統一社會信用代碼", email: "郵箱", address: "詳細地址", date: "日期",
  passport: "護照", permit: "港澳台通行證", plate: "車牌", im: "微信/QQ" };
const NAME_CATS = ["person", "company", "address", "mobile", "phone", "idcard", "account", "uscc", "email",
  "passport", "permit", "plate", "im"];
const main = document.getElementById("main");
let STATUS = null;

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "value") el.value = v;
    else if (k === "checked") el.checked = !!v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}
function toast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg; t.classList.add("show");
  clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), 2200);
}
async function api(method, path, body) {
  const r = await fetch("/api/" + path, { method, credentials: "same-origin",
    headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
  const data = await r.json().catch(() => null);
  if (r.status === 423) { location.hash = "#/unlock"; throw new Error("locked"); }
  if (!r.ok) { const msg = (data && data.error) || ("出錯了（" + r.status + "）"); toast(msg); throw new Error(msg); }
  return data;
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast("已複製"); }
  catch { toast("複製失敗，請手動選中複製"); }
}
// 「選擇…」：由本機服務彈出 Windows 的選文件窗口，選好的路徑填進輸入框（手打路徑照樣可以）
function pickBtn(input, purpose) {
  return h("button", { type: "button", onclick: async e => {
    e.target.disabled = true;
    try { const r = await api("POST", "pick", { purpose }); if (r.path) input.value = r.path; }
    finally { e.target.disabled = false; } } }, "選擇…");
}
function panel(title, ...kids) { return h("section", { class: "panel" }, title ? h("h2", {}, title) : null, ...kids); }
function banner(kind, ...kids) { return h("div", { class: "banner " + kind }, ...kids); }
function render(...nodes) { main.replaceChildren(...nodes.filter(n => n != null && n !== false)); }

// ---------- 路由 ----------
const routes = { home: pageHome, report: pageReport, lookup: pageLookup, text: pageText, lists: pageLists,
  settings: pageSettings, backup: pageBackup, unlock: pageUnlock };
async function route() {
  const [name, arg] = (location.hash.replace(/^#\//, "") || "home").split("/");
  document.querySelectorAll("#nav a").forEach(a => a.classList.toggle("on", a.dataset.r === name));
  try { STATUS = await api("GET", "status"); } catch { return; }
  if (STATUS.locked && name !== "unlock") { location.hash = "#/unlock"; return; }
  try { await (routes[name] || pageHome)(decodeURIComponent(arg || "")); }
  catch (e) { if (e.message !== "locked") render(banner("bad", "頁面出錯：" + e.message)); }
}
window.addEventListener("hashchange", route);

// ---------- 首頁 ----------
function tipsPanel() {
  return banner("info",
    h("strong", {}, "用之前請記住兩件事"),
    h("ul", {},
      h("li", {}, "對話框裡打的字不會被脫敏。要提到某個人或某家公司，先在「查代號」裡查到代號再用；或者把要求寫進一個說明文件，和數據一起脫敏。"),
      h("li", {}, "讓智能體只在脫敏工作區裡幹活。不要在放著原文件的文件夾裡打開智能體，否則它自己就能讀到原文件。")),
    h("div", { class: "row" }, h("button", { class: "primary", onclick: async () => {
      await api("PATCH", "settings", { tips_seen: true }); route(); } }, "知道了")));
}
async function pageHome() {
  const reports = await api("GET", "reports");
  const rows = reports.map(r => h("tr", {},
    h("td", {}, h("a", { href: "#/report/" + encodeURIComponent(r.batch_id) }, r.batch_id)),
    h("td", {}, r.action === "mask" ? "脫敏" : "還原"),
    h("td", {}, r.created.replace("T", " ")),
    h("td", {}, r.file_count + " 個文件",
      r.error_count ? h("span", { class: "bad" }, "，" + r.error_count + " 個出錯") : null,
      r.leak_count ? h("span", { class: "bad" }, "，" + r.leak_count + " 個有殘留") : null)));
  render(
    h("h1", {}, "AI 脫敏助手"),
    STATUS.tips_seen ? null : tipsPanel(),
    STATUS.backup_due ? banner("warn",
      STATUS.backup_due.added > 200 && STATUS.backup_due.days <= 30
        ? "上次備份以來新加了 " + STATUS.backup_due.added + " 個代號，建議現在備份一次。"
        : (STATUS.backup_at ? "已經 " + STATUS.backup_due.days + " 天沒備份了" : "已經 " + STATUS.backup_due.days + " 天沒有記錄到備份") +
          "，這期間新加了 " + STATUS.backup_due.added + " 個代號。對照表只存在這台電腦上，電腦壞了以前的結果就還原不回來。",
      " ", h("a", { href: "#/backup" }, "去備份"), " ",
      h("button", { class: "link", onclick: async () => { await api("POST", "backup/snooze", {}); route(); } }, "知道了")) : null,
    STATUS.mirror_error ? banner("bad", STATUS.mirror_error + "。請檢查 U 盤是否插著，或到「設置」裡換一個位置。") : null,
    STATUS.synced ? banner("warn", "工作區在「" + STATUS.synced + "」同步文件夾裡，還原出來的真數據會被傳到網盤。建議到「設置」裡換一個位置。") : null,
    panel("怎麼用",
      h("ol", {},
        h("li", {}, "在文件上右鍵 →「顯示更多選項」→「脫敏給 AI」，或者把文件拖到桌面上的「脫敏給 AI」圖標上。"),
        h("li", {}, "看一眼「這次換了什麼」，把副本拖給智能體。"),
        h("li", {}, "AI 改好的文件右鍵「還原（AI 脫敏助手）」，或拖到桌面「還原」圖標上；對話框裡的文字到「文字脫敏 / 還原」頁粘貼還原。"),
        h("li", {}, "只是一段文字：複製後按 " + (STATUS.hotkey_mask || "（沒設快捷鍵）") + "，剪貼板裡的文字就換好了，直接粘貼給 AI；" +
          "AI 的回覆複製後按 " + (STATUS.hotkey_restore || "（沒設快捷鍵）") + " 換回真名。快捷鍵可以在「設置」裡改。")),
      h("div", { class: "row" },
        h("span", { class: "muted" }, "工作區："), h("span", { class: "path" }, STATUS.workspace),
        h("button", { onclick: () => api("POST", "open", { what: "workspace" }) }, "打開工作區")),
      h("div", { class: "row" },
        h("span", { class: "muted" }, "還原結果："), h("span", { class: "path" }, STATUS.restore_root),
        h("span", { class: "small muted" }, "（放在工作區外面，智能體在工作區裡讀不到）"))),
    panel("最近的批次", reports.length ? h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, "批次"), h("th", {}, "類型"), h("th", {}, "時間"), h("th", {}, "結果"))),
      h("tbody", {}, rows)) : h("p", { class: "muted" }, "還沒有做過脫敏。")));
}

// ---------- 這次換了什麼 ----------
async function pageReport(bid) {
  const r = await api("GET", "reports/" + encodeURIComponent(bid));
  const uncheck = new Set();
  const adds = [];
  const isMask = r.action === "mask";
  const problems = r.files.filter(f => f.result.status !== "ok");
  const leaks = r.files.filter(f => f.result.leaks && f.result.leaks.length);
  const notes = r.files.filter(f => f.result.status === "ok" && f.result.note);
  const base = p => (p || "").split(/[\\/]/).pop();

  const byCat = {};
  for (const x of r.replacements) (byCat[x.category] = byCat[x.category] || []).push(x);
  const tables = Object.keys(byCat).sort().map(cat => h("div", {},
    h("h2", {}, CAT[cat] || cat, " ", h("span", { class: "tag" }, byCat[cat].length + " 項")),
    h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "換"), h("th", {}, "原文"), h("th", {}, "代號"),
      h("th", {}, "次數"), h("th", {}, "出現在"))),
      h("tbody", {}, byCat[cat].map(x => {
        const tr = h("tr", { class: x.sure ? "" : "unsure", title: x.sure ? "" : "拿不準，請確認" },
          h("td", {}, h("input", { type: "checkbox", checked: true, onchange: e => {
            e.target.checked ? uncheck.delete(x.original) : uncheck.add(x.original);
            tr.classList.toggle("off", !e.target.checked); } })),
          h("td", {}, x.original), h("td", {}, h("code", {}, x.code)), h("td", {}, x.count),
          h("td", { class: "small muted" }, x.files.join("、")));
        return tr;
      })))));

  const addText = h("input", { type: "text", placeholder: "漏掉的名字或號碼" });
  const addCat = h("select", {}, NAME_CATS.map(c => h("option", { value: c }, CAT[c])));
  const addList = h("ul", { class: "list" });
  const firstMaskDone = isMask && r.files.some(f => f.result.status === "ok") && !STATUS.backup_reminded;

  render(
    h("h1", {}, isMask ? "這次換了什麼" : "還原結果", " ", h("span", { class: "tag" }, r.batch_id)),
    r.synced_warning ? banner("warn", "工作區在「" + r.synced_warning + "」同步文件夾裡，真數據可能被傳到網盤。") : null,
    leaks.length ? banner("bad", h("strong", {}, "注意：下面的副本裡還搜得到原文，先別交給 AI。"),
      h("ul", {}, leaks.map(f => h("li", {}, base(f.output), "（", f.result.leaks.join("、"), "）"))),
      h("div", {}, "可以在下面「補充漏掉的」裡加上，再按「重新生成」。")) : null,
    problems.length ? banner("warn", h("strong", {}, "有 " + problems.length + " 個文件沒有處理："),
      h("ul", {}, problems.map(f => h("li", {}, base(f.source), "：", f.result.note)))) : null,
    notes.length ? banner("info", h("ul", {}, notes.map(f => h("li", {}, base(f.source), "：", f.result.note)))) : null,
    (r.notes || []).length ? banner("info", h("ul", {}, r.notes.map(n => h("li", {}, n)))) : null,
    r.code_like_in_source.length ? banner("warn", "這些原文件裡本來就有「[人名_001]」這種樣子的文字，還原時可能被當成代號換掉：",
      r.code_like_in_source.join("、")) : null,
    Object.keys(r.unknown_codes || {}).length ? banner("warn", h("strong", {}, "這些代號在對照表裡找不到，沒有還原："),
      h("ul", {}, Object.entries(r.unknown_codes).map(([c, fs]) => h("li", {}, h("code", {}, c), "（", fs.join("、"), "）")))) : null,
    firstMaskDone ? banner("info", "第一次脫敏成功了。建議現在去「備份」把代號對照表備份一份，換電腦或重裝系統時才能還原舊結果。 ",
      h("a", { href: "#/backup" }, "去備份"), " ",
      h("button", { class: "link", onclick: async () => { await api("PATCH", "settings", { backup_reminded: true }); route(); } }, "知道了")) : null,
    panel(null, h("div", { class: "row" },
      h("span", { class: "muted" }, isMask ? "副本在：" : "還原結果在："), h("span", { class: "path" }, r.out_dir),
      h("button", { onclick: () => api("POST", "open", { batch_id: r.batch_id }) }, "打開文件夾")),
      h("div", { class: "small muted" }, "共 " + r.files.length + " 個文件，" +
        r.files.filter(f => f.result.status === "ok").length + " 個成功。黃底是拿不準的，請確認；不該換的取消勾選。"),
      isMask && !leaks.length ? h("div", { class: "small muted" },
        "已認出的詞都換掉了；沒認出的不在此列" + ((r.suggestions || []).length ? "，請看下面「可能漏掉的」。" : "。")) : null),
    isMask ? panel("替換清單", tables.length ? tables : h("p", { class: "muted" }, "這次沒有找到要換的內容。")) : null,
    isMask && (r.suggestions || []).length ? panel("可能漏掉的（沒有替換）",
      h("p", { class: "small muted" }, "工具或本機小模型覺得這些可能是名字，但沒有替換。確實要換的勾上，再按下面的「重新生成」；不是的不用管。"),
      h("table", {}, h("tbody", {}, r.suggestions.map(sg => h("tr", { class: "unsure" },
        h("td", {}, h("input", { type: "checkbox", onchange: e => {
          const i = adds.findIndex(a => a[0] === sg[0] && a[1] === sg[1]);
          if (e.target.checked && i < 0) adds.push([sg[0], sg[1]]);
          if (!e.target.checked && i >= 0) adds.splice(i, 1); } })),
        h("td", {}, sg[0]), h("td", {}, CAT[sg[1]] || sg[1]), h("td", { class: "small muted" }, sg[2]),
        h("td", { class: "small muted" }, sg[3] === "guess" ? "猜測" : "小模型")))))) : null,
    isMask ? panel("補充漏掉的",
      h("div", { class: "row" }, addText, addCat, h("button", { onclick: () => {
        const t = addText.value.trim(); if (!t) return;
        adds.push([t, addCat.value]); addList.append(h("li", {}, t + "（" + CAT[addCat.value] + "）")); addText.value = ""; } }, "加入")),
      addList,
      h("div", { class: "row" }, h("button", { class: "primary", onclick: async e => {
        e.target.disabled = true;
        try { await api("POST", "reports/" + encodeURIComponent(r.batch_id) + "/regenerate",
          { uncheck: [...uncheck], add: adds }); toast("已重新生成"); route(); }
        finally { e.target.disabled = false; } } }, "重新生成"),
        h("span", { class: "small muted" }, "取消勾選的詞以後都不換（進白名單）；補充的詞以後都換（進名單）。"))) : null);
}

// ---------- 查代號 ----------
async function pageLookup() {
  const q = h("input", { type: "text", placeholder: "輸入名字或代號，例如 张三 或 [人名_001]", autofocus: true });
  const out = h("div", {});
  let t;
  q.addEventListener("input", () => { clearTimeout(t); t = setTimeout(async () => {
    const v = q.value.trim(); if (!v) { out.replaceChildren(); return; }
    const res = await api("GET", "lookup?q=" + encodeURIComponent(v));
    out.replaceChildren(res.length ? h("table", {}, h("tbody", {}, res.map(x => h("tr", {},
      h("td", {}, CAT[x.category] || x.category), h("td", {}, x.original), h("td", {}, h("code", {}, x.code)),
      h("td", {}, h("button", { onclick: () => copy(x.code) }, "複製代號"), " ",
        h("button", { onclick: () => copy(x.original) }, "複製原文")))))) :
      h("p", { class: "muted" }, "對照表裡沒有。這個名字還沒被換過；可以到「名單」裡加上。"));
  }, 250); });
  render(h("h1", {}, "查代號"),
    panel(null, h("p", { class: "muted" }, "在智能體的對話框裡要提到某個人或某家公司時，先在這裡查到代號，複製過去再問。"), q, out));
}

// ---------- 文字脫敏 / 還原 ----------
async function pageText() {
  const a = h("textarea", { placeholder: "粘貼要發給 AI 的文字" });
  const aOut = h("textarea", { readonly: true });
  const aInfo = h("div", { class: "small muted" });
  const b = h("textarea", { placeholder: "粘貼 AI 的回覆" });
  const bOut = h("textarea", { readonly: true });
  const bInfo = h("div", { class: "small" });
  render(h("h1", {}, "文字脫敏 / 還原"),
    h("div", { class: "grid2" },
      panel("文字脫敏", a, h("div", { class: "row" },
        h("button", { class: "primary", onclick: async () => {
          const r = await api("POST", "text/mask", { text: a.value });
          aOut.value = r.text;
          aInfo.replaceChildren(r.replacements.length ? "換了：" + r.replacements.map(x => x.original + " → " + x.code).join("；")
            : "沒有找到要換的內容。");
        } }, "脫敏"), h("button", { onclick: () => copy(aOut.value) }, "複製結果")), aOut, aInfo),
      panel("文字還原", b, h("div", { class: "row" },
        h("button", { class: "primary", onclick: async () => {
          const r = await api("POST", "text/restore", { text: b.value });
          bOut.value = r.text;
          bInfo.replaceChildren(h("span", { class: "muted" }, "換回了 " + r.count + " 處。"),
            r.unknown.length ? h("span", { class: "bad" }, " 認不出的代號：" + r.unknown.join("、")) : "");
        } }, "還原"), h("button", { onclick: () => copy(bOut.value) }, "複製結果")), bOut, bInfo)));
}

// ---------- 名單 ----------
async function pageLists(tab) {
  tab = tab || "person";
  const data = await api("GET", "lists");
  const tabs = h("div", { class: "tabs" },
    ...["person", "company", "address"].map(c => h("button", { class: c === tab ? "on" : "", onclick: () => location.hash = "#/lists/" + c }, CAT[c])),
    h("button", { class: tab === "allow" ? "on" : "", onclick: () => location.hash = "#/lists/allow" }, "白名單（不換的詞）"));
  let body;
  if (tab === "allow") {
    const w = h("input", { type: "text", placeholder: "不需要換的詞，例如某個公共機構名" });
    body = panel("白名單", h("p", { class: "muted" }, "白名單裡的詞永遠不換成代號。工具自帶一批公共機構和常見軟件名，這裡只列你自己加的。"),
      h("div", { class: "row" }, w, h("button", { class: "primary", onclick: async () => {
        if (!w.value.trim()) return; await api("POST", "lists/allow", { word: w.value.trim() }); route(); } }, "加入白名單")),
      h("ul", { class: "list" }, data.allow.map(x => h("li", {}, x, h("button", { class: "link", onclick: async () => {
        await api("DELETE", "lists/allow", { word: x }); route(); } }, "刪除")))));
  } else {
    const items = (data.names[tab] || []);
    const learned = ((data.learned || {})[tab] || []);
    const ta = h("textarea", { placeholder: "一行一個" , style: "min-height:110px" });
    const path = h("input", { type: "text", placeholder: "點「選擇…」，或粘貼表格文件的完整路徑", style: "flex:1" });
    const col = h("input", { type: "text", placeholder: "列：表頭文字（如 客户名称）或列字母（如 B）" });
    const sheet = h("input", { type: "text", placeholder: "工作表名（可不填，默認第一個）" });
    body = h("div", {},
      panel("名單：" + CAT[tab] + "（" + items.length + "）",
        h("p", { class: "muted" }, "名單裡的詞，在任何文件、任何位置都會被換成代號。最準的辦法是把客戶、供應商、員工名單導進來。"),
        ta, h("div", { class: "row" }, h("button", { class: "primary", onclick: async () => {
          const names = ta.value.split(/\r?\n/).map(s => s.trim()).filter(Boolean); if (!names.length) return;
          const r = await api("POST", "lists/names", { category: tab, names }); toast("加入了 " + r.added + " 個"); route(); } }, "加入名單")),
        h("ul", { class: "list" }, items.map(x => h("li", {}, x, h("button", { class: "link", onclick: async () => {
          await api("DELETE", "lists/names", { category: tab, name: x }); route(); } }, "刪除"))))),
      panel("自動學會的：" + CAT[tab] + "（" + learned.length + "）",
        h("p", { class: "muted" }, "這些是從表格的姓名列、客戶列，或「聯繫人：」這類寫法裡自動認出來的，以後在任何文件裡都會換。" +
          "認錯了的按「刪除」，以後就不再到處換（以前的代號照樣能還原）；根本不該換的詞按「不換」，放進白名單。"),
        learned.length ? h("ul", { class: "list" }, learned.map(x => h("li", {}, x,
          h("button", { class: "link", onclick: async () => {
            await api("DELETE", "lists/names", { category: tab, name: x }); route(); } }, "刪除"),
          h("button", { class: "link", onclick: async () => {
            await api("POST", "lists/allow", { word: x }); route(); } }, "不換")))) :
          h("p", { class: "muted" }, "還沒有。")),
      panel("從表格導入",
        h("div", { class: "row" }, path, pickBtn(path, "list_import")), h("div", { class: "row" }, col, sheet),
        h("div", { class: "row" }, h("button", { class: "primary", onclick: async () => {
          const r = await api("POST", "lists/import", { path: path.value.trim().replace(/^"|"$/g, ""), column: col.value.trim(),
            sheet: sheet.value.trim(), category: tab });
          toast("讀到 " + r.read + " 個，新加入 " + r.added + " 個"); route(); } }, "導入到「" + CAT[tab] + "」"))));
  }
  render(h("h1", {}, "名單"), tabs, body);
}

// ---------- 設置 ----------
async function pageSettings() {
  const s = await api("GET", "settings");
  const cats = s.categories.map(c => h("label", { class: "row" },
    h("input", { type: "checkbox", value: c, checked: s.enabled.includes(c) }), CAT[c]));
  const style = h("select", {}, h("option", { value: "sc" }, "簡體（[手机_001]）"), h("option", { value: "tc" }, "繁體（[手機_001]）"));
  style.value = s.label_style;
  const ws = h("input", { type: "text", value: s.workspace, style: "width:100%" });
  const rd = h("input", { type: "text", value: s.restore_dir, placeholder: "不填＝" + s.restore_root, style: "width:100%" });
  const dates = h("input", { type: "checkbox", checked: s.mask_dates });
  const oll = h("input", { type: "checkbox", checked: s.ollama_enabled });
  const ollUrl = h("input", { type: "text", value: s.ollama_url });
  const ollModel = h("input", { type: "text", value: s.ollama_model, placeholder: "例如 qwen2.5:3b" });
  const mirror = h("input", { type: "text", value: s.backup_mirror, placeholder: "例如 E:\\脫敏備份；不填＝不另存", style: "width:100%" });
  const hkMask = h("input", { type: "text", value: s.hotkey_mask, placeholder: "例如 Ctrl+Alt+D；留空＝不要" });
  const hkRestore = h("input", { type: "text", value: s.hotkey_restore, placeholder: "例如 Ctrl+Alt+R；留空＝不要" });
  const pwOld = h("input", { type: "password", placeholder: "原密碼（沒設過就不填）" });
  const pwNew = h("input", { type: "password", placeholder: "新密碼（留空表示關閉）" });
  const pwNew2 = h("input", { type: "password", placeholder: "再輸一次新密碼" });

  render(h("h1", {}, "設置"),
    panel("換哪些內容", h("div", { class: "grid2" }, cats),
      h("label", { class: "row" }, dates, "日期也換"),
      h("div", { class: "small muted" }, "不建議打開「日期也換」：換掉日期以後，AI 就沒法按月份、按日期算了。金額始終不換。")),
    panel("代號樣式", style),
    panel("剪貼板快捷鍵",
      h("div", { class: "row" }, "剪貼板脫敏", hkMask), h("div", { class: "row" }, "剪貼板還原", hkRestore),
      h("div", { class: "small muted" }, "複製一段文字後按快捷鍵，剪貼板裡的文字就換好了。要按住兩個鍵（Ctrl、Alt、Shift 裡任選兩個）再加一個字母或數字。" +
        "快捷鍵放在開始菜單「AI 脫敏助手」文件夾的兩個快捷方式上，刪掉它們快捷鍵就不管用了。")),
    panel("脫敏工作區", ws, s.synced ? banner("warn", "這個位置在「" + s.synced + "」同步文件夾裡，還原出來的真數據會被傳到網盤。") : null,
      h("div", { class: "small muted" }, "脫敏副本放在這裡，讓智能體只在這裡幹活。不要放在 OneDrive、百度網盤等會同步的文件夾裡。")),
    panel("還原結果放在", rd, s.restore_synced ? banner("warn", "這個位置在「" + s.restore_synced + "」同步文件夾裡，還原出來的真數據會被傳到網盤。") : null,
      h("div", { class: "small muted" }, "還原出來的是真數據，所以放在工作區外面，不能放在工作區裡面。不填就用工作區旁邊的「AI脫敏已還原」。")),
    panel("另存一份自動備份到（可選）", mirror,
      STATUS.mirror_error ? banner("bad", STATUS.mirror_error) : null,
      h("div", { class: "small muted" }, "每次對照表有變化，把加密的對照表另存一份到這裡（比如 U 盤或另一個盤），保留最近 5 份，用來防對照表文件被誤刪或損壞。" +
        "這份副本只能在這台電腦、這個 Windows 賬號下打開；換電腦、重裝系統要用「備份」頁的「導出備份」（用密碼加密）。不能放在工作區、還原結果文件夾或網盤同步文件夾裡。")),
    panel("本機小模型（可選）",
      h("label", { class: "row" }, oll, "用本機 Ollama 補抓正文裡漏掉的人名、公司名（只標黃讓你確認，不直接換）"),
      h("div", { class: "row" }, "地址", ollUrl, "模型", ollModel),
      h("div", { class: "small muted" }, "只能連本機（127.0.0.1）。沒裝 Ollama 就保持關閉，不影響使用。")),
    h("div", { class: "row" }, h("button", { class: "primary", onclick: async () => {
      const enabled = cats.map(l => l.querySelector("input")).filter(i => i.checked).map(i => i.value);
      await api("PATCH", "settings", { enabled, label_style: style.value, workspace: ws.value.trim(), restore_dir: rd.value.trim(), mask_dates: dates.checked,
        hotkey_mask: hkMask.value.trim(), hotkey_restore: hkRestore.value.trim(), backup_mirror: mirror.value.trim().replace(/^"|"$/g, ""),
        ollama_enabled: oll.checked, ollama_url: ollUrl.value.trim(), ollama_model: ollModel.value.trim() });
      toast("已保存"); route(); } }, "保存設置")),
    panel("啟動密碼",
      h("p", {}, "現在：", STATUS.has_password ? h("strong", {}, "已設置") : "沒有設置"),
      h("p", { class: "small muted" }, "智能體和本工具用的是同一個 Windows 賬號，能執行命令的智能體理論上可以解開代號對照表。設了啟動密碼後，對照表和報告都要密碼才能解開；但它只在「鎖著」的時候管用：解鎖以後的 4 小時裡（到時自動重新上鎖），能執行命令的智能體仍有可能通過本工具讀到。所以不用時可以關機或註銷。忘了密碼就只能從備份恢復。"),
      h("div", { class: "row" }, pwOld), h("div", { class: "row" }, pwNew, pwNew2),
      h("button", { onclick: async () => {
        if (pwNew.value !== pwNew2.value) { toast("兩次新密碼不一樣"); return; }
        await api("POST", "password", { old: pwOld.value || null, new: pwNew.value || null });
        toast(pwNew.value ? "啟動密碼已設置" : "啟動密碼已關閉"); route(); } }, "保存密碼")));
}

// ---------- 備份 ----------
async function pageBackup() {
  const ep = h("input", { type: "text", placeholder: "點「選擇…」選保存位置，或粘貼完整路徑，例如 D:\\備份\\脫敏對照表.bak", style: "flex:1" });
  const e1 = h("input", { type: "password", placeholder: "備份密碼" });
  const e2 = h("input", { type: "password", placeholder: "再輸一次" });
  const ip = h("input", { type: "text", placeholder: "點「選擇…」，或粘貼備份文件的完整路徑", style: "flex:1" });
  const i1 = h("input", { type: "password", placeholder: "備份密碼（.dat 副本填啟動密碼或留空）" });
  const res = h("div", {});
  render(h("h1", {}, "備份"),
    panel("導出備份", h("p", { class: "muted" }, "代號對照表只存在這台電腦上。換電腦、重裝系統以前，一定要先備份，否則以前發出去的結果就還原不回來了。備份文件用你設的密碼加密，換電腦也能恢復。"),
      h("p", {}, "上次備份：", STATUS.backup_at ? STATUS.backup_at.replace("T", " ") : h("strong", {}, "沒有記錄"),
        STATUS.backup_at ? null : h("span", { class: "small muted" }, "（1.3.0 以前導出的備份不記時間）")),
      h("div", { class: "row" }, ep, pickBtn(ep, "backup_export")), h("div", { class: "row" }, e1, e2),
      h("button", { class: "primary", onclick: async () => {
        if (!e1.value || e1.value !== e2.value) { toast("兩次密碼要一樣，且不能為空"); return; }
        await api("POST", "backup/export", { path: ep.value.trim().replace(/^"|"$/g, ""), password: e1.value });
        await api("PATCH", "settings", { backup_reminded: true });
        toast("備份好了"); route(); } }, "導出")),
    panel("從備份恢復", h("p", { class: "muted" }, "恢復是「合併」：本機已有的代號保持不變，備份裡多出來的加進來。如果同一個代號在兩邊對應不同的人或公司，會先停下來讓你選。"),
      h("p", { class: "small muted" }, "也可以選「另存一份自動備份」位置裡的 .dat 副本（只能在這台電腦、這個 Windows 賬號下用；設了啟動密碼的，密碼框填啟動密碼，沒設的留空）。"),
      h("div", { class: "row" }, ip, pickBtn(ip, "backup_import")), h("div", { class: "row" }, i1),
      h("button", { onclick: async () => {
        const body = { path: ip.value.trim().replace(/^"|"$/g, ""), password: i1.value };
        const show = r => res.replaceChildren(r.changed && r.changed.length
          ? banner("warn", "已以備份為準。本機原來的這些代號換了新編號，用這些舊代號的文件，這幾處要按新代號手工改：",
              h("ul", {}, r.changed.map(c => h("li", {}, c[1] + "：" + c[2] + " → " + c[3]))))
          : banner("info", "恢復完成。"));
        const r = await api("POST", "backup/import", body);
        if (r.ok) { show(r); return; }
        res.replaceChildren(banner("bad",
          h("strong", {}, "備份和本機對照表有 " + r.conflicts.length + " 處衝突，什麼都還沒改："),
          h("ul", {}, r.conflicts.map(c => h("li", {}, "備份裡 " + c[2] + " 是「" + c[1] + "」，本機是「" + c[3] + "」"))),
          h("p", {}, "如果要還原的是備份那台電腦上做的文件，選「以備份為準」；否則不要恢復。"),
          h("button", { class: "primary", onclick: async () => show(await api("POST", "backup/import", { ...body, mode: "replace" })) },
            "以備份為準")));
      } }, "恢復"), res));
}

// ---------- 解鎖 ----------
async function pageUnlock() {
  if (!STATUS.locked) { location.hash = "#/home"; return; }
  const pw = h("input", { type: "password", placeholder: "啟動密碼", autofocus: true });
  const go = async () => { await api("POST", "unlock", { password: pw.value }); toast("已解鎖"); location.hash = "#/home"; };
  pw.addEventListener("keydown", e => { if (e.key === "Enter") go(); });
  render(h("h1", {}, "輸入啟動密碼"), panel(null, h("p", { class: "muted" }, "代號對照表設了啟動密碼。輸入後，正在等待的脫敏/還原會自動繼續。"),
    h("div", { class: "row" }, pw, h("button", { class: "primary", onclick: go }, "解鎖"))));
}

route();
