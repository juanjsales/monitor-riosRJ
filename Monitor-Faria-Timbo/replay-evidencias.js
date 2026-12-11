/* Replays documentais. A janela de um pluviômetro não é uma série horária. */
function selectedEvidence() {
  return state.mode === "history" ? state.evidence?.events.find(item => item.id === state.caseId) : null;
}

const evidenceClock = new Intl.DateTimeFormat("pt-BR", {
  timeZone: "America/Sao_Paulo", hour: "2-digit", minute: "2-digit"
});
const localClock = stamp => evidenceClock.format(new Date(stamp));
const markLabels = {
  occurrence: "Hora da ocorrência",
  publication: "Hora da publicação",
  official: "Hora do ato oficial"
};

function evidenceLink(url, text) {
  const link = document.createElement("a");
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener";
  link.textContent = text;
  return link;
}

function seekEvidence(stamp) {
  const event = selectedEvidence();
  if (!event) return;
  const start = Date.parse(event.from);
  const elapsed = stamp - start;
  state.evidenceInstant = stamp;
  el("evidenceCursor").value = elapsed / 60000;
  el("evidenceTime").textContent = time.format(new Date(stamp));
  const portion = elapsed / (Date.parse(event.through) - start) * 100;
  for (const cursor of el("evidenceTracks").querySelectorAll(".cursor")) cursor.style.left = portion + "%";
  draw(performance.now());
}

function writeEvidenceList(id, entries) {
  const parent = el(id);
  parent.replaceChildren();
  for (const entry of entries) {
    const li = document.createElement("li");
    li.append(entry);
    parent.append(li);
  }
}

function jumpEvidence(stamp, text) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = text;
  button.onclick = () => {
    stop();
    seekEvidence(Date.parse(stamp));
  };
  return button;
}

function drawEvidenceTracks(event, percent) {
  const tracks = el("evidenceTracks");
  tracks.replaceChildren();
  const track = label => {
    const title = document.createElement("span");
    title.textContent = label;
    const row = document.createElement("div");
    row.className = "track";
    tracks.append(title, row);
    return row;
  };
  const rain = track("Janela de chuva");
  const band = document.createElement("span");
  band.className = "band";
  band.style.left = percent(event.rain.from) + "%";
  band.style.width = (percent(event.rain.through) - percent(event.rain.from)) + "%";
  band.title = "Janela de acumulação em pluviômetros";
  rain.append(band);
  const tide = track("Maré prevista");
  const occurrences = track("Registros com hora");
  for (const [row, entries, isEvent] of [[tide, event.tides, false], [occurrences, event.marks, true]]) {
    for (const [stamp, value, kind, precision] of entries) {
      if (!stamp) continue;
      const button = jumpEvidence(stamp, "");
      button.className = "marker" + (isEvent ? " event-mark" : "");
      button.style.left = percent(stamp) + "%";
      button.title = isEvent ? localClock(stamp) + " · " + markLabels[precision] + " · " + value :
        localClock(stamp) + " · " + kind + " · " + value + " m";
      button.setAttribute("aria-label", button.title);
      row.append(button);
    }
  }
  for (const row of [rain, tide, occurrences]) {
    const cursor = document.createElement("span");
    cursor.className = "cursor";
    row.append(cursor);
  }
}

function loadEvidence(event) {
  const start = Date.parse(event.from), end = Date.parse(event.through);
  const percent = stamp => (Date.parse(stamp) - start) / (end - start) * 100;
  el("evidenceTitle").textContent = event.label;
  el("evidenceCursor").max = (end - start) / 60000;
  el("evidenceStart").textContent = localClock(event.from);
  el("evidenceEnd").textContent = time.format(new Date(event.through));
  el("evidenceRainWindow").textContent = time.format(new Date(event.rain.from)) + " → " +
    time.format(new Date(event.rain.through));
  writeEvidenceList("evidenceRain", [
    ...event.rain.stations.map(([station, mm]) => station + " · " + formatMM(mm)),
    evidenceLink(event.rain.source, "Fonte e janela dos pluviômetros"),
    ...(event.rain.antecedent ? [event.rain.antecedent] : [])
  ]);
  writeEvidenceList("evidenceTides", [
    ...event.tides.map(([stamp, height, kind]) => jumpEvidence(stamp, localClock(stamp) + " · " +
      height.toLocaleString("pt-BR", {minimumFractionDigits: 2}) + " m · " + kind)),
    evidenceLink(state.evidence.tide_source, "Reprodução da tábua de 2026"),
    evidenceLink(state.evidence.tide_index, "Catálogo do CHM")
  ]);
  writeEvidenceList("evidenceEvents", event.marks.map(([stamp, title, url, precision]) => {
    const item = document.createDocumentFragment();
    item.append(stamp ? jumpEvidence(stamp, localClock(stamp) + " · " + markLabels[precision]) :
      "Horário desconhecido · ", url ? evidenceLink(url, title) : title);
    return item;
  }));
  el("evidenceLocal").textContent = event.summary;
  el("evidenceCross").textContent = event.comparison;
  el("evidenceCompare").textContent = state.evidence.comparison;
  drawEvidenceTracks(event, percent);
  seekEvidence(Date.parse(event.focus));
}

function bindEvidenceControls() {
  el("replayCase").onchange = event => {
    stop();
    state.caseId = event.target.value;
    const episode = selectedEvidence();
    if (episode) loadEvidence(episode);
    update();
  };
  el("evidenceCursor").oninput = event => {
    stop();
    const episode = selectedEvidence();
    if (episode) seekEvidence(Date.parse(episode.from) + Number(event.target.value) * 60000);
  };
  el("evidencePlay").onclick = () => {
    if (timer) {
      stop();
      return;
    }
    const event = selectedEvidence();
    if (!event) return;
    const end = Date.parse(event.through);
    if (state.evidenceInstant >= end) seekEvidence(Date.parse(event.from));
    el("evidencePlay").textContent = "Pausar";
    timer = setInterval(() => {
      seekEvidence(Math.min(end, state.evidenceInstant + 30 * 60000));
      if (state.evidenceInstant >= end) stop();
    }, 480);
  };
}
