/* Body's assistant panel (BODY-ASISTENTE-ASPECTO-LOTES-1, agent-ui-v2 from Lotes b0be7b38). Plain
   hand-written JS, no build step. Talks to POST /asistente/preguntar and reads its text/event-stream
   body with a ReadableStream reader (not EventSource -- it cannot POST). The model's answer is never
   written as raw markup: every answer is built as DOM nodes via textContent, and this file never
   assigns raw HTML to an element or calls eval (tests/test_asistente_panel.py's AssistantJsSafetyTest). */
(function () {
  "use strict";

  // BODY-AGENTE-ADJUNTOS-1 ruling A: the downscale itself is body/static/imagen_reducir.js's own
  // window.bodyReencodeImagen, loaded by base.html before this file -- this panel only calls it.

  var btnEl = document.getElementById("asis-btn");
  var panelEl = document.getElementById("asis-panel");
  if (!btnEl || !panelEl) return;

  var dotEl = btnEl.querySelector(".asis-dot");
  var rielEl = document.getElementById("asis-riel");
  var rielBtn = document.getElementById("asis-riel-btn");
  var resizeEl = document.getElementById("asis-resize");
  var sizeBtn = document.getElementById("asis-size");
  var sizeIconoRight = document.getElementById("asis-size-icono-right");
  var sizeIconoLeft = document.getElementById("asis-size-icono-left");
  var nuevaBtn = document.getElementById("asis-nueva");
  var historialBtn = document.getElementById("asis-historial");
  var vistaHistorialEl = document.getElementById("asis-vista-historial");
  var cuotaEl = document.getElementById("asis-cuota");
  var cerrarBtn = document.getElementById("asis-cerrar");
  var mensajesEl = document.getElementById("asis-mensajes");
  var vivoEl = document.getElementById("asis-vivo");
  var formEl = document.getElementById("asis-form");
  var inputEl = document.getElementById("asis-input");
  var enviarBtn = formEl ? formEl.querySelector(".asis-enviar") : null;
  var vozBtn = document.getElementById("asis-voz");
  var vozIconoReposo = document.getElementById("asis-voz-icono-reposo");
  var vozIconoGrabando = document.getElementById("asis-voz-icono-grabando");
  var vozEstadoEl = document.getElementById("asis-voz-estado");
  var cronometroEl = document.getElementById("asis-cronometro");
  var adjuntarBtn = document.getElementById("asis-adjuntar");
  var adjuntarInput = document.getElementById("asis-adjuntar-input");
  var adjuntosEl = document.getElementById("asis-adjuntos");
  var adjuntosEstadoEl = document.getElementById("asis-adjuntos-estado");

  var i18n = { herramientas: {}, errores: {}, voz: {}, adjuntos: {}, tamano: {} };
  try {
    var raw = document.getElementById("asis-i18n");
    if (raw) i18n = JSON.parse(raw.textContent || "{}");
  } catch (e) {}
  i18n.herramientas = i18n.herramientas || {};
  i18n.errores = i18n.errores || {};
  i18n.voz = i18n.voz || {};
  i18n.adjuntos = i18n.adjuntos || {};
  i18n.tamano = i18n.tamano || {};
  i18n.pensando = i18n.pensando || "…";
  i18n.como = i18n.como || "{n}|{n}";
  i18n.reintentar = i18n.reintentar || "";
  i18n.titulo = i18n.titulo || "";
  var LANG = (document.documentElement.getAttribute("lang") || "es").slice(0, 2);

  // ---- small storage helpers: every read/write in try/catch, the panel works without either ----
  function leerLS(clave) {
    try { return localStorage.getItem(clave); } catch (e) { return null; }
  }
  function guardarLS(clave, valor) {
    try { localStorage.setItem(clave, valor); } catch (e) {}
  }
  function leerConversacionId() {
    try {
      var v = sessionStorage.getItem("body.asis.conversacion_id");
      return v ? Number(v) : null;
    } catch (e) { return null; }
  }
  function guardarConversacionId(id) {
    try { sessionStorage.setItem("body.asis.conversacion_id", String(id)); } catch (e) {}
  }
  function limpiarConversacionId() {
    try { sessionStorage.removeItem("body.asis.conversacion_id"); } catch (e) {}
  }

  // ---- geometry (README section 2 / ruling 12): one breakpoint, 1024px -------------------------
  var panelAbierto = false;
  var trabajando = false;
  var sinVer = false;
  var scrollGuardado = 0;
  var TAMANOS = ["lado", "amplio", "completo"];
  var tamano = leerLS("body:asistente-tamano") || "lado";
  if (TAMANOS.indexOf(tamano) === -1) tamano = "lado";
  var anchoPx = Number(leerLS("body:asistente-ancho")) || 400;
  var ANCHO_PANEL_MINIMO = 400;
  var ANCHO_PAGINA_MINIMO = 480;

  function esMovil() {
    return window.matchMedia("(max-width:1023.98px)").matches;
  }
  function anchoNav() {
    if (esMovil()) return 0;
    try {
      var v = getComputedStyle(document.documentElement).getPropertyValue("--asis-nav-ancho");
      var n = parseFloat(v);
      return isFinite(n) ? n : 0;
    } catch (e) { return 0; }
  }
  // The docked panel's own range: 400 .. min(half the window, window - nav - 480). When max < min
  // the page and the panel do not both fit, and the panel overlays the page at 400px instead.
  function rango() {
    var vw = window.innerWidth;
    return { min: ANCHO_PANEL_MINIMO, max: Math.floor(Math.min(vw * 0.5, vw - anchoNav() - ANCHO_PAGINA_MINIMO)) };
  }
  function cabeAcoplado() {
    var r = rango();
    return r.max >= r.min;
  }
  function clampAncho(px) {
    var r = rango();
    return Math.round(Math.min(Math.max(px, r.min), Math.max(r.max, r.min)));
  }
  // Does the open panel cover the page? The phone sheet, "completo" and the 400px overlay do; the
  // docked column does not (aria-modal is set only while it genuinely covers -- ruling 12).
  function cubre() {
    return esMovil() || tamano === "completo" || !cabeAcoplado();
  }

  function siguienteTamano(t) {
    if (t === "completo") return "lado";
    if (t === "lado") return "amplio";
    return "completo";
  }
  function etiquetaSiguienteTamano(t) {
    var sig = siguienteTamano(t);
    return sig === "lado" ? i18n.tamano.panel_lateral : sig === "amplio" ? i18n.tamano.panel_ancho : i18n.tamano.pantalla_completa;
  }

  function actualizarDot() {
    var aviso = trabajando || sinVer;
    if (dotEl) dotEl.hidden = !aviso;
  }

  function medirBoton() {
    try {
      var h = btnEl.getBoundingClientRect().height || 48;
      document.documentElement.style.setProperty("--asis-pad", (h + 16) + "px");
    } catch (e) {}
  }

  function iconoTamano() {
    if (!sizeIconoRight || !sizeIconoLeft) return;
    var completo = tamano === "completo";
    sizeIconoRight.hidden = completo;
    sizeIconoLeft.hidden = !completo;
  }

  // BODY-ANCHO-MEDIO-1 ruling 1: a closed assistant never moves the page AT THE WIDTHS WHERE IT
  // CANNOT DOCK (below 1024px, esMovil()) -- there this removes --asis-mr and
  // html[data-asis-acoplado] (never a bare "0px") so body.css's plain `main{margin:0 auto}`
  // governs and the page stays centred (the measured 769-1023px bug). From 1024px the two
  // pre-existing desktop states are unchanged (ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 10 /
  // BODY-ASISTENTE-ASPECTO-LOTES-1 ruling 3/12): closed still reserves the rail's own MEASURED
  // width (the rail still shows then and would otherwise sit under the page's own right edge),
  // and an open panel reserves its own width only while docked (full/overlay keep the page's own
  // width behind them, so those two remove it same as the mobile branch). The ONLY writer of
  // --asis-mr and of html[data-asis-acoplado] (both read by body.css's own `main` rule). Runs on
  // open, on close, on resize and at first load (aplicarTamano/cerrar/the resize listener/the
  // init block below all call this instead of writing either themselves).
  function actualizarMargen(px) {
    var raiz = document.documentElement;
    if (esMovil()) {
      raiz.removeAttribute("data-asis-acoplado");
      raiz.style.removeProperty("--asis-mr");
      return;
    }
    if (!panelAbierto) {
      var anchoRiel = 0;
      if (rielEl && !rielEl.hidden) {
        try { anchoRiel = rielEl.getBoundingClientRect().width || 0; } catch (e) {}
      }
      raiz.style.setProperty("--asis-mr", anchoRiel + "px");
      raiz.setAttribute("data-asis-acoplado", "");
      return;
    }
    var esCompleto = tamano === "completo";
    var acoplado = !esCompleto && cabeAcoplado();
    if (!acoplado) {
      raiz.removeAttribute("data-asis-acoplado");
      raiz.style.removeProperty("--asis-mr");
      return;
    }
    raiz.style.setProperty("--asis-mr", px + "px");
    raiz.setAttribute("data-asis-acoplado", "");
  }

  function aplicarTamano() {
    var raiz = document.documentElement.style;
    panelEl.setAttribute("data-tamano", esMovil() ? "lado" : tamano);
    if (esMovil()) {
      if (sizeBtn) sizeBtn.hidden = true;
      if (resizeEl) resizeEl.hidden = true;
      actualizarMargen();
      panelEl.removeAttribute("data-superpuesto");
    } else {
      if (sizeBtn) {
        sizeBtn.hidden = false;
        sizeBtn.setAttribute("aria-label", etiquetaSiguienteTamano(tamano));
        iconoTamano();
      }
      var esCompleto = tamano === "completo";
      var acoplado = !esCompleto && cabeAcoplado();
      var px = esCompleto ? null : (acoplado ? clampAncho(tamano === "amplio" ? window.innerWidth * 0.5 : anchoPx)
                                              : ANCHO_PANEL_MINIMO);
      if (resizeEl) {
        resizeEl.hidden = esCompleto || !acoplado;
        if (!esCompleto) {
          var r = rango();
          resizeEl.setAttribute("aria-valuenow", String(px));
          resizeEl.setAttribute("aria-valuemin", String(r.min));
          resizeEl.setAttribute("aria-valuemax", String(Math.max(r.max, r.min)));
        }
      }
      if (!esCompleto) raiz.setProperty("--asis-w", px + "px");
      // docked: the page beside it reflows; full or overlay: the page keeps its width behind it
      actualizarMargen(px);
      if (!esCompleto && !acoplado) panelEl.setAttribute("data-superpuesto", "");
      else panelEl.removeAttribute("data-superpuesto");
    }
    if (cubre()) panelEl.setAttribute("aria-modal", "true");
    else panelEl.removeAttribute("aria-modal");
  }

  function abrir() {
    panelAbierto = true;
    panelEl.hidden = false;
    if (rielEl) rielEl.hidden = true;
    btnEl.setAttribute("aria-expanded", "true");
    sinVer = false;
    actualizarDot();
    if (esMovil()) {
      scrollGuardado = window.scrollY;
      document.body.style.overflow = "hidden";
    } else {
      guardarLS("body:asistente-abierto", "1");
    }
    aplicarTamano();
    pegado = true;
    bajarAlFinal();
    try { inputEl.focus(); } catch (e) {}
    leerCuota();
  }

  function cerrar(explicito) {
    if (vistaHistorial) cerrarHistorial(false);
    panelAbierto = false;
    panelEl.hidden = true;
    if (rielEl && !esMovil()) rielEl.hidden = false;
    btnEl.setAttribute("aria-expanded", "false");
    actualizarMargen();
    if (document.body.style.overflow === "hidden") {
      document.body.style.overflow = "";
      try { window.scrollTo(0, scrollGuardado); } catch (e) {}
    }
    if (explicito && !esMovil()) guardarLS("body:asistente-abierto", "0");
  }

  btnEl.addEventListener("click", function () { panelAbierto ? cerrar(true) : abrir(); });
  if (rielBtn) rielBtn.addEventListener("click", abrir);
  if (cerrarBtn) cerrarBtn.addEventListener("click", function () { cerrar(true); });

  // The "Tell Body ..." row in Today is a plain <a href="#asis-btn"> (works with no JS: the
  // fragment scrolls to the floating button). Delegated so it also covers a row rendered after
  // this script runs.
  document.addEventListener("click", function (e) {
    var fila = e.target && e.target.closest ? e.target.closest(".tellbody") : null;
    if (!fila) return;
    e.preventDefault();
    abrir();
  });
  // Escape closes only a panel that covers the page (ruling 4/12); a docked column stays.
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && desarmarFila()) return;
    if (e.key === "Escape" && panelAbierto && cubre()) cerrar(true);
  });
  window.addEventListener("resize", function () {
    medirBoton();
    if (panelAbierto) aplicarTamano();
    else actualizarMargen();
  });
  medirBoton();

  if (sizeBtn) {
    sizeBtn.addEventListener("click", function () {
      tamano = siguienteTamano(tamano);
      if (tamano !== "completo") anchoPx = tamano === "amplio" ? clampAncho(window.innerWidth * 0.5) : clampAncho(400);
      guardarLS("body:asistente-tamano", tamano);
      guardarLS("body:asistente-ancho", String(anchoPx));
      aplicarTamano();
    });
  }

  // ---- the thread: pinned to its end only while the reader is there (agent-ui-v1 R5) -----------
  var pegado = true;
  var ultimoTop = 0;
  function bajarAlFinal() {
    mensajesEl.scrollTop = mensajesEl.scrollHeight;
    ultimoTop = mensajesEl.scrollTop;
  }
  mensajesEl.addEventListener("scroll", function () {
    var alFinal = mensajesEl.scrollTop + mensajesEl.clientHeight >= mensajesEl.scrollHeight - 2;
    var subio = mensajesEl.scrollTop < ultimoTop;
    ultimoTop = mensajesEl.scrollTop;
    pegado = alFinal || (pegado && !subio);
  }, { passive: true });
  var observador = null;
  try {
    observador = new ResizeObserver(function () { if (pegado) bajarAlFinal(); });
    observador.observe(mensajesEl);
    if (vivoEl) observador.observe(vivoEl);
  } catch (e) { observador = null; }
  function observar(el) {
    if (observador) { try { observador.observe(el); } catch (e) {} }
  }
  // A new turn or card goes before the always-mounted live line, which stays the thread's last child.
  function agregarAlHilo(el) {
    if (vivoEl && vivoEl.parentNode === mensajesEl) mensajesEl.insertBefore(el, vivoEl);
    else mensajesEl.appendChild(el);
    observar(el);
    actualizarNueva();
  }
  function hiloVacio() {
    for (var i = 0; i < mensajesEl.children.length; i++) {
      if (mensajesEl.children[i] !== vivoEl) return false;
    }
    return true;
  }
  function limpiarHilo() {
    var hijos = Array.prototype.slice.call(mensajesEl.children);
    hijos.forEach(function (h) { if (h !== vivoEl) mensajesEl.removeChild(h); });
    if (vivoEl) vivoEl.textContent = "";
    pegado = true;
    actualizarNueva();
  }
  // «Nueva» is enabled only when the thread holds something.
  function actualizarNueva() {
    if (nuevaBtn) nuevaBtn.disabled = hiloVacio() || trabajando;
  }
  // When an answer ends and it does not fit, the thread goes back to its START (8px above it),
  // unless the reader scrolled away meanwhile; then it is no longer pinned.
  function anclarInicio(bloque) {
    if (!bloque || !pegado) return;
    var inicio = bloque.getBoundingClientRect().top - mensajesEl.getBoundingClientRect().top + mensajesEl.scrollTop;
    if (mensajesEl.scrollHeight - inicio <= mensajesEl.clientHeight) return;
    mensajesEl.scrollTop = Math.max(0, inicio - 8);
    ultimoTop = mensajesEl.scrollTop;
    pegado = false;
  }

  if (nuevaBtn) {
    nuevaBtn.addEventListener("click", function () {
      if (vistaHistorial) cerrarHistorial(false);
      limpiarConversacionId();
      limpiarHilo();
      try { inputEl.focus(); } catch (e) {}
    });
  }

  // ---- the draggable inner edge (role=separator): 400px .. the docked range; arrow keys +-16px --
  if (resizeEl) {
    var arrastrando = false, inicioX = 0, inicioAncho = 0;
    function fijarAncho(px) {
      anchoPx = clampAncho(px);
      if (tamano === "amplio") tamano = "lado";  // a dragged width is its own size, remembered as px
      aplicarTamano();
    }
    function guardarAncho() {
      guardarLS("body:asistente-ancho", String(anchoPx));
      guardarLS("body:asistente-tamano", tamano);
    }
    resizeEl.addEventListener("pointerdown", function (e) {
      if (tamano === "completo" || esMovil()) return;
      arrastrando = true;
      inicioX = e.clientX;
      inicioAncho = Number(resizeEl.getAttribute("aria-valuenow")) || anchoPx;
      try { resizeEl.setPointerCapture(e.pointerId); } catch (err) {}
    });
    resizeEl.addEventListener("pointermove", function (e) {
      if (!arrastrando) return;
      fijarAncho(inicioAncho + (inicioX - e.clientX));
    });
    function terminarArrastre() {
      if (!arrastrando) return;
      arrastrando = false;
      guardarAncho();
    }
    resizeEl.addEventListener("pointerup", terminarArrastre);
    resizeEl.addEventListener("pointercancel", terminarArrastre);
    resizeEl.addEventListener("keydown", function (e) {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault();
      var actual = Number(resizeEl.getAttribute("aria-valuenow")) || anchoPx;
      fijarAncho(actual + (e.key === "ArrowLeft" ? 16 : -16));  // Left widens: the left edge moves left
      guardarAncho();
    });
  }

  // ---- reduced motion / Save-Data (lib_movimiento.ts L10-36): stops the dots and the mic pulse --
  function movimientoReducido() {
    var prefiereReducido = false;
    try { prefiereReducido = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches; } catch (e) {}
    var ahorraDatos = false;
    try { ahorraDatos = !!(navigator.connection && navigator.connection.saveData === true); } catch (e) {}
    return prefiereReducido || ahorraDatos;
  }

  // ---- rendering an answer safely: DOM nodes built with textContent only, never raw markup ----
  function inlineNodes(texto) {
    var frag = document.createDocumentFragment();
    var partes = texto.split(/(\*\*[^*]+\*\*)/g);
    for (var i = 0; i < partes.length; i++) {
      var parte = partes[i];
      if (!parte) continue;
      if (parte.length > 4 && parte.slice(0, 2) === "**" && parte.slice(-2) === "**") {
        var strong = document.createElement("strong");
        strong.textContent = parte.slice(2, -2);
        frag.appendChild(strong);
      } else {
        frag.appendChild(document.createTextNode(parte));
      }
    }
    return frag;
  }

  function esSeparadorTabla(celdas) {
    for (var i = 0; i < celdas.length; i++) {
      if (!/^:?-{2,}:?$/.test(celdas[i])) return false;
    }
    return true;
  }

  function filaTabla(linea) {
    var t = linea.trim();
    if (t.charAt(0) === "|") t = t.slice(1);
    if (t.charAt(t.length - 1) === "|") t = t.slice(0, -1);
    var celdas = t.split("|");
    for (var i = 0; i < celdas.length; i++) celdas[i] = celdas[i].trim();
    return celdas;
  }

  function renderTabla(lineas) {
    var wrap = document.createElement("div");
    wrap.className = "asis-table-wrap";
    var filas = [];
    for (var i = 0; i < lineas.length; i++) {
      var celdas = filaTabla(lineas[i]);
      if (!esSeparadorTabla(celdas)) filas.push(celdas);
    }
    if (!filas.length) return wrap;
    var table = document.createElement("table");
    var thead = document.createElement("thead");
    var trh = document.createElement("tr");
    for (var c = 0; c < filas[0].length; c++) {
      var th = document.createElement("th");
      th.appendChild(inlineNodes(filas[0][c]));
      trh.appendChild(th);
    }
    thead.appendChild(trh);
    table.appendChild(thead);
    var tbody = document.createElement("tbody");
    for (var r = 1; r < filas.length; r++) {
      var tr = document.createElement("tr");
      for (var c2 = 0; c2 < filas[r].length; c2++) {
        var td = document.createElement("td");
        td.appendChild(inlineNodes(filas[r][c2]));
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    wrap.appendChild(table);
    return wrap;
  }

  // A line starting with "- ", "* " or "N. " starts or continues a list even when no blank line
  // sets it off from the text before it (models write "Texto:\n- a\n- b" as one block).
  function tipoLinea(l) {
    if (/^[-*]\s+/.test(l)) return "ul";
    if (/^\d+[.)]\s+/.test(l)) return "ol";
    return "p";
  }

  function renderLineas(lineas, contenedor) {
    var i = 0;
    while (i < lineas.length) {
      var tipo = tipoLinea(lineas[i]);
      var grupo = [lineas[i]];
      i++;
      while (i < lineas.length && tipoLinea(lineas[i]) === tipo) {
        grupo.push(lineas[i]);
        i++;
      }
      if (tipo === "p") {
        var p = document.createElement("p");
        p.appendChild(inlineNodes(grupo.join(" ")));
        contenedor.appendChild(p);
      } else {
        var marcador = tipo === "ul" ? /^[-*]\s+/ : /^\d+[.)]\s+/;
        var listEl = document.createElement(tipo === "ul" ? "ul" : "ol");
        grupo.forEach(function (l) {
          var li = document.createElement("li");
          li.appendChild(inlineNodes(l.replace(marcador, "")));
          listEl.appendChild(li);
        });
        contenedor.appendChild(listEl);
      }
    }
  }

  function renderMD(texto, contenedor) {
    contenedor.textContent = "";
    var bloques = texto.split(/\n\s*\n/);
    for (var b = 0; b < bloques.length; b++) {
      var lineas = bloques[b].split("\n").filter(function (l) { return l.length > 0; });
      if (!lineas.length) continue;
      if (lineas.length === 1 && /^#{1,2}\s+/.test(lineas[0])) {
        var nivel = lineas[0].charAt(1) === "#" ? "h4" : "h3";
        var hEl = document.createElement(nivel);
        hEl.appendChild(inlineNodes(lineas[0].replace(/^#{1,2}\s+/, "")));
        contenedor.appendChild(hEl);
        continue;
      }
      if (lineas.every(function (l) { return l.trim().charAt(0) === "|"; })) {
        contenedor.appendChild(renderTabla(lineas));
        continue;
      }
      renderLineas(lineas, contenedor);
    }
  }

  // i18n.como carries both forms, singular and plural, separated by "|".
  function formatComo(n) {
    var partes = String(i18n.como || "{n}").split("|");
    var tmpl = (n === 1 && partes.length > 1) ? partes[0] : partes[partes.length - 1];
    return tmpl.replace("{n}", String(n));
  }

  // ---- the question/answer turn: the person's ink bubble; the assistant has no bubble, a label
  // row then the text (README "Thread") ---------------------------------------------------------
  function burbuja(texto) {
    var q = document.createElement("p");
    q.className = "asis-msg-q";
    q.textContent = texto;
    return q;
  }
  function etiquetaAsistente() {
    var l = document.createElement("p");
    l.className = "asis-etiqueta";
    l.textContent = i18n.titulo;
    return l;
  }
  function bloqueRespuesta() {
    var resp = document.createElement("div");
    resp.className = "asis-resp";
    resp.appendChild(etiquetaAsistente());
    return resp;
  }

  // While it works: ONE line in the always-mounted polite live region (the label row, three dots,
  // the step's name). Reduced motion/Save-Data stops the dots (CSS handles that via asistente-puntos).
  function mostrarPensando(texto) {
    if (!vivoEl) return;
    var linea = vivoEl.querySelector(".asis-status-txt");
    if (linea) { linea.textContent = texto; return; }
    vivoEl.textContent = "";
    vivoEl.appendChild(etiquetaAsistente());
    var status = document.createElement("p");
    status.className = "asis-status";
    var puntos = document.createElement("span");
    puntos.className = "asis-puntos asistente-puntos";
    puntos.setAttribute("aria-hidden", "true");
    for (var i = 0; i < 3; i++) puntos.appendChild(document.createElement("span"));
    var txt = document.createElement("span");
    txt.className = "asis-status-txt";
    txt.textContent = texto;
    status.appendChild(puntos);
    status.appendChild(txt);
    vivoEl.appendChild(status);
  }
  function ocultarPensando() {
    if (vivoEl) vivoEl.textContent = "";
  }

  function nuevoTurno(pregunta) {
    var turno = document.createElement("div");
    turno.className = "asis-turno";
    turno.appendChild(burbuja(pregunta));
    pegado = true;  // the person's own message always brings the end into view
    agregarAlHilo(turno);
    mostrarPensando(i18n.pensando);
    bajarAlFinal();
    return { turno: turno };
  }

  function crearPasos(n, nombres) {
    var det = document.createElement("details");
    det.className = "asis-steps";
    var sum = document.createElement("summary");
    sum.className = "asis-foco asis-toque";
    sum.textContent = formatComo(n);
    det.appendChild(sum);
    if (nombres && nombres.length) {
      var ul = document.createElement("ul");
      nombres.forEach(function (nombre) {
        var li = document.createElement("li");
        li.textContent = i18n.herramientas[nombre] || nombre;
        ul.appendChild(li);
      });
      det.appendChild(ul);
    }
    return det;
  }

  // R5 order: the folded steps sit between the label row and the answer's text.
  function agregarPasos(resp, pasos, answerEl) {
    if (!pasos.length || !resp) return;
    var det = crearPasos(pasos.length, pasos);
    if (answerEl && answerEl.parentNode === resp) resp.insertBefore(det, answerEl);
    else resp.appendChild(det);
  }

  function mostrarError(turno, codigo, pregunta, imagenes) {
    var div = document.createElement("p");
    div.className = "asis-error";
    div.setAttribute("role", "alert");
    var msg = document.createElement("span");
    msg.textContent = i18n.errores[codigo] || i18n.errores.red || codigo;
    div.appendChild(msg);
    if (codigo !== "tope_diario" && i18n.reintentar) {
      var retry = document.createElement("button");
      retry.type = "button";
      retry.className = "asis-texto-btn asis-foco asis-toque";
      retry.textContent = i18n.reintentar;
      retry.addEventListener("click", function () {
        if (turno.parentNode) turno.parentNode.removeChild(turno);
        actualizarNueva();
        preguntar(pregunta, imagenes);
      });
      div.appendChild(retry);
    }
    turno.appendChild(div);
  }

  // ---- proposal cards (BODY-ASISTENTE-PROPUESTAS-1): nothing changes until the person taps
  // Aprobar here. The generic shell (README "Proposal card shell"): a paper header with a dot
  // (accent while open, ink once answered) and a caps label, rows with hairlines, the full-width
  // ink «Aprobar» and a quiet «Descartar». Built with textContent only, like every other node. ----
  var ETIQUETA_CORTA = { aplicada: "aplicada", descartada: "descartada", deshecha: "deshecha",
                         expirada: "no_vigente", ya_resuelta: "no_vigente" };
  function etiquetaEstado(etiquetas, estado) {
    var mapa = {
      aplicada: etiquetas.aplicada, descartada: etiquetas.descartada, deshecha: etiquetas.deshecha,
      expirada: etiquetas.no_vigente, ya_resuelta: etiquetas.no_vigente,
      propuesta_desactualizada: etiquetas.desactualizada, sin_deshacer: etiquetas.sin_deshacer,
      deshacer_desactualizado: etiquetas.deshacer_desactualizado,
    };
    return mapa[estado] || estado;
  }

  function marcarEstado(card, estado, etiquetas) {
    var corta = ETIQUETA_CORTA[estado];
    if (corta && etiquetas[corta]) {
      card.titulo.textContent = etiquetas[corta];
      card.wrap.setAttribute("data-estado", "respondida");
    }
  }

  function botonQuieto(texto, alTocar) {
    var b = document.createElement("button");
    b.type = "button";
    b.className = "asis-quieto asis-foco asis-toque";
    b.textContent = texto;
    b.addEventListener("click", alTocar);
    return b;
  }

  function actualizarTarjeta(card, estado, etiquetas, puedeDeshacer) {
    card.acciones.textContent = "";
    marcarEstado(card, estado, etiquetas);
    var texto = ETIQUETA_CORTA[estado] ? "" : etiquetaEstado(etiquetas, estado);
    card.resultado.textContent = texto;
    card.resultado.hidden = !texto;
    if (estado === "aplicada" && puedeDeshacer) {
      var btnDeshacer = botonQuieto(etiquetas.deshacer, function () {
        llamarPropuesta(card, card.id, "deshacer", etiquetas, false, btnDeshacer);
      });
      card.acciones.appendChild(btnDeshacer);
    }
  }

  // BODY-DESHACER-DERIVADOS-1 ruling 3: a non-OK response, a body that is not JSON, or a network
  // failure never falls through silently -- the card shows a plain message and the tapped button
  // (when one was passed) is re-enabled rather than left looking like the tap never registered.
  function llamarPropuesta(card, id, ruta, etiquetas, puedeDeshacer, boton) {
    if (boton) { boton.disabled = true; }
    function fallo() {
      if (boton) { boton.disabled = false; }
      card.resultado.textContent = etiquetas.fallo;
      card.resultado.hidden = false;
    }
    fetch("/asistente/propuestas/" + id + "/" + ruta, { method: "POST", credentials: "same-origin" })
      .then(function (resp) {
        if (!resp.ok) { fallo(); return; }
        return resp.json().then(function (datos) {
          actualizarTarjeta(card, datos.estado, etiquetas, puedeDeshacer);
        }, fallo);
      })
      .catch(fallo);
  }

  function crearTablaSeries(series, etiquetas) {
    // A manual session has no watch set at any order -- the "Reloj"/"Watch" column is dropped
    // entirely rather than shown full of "—" (BODY-ENTRENO-TOOLS-1-M fix 2).
    var tieneReloj = series.some(function (fila) { return fila.reloj != null; });
    var tabla = document.createElement("table");
    tabla.className = "asis-propuesta-series";
    var thead = document.createElement("thead");
    var trh = document.createElement("tr");
    var encabezados = tieneReloj ? ["", etiquetas.entreno_reloj || "", etiquetas.entreno_tu || ""]
                                  : ["", etiquetas.entreno_tu || ""];
    encabezados.forEach(function (texto) {
      var th = document.createElement("th");
      th.textContent = texto;
      trh.appendChild(th);
    });
    thead.appendChild(trh);
    tabla.appendChild(thead);
    var tbody = document.createElement("tbody");
    series.forEach(function (fila) {
      var tr = document.createElement("tr");
      var valores = tieneReloj ? [fila.orden, fila.reloj || "—", fila.tu || "—"] : [fila.orden, fila.tu || "—"];
      valores.forEach(function (valor) {
        var td = document.createElement("td");
        td.textContent = valor;
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    tabla.appendChild(tbody);
    return tabla;
  }

  function crearTarjetaPropuesta(datos) {
    var etiquetas = datos.etiquetas || {};
    var wrap = document.createElement("div");
    wrap.className = "asis-propuesta";
    var cabeza = document.createElement("div");
    cabeza.className = "asis-propuesta-cabeza";
    var punto = document.createElement("span");
    punto.className = "asis-propuesta-punto";
    punto.setAttribute("aria-hidden", "true");
    var titulo = document.createElement("p");
    titulo.className = "asis-propuesta-titulo";
    titulo.textContent = datos.titulo;
    cabeza.appendChild(punto);
    cabeza.appendChild(titulo);
    wrap.appendChild(cabeza);
    var cuerpo = document.createElement("div");
    cuerpo.className = "asis-propuesta-cuerpo";
    if (datos.origen_etiqueta) {
      var origen = document.createElement("p");
      origen.className = "asis-propuesta-origen";
      origen.textContent = datos.origen_etiqueta;
      cuerpo.appendChild(origen);
    }
    var filas = document.createElement("div");
    filas.className = "asis-propuesta-filas";
    if (datos.antes) {
      var antes = document.createElement("p");
      antes.className = "asis-propuesta-antes";
      antes.textContent = datos.antes;
      filas.appendChild(antes);
    }
    // BODY-COMIDA-1-M fix 2: `despues` may carry several "\n"-joined lines (a meal's own card) --
    // only the first renders in the value weight, the rest in normal weight; each line its own row.
    String(datos.despues || "").split("\n").forEach(function (linea, i) {
      if (!linea) return;
      var p = document.createElement("p");
      p.className = i === 0 ? "asis-propuesta-despues" : "asis-propuesta-despues-linea";
      p.textContent = linea;
      filas.appendChild(p);
    });
    if (filas.children.length) cuerpo.appendChild(filas);
    if (datos.series && datos.series.length) {
      cuerpo.appendChild(crearTablaSeries(datos.series, etiquetas));
    }
    var acciones = document.createElement("div");
    acciones.className = "asis-propuesta-acciones";
    var resultado = document.createElement("p");
    resultado.className = "asis-propuesta-resultado";
    resultado.hidden = true;
    var card = { id: datos.id, wrap: wrap, titulo: titulo, acciones: acciones, resultado: resultado };
    if (datos.estado === "propuesta") {
      var btnAplicar = document.createElement("button");
      btnAplicar.type = "button";
      btnAplicar.className = "asis-aprobar asis-foco asis-toque";
      btnAplicar.textContent = etiquetas.aplicar;
      btnAplicar.addEventListener("click", function () {
        llamarPropuesta(card, datos.id, "aplicar", etiquetas, datos.deshacer, btnAplicar);
      });
      var btnDescartar = botonQuieto(etiquetas.descartar, function () {
        llamarPropuesta(card, datos.id, "descartar", etiquetas, datos.deshacer, btnDescartar);
      });
      acciones.appendChild(btnAplicar);
      acciones.appendChild(btnDescartar);
    } else {
      marcarEstado(card, datos.estado, etiquetas);
      var texto0 = ETIQUETA_CORTA[datos.estado] ? "" : etiquetaEstado(etiquetas, datos.estado);
      resultado.textContent = texto0;
      resultado.hidden = !texto0;
      if (datos.estado === "aplicada" && datos.deshacer) {
        var btnDeshacer2 = botonQuieto(etiquetas.deshacer, function () {
          llamarPropuesta(card, datos.id, "deshacer", etiquetas, false, btnDeshacer2);
        });
        acciones.appendChild(btnDeshacer2);
      }
    }
    cuerpo.appendChild(resultado);
    cuerpo.appendChild(acciones);
    wrap.appendChild(cuerpo);
    return wrap;
  }

  // ---- reading the SSE body: a POST response, so EventSource cannot be used -----------------
  function leerSSE(response, onEvento) {
    var reader = response.body.getReader();
    var decoder = new TextDecoder();
    var buffer = "";

    function paso() {
      return reader.read().then(function (r) {
        if (r.done) return;
        buffer += decoder.decode(r.value, { stream: true });
        var idx;
        while ((idx = buffer.indexOf("\n\n")) !== -1) {
          var crudo = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);
          var evento = "message", datos = "";
          crudo.split("\n").forEach(function (linea) {
            if (linea.indexOf("event:") === 0) evento = linea.slice(6).trim();
            else if (linea.indexOf("data:") === 0) datos += linea.slice(5).trim();
          });
          if (datos) {
            try { onEvento(evento, JSON.parse(datos)); } catch (e) {}
          }
        }
        return paso();
      });
    }
    return paso();
  }

  // ---- attaching images (BODY-AGENTE-ADJUNTOS-1): up to 3, each downscaled client-side by the
  // shared window.bodyReencodeImagen before it ever counts against the cap -- the server re-checks
  // every cap itself, this is only so a too-big photo never leaves the device at all. -------------
  var MAX_IMAGENES = 3;
  var MAX_BYTES_IMAGEN = 1000000;
  var imagenesAdjuntas = [];
  var pendientesAdjuntos = 0;

  function mostrarAdjuntosEstado(texto) {
    if (!adjuntosEstadoEl) return;
    adjuntosEstadoEl.textContent = texto || "";
    adjuntosEstadoEl.hidden = !texto;
  }

  function renderAdjuntos() {
    if (!adjuntosEl) return;
    adjuntosEl.textContent = "";
    adjuntosEl.hidden = !imagenesAdjuntas.length;
    imagenesAdjuntas.forEach(function (item, i) {
      var div = document.createElement("div");
      div.className = "asis-adjunto";
      var img = document.createElement("img");
      img.src = item.dataUrl;
      img.alt = "";
      var quitar = document.createElement("button");
      quitar.type = "button";
      quitar.className = "asis-adjunto-quitar asis-foco asis-toque";
      quitar.setAttribute("aria-label", i18n.adjuntos.quitar || "");
      quitar.textContent = "×";
      quitar.addEventListener("click", function () {
        imagenesAdjuntas.splice(i, 1);
        renderAdjuntos();
      });
      div.appendChild(img);
      div.appendChild(quitar);
      adjuntosEl.appendChild(div);
    });
  }

  function agregarArchivo(file) {
    if (imagenesAdjuntas.length + pendientesAdjuntos >= MAX_IMAGENES) {
      mostrarAdjuntosEstado(i18n.adjuntos.maximo || "");
      return;
    }
    pendientesAdjuntos++;
    window.bodyReencodeImagen(file, function (blob, dataUrl) {
      pendientesAdjuntos--;
      if (blob.size > MAX_BYTES_IMAGEN) {
        mostrarAdjuntosEstado(i18n.adjuntos.muy_grande || "");
        return;
      }
      if (imagenesAdjuntas.length >= MAX_IMAGENES) {
        mostrarAdjuntosEstado(i18n.adjuntos.maximo || "");
        return;
      }
      mostrarAdjuntosEstado("");
      imagenesAdjuntas.push({ dataUrl: dataUrl, base64: dataUrl.split(",")[1] });
      renderAdjuntos();
    }, function () {
      pendientesAdjuntos--;
      mostrarAdjuntosEstado(i18n.adjuntos.muy_grande || "");
    });
  }

  function limpiarAdjuntos() {
    imagenesAdjuntas = [];
    mostrarAdjuntosEstado("");
    renderAdjuntos();
  }

  if (adjuntarBtn && adjuntarInput) {
    adjuntarBtn.addEventListener("click", function () { adjuntarInput.click(); });
    adjuntarInput.addEventListener("change", function () {
      var archivos = Array.prototype.slice.call(adjuntarInput.files || []);
      adjuntarInput.value = "";
      archivos.forEach(agregarArchivo);
    });
  }

  function preguntar(pregunta, imagenes) {
    imagenes = imagenes || [];
    trabajando = true;
    actualizarDot();
    var turno = nuevoTurno(pregunta);
    actualizarNueva();
    var pasos = [];
    var textoAcum = "";
    var resp = null;
    var answerEl = null;
    var huboError = false;
    var propuestasPendientes = [];

    function onEvento(nombre, datos) {
      if (nombre === "herramienta") {
        pasos.push(datos.nombre);
        mostrarPensando(i18n.herramientas[datos.nombre] || i18n.pensando);
      } else if (nombre === "texto") {
        textoAcum += datos.delta || "";
        ocultarPensando();
        if (!answerEl) {
          resp = bloqueRespuesta();
          answerEl = document.createElement("div");
          answerEl.className = "asis-answer";
          resp.appendChild(answerEl);
          turno.turno.appendChild(resp);
        }
        renderMD(textoAcum, answerEl);
        if (pegado) bajarAlFinal();
      } else if (nombre === "propuesta") {
        // Queued, not appended here: this event can arrive before the turn's answer text does,
        // and the card must sit under the answer, not between the question and the folded steps.
        propuestasPendientes.push(datos);
      } else if (nombre === "fin") {
        ocultarPensando();
        guardarConversacionId(datos.conversacion_id);
        agregarPasos(resp, pasos, answerEl);
        propuestasPendientes.forEach(function (p) {
          turno.turno.appendChild(crearTarjetaPropuesta(p));
        });
        if (propuestasPendientes.length) { if (pegado) bajarAlFinal(); }
        else anclarInicio(resp);
      } else if (nombre === "error") {
        huboError = true;
        ocultarPensando();
        mostrarError(turno.turno, datos.codigo, pregunta, imagenes);
      }
    }

    return fetch("/asistente/preguntar", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({
        pregunta: pregunta,
        imagenes: imagenes.map(function (b64) { return { media_type: "image/jpeg", datos_b64: b64 }; }),
        conversacion_id: leerConversacionId(),
        lugar: location.pathname,
      }),
    }).then(function (resp) {
      if (!resp.ok || !resp.body) throw new Error("http_" + resp.status);
      return leerSSE(resp, onEvento);
    }).catch(function () {
      if (!huboError) {
        ocultarPensando();
        mostrarError(turno.turno, "red", pregunta, imagenes);
      }
    }).then(function () {
      trabajando = false;
      if (!panelAbierto) sinVer = true;
      actualizarDot();
      actualizarNueva();
      leerCuota();
    });
  }

  // The send button is always drawn solid (Lotes); while the field is empty it is aria-disabled.
  function actualizarEnviar() {
    if (!enviarBtn || !inputEl) return;
    enviarBtn.setAttribute("aria-disabled", (inputEl.value || "").trim() || imagenesAdjuntas.length ? "false" : "true");
  }
  function ajustarAlto() {
    if (!inputEl) return;
    inputEl.style.height = "44px";
    var h = Math.min(inputEl.scrollHeight, 120);
    if (h > 44) inputEl.style.height = h + "px";
  }

  if (formEl) {
    formEl.addEventListener("submit", function (e) {
      e.preventDefault();
      var texto = (inputEl.value || "").trim();
      if (!texto && !imagenesAdjuntas.length) return;
      var imagenes = imagenesAdjuntas.map(function (item) { return item.base64; });
      inputEl.value = "";
      limpiarAdjuntos();
      actualizarEnviar();
      ajustarAlto();
      preguntar(texto, imagenes);
    });
  }
  if (inputEl) {
    inputEl.addEventListener("input", function () { actualizarEnviar(); ajustarAlto(); });
    actualizarEnviar();
  }

  // On a computer (>=1024px) Enter sends and Shift+Enter inserts a line; on a phone Enter inserts
  // a line (the on-screen keyboard has no Shift) and the send button submits.
  if (inputEl && formEl) {
    inputEl.addEventListener("keydown", function (e) {
      if (e.key !== "Enter" || e.shiftKey || esMovil()) return;
      e.preventDefault();
      if (formEl.requestSubmit) formEl.requestSubmit();
      else formEl.dispatchEvent(new Event("submit", { cancelable: true }));
    });
  }

  // ---- voice in (BODY-AGENTE-VOZ-1): record, stop, transcribe server-side, land in #asis-input
  // for the person to edit -- NEVER sent on its own. The mic glyph is Pedidos' own path (ruling
  // 12); recording swaps to the square glyph by toggling which SVG carries `hidden`, never by
  // writing raw HTML. ------------------------------------------------------------------------------
  var MAX_GRABACION_MS = 2 * 60 * 1000;
  var grabando = false;
  var mediaRecorder = null;
  var vozChunks = [];
  var vozTimer = null;
  var cronometroTimer = null;
  var grabacionInicio = 0;

  function mostrarVozEstado(texto) {
    if (!vozEstadoEl) return;
    vozEstadoEl.textContent = texto || "";
    vozEstadoEl.hidden = !texto;
  }

  function actualizarCronometro() {
    if (!cronometroEl) return;
    var s = Math.floor((Date.now() - grabacionInicio) / 1000);
    var mm = Math.floor(s / 60), ss = s % 60;
    cronometroEl.textContent = mm + ":" + (ss < 10 ? "0" : "") + ss;
  }

  function terminarGrabacionUI() {
    grabando = false;
    if (vozTimer) { clearTimeout(vozTimer); vozTimer = null; }
    if (cronometroTimer) { clearInterval(cronometroTimer); cronometroTimer = null; }
    if (cronometroEl) cronometroEl.hidden = true;
    if (vozBtn) {
      vozBtn.classList.remove("asis-voz-activo");
      vozBtn.classList.remove("asistente-grabando");
      vozBtn.setAttribute("aria-label", i18n.voz.dictar || "");
    }
    if (vozIconoReposo) vozIconoReposo.hidden = false;
    if (vozIconoGrabando) vozIconoGrabando.hidden = true;
  }

  function detenerGrabacion() {
    if (mediaRecorder && mediaRecorder.state !== "inactive") mediaRecorder.stop();
  }

  function enviarAudio(blob, tipoContenido) {
    mostrarVozEstado(i18n.voz.transcribiendo);
    fetch("/agente/transcripcion", {
      method: "POST",
      headers: { "Content-Type": tipoContenido },
      credentials: "same-origin",
      body: blob,
    }).then(function (resp) {
      return resp.json().catch(function () { return {}; }).then(function (datos) {
        if (!resp.ok) throw new Error(datos.error || "proveedor");
        mostrarVozEstado("");
        if (datos.texto) {
          inputEl.value = inputEl.value ? (inputEl.value + " " + datos.texto) : datos.texto;
          actualizarEnviar();
          ajustarAlto();
          try { inputEl.focus(); } catch (e) {}
        }
      });
    }).catch(function (e) {
      var codigo = (e && e.message) || "";
      var clave = (codigo === "audio_demasiado_largo" || codigo === "sin_texto") ? codigo : "proveedor";
      mostrarVozEstado(i18n.voz[clave] || i18n.voz.proveedor || "");
    });
  }

  function iniciarGrabacion() {
    if (!window.MediaRecorder || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      mostrarVozEstado(i18n.voz.sin_soporte);
      return;
    }
    navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
      var mimeType = "audio/webm";
      try {
        if (window.MediaRecorder.isTypeSupported && !window.MediaRecorder.isTypeSupported(mimeType)) mimeType = "";
      } catch (e) { mimeType = ""; }
      try {
        mediaRecorder = mimeType ? new MediaRecorder(stream, { mimeType: mimeType }) : new MediaRecorder(stream);
      } catch (e) {
        mostrarVozEstado(i18n.voz.sin_soporte);
        stream.getTracks().forEach(function (tr) { tr.stop(); });
        return;
      }
      vozChunks = [];
      mediaRecorder.addEventListener("dataavailable", function (e) {
        if (e.data && e.data.size) vozChunks.push(e.data);
      });
      mediaRecorder.addEventListener("stop", function () {
        stream.getTracks().forEach(function (tr) { tr.stop(); });
        terminarGrabacionUI();
        var tipo = (mediaRecorder.mimeType || mimeType || "audio/webm").split(";")[0];
        var blob = new Blob(vozChunks, { type: tipo });
        vozChunks = [];
        enviarAudio(blob, tipo);
      });
      grabando = true;
      grabacionInicio = Date.now();
      if (vozBtn) {
        vozBtn.classList.add("asis-voz-activo");
        if (!movimientoReducido()) vozBtn.classList.add("asistente-grabando");
        vozBtn.setAttribute("aria-label", i18n.voz.detener || "");
      }
      if (vozIconoReposo) vozIconoReposo.hidden = true;
      if (vozIconoGrabando) vozIconoGrabando.hidden = false;
      if (cronometroEl) { cronometroEl.hidden = false; actualizarCronometro(); }
      cronometroTimer = setInterval(actualizarCronometro, 1000);
      mostrarVozEstado(i18n.voz.grabando);
      mediaRecorder.start();
      vozTimer = setTimeout(detenerGrabacion, MAX_GRABACION_MS);
    }).catch(function () {
      mostrarVozEstado(i18n.voz.permiso);
    });
  }

  if (vozBtn) {
    vozBtn.addEventListener("click", function () {
      if (grabando) { detenerGrabacion(); return; }
      iniciarGrabacion();
    });
  }

  // ---- restoring a conversation after a page change: the id lives in sessionStorage, the turns
  // themselves do not (so a GET of another person's id, or a 404, cannot leak anything) ---------
  function renderTurnoCargado(t) {
    if (t.rol === "persona") {
      var turno = document.createElement("div");
      turno.className = "asis-turno";
      turno.appendChild(burbuja(t.texto));
      if (t.imagenes) {
        var cargados = document.createElement("div");
        cargados.className = "asis-adjuntos-cargados";
        for (var i = 0; i < t.imagenes; i++) {
          var img = document.createElement("img");
          img.src = "/asistente/adjunto/" + t.mensaje_id + "/" + i;
          img.alt = "";
          cargados.appendChild(img);
        }
        turno.appendChild(cargados);
      }
      agregarAlHilo(turno);
      return turno;
    }
    return null;
  }

  // Redraws the whole thread from a conversation's turns and cards (GET /asistente/conversacion/{id},
  // or the history's GET /asistente/conversaciones/{id}, which carries the same thread).
  function pintarHilo(datos) {
    limpiarHilo();
    var turnoActual = null;
    (datos.turnos || []).forEach(function (t) {
      if (t.rol === "persona") {
        turnoActual = renderTurnoCargado(t);
        return;
      }
      if (!turnoActual) return;
      var resp = bloqueRespuesta();
      if (t.pasos) resp.appendChild(crearPasos(t.pasos, null));
      var answerEl = document.createElement("div");
      answerEl.className = "asis-answer";
      renderMD(t.texto || "", answerEl);
      resp.appendChild(answerEl);
      turnoActual.appendChild(resp);
    });
    (datos.propuestas || []).forEach(function (p) {
      agregarAlHilo(crearTarjetaPropuesta(p));
    });
    pegado = true;
    bajarAlFinal();
  }

  function cargarConversacion(id) {
    fetch("/asistente/conversacion/" + id, { credentials: "same-origin" }).then(function (resp) {
      if (resp.status === 404) {
        limpiarConversacionId();
        return null;
      }
      return resp.ok ? resp.json() : null;
    }).then(function (datos) {
      if (!datos) return;
      // BODY-TUTORIALES-EN-1 ruling 3: the "pendiente" sentinel with nothing pending answers 200
      // with conversacion_id: null, not 404 -- treated exactly like the 404 above.
      if (datos.conversacion_id === null) {
        limpiarConversacionId();
        return;
      }
      if (datos.conversacion_id) guardarConversacionId(datos.conversacion_id);
      pintarHilo(datos);
    }).catch(function () {});
  }

  // ---- the monthly counter (ruling 12): "{n} de {cuota} mensajes este mes" over a 4px track; the
  // fill is clamped to 0..100 and takes the alert paint only past the allowance; at or over it a
  // second line says it never stops anything. Information only -- GET /asistente/cuota, read when
  // the panel opens and after each answer ends; never blocks, nothing on a failure. ---------------
  function plantilla(texto, valores) {
    return String(texto || "").replace(/\{(\w+)\}/g, function (m, k) {
      return Object.prototype.hasOwnProperty.call(valores, k) ? String(valores[k]) : m;
    });
  }
  function fechaReinicio(iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ""));
    if (!m) return "";
    var d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    try { return d.toLocaleDateString(LANG, { day: "numeric", month: "long" }); } catch (e) { return m[0]; }
  }
  function ocultarCuota() {
    if (cuotaEl) cuotaEl.hidden = true;
  }
  function pintarCuota(datos) {
    if (!cuotaEl) return;
    var n = Number(datos && datos.preguntas_mes), cuota = Number(datos && datos.cuota_mensual);
    if (!isFinite(n) || !isFinite(cuota) || cuota <= 0 || n < 0) { ocultarCuota(); return; }
    var texto = plantilla(i18n.cuota_linea, { n: n, cuota: cuota });
    var pista = cuotaEl.querySelector(".asis-cuota-pista");
    var relleno = cuotaEl.querySelector(".asis-cuota-relleno");
    var lineas = cuotaEl.querySelectorAll(".asis-cuota-linea");
    var ancho = Math.max(0, Math.min(100, (n / cuota) * 100));
    relleno.style.width = ancho + "%";
    pista.setAttribute("aria-valuenow", String(Math.min(n, cuota)));
    pista.setAttribute("aria-valuemax", String(cuota));
    pista.setAttribute("aria-label", texto);
    if (n >= cuota) cuotaEl.setAttribute("data-pasada", ""); else cuotaEl.removeAttribute("data-pasada");
    lineas[0].textContent = texto;
    var aviso = cuotaEl.querySelector(".asis-cuota-aviso");
    if (n >= cuota && i18n.cuota_aviso) {
      aviso.textContent = plantilla(i18n.cuota_aviso, { cuota: cuota, fecha: fechaReinicio(datos.reinicia_en) });
      aviso.hidden = false;
    } else {
      aviso.textContent = "";
      aviso.hidden = true;
    }
    cuotaEl.hidden = false;
  }
  function leerCuota() {
    if (!cuotaEl) return;
    fetch("/asistente/cuota", { credentials: "same-origin" }).then(function (resp) {
      return resp.ok ? resp.json() : null;
    }).then(function (datos) {
      if (datos) pintarCuota(datos); else ocultarCuota();
    }).catch(ocultarCuota);
  }

  // ---- «Historial» (ruling 12, Lotes' app_asistente-historial.tsx): a list of the person's own
  // conversations that REPLACES the thread and the composer, not an overlay. Delete is two taps:
  // the first arms the row («Sí, descartar»), the second deletes it; a tap elsewhere, or Escape,
  // disarms. Deleting the open conversation clears the remembered id and empties the thread. -----
  var vistaHistorial = false;
  var filaArmada = null;
  var conversaciones = null;
  var falloLista = false;
  var falloAbrir = false;
  var lecturaLista = 0;

  function fechaFila(iso) {
    var d = new Date(iso);
    if (isNaN(d.getTime())) return "";
    try {
      return d.toLocaleString(LANG, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
    } catch (e) { return d.toISOString().slice(0, 16).replace("T", " "); }
  }

  function lineaEstado(texto, alerta) {
    var p = document.createElement("p");
    p.className = "asis-hist-linea";
    if (alerta) p.setAttribute("role", "alert");
    p.textContent = texto;
    return p;
  }

  function botonBorrar(id) {
    return vistaHistorialEl ? vistaHistorialEl.querySelector('.asis-hist-borrar[data-id="' + id + '"]') : null;
  }

  function pintarHistorial() {
    if (!vistaHistorialEl) return;
    vistaHistorialEl.textContent = "";
    if (falloLista) vistaHistorialEl.appendChild(lineaEstado(i18n.historial_fallo || i18n.errores.red || "", true));
    if (falloAbrir) vistaHistorialEl.appendChild(lineaEstado(i18n.historial_abrir_fallo || "", true));
    if (conversaciones === null) return;
    if (!conversaciones.length) {
      vistaHistorialEl.appendChild(lineaEstado(i18n.historial_vacio || "", false));
      return;
    }
    var lista = document.createElement("ul");
    lista.className = "asis-hist-lista";
    conversaciones.forEach(function (c) {
      var li = document.createElement("li");
      li.className = "asis-hist-fila";
      var abrirFila = document.createElement("button");
      abrirFila.type = "button";
      abrirFila.className = "asis-hist-abrir asis-foco asis-toque";
      abrirFila.setAttribute("data-id", String(c.id));
      var tituloId = "asis-hist-t-" + c.id;
      if (c.titulo !== null && c.titulo !== undefined && c.titulo !== "") {
        var titulo = document.createElement("span");
        titulo.className = "asis-hist-titulo";
        titulo.id = tituloId;
        titulo.textContent = c.titulo;
        abrirFila.appendChild(titulo);
      }
      var fecha = document.createElement("span");
      fecha.className = "asis-hist-fecha";
      fecha.textContent = fechaFila(c.actualizada_en || c.creada_en);
      abrirFila.appendChild(fecha);
      abrirFila.addEventListener("click", function (e) {
        e.stopPropagation();
        desarmarFila();
        abrirDelHistorial(c.id);
      });
      var borrar = document.createElement("button");
      borrar.type = "button";
      borrar.className = "asis-hist-borrar asis-foco asis-toque";
      borrar.setAttribute("data-id", String(c.id));
      if (c.titulo) borrar.setAttribute("aria-describedby", tituloId);
      if (filaArmada === c.id) borrar.setAttribute("data-armada", "");
      borrar.textContent = filaArmada === c.id ? i18n.historial_si_descartar : i18n.historial_descartar;
      borrar.addEventListener("click", function (e) {
        e.stopPropagation();
        tocarEliminar(c.id);
      });
      li.appendChild(abrirFila);
      li.appendChild(borrar);
      lista.appendChild(li);
    });
    vistaHistorialEl.appendChild(lista);
  }

  function marcarArmada(id, armada) {
    var b = botonBorrar(id);
    if (!b) return;
    if (armada) b.setAttribute("data-armada", ""); else b.removeAttribute("data-armada");
    b.textContent = armada ? i18n.historial_si_descartar : i18n.historial_descartar;
  }
  function desarmarFila() {
    if (filaArmada === null) return false;
    var id = filaArmada;
    filaArmada = null;
    marcarArmada(id, false);
    return true;
  }

  function tocarEliminar(id) {
    if (filaArmada !== id) {
      desarmarFila();
      filaArmada = id;
      marcarArmada(id, true);
      return;
    }
    filaArmada = null;
    eliminarConversacion(id);
  }

  function eliminarConversacion(id) {
    var b = botonBorrar(id);
    if (b) b.disabled = true;
    fetch("/asistente/conversaciones/" + id, { method: "DELETE", credentials: "same-origin" }).then(function (resp) {
      if (!resp.ok && resp.status !== 404) throw new Error("http_" + resp.status);
      var indice = -1;
      (conversaciones || []).forEach(function (c, i) { if (c.id === id) indice = i; });
      if (indice !== -1) conversaciones.splice(indice, 1);
      if (leerConversacionId() === id) {
        limpiarConversacionId();
        limpiarHilo();
      }
      falloLista = false;
      pintarHistorial();
      var filas = vistaHistorialEl.querySelectorAll(".asis-hist-abrir");
      var destino = filas[Math.min(indice, filas.length - 1)] || historialBtn;
      try { if (destino) destino.focus(); } catch (e) {}
    }).catch(function () {
      if (b) b.disabled = false;
      marcarArmada(id, false);
      falloLista = true;
      var foco = document.activeElement;
      pintarHistorial();
      var mismo = botonBorrar(id);
      try { if (mismo && foco === b) mismo.focus(); } catch (e) {}
    });
  }

  function leerHistorial() {
    var lectura = ++lecturaLista;
    fetch("/asistente/conversaciones", { credentials: "same-origin" }).then(function (resp) {
      if (!resp.ok) throw new Error("http_" + resp.status);
      return resp.json();
    }).then(function (datos) {
      if (lectura !== lecturaLista) return;
      conversaciones = (datos && datos.conversaciones) || [];
      falloLista = false;
      pintarHistorial();
    }).catch(function () {
      if (lectura !== lecturaLista) return;
      falloLista = true;
      pintarHistorial();
    });
  }

  function abrirDelHistorial(id) {
    if (trabajando) return;  // an answer on its way belongs to the thread on screen
    fetch("/asistente/conversaciones/" + id, { credentials: "same-origin" }).then(function (resp) {
      if (!resp.ok) throw new Error("http_" + resp.status);
      return resp.json();
    }).then(function (datos) {
      if (!datos || datos.conversacion_id !== id) throw new Error("forma");
      falloAbrir = false;
      guardarConversacionId(id);
      cerrarHistorial(false);
      pintarHilo(datos);
      try { inputEl.focus(); } catch (e) {}
    }).catch(function () {
      falloAbrir = true;
      pintarHistorial();
      var b = vistaHistorialEl.querySelector('.asis-hist-abrir[data-id="' + id + '"]');
      try { if (b) b.focus(); } catch (e) {}
    });
  }

  function abrirHistorial() {
    vistaHistorial = true;
    filaArmada = null;
    falloAbrir = false;
    falloLista = false;
    conversaciones = null;
    mensajesEl.hidden = true;
    if (formEl) formEl.hidden = true;
    vistaHistorialEl.hidden = false;
    historialBtn.setAttribute("aria-pressed", "true");
    pintarHistorial();
    leerHistorial();
  }

  function cerrarHistorial(enfocar) {
    vistaHistorial = false;
    filaArmada = null;
    lecturaLista++;
    vistaHistorialEl.hidden = true;
    vistaHistorialEl.textContent = "";
    mensajesEl.hidden = false;
    if (formEl) formEl.hidden = false;
    historialBtn.setAttribute("aria-pressed", "false");
    pegado = true;
    bajarAlFinal();
    if (enfocar) { try { historialBtn.focus(); } catch (e) {} }
  }

  if (historialBtn && vistaHistorialEl) {
    historialBtn.hidden = false;  // a script-only view: with no script the button never shows
    historialBtn.addEventListener("click", function () {
      if (vistaHistorial) cerrarHistorial(true); else abrirHistorial();
    });
    document.addEventListener("click", function (e) {
      if (filaArmada === null) return;
      var b = e.target && e.target.closest ? e.target.closest(".asis-hist-borrar") : null;
      if (!b || b.getAttribute("data-id") !== String(filaArmada)) desarmarFila();
    }, true);
  }

  // A Hoy line's own link names a conversation in the URL (BODY-MCP-LOCAL-1-B): that one wins, is
  // opened right away, and is remembered from here on. With no conversation named at all --
  // neither the URL nor sessionStorage -- the panel's own default is the newest conversation still
  // holding a pending outside proposal, if any, loaded (not forced open) before falling back to
  // today's behaviour (nothing).
  function idDesdeUrl() {
    try {
      var valor = new URLSearchParams(location.search).get("asis_conversacion");
      return valor ? Number(valor) : null;
    } catch (e) { return null; }
  }

  // ---- initial open state (ruling 3): below 1024px the panel starts closed, as always. From
  // 1024px it is OPEN BY DEFAULT and docked, unless the person explicitly closed it last time
  // (localStorage["body:asistente-abierto"] === "0"), in which case the rail shows instead. -------
  if (!esMovil()) {
    var abiertoGuardado = leerLS("body:asistente-abierto");
    if (abiertoGuardado === "0") {
      if (rielEl) rielEl.hidden = false;
      actualizarMargen();
    } else {
      abrir();
    }
  }

  var idUrl = idDesdeUrl();
  if (idUrl) {
    cargarConversacion(idUrl);
    abrir();
  } else {
    var idAlCargar = leerConversacionId();
    cargarConversacion(idAlCargar || "pendiente");
  }
})();
