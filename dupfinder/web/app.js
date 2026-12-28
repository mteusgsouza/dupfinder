"use strict";

const $ = (id) => document.getElementById(id);
const PAGE = 30; // grupos desenhados por vez
const FRAME = 180; // altura da moldura de cada miniatura, igual à do CSS

let state = null;
let groups = [];
let scan = 0;
let drawn = 0;
let choices = new Map(); // id -> true (sai) / false (fica): só o que o usuário decidiu
let thumbs = new Map(); // id -> <img>, reaproveitada quando a lista muda, para não piscar
const cards = new Map(); // id -> { photo, card, frame, fate }
const headers = new Map(); // grupo -> função que atualiza o cabeçalho

// ---------------------------------------------------------------- utilidades

async function api(path, body) {
  const options = body && {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-DupFinder": "1" },
    body: JSON.stringify(body),
  };
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    waitForReturn();
    throw new Error("O DupFinder está fechado. Abra o DupFinder.bat e deixe a janela preta aberta. Esta página volta a funcionar sozinha.");
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

let returning = 0;

/** O programa fechou com a página aberta. Quando ele abrir de novo, a página volta a funcionar. */
function waitForReturn() {
  if (returning) return;
  returning = setInterval(async () => {
    let now;
    try {
      now = await (await fetch("/api/state")).json();
    } catch {
      return;
    }
    clearInterval(returning);
    returning = 0;
    const root = $("root").value || state?.root || "";
    hideToast();
    $("start-error").textContent = "";
    // Na tela inicial, um resultado antigo não deve pular na frente do que a pessoa ia fazer.
    if (!showing("start") || !["inicio", "pronto"].includes(now.phase)) await follow();
    if (!$("root").value) $("root").value = root;
    if (now.phase === "inicio") toast("O DupFinder abriu de novo. Clique em Procurar repetidas.");
  }, 1500);
}

function make(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

const number = (value) => value.toLocaleString("pt-BR");
const plural = (n, one, many) => `${number(n)} ${n === 1 ? one : many}`;
const total = (photos) => photos.reduce((sum, photo) => sum + photo.size, 0);

function bytes(size) {
  if (!size) return "0 MB";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let unit = 0;
  while (size >= 1000 && unit < 4) { size /= 1024; unit++; }
  // GB com uma casa sempre: de 12 para 12,4 GB é bastante imagem.
  const digits = unit >= 3 || (size < 10 && unit) ? 1 : 0;
  return `${size.toLocaleString("pt-BR", { maximumFractionDigits: digits })} ${units[unit]}`;
}

const picture = (kind, photo) => `/${kind}/${scan}/${photo.id}?v=${photo.version}`;
const meta = (photo) => `${photo.width} × ${photo.height}, ${bytes(photo.size)}, ${photo.format}`;

// ---------------------------------------------------------------- movimento

const calm = matchMedia("(prefers-reduced-motion: reduce)");

/** Troca de estado com transição, quando o navegador e o usuário permitem. */
function smooth(change) {
  if (!document.startViewTransition || calm.matches || document.hidden) {
    return Promise.resolve(change());
  }
  const transition = document.startViewTransition(change);
  transition.ready.catch(() => {}); // outra transição tomou o lugar desta: tudo bem
  return transition.finished;
}

/** Muda a lista fazendo cada card visível deslizar até o lugar novo. */
async function slide(change) {
  const name = () => {
    for (const [id, { card }] of cards) {
      const box = card.getBoundingClientRect();
      if (box.bottom <= 0 || box.top >= innerHeight) continue;
      card.style.viewTransitionName = `card-${id}`;
      card.style.viewTransitionClass = "card";
      // Grupo recém-criado ainda não foi desenhado, e sem isto o navegador o ignoraria.
      card.closest(".group").style.contentVisibility = "visible";
    }
  };
  document.documentElement.dataset.move = "";
  $("groups").classList.add("still");
  name();
  try {
    await smooth(() => { change(); name(); });
  } finally {
    delete document.documentElement.dataset.move;
    for (const { card } of cards.values()) {
      card.style.viewTransitionName = "";
      card.closest(".group").style.contentVisibility = "";
    }
  }
}

/** Números que correm até o valor novo. */
function roll(node, goal, render, time = 420) {
  const from = node.shown ?? goal;
  cancelAnimationFrame(node.frame);
  const finish = () => { node.shown = goal; node.textContent = render(...goal); };
  if (calm.matches || document.hidden || goal.every((value, i) => value === from[i])) return finish();
  const begin = performance.now();
  const step = (now) => {
    const part = Math.max(0, (now - begin) / time);
    if (part >= 1) return finish();
    const eased = 1 - (1 - part) ** 3;
    node.shown = goal.map((value, i) => Math.round(from[i] + (value - from[i]) * eased));
    node.textContent = render(...node.shown);
    node.frame = requestAnimationFrame(step);
  };
  node.frame = requestAnimationFrame(step);
}

// ---------------------------------------------------------------- decisões

// Só cópias comprovadas já vêm marcadas. As "parecidas" esperam o usuário aceitar.
const suggested = (photo) => photo.kind === "identica" || photo.kind === "mesma";
const isOut = (photo) => choices.get(photo.id) ?? suggested(photo);
const undecided = (photo) => photo.kind === "parecida" && !choices.has(photo.id);

function reason(photo) {
  if (photo.kind === "fica") return photo.reason;
  if (photo.kind === "parecida") {
    return photo.reason === "Mesma qualidade" ? "Parecida" : `Parecida. ${photo.reason}`;
  }
  const why = photo.reason === "Mesma qualidade" ? "Mesma imagem" : photo.reason;
  return photo.copyOf ? `Cópia de ${photo.copyOf}. ${why}` : why;
}

function fate(photo) {
  if (isOut(photo)) return "Sai";
  return undecided(photo) ? "Você decide" : "Fica";
}

function decide(photos, out) {
  photos.forEach((photo, i) => {
    choices.set(photo.id, out);
    // Marcando várias, os riscos saem um depois do outro.
    cards.get(photo.id)?.card.style.setProperty("--d", `${Math.min(i * 45, 360)}ms`);
  });
  refresh();
}

function refresh() {
  for (const { photo, card, frame, fate: line } of cards.values()) {
    const out = isOut(photo);
    card.classList.toggle("out", out);
    frame.setAttribute("aria-pressed", out);
    line.textContent = fate(photo);
  }
  for (const update of headers.values()) update();

  const all = groups.flat();
  const out = all.filter(isOut);
  const waiting = all.filter(undecided);
  roll($("out-count"), [out.length], number);
  roll($("out-size"), [total(out)], bytes);
  $("out-count-label").textContent = out.length === 1 ? "imagem selecionada" : "imagens selecionadas";
  $("out-size-label").textContent = state.useBin ? "para a Lixeira" : "para separar";
  $("spoken").textContent = `${plural(out.length, "imagem selecionada", "imagens selecionadas")}, ${bytes(total(out))}`;
  $("remove").textContent = state.useBin ? "Mover para a Lixeira…" : "Separar em outra pasta…";
  $("remove").disabled = !out.length;
  $("accept-all").hidden = !waiting.length;
  $("accept-all").textContent = `Marcar também ${plural(waiting.length, "parecida", "parecidas")}`;
}

function showSent() {
  const { count, bytes: size } = state.sent ?? { count: 0, bytes: 0 };
  const before = $("sent-value").shown?.[0];
  roll($("sent-value"), [count, size],
    (n, b) => (n ? `${plural(n, "imagem", "imagens")}, ${bytes(b)}` : "Nada ainda"), 700);
  $("sent-label").textContent = count > 1 ? "já foram para a Lixeira" : count ? "já foi para a Lixeira" : "foi para a Lixeira";
  if (before !== undefined && count > before) {
    $("sent").classList.remove("bump");
    void $("sent").offsetWidth; // reinicia a animação
    $("sent").classList.add("bump");
  }
  $("start-sent").hidden = !count;
  $("start-sent").textContent = `Até hoje, ${plural(count, "imagem foi", "imagens foram")} para a Lixeira pelo DupFinder, somando ${bytes(size)}.`;
}

// ---------------------------------------------------------------- grupos

function pencil(width) {
  const at = (x, y) => `${Math.round((x * width) / 100)} ${Math.round((y * FRAME) / 100)}`;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${FRAME}`);
  svg.setAttribute("aria-hidden", "true");
  for (const d of [
    `M${at(15, 17)}C${at(31, 32)} ${at(47, 49)} ${at(60, 62)} ${at(70, 72)} ${at(78, 79)} ${at(86, 85)}`,
    `M${at(85, 14)}C${at(72, 28)} ${at(57, 41)} ${at(45, 55)} ${at(34, 67)} ${at(24, 77)} ${at(13, 87)}`,
  ]) {
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("class", "stroke");
    path.setAttribute("pathLength", "1");
    path.setAttribute("d", d);
    svg.append(path);
  }
  return svg;
}

function thumb(photo, width) {
  let image = thumbs.get(photo.id);
  if (!image) {
    image = make("img", { alt: "", loading: "lazy", decoding: "async", draggable: false });
    image.onload = () => image.classList.add("ready");
    image.src = picture("mini", photo);
    const height = Math.min(FRAME, (width * photo.height) / photo.width);
    image.style.height = `${height}px`;
    image.style.width = `${(height * photo.width) / photo.height}px`;
    thumbs.set(photo.id, image);
  }
  return image;
}

function drawCard(photo, group) {
  const width = Math.round(Math.min(330, Math.max(170, (FRAME * photo.width) / photo.height)));
  const frame = make("button", { type: "button", className: "frame" }, thumb(photo, width), pencil(width));
  frame.setAttribute("aria-label", `Selecionar ${photo.name} para sair`);
  frame.onclick = () => decide([photo], !isOut(photo));

  const zoom = make("button", { type: "button", className: "button small zoom", textContent: "Comparar" });
  zoom.setAttribute("aria-label", `Comparar ${photo.name} com as outras`);
  zoom.onclick = () => openViewer(group, group.indexOf(photo));

  const line = make("div", { className: "fate" });
  const path = photo.folder ? `${photo.folder}\\${photo.name}` : photo.name;
  const card = make("div", { className: "card" }, frame, zoom, line,
    make("div", { textContent: reason(photo) }),
    make("div", { className: "name", textContent: photo.name, title: path }),
    make("div", { className: "soft numbers", textContent: meta(photo) }));
  if (photo.folder) {
    card.append(make("div", { className: "name soft", textContent: photo.folder, title: path }));
  }
  card.style.setProperty("--w", `${width}px`);
  cards.set(photo.id, { photo, card, frame, fate: line });
  return card;
}

function drawGroup(group, i) {
  const title = make("p", { className: "numbers" });
  const accept = make("button", { type: "button", className: "button small", textContent: "Aceitar sugestão" });
  const keep = make("button", { type: "button", className: "button small", textContent: "Manter todas" });
  accept.onclick = () => {
    choices.set(group[0].id, false);
    decide(group.slice(1), true);
  };
  keep.onclick = () => decide(group, false);

  headers.set(group, () => {
    const out = group.filter(isOut);
    title.textContent = `${plural(group.length, "imagem", "imagens")}, ` +
      (out.length === group.length ? "nenhuma fica" : out.length ? `${number(out.length)} para sair (${bytes(total(out))})` : "todas ficam");
    accept.hidden = !isOut(group[0]) && group.slice(1).every(isOut);
    keep.hidden = !out.length;
  });
  const section = make("section", { className: "group" },
    make("header", {}, title, accept, keep),
    make("div", { className: "sheet" }, ...group.map((photo) => drawCard(photo, group))));
  section.style.setProperty("--i", Math.min(i, 5));
  return section;
}

function drawMore() {
  if (drawn >= groups.length) return;
  $("groups").append(...groups.slice(drawn, drawn + PAGE).map(drawGroup));
  drawn += PAGE;
  refresh();
}

new IntersectionObserver((entries) => {
  if (!entries.some((entry) => entry.isIntersecting)) return;
  $("groups").classList.remove("still");
  drawMore();
}, { rootMargin: "1500px" }).observe($("more"));

/** Desenha a lista. Com `least`, desenha ao menos essa quantidade, para manter a rolagem. */
function render(data, least = 0) {
  if (data.scan !== scan) {
    choices = new Map();
    thumbs = new Map();
  }
  scan = data.scan;
  groups = data.groups;
  drawn = 0;
  cards.clear();
  headers.clear();
  $("groups").replaceChildren();

  $("summary").textContent = groups.length
    ? `${plural(groups.length, "grupo", "grupos")} em ${plural(state.photos, "imagem", "imagens")}`
    : `${plural(state.photos, "imagem", "imagens")} na pasta`;
  $("summary").title = $("summary").textContent;
  $("where-path").firstChild.textContent = state.root;
  $("where-path").title = state.root;
  document.querySelector(`[name=level][value=${data.level}]`).checked = true;

  $("empty").hidden = groups.length > 0;
  $("dock").hidden = !groups.length;
  $("empty").textContent = !state.photos ? "Não há imagens nesta pasta."
    : data.level === "parecidas" ? "Nenhuma imagem repetida nesta pasta."
    : "Nada repetido neste nível. Tente juntar também as parecidas.";

  const box = $("failures");
  box.hidden = !state.failures.length;
  box.querySelector("summary").textContent =
    `${plural(state.failures.length, "arquivo não pôde ser lido e ficou", "arquivos não puderam ser lidos e ficaram")} de fora`;
  box.querySelector("ul").replaceChildren(...state.failures.map((f) => make("li", { textContent: f.path })));
  do drawMore(); while (drawn < Math.min(least, groups.length));
  refresh();
}

// ---------------------------------------------------------------- avisos

let toastTimer = 0;

function toast(text, problems = []) {
  clearTimeout(toastTimer);
  $("toast-text").replaceChildren(text);
  if (problems.length) {
    $("toast-text").append(make("ul", {}, ...problems.map((p) => make("li", { textContent: `${p.path}: ${p.why}` }))));
  } else {
    toastTimer = setTimeout(hideToast, 9000);
  }
  $("toast").hidden = false;
}

function hideToast() {
  clearTimeout(toastTimer);
  $("toast").hidden = true;
}

function tellRemoval(result) {
  const one = result.count === 1;
  const text = !result.count ? "Nenhuma imagem saiu da pasta."
    : state.useBin ? `${plural(result.count, "imagem foi", "imagens foram")} para a Lixeira (${bytes(result.freed)}). Se precisar, dá para restaurar por lá.`
    : `${plural(result.count, "imagem foi separada", "imagens foram separadas")} (${bytes(result.freed)}). ${one ? "Ela está" : "Elas estão"} em ${state.root}\\_DupFinder_removidas.`;
  toast(text, result.problems);
}

function complain(error) {
  if ($("results").hidden) {
    $("start-error").textContent = error.message;
  } else {
    if ($("viewer").open) $("viewer").close();
    toast(error.message);
  }
}

// ---------------------------------------------------------------- confirmação

function askRemoval() {
  const out = groups.flat().filter(isOut);
  const size = total(out);
  const emptied = groups.filter((group) => group.every(isOut)).length;
  const amount = plural(out.length, "imagem", "imagens");
  $("confirm-title").textContent = state.useBin ? `Mover ${amount} para a Lixeira?` : `Separar ${amount} em outra pasta?`;
  $("confirm-text").textContent = state.useBin
    ? `Isso libera ${bytes(size)} quando você esvaziar a Lixeira. Até lá, dá para restaurar.`
    : `Este disco não tem Lixeira, então nada será apagado: as imagens (${bytes(size)}) vão para a pasta _DupFinder_removidas, dentro da pasta escolhida.`;
  const similar = out.filter((photo) => photo.kind === "parecida").length;
  const warnings = [];
  if (similar) warnings.push(`${plural(similar, "delas é só parecida, não é cópia", "delas são só parecidas, não são cópias")}.`);
  if (emptied) warnings.push(`Em ${plural(emptied, "grupo", "grupos")} você selecionou todas as imagens, então não vai sobrar nenhuma.`);
  $("confirm-warning").hidden = !warnings.length;
  $("confirm-warning").textContent = warnings.join(" ");
  $("confirm-yes").textContent = state.useBin ? `Mover ${amount}` : `Separar ${amount}`;
  $("confirm-yes").onclick = async () => {
    $("confirm").close();
    try {
      await api("/api/remove", { scan, ids: out.map((photo) => photo.id) });
      follow();
    } catch (error) {
      complain(error);
    }
  };
  $("confirm").showModal();
  $("confirm-no").focus();
}

/** A remoção acontece sem sair da lista: a barra de baixo mostra o andamento. */
function busy(on) {
  if (on && !$("dock").classList.contains("busy")) $("out-count").shown = [0];
  $("dock").classList.toggle("busy", on);
  $("groups").inert = on;
  $("levels").disabled = on;
  $("again").disabled = on;
  if (!on) return $("dock").style.removeProperty("--done");
  $("dock").style.setProperty("--done", state.done / state.total);
  roll($("out-count"), [state.done], (n) => `${number(n)} de ${number(state.total)}`);
  $("out-count-label").textContent = state.useBin ? "indo para a Lixeira" : "sendo separadas";
}

// ---------------------------------------------------------------- comparação

let viewing = [];
let position = 0;
let sharp = new Map(); // endereço -> foto grande já carregada

function view(group) {
  viewing = group;
  $("strip").replaceChildren(...group.map((photo, i) => {
    const button = make("button", { type: "button" }, make("img", { src: picture("mini", photo), alt: photo.name }));
    button.onclick = () => showBig(i);
    return button;
  }));
}

function openViewer(group, index) {
  view(group);
  sharp = new Map();
  $("stage").classList.remove("near");
  const small = thumbs.get(group[index].id);
  small.style.viewTransitionName = "foto";
  smooth(async () => {
    small.style.viewTransitionName = "";
    $("big").style.viewTransitionName = "foto";
    $("viewer").showModal();
    $("stage").focus();
    showBig(index);
    // A miniatura já está no navegador, então isto é quase imediato.
    await Promise.race([$("big").decode().catch(() => {}), new Promise((done) => setTimeout(done, 200))]);
  }).finally(() => { $("big").style.viewTransitionName = ""; });
}

function closeViewer() {
  const small = thumbs.get(viewing[position].id);
  $("big").style.viewTransitionName = "foto";
  smooth(() => {
    $("big").style.viewTransitionName = "";
    $("viewer").close();
    if (!small?.isConnected) return;
    small.scrollIntoView({ block: "nearest" });
    small.style.viewTransitionName = "foto";
  }).finally(() => { if (small) small.style.viewTransitionName = ""; });
}

/** Começa pela miniatura e troca pela foto nítida quando ela estiver pronta. */
function loadSharp(photo) {
  const address = picture("foto", photo);
  if (!sharp.has(address)) {
    const image = new Image();
    image.src = address;
    const entry = { ready: false };
    entry.loading = image.decode().then(() => { entry.ready = true; entry.image = image; }, () => {});
    sharp.set(address, entry);
  }
  return sharp.get(address);
}

function showBig(index) {
  position = (index + viewing.length) % viewing.length;
  const photo = viewing[position];
  const address = picture("foto", photo);
  const entry = loadSharp(photo);
  const big = $("big");
  $("stage").style.setProperty("--ratio", photo.width / photo.height);
  big.alt = photo.name;
  if (big.getAttribute("src") !== address) big.src = entry.ready ? address : picture("mini", photo);
  entry.loading.then(() => {
    if (entry.ready && viewing[position] === photo && big.getAttribute("src") !== address) big.src = address;
  });

  $("big-note").textContent = "";
  $("big-name").textContent = photo.name;
  $("big-meta").textContent = `${meta(photo)}, ${new Date(photo.date).toLocaleDateString("pt-BR")}`;
  $("big-reason").textContent = reason(photo);
  $("big-fate").textContent = fate(photo);
  $("big-fate").classList.toggle("out", isOut(photo));
  $("big-toggle").replaceChildren(isOut(photo) ? "Manter esta" : "Selecionar para sair", make("kbd", { textContent: "D" }));
  [...$("strip").children].forEach((button, i) => {
    button.setAttribute("aria-current", i === position);
    button.classList.toggle("out", isOut(viewing[i]));
  });
  $("strip").children[position].scrollIntoView({ block: "nearest", inline: "nearest" });
  for (const step of [1, -1]) loadSharp(viewing[(position + step + viewing.length) % viewing.length]);
}

function toggleBig() {
  const photo = viewing[position];
  decide([photo], !isOut(photo));
  showBig(position);
}

function aim(event) {
  const big = $("big");
  const box = $("stage").getBoundingClientRect();
  const x = ((event.clientX - box.left - (box.width - big.offsetWidth) / 2) / big.offsetWidth) * 100;
  const y = ((event.clientY - box.top - (box.height - big.offsetHeight) / 2) / big.offsetHeight) * 100;
  big.style.transformOrigin = `${x}% ${y}%`;
}

$("stage").onclick = (event) => { if (cut) return; aim(event); $("stage").classList.toggle("near"); };
$("stage").onmousemove = (event) => { if ($("stage").classList.contains("near")) aim(event); };
$("big-toggle").onclick = toggleBig;
$("big-close").onclick = closeViewer;
$("big-reveal").onclick = () => api("/api/reveal", { scan, id: viewing[position].id }).catch(complain);
$("viewer").oncancel = (event) => { event.preventDefault(); if (cut) stopCrop(); else closeViewer(); };
$("viewer").onkeydown = (event) => {
  if (cut) return nudge(event);
  if (event.ctrlKey || event.altKey || event.metaKey) return;
  if (event.key.toLowerCase() === "d") { if (!event.repeat) toggleBig(); }
  else if (event.key === "ArrowRight") showBig(position + 1);
  else if (event.key === "ArrowLeft") showBig(position - 1);
  else if (event.key === " " && !$("big-buttons").contains(event.target)) toggleBig();
  else return;
  event.preventDefault();
  if (!$("big-buttons").contains(event.target)) $("stage").focus();
};

// ---------------------------------------------------------------- corte

let cut = null; // { photo, rules, ratio, base, left, top, right, bottom, saving }, em pontos da imagem

const isWhole = () => cut.right - cut.left === cut.photo.width && cut.bottom - cut.top === cut.photo.height;
const clamp = (value, low, high) => Math.min(Math.max(value, low), high);

/** Atualiza a lista depois de uma edição, sem sair da imagem aberta. */
async function reload(id) {
  state = await api("/api/state");
  const data = await api("/api/groups");
  const top = scrollY;
  $("groups").classList.add("still");
  render(data, drawn);
  scrollTo(0, top);
  if (!$("viewer").open) return;
  const group = groups.find((photos) => photos.some((photo) => photo.id === id));
  if (!group) return $("viewer").close();
  view(group);
  showBig(group.findIndex((photo) => photo.id === id));
}

async function startCrop() {
  const photo = viewing[position];
  $("big-crop").disabled = true;
  try {
    const rules = await api("/api/crop-rules", { scan, id: photo.id });
    if (viewing[position] !== photo || !$("viewer").open) return;
    const whole = { left: 0, top: 0, right: photo.width, bottom: photo.height };
    cut = { photo, rules, ratio: 0, base: whole, ...whole };
    lockRatio("");
    const ratio = photo.width / photo.height;
    $("cut-left").hidden = $("cut-right").hidden = ratio < 3.15 || ratio > 3.7;
    $("cut-note").textContent = "";
    // Texto fixo: se mudasse de tamanho durante o arrasto, a imagem sairia do lugar.
    const step = Math.max(rules.x, rules.y);
    $("cut-info").textContent = "Arraste sobre a imagem para escolher a parte que fica. "
      + (step > 1 ? `Para não perder qualidade, este JPEG encaixa de ${step} em ${step} pontos. ` : "")
      + `Se substituir, a original vai para ${state.useBin ? "a Lixeira" : "a pasta _DupFinder_removidas"}.`;
    $("stage").classList.remove("near");
    switchCrop(true);
    $("cut").focus({ focusVisible: false });
  } catch (error) {
    $("big-note").textContent = error.message;
  } finally {
    $("big-crop").disabled = false;
  }
}

function switchCrop(on) {
  $("viewer").classList.toggle("cropping", on);
  $("cropper").hidden = $("crop-panel").hidden = !on;
  $("panel").hidden = on;
  $("loupe").hidden = true;
  if (on) placeCut();
}

function stopCrop() {
  if (cut?.saving) return;
  cut = null;
  switchCrop(false);
  $("stage").focus();
}

function placeCut() {
  const { photo, left, top, right, bottom } = cut;
  const percent = { l: left / photo.width, r: right / photo.width, t: top / photo.height, b: bottom / photo.height };
  for (const [name, value] of Object.entries(percent)) $("cropper").style.setProperty(`--${name}`, `${value * 100}%`);
  const whole = isWhole();
  $("cut").classList.toggle("whole", whole);
  $("cut-size").textContent = `${right - left} × ${bottom - top}`;
  $("cut-copy").disabled = $("cut-replace").disabled = whole || Boolean(cut.saving);
}

/** Encaixa no passo que a imagem permite, sempre para fora, para não comer o que foi escolhido. */
function setCut(box, keepSize = false) {
  const { photo, rules } = cut;
  let { left, top, right, bottom } = Object.fromEntries(Object.entries(box).map(([k, v]) => [k, Math.round(v)]));
  const [width, height] = [right - left, bottom - top];
  if (rules.xEnd) right = photo.width - Math.floor((photo.width - right) / rules.x) * rules.x;
  else left = Math.floor(left / rules.x) * rules.x;
  if (rules.yEnd) bottom = photo.height - Math.floor((photo.height - bottom) / rules.y) * rules.y;
  else top = Math.floor(top / rules.y) * rules.y;
  if (keepSize) {
    if (rules.xEnd) left = right - width; else right = left + width;
    if (rules.yEnd) top = bottom - height; else bottom = top + height;
  }
  cut.base = { left, top, right, bottom };
  Object.assign(cut, cut.base);
  placeCut();
}

function lockRatio(name) {
  const [across, down] = name === "original" ? [cut.photo.width, cut.photo.height] : name.split("/");
  cut.ratio = name ? across / down : 0; // 0 é livre
  for (const button of $("ratios").querySelectorAll("button")) button.ariaPressed = button.dataset.ratio === name;
}

/** Trava a proporção e encaixa a maior área possível dentro do que já estava escolhido. */
function pickRatio(name) {
  if (!cut || cut.saving) return;
  lockRatio(name);
  const { photo, base, ratio, rules: { smallest } } = cut;
  if (!ratio) return;
  const least = Math.max(smallest, smallest * ratio);
  const wide = Math.min(Math.max(Math.min(base.right - base.left, (base.bottom - base.top) * ratio), least), photo.width, photo.height * ratio);
  const width = Math.round(wide);
  const height = Math.min(Math.round(wide / ratio), photo.height);
  const left = Math.round(clamp((base.left + base.right - width) / 2, 0, photo.width - width));
  const top = Math.round(clamp((base.top + base.bottom - height) / 2, 0, photo.height - height));
  setCut({ left, top, right: left + width, bottom: top + height }, true);
  cut.base = base; // trocar de proporção várias vezes não vai encolhendo a área
}

/** Tamanho novo na proporção travada. O canto ou o lado oposto ao que está sendo puxado fica parado. */
function inRatio(side, from, x, y) {
  const { photo, ratio, rules } = cut;
  const [l, t, r, b] = ["l", "t", "r", "b"].map((letter) => side.includes(letter));
  const least = Math.max(rules.smallest, rules.smallest * ratio);
  const across = l ? from.right - x : r ? x - from.left : 0;
  const down = t ? from.bottom - y : b ? y - from.top : 0;
  const roomX = l ? from.right : r ? photo.width - from.left : photo.width;
  const roomY = t ? from.bottom : b ? photo.height - from.top : photo.height;
  const wide = Math.min(Math.max(across, down * ratio, least), roomX, roomY * ratio);
  const width = Math.round(wide);
  const height = Math.min(Math.round(wide / ratio), roomY);
  const left = clamp(l || (!r && rules.xEnd) ? from.right - width : from.left, 0, photo.width - width);
  const top = clamp(t || (!b && rules.yEnd) ? from.bottom - height : from.top, 0, photo.height - height);
  return { left, top, right: left + width, bottom: top + height };
}

function moveCut(from, dx, dy) {
  const { photo } = cut;
  dx = clamp(dx, -from.left, photo.width - from.right);
  dy = clamp(dy, -from.top, photo.height - from.bottom);
  setCut({ left: from.left + dx, right: from.right + dx, top: from.top + dy, bottom: from.bottom + dy }, true);
}

// Vale começar na margem em volta da imagem: assim dá para pegar o canto sem mirar.
$("stage").onpointerdown = (event) => {
  if (event.button || !cut || cut.saving) return;
  event.preventDefault();
  const { photo, rules: { smallest } } = cut;
  const area = $("cropper").getBoundingClientRect();
  const at = (e) => [
    clamp(((e.clientX - area.left) / area.width) * photo.width, 0, photo.width),
    clamp(((e.clientY - area.top) / area.height) * photo.height, 0, photo.height),
  ];
  const { left, top, right, bottom } = cut;
  const [x0, y0] = at(event);
  // Com a imagem inteira escolhida, arrastar desenha a área, como no Lightshot.
  const side = event.target.dataset.side ?? (event.target.id === "cut" && !isWhole() ? "move" : "new");
  const smallX = Math.min(smallest, photo.width);
  const smallY = Math.min(smallest, photo.height);
  $("stage").setPointerCapture(event.pointerId);
  $("cut").focus({ focusVisible: false });
  $("stage").onpointermove = (e) => {
    const [x, y] = at(e);
    if (side === "move") return moveCut({ left, top, right, bottom }, x - x0, y - y0);
    if (side === "new") {
      if (Math.hypot(e.clientX - event.clientX, e.clientY - event.clientY) < 5) return;
      const x1 = clamp(x0, 0, photo.width - smallX);
      const y1 = clamp(y0, 0, photo.height - smallY);
      if (cut.ratio) {
        const corner = (x < x0 ? "l" : "r") + (y < y0 ? "t" : "b");
        const start = { left: Math.round(x1), right: Math.round(x1), top: Math.round(y1), bottom: Math.round(y1) };
        setCut(inRatio(corner, start, x, y), true);
      } else setCut({
        left: Math.min(x1, x), right: Math.max(x1 + smallX, x0, x),
        top: Math.min(y1, y), bottom: Math.max(y1 + smallY, y0, y),
      });
    } else if (cut.ratio) {
      setCut(inRatio(side, { left, top, right, bottom }, x, y), true);
    } else {
      setCut({
        left: side.includes("l") ? Math.min(x, right - smallX) : left,
        right: side.includes("r") ? Math.max(x, left + smallX) : right,
        top: side.includes("t") ? Math.min(y, bottom - smallY) : top,
        bottom: side.includes("b") ? Math.max(y, top + smallY) : bottom,
      });
    }
    magnify(e, side === "new" ? (x < x0 ? "l" : "r") + (y < y0 ? "t" : "b") : side, x, y);
  };
  $("stage").onpointerup = $("stage").onpointercancel = () => {
    $("stage").onpointermove = $("stage").onpointerup = $("stage").onpointercancel = null;
    $("loupe").hidden = true;
  };
};

/** Lupa perto do ponteiro: a imagem aparece reduzida, e a borda precisa cair no ponto certo. */
function magnify(event, side, x, y) {
  const { image } = loadSharp(cut.photo);
  const loupe = $("loupe");
  loupe.hidden = !image;
  if (!image) return;
  const cx = side.includes("l") ? cut.left : side.includes("r") ? cut.right : x;
  const cy = side.includes("t") ? cut.top : side.includes("b") ? cut.bottom : y;
  const zoom = 5;
  const reach = loupe.width / zoom / 2;
  const put = (value, center) => (value - center + reach) * zoom;
  const pen = loupe.getContext("2d");
  pen.imageSmoothingEnabled = false;
  pen.fillStyle = "#000";
  pen.fillRect(0, 0, loupe.width, loupe.height);
  pen.drawImage(image, put(0, cx), put(0, cy), cut.photo.width * zoom, cut.photo.height * zoom);
  const [l, t, r, b] = [put(cut.left, cx), put(cut.top, cy), put(cut.right, cx), put(cut.bottom, cy)];
  pen.fillStyle = "rgb(0 0 0 / 0.62)";
  const outside = new Path2D();
  outside.rect(0, 0, loupe.width, loupe.height);
  outside.rect(l, t, r - l, b - t);
  pen.fill(outside, "evenodd");
  pen.strokeStyle = "#fff";
  pen.strokeRect(l, t, r - l, b - t);
  const box = $("stage").getBoundingClientRect();
  const [px, py] = [event.clientX - box.left, event.clientY - box.top];
  const gap = 26;
  loupe.style.left = `${px + gap + loupe.width > box.width ? px - gap - loupe.width : px + gap}px`;
  loupe.style.top = `${py + gap + loupe.height > box.height ? py - gap - loupe.height : py + gap}px`;
}

function nudge(event) {
  if (event.key.toLowerCase() === "p" && !event.ctrlKey && !event.altKey && !event.metaKey) {
    event.preventDefault();
    const names = [...$("ratios").querySelectorAll("button")];
    const now = names.findIndex((button) => button.ariaPressed === "true");
    return pickRatio(names[(now + (event.shiftKey ? names.length - 1 : 1)) % names.length].dataset.ratio);
  }
  const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
  if (!step || cut.saving || document.activeElement !== $("cut")) return;
  event.preventDefault();
  const { photo, rules, left, top, right, bottom } = cut;
  const [dx, dy] = [step[0] * rules.x, step[1] * rules.y];
  if (!event.shiftKey) return moveCut({ left, top, right, bottom }, dx, dy);
  if (cut.ratio) {
    const [endX, endY] = [rules.xEnd ? "l" : "r", rules.yEnd ? "t" : "b"];
    const x = rules.xEnd ? left - dx : right + dx;
    const y = rules.yEnd ? top - dy : bottom + dy;
    return setCut(inRatio(dx ? endX : endY, { left, top, right, bottom }, x, y), true);
  }
  // Muda o lado que a imagem deixa livre; o outro está preso ao passo do JPEG.
  const grow = (low, high, by, end, size) => end
    ? [clamp(low - by, 0, high - rules.smallest), high] : [low, clamp(high + by, low + rules.smallest, size)];
  const [l, r] = grow(left, right, dx, rules.xEnd, photo.width);
  const [t, b] = grow(top, bottom, dy, rules.yEnd, photo.height);
  setCut({ left: l, right: r, top: t, bottom: b });
}

async function saveCrop(replace) {
  const { photo, left, top, right, bottom } = cut;
  const button = $(replace ? "cut-replace" : "cut-copy");
  const label = button.textContent;
  cut.saving = true;
  button.textContent = "Salvando…";
  $("cut-note").textContent = "";
  $("cut-left").disabled = $("cut-right").disabled = $("cut-cancel").disabled = true;
  placeCut();
  let result;
  try {
    result = await api("/api/crop", { scan, id: photo.id, box: [left, top, right, bottom], replace });
  } catch (error) {
    $("cut-note").textContent = error.message;
  }
  button.textContent = label;
  $("cut-left").disabled = $("cut-right").disabled = $("cut-cancel").disabled = false;
  cut.saving = false;
  if (!result) return placeCut();
  choices.set(result.id, false); // acabou de ser editada: não entra em "Marcar também as parecidas"
  thumbs.delete(result.id);
  stopCrop();
  try {
    await reload(result.id);
    $("big-note").textContent = !replace ? `Corte salvo como ${result.name}.`
      : result.left ? `Imagem cortada. A original ficou na pasta com o nome ${result.left}.`
      : `Imagem cortada. A original está ${state.useBin ? "na Lixeira" : "na pasta _DupFinder_removidas"}.`;
  } catch (error) {
    complain(error);
  }
}

$("big-crop").onclick = startCrop;
$("cut-cancel").onclick = stopCrop;
$("cut-copy").onclick = () => saveCrop(false);
$("cut-replace").onclick = () => saveCrop(true);

/** Depois de um clique, as setas do teclado voltam a valer para a área do corte. */
const backToCut = (event) => { if (event.detail) $("cut").focus({ focusVisible: false }); };

function pickMonitor(event, left) {
  const { width, height } = cut.photo;
  if (Math.abs(cut.ratio / (width / 2 / height) - 1) > 0.002) lockRatio("");
  setCut({ left, top: 0, right: left + width / 2, bottom: height });
  backToCut(event);
}
$("cut-left").onclick = (event) => pickMonitor(event, 0);
$("cut-right").onclick = (event) => pickMonitor(event, cut.photo.width / 2);
$("ratios").onclick = (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  pickRatio(button.dataset.ratio);
  backToCut(event);
};

// ---------------------------------------------------------------- outro programa

let outside = false;

$("big-open").onclick = async () => {
  try {
    await api("/api/open", { scan, id: viewing[position].id });
    outside = true;
    $("big-note").textContent = "Abri no app padrão. Se você salvar mudanças lá, elas aparecem aqui quando você voltar.";
  } catch (error) {
    $("big-note").textContent = error.message;
  }
};

addEventListener("focus", async () => {
  if (!outside || cut || !showing("results")) return;
  try {
    const { changed } = await api("/api/refresh", { scan });
    if (!changed.length) return;
    for (const id of changed) {
      thumbs.delete(id);
      choices.set(id, false);
    }
    await reload(viewing[position]?.id);
    if ($("viewer").open) $("big-note").textContent = "Imagem atualizada com as mudanças feitas fora daqui.";
  } catch (error) {
    complain(error);
  }
});

// ---------------------------------------------------------------- telas

const showing = (screen) => !$(screen).hidden;

function show(screen) {
  for (const id of ["start", "reading", "results"]) $(id).hidden = id !== screen;
}

function showProgress(title) {
  $("cancel").hidden = state.phase === "apagando";
  $("reading-title").textContent = title;
  $("bar").classList.toggle("waiting", !state.total);
  $("bar").style.setProperty("--done", state.total ? state.done / state.total : 0);
  if (state.total) $("bar").ariaValueNow = Math.round((100 * state.done) / state.total);
  else $("bar").removeAttribute("aria-valuenow");
  $("reading-text").textContent = state.total ? `${number(state.done)} de ${number(state.total)}`
    : state.phase === "lendo" ? "Procurando arquivos" : "Comparando";
  if (!showing("reading")) smooth(() => show("reading"));
}

let removing = false;

async function follow() {
  try {
    state = await api("/api/state");
    showSent();
    const title = {
      lendo: "Lendo as imagens",
      conferindo: "Conferindo de perto as repetidas",
      apagando: "Tirando as imagens da pasta",
    }[state.phase];
    if (state.phase === "apagando" && showing("results")) {
      removing = true;
      busy(true);
      setTimeout(follow, 150);
    } else if (title) {
      showProgress(title);
      setTimeout(follow, 200);
    } else if (state.phase === "pronto") {
      const data = await api("/api/groups");
      if (showing("results")) {
        busy(false);
        await slide(() => render(data, drawn));
      } else {
        $("groups").classList.remove("still");
        await smooth(() => { show("results"); render(data); scrollTo(0, 0); });
      }
      if (state.removal && removing) tellRemoval(state.removal);
      removing = false;
    } else {
      $("start-error").textContent = state.error;
      if (state.root) $("root").value = state.root;
      await smooth(() => show("start"));
    }
  } catch (error) {
    busy(false);
    if (!showing("results")) show("start");
    complain(error);
  }
}

$("pick").onclick = async () => {
  $("pick").disabled = true;
  try {
    const { path } = await api("/api/pick", { start: $("root").value });
    if (path) $("root").value = path;
    $("start-error").textContent = "";
  } catch (error) {
    complain(error);
  } finally {
    $("pick").disabled = false;
  }
};

$("scan-form").onsubmit = async (event) => {
  event.preventDefault();
  try {
    await api("/api/scan", { root: $("root").value, recursive: $("recursive").checked });
    follow();
  } catch (error) {
    complain(error);
  }
};

$("cancel").onclick = () => api("/api/cancel", {}).catch(complain);
$("again").onclick = () => {
  $("root").value = state.root;
  $("start-error").textContent = "";
  hideToast();
  smooth(() => { show("start"); scrollTo(0, 0); });
};
$("remove").onclick = askRemoval;
$("confirm-no").onclick = () => $("confirm").close();
$("accept-all").onclick = () => decide(groups.flat().filter(undecided), true);
$("toast-close").onclick = hideToast;
$("levels").onchange = async (event) => {
  $("levels").disabled = true;
  $("groups").classList.add("waiting");
  hideToast();
  try {
    state = await api("/api/level", { level: event.target.value });
    const data = await api("/api/groups");
    await slide(() => {
      $("groups").classList.remove("waiting");
      render(data);
      scrollTo(0, 0);
    });
  } catch (error) {
    complain(error);
  } finally {
    $("levels").disabled = false;
    $("groups").classList.remove("waiting");
  }
};

follow();
