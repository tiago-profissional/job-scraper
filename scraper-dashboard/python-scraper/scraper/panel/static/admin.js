// Todo texto vindo da API entra na página por textContent: a quarentena traz
// conteúdo de terceiros e nunca deve virar HTML.
(function () {
  "use strict";
  let token = sessionStorage.getItem("panelToken") || "";
  const $ = (id) => document.getElementById(id);

  function el(tag, props, ...children) {
    const node = document.createElement(tag);
    Object.entries(props || {}).forEach(([key, value]) => {
      if (key === "class") node.className = value;
      else if (key === "onclick") node.addEventListener("click", value);
      else node[key] = value;
    });
    children.flat().forEach((child) => {
      if (child === null || child === undefined) return;
      node.append(child.nodeType ? child : document.createTextNode(String(child)));
    });
    return node;
  }

  function say(text, bad) {
    const status = $("status");
    status.textContent = text;
    status.className = bad ? "bad" : "muted";
  }

  async function call(method, path, body) {
    const response = await fetch(path, {
      method,
      headers: Object.assign(
        { Authorization: "Bearer " + token },
        body ? { "Content-Type": "application/json" } : {}
      ),
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) {
      sessionStorage.removeItem("panelToken");
      $("app").hidden = true;
      throw new Error("Token inválido.");
    }
    if (!response.ok) throw new Error(data.detail || "Erro " + response.status);
    return data;
  }

  function act(method, path, okMessage) {
    return async () => {
      try {
        await call(method, path);
        say(okMessage);
      } catch (err) {
        say(err.message, true);
      }
      refresh();
    };
  }

  const when = (value) => (value ? value.replace("T", " ").slice(0, 19) : "-");
  const statusClass = (s) => (s === "succeeded" ? "ok" : s === "failed" ? "bad" : "warn");

  function table(target, headers, rows) {
    target.replaceChildren(
      el("thead", {}, el("tr", {}, headers.map((h) => el("th", {}, h)))),
      el("tbody", {}, rows.map((cells) => el("tr", {}, cells.map((c) => el("td", {}, c)))))
    );
  }

  function renderMetrics(m) {
    const cards = [
      ["Fontes ligadas", m.sources.enabled + " / " + m.sources.total],
      ["Na fila", m.runs.queued],
      ["Rodando", m.runs.running],
      ["Concluídas (24h)", m.runs.succeeded_24h],
      ["Falhas (24h)", m.runs.failed_24h],
      ["Vagas no banco", m.jobs ? m.jobs.total : "-"],
      ["Quarentena pendente", m.quarantine ? (m.quarantine.pending || 0) + (m.quarantine.analyzed || 0) : "-"],
    ];
    $("metrics").replaceChildren(
      ...cards.map(([label, value]) => el("div", { class: "card" }, el("b", {}, value), el("span", {}, label)))
    );
  }

  function renderSources(sources) {
    table($("sources"), ["Fonte", "Ligada", "Última execução", "Ações"], sources.map((s) => [
      s.name + " (" + s.id + ")",
      el("span", { class: s.enabled ? "ok" : "muted" }, s.enabled ? "sim" : "não"),
      s.last_run
        ? [el("span", { class: statusClass(s.last_run.status) }, s.last_run.status), " ",
           "#" + s.last_run.id + " " + when(s.last_run.finished_at)]
        : "-",
      el("div", { class: "actions" },
        el("button", { type: "button", onclick: toggle(s) }, s.enabled ? "Desligar" : "Ligar"),
        el("button", {
          type: "button", disabled: !s.enabled || s.active_run !== null,
          onclick: act("POST", "/sources/" + s.id + "/run", "Pedido de execução enviado."),
        }, s.active_run !== null ? "Na fila…" : "Rodar")),
    ]));
  }

  function toggle(source) {
    return async () => {
      try {
        await call("PATCH", "/sources/" + source.id, { enabled: !source.enabled });
        say("Fonte atualizada.");
      } catch (err) {
        say(err.message, true);
      }
      refresh();
    };
  }

  function renderRuns(runs) {
    table($("runs"), ["#", "Tipo", "Alvo", "Status", "Início", "Fim", "Achadas/Válidas/Inválidas/Gravadas", "Erro", ""],
      runs.map((r) => [
        r.id,
        r.kind,
        r.source || "quarentena #" + r.target_id,
        el("div", {},
          el("span", { class: statusClass(r.status) }, r.status),
          r.retry_count ? el("div", { class: "muted" }, "tentativa automática " + r.retry_count + "/3") : null,
          r.status === "queued" && r.run_after ? el("div", { class: "muted" }, "começa em " + when(r.run_after)) : null),
        when(r.started_at),
        when(r.finished_at),
        [r.found, r.valid, r.invalid, r.saved].join(" / "),
        r.error ? el("div", { class: "error" }, r.error) : "",
        r.status === "failed"
          ? el("button", { type: "button", onclick: act("POST", "/runs/" + r.id + "/retry", "Nova tentativa enfileirada.") }, "Tentar de novo")
          : "",
      ]));
  }

  function renderStaging(items) {
    if (!items.length) {
      $("staging").replaceChildren(el("p", { class: "muted" }, "Nada pendente."));
      return;
    }
    $("staging").replaceChildren(...items.map((item) => {
      const busy = item.approval.state === "queued" || item.approval.state === "running";
      return el("div", { class: "item" },
        el("div", { class: "url" }, item.url),
        el("div", { class: "muted" }, item.source + " · " + item.reason + (item.quality_score != null ? " (score " + item.quality_score + ")" : "") + " · " + item.status + " · " + when(item.created_at)),
        el("pre", {}, item.preview),
        busy ? el("div", { class: "warn" }, "Aprovação " + (item.approval.state === "queued" ? "na fila" : "rodando") + "…") : null,
        item.approval.last_error ? el("div", { class: "error" }, "Última tentativa falhou: " + item.approval.last_error) : null,
        el("div", { class: "actions" },
          el("button", { type: "button", disabled: busy, onclick: act("POST", "/jobs/" + item.id + "/approve", "Aprovação enfileirada.") }, "Aprovar"),
          el("button", { type: "button", disabled: busy, onclick: act("POST", "/jobs/" + item.id + "/reject", "Item rejeitado.") }, "Rejeitar")));
    }));
  }

  async function refresh() {
    if (!token) return;
    try {
      const [metrics, sources, runs, staging] = await Promise.all([
        call("GET", "/metrics/summary"), call("GET", "/sources"),
        call("GET", "/runs?limit=30"), call("GET", "/jobs/staging?limit=50"),
      ]);
      renderMetrics(metrics); renderSources(sources); renderRuns(runs); renderStaging(staging);
      $("app").hidden = false;
    } catch (err) {
      say(err.message, true);
    }
  }

  $("login").addEventListener("submit", (event) => {
    event.preventDefault();
    token = $("token").value.trim();
    $("token").value = "";
    sessionStorage.setItem("panelToken", token);
    say("");
    refresh();
  });
  $("refresh").addEventListener("click", refresh);
  setInterval(refresh, 10000);
  refresh();
})();
