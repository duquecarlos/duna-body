/* The image spin itself (BODY-CUERPO-SPIN-HOY-1), ported from Carlos's approved mock
   (research/avatar-3d-mock/index.html v10) -- 16 views 22.5 degrees apart, six layers, the muscle
   layer tinted by its REAL training state (never the mock's own invented demo numbers).
   BODY-GIRO-SOLO-3D-2: the switch is gone, so this script loads straight off the page (its own
   bottom self-init below wires every `.cuerpo-card` it finds, never a click). REGION mirrors
   body/giro.py's own GIRO_REGIONES byte for byte -- the mask's own grey value, divided by 10, is
   the index into it (research/avatar-giro/regiones_render.py).

   BODY-GIRO-FLUIDO-1: Carlos, 6 Dec, relayed by the desk -- the spin lagged on every turn and the
   two frames' own colours bled into each other mid-crossfade. Ruling 1: `mostrar()` now asks for
   a KEY (layer, view, period, highlight, hatch scale) and only ever recomputes a key it has not
   painted before -- a key already painted is shown from `cachePintura`, never recomputed; a
   pointer drag is coalesced to at most one `mostrar` per animation frame. Ruling 2: the expensive
   per-pixel math moved to body/static/giro_pintor.js as pure functions (`GiroPintor`), called
   directly here on a browser with no Worker/OffscreenCanvas, or offloaded to a Worker built from
   that same file otherwise -- one copy of the rules, never two. Ruling 3: TWO tint/outline canvas
   pairs now exist, one per crossfading frame (`.a`/`.b`), each carrying its OWN view's colours at
   its OWN frame's opacity, so a blend of two views never shows one view's colours over another's
   picture. Ruling 4: a frame whose colours are not ready yet shows in greyscale
   (`giro-sin-color`) rather than the raw green art. Ruling 5: at rest, only the view on screen
   and its two neighbours each side are fetched/decoded; the rest loads lazily, the first time the
   person's own turn reaches it. Ruling 6: once a view's tint is painted, its raw decode (shading,
   raw RGBA, the painted state images) is released -- only the finished picture (cached by key)
   and the 16 muscle masks (`tocar()` needs them) are kept, and switching layer closes the
   previous layer's own cached pictures.

   BODY-GIRO-FLUIDO-2: FLUIDO-1 passed every test yet did not work in a browser -- half a turn
   still showed the view before, in its colours, six seconds after the finger lifted. Supersedes
   ruling 1 and ruling 5 above. Ruling 1 (new): asking for a picture is the dispatcher's job, not
   `mostrar()`'s -- `pintarEn` below only ever shows a cached picture or grey, while
   `planear`/`despachar`/`pedirCuadro` rebuild the wanted list on every move (the two views on
   screen, then the ones the turn is heading to) and ask for a given key only once, tracked by
   `enCurso` across both slots and every Worker, so the same pending picture is never asked for
   twice. An answer is now always kept (`pedirCuadro`), even for a slot whose view moved on
   before it landed -- never dropped as stale. Ruling 5 (new): neighbour PREFETCH (the raw frame
   image, `precargarVistas`/`vecinos`) still stays to the view on screen and its two neighbours
   each side at rest; the PAINT request list does not -- once the person has touched the figure,
   `planear` queues every view toward where the turn is heading, not only the immediate
   neighbours, so a fast turn's own destination is never left waiting behind requests for views
   it already passed. */
(function () {
  "use strict";

  var N = 16, PASO = 22.5, ANCHO_MASCARA = 816;
  var REGION = [null, "pecho", "hombros", "deltoides_post", "biceps", "triceps", "antebrazos", "abdomen",
                "oblicuos", "trapecio", "cuello", "espalda_alta", "dorsales", "lumbares", "gluteos",
                "cuadriceps", "aductores", "isquios", "gemelos", "tibiales"];
  var ORDEN_ESTADOS = ["en_rango", "recuperando", "subentrenado", "sobrecargado", "historial_corto",
                       "sin_datos", "no_medido"];
  var CAPA_TINTADA = "giro";
  /* BODY-GIRO-SISTEMAS-1 ruling 1/3b: the four lit systems -- their own mask set (grey value /10:
     0 nothing, 1 primary, 2 secondary), tinted by the SAME code-tint blend formula on every one of
     them, never colour-keying the real artwork. HALO_CAPAS (ruling 3b) is the two systems that also
     get the soft radial halo at the organ centroid -- esqueleto and nervios read the mask alone. */
  var CAPAS_SISTEMA = ["corazon", "pulmones", "esqueleto", "nervios"];
  var HALO_CAPAS = { corazon: true, pulmones: true };
  var PESO_MASCARA = [0, 1, 0.55];
  /* BODY-GIRO-PERIODO-1 ruling 2: the three windows the control offers -- "7" reads the 7-day
     default blob (cuerpo3d-regiones), "30"/"90" read their own alternate off cuerpo3d-ventanas. */
  var PERIODOS = ["7", "30", "90"];
  /* BODY-HISTORIA-ENTRENO-CALENDARIO-1 ruling 3, redone by BODY-HISTORIA-ENTRENO-CALENDARIO-
     PULIDO-1 ruling 5 (Carlos, 5 Dec, approved the avatar and its colours the same day a near-
     black darkened body read as heavy): the calendar's own highlight hook --
     `Giro.resaltar(card, regiones)` paints every NON-chosen muscle region the SAME quiet grey a
     region with no reading already uses (pintar's own `g = 0.3 + 0.7 * lum` on 232/226/218,
     never the region's own state colour darkened), keeps the chosen regions in their own state
     colour, and outlines them with the SAME navy the objetivo/lesion outline already uses (no
     new colour); `Giro.limpiar(card)` clears it. LADO_MUSCULO mirrors anatomia.REGIONES' own
     front/back split (body/anatomia.py), so a selection made mostly of back muscles rotates the
     figure to "espalda" instead of staying on whatever view was showing. This hook's own
     signature is shared with the coming BODY-MUSCULO-ANIMACION-1. */
  var LADO_MUSCULO = {
    pecho: "frente", hombros: "frente", biceps: "frente", cuadriceps: "frente", abdomen: "frente",
    antebrazos: "frente", oblicuos: "frente", cuello: "frente", aductores: "frente", tibiales: "frente",
    dorsales: "espalda", espalda_alta: "espalda", deltoides_post: "espalda", gluteos: "espalda",
    isquios: "espalda", triceps: "espalda", lumbares: "espalda", trapecio: "espalda", gemelos: "espalda"
  };
  var VISTA_LADO = { frente: 0, espalda: 8 };
  /* BODY-MUSCULO-FOCO-1 (ORCH-CARLOS-DELEGATES-TIER-1-1): Carlos, 7 Dec, dictated to the desk --
     "an additional animation ... when a specific muscle is selected". A single-region highlight
     now turns to the muscle's OWN best view (never only front/back) and the figure zooms toward
     it when its panel opens. [vista, cx, cy] per region -- the frame index (0-15) and the
     region's own centroid in that view, as fractions of the frame -- measured by the orchestrator
     off the shipped giro-regiones-VV.png masks (research/musculo-foco/foco.py): the region's own
     LADO_MUSCULO cardinal view (0 or 8) when its area there is at least 85% of its largest area
     over the 16 views, otherwise the view with the largest area. Copied exactly; this repo's own
     venv has no Pillow, so nothing here can re-measure them. */
  var VISTA_FOCO = {
    pecho: [0, 0.5, 0.251], hombros: [0, 0.499, 0.222], deltoides_post: [8, 0.499, 0.225],
    biceps: [0, 0.5, 0.311], triceps: [7, 0.498, 0.316], antebrazos: [0, 0.499, 0.415],
    abdomen: [0, 0.5, 0.386], oblicuos: [0, 0.498, 0.384], trapecio: [8, 0.499, 0.213],
    cuello: [3, 0.519, 0.164], espalda_alta: [8, 0.501, 0.253], dorsales: [8, 0.499, 0.335],
    lumbares: [8, 0.499, 0.423], gluteos: [6, 0.489, 0.503], cuadriceps: [0, 0.5, 0.586],
    aductores: [0, 0.5, 0.539], isquios: [7, 0.512, 0.624], gemelos: [8, 0.5, 0.812],
    tibiales: [0, 0.499, 0.81]
  };
  /* Ruling 2: scale 1.7 around the muscle's own centroid, translated so that point sits at 22% of
     the scene's own height -- the band the sheet leaves visible at 375x812 (docs/DESIGN.md). With
     `transform-origin` at the centroid and `transform: scale(S) translateY(ty%)`, the origin point
     itself moves by S*ty (CSS composes the whole list inside one transform-origin wrap), so
     ty% = 100 * (ZOOM_BANDA - cy) / ZOOM_FOCO puts it exactly at ZOOM_BANDA. */
  var ZOOM_FOCO = 1.7, ZOOM_BANDA = 0.22;
  /* BODY-MUSCULO-ANIMACION-1 ruling 2: the tapped region's own short pulse -- 2 cycles over
     ~900ms, read off the SAME border colour giro_pintor.js paints with and its own steady alpha
     (ruling 2's "no new colour token" since the hook already has one), never a CSS animation (this
     hook draws to a <canvas> raster, not a DOM/SVG layer a stylesheet could reach pixel by pixel). */
  var PULSO_DURACION_MS = 900, PULSO_CICLOS = 2, PULSO_ALFA_MIN = 90, PULSO_ALFA_MAX = 235;

  function mod(a, n) { return ((a % n) + n) % n; }
  function pad2(n) { return (n < 10 ? "0" : "") + n; }
  /* BODY-MUSCULO-ANIMACION-2 ruling 1: true when two region lists name the exact same set (order
     ignored) -- how __giroResaltar below tells "the same muscle, called again" (abrirDetalle
     after tocar already highlighted it) from "a new highlight", so the pulse never restarts for
     the former. */
  function mismaResalte(a, b) {
    if (!a || !b || a.length !== b.length) return false;
    for (var i = 0; i < a.length; i++) if (b.indexOf(a[i]) === -1) return false;
    return true;
  }

  function leerPeriodo() {
    try {
      var v = localStorage.getItem("body.giro.periodo");
      return PERIODOS.indexOf(v) !== -1 ? v : "7";
    } catch (e) { return "7"; }
  }

  function guardarPeriodo(v) {
    try { localStorage.setItem("body.giro.periodo", v); } catch (e) { /* stays in memory only */ }
  }

  function leerJson(card, clase) {
    var el = card.querySelector("." + clase);
    if (!el) return null;
    try { return JSON.parse(el.textContent); } catch (e) { return null; }
  }

  function iniciar(card) {
    var track = card.querySelector(".cuerpo3d-track");
    if (!track || track.dataset.girado) return;
    track.dataset.girado = "1";

    var datos = {
      estados: leerJson(card, "cuerpo3d-regiones") || {},
      colores: leerJson(card, "cuerpo3d-colores") || {},
      nombres: leerJson(card, "cuerpo3d-nombres") || {},
      estadosTexto: leerJson(card, "cuerpo3d-estados-texto") || {},
      objetivo: leerJson(card, "cuerpo3d-objetivo") || [],
      lesion: leerJson(card, "cuerpo3d-lesion") || [],
      lesionLeyenda: leerJson(card, "cuerpo3d-lesion-leyenda") || "",
      lesionDetalle: leerJson(card, "cuerpo3d-lesion-detalle") || "",
      vistasTexto: leerJson(card, "cuerpo3d-vistas") || [],
      rutasCapas: leerJson(card, "cuerpo3d-rutas-capas") || {},
      rutasMascaras: leerJson(card, "cuerpo3d-rutas-mascaras") || [],
      rutasMascarasSistema: leerJson(card, "cuerpo3d-rutas-mascaras-sistema") || {},
      rutasImagenesEstado: leerJson(card, "cuerpo3d-rutas-imagenes-estado") || {},
      anguloTexto: leerJson(card, "cuerpo3d-angulo-texto") || "{vista}",
      verDetalleTexto: leerJson(card, "cuerpo3d-ver-detalle-texto") || "Ver detalle",
      ventanas: { "30": leerJson(card, "cuerpo3d-ventana-30") || {}, "90": leerJson(card, "cuerpo3d-ventana-90") || {} },
      periodoCaption: leerJson(card, "cuerpo3d-periodo-caption") || "",
      sistemaNivel: leerJson(card, "cuerpo3d-sistemas-nivel") || {},
      sistemaLectura: leerJson(card, "cuerpo3d-sistemas-lectura") || {},
      sistemaFuente: leerJson(card, "cuerpo3d-sistemas-fuente") || {},
      sistemaSinDatosTexto: leerJson(card, "cuerpo3d-sistemas-sin-datos-texto") || "",
      sistemaNivelVentanas: { "30": leerJson(card, "cuerpo3d-sistemas-nivel-30") || {}, "90": leerJson(card, "cuerpo3d-sistemas-nivel-90") || {} },
      sistemaLecturaVentanas: { "30": leerJson(card, "cuerpo3d-sistemas-lectura-30") || {}, "90": leerJson(card, "cuerpo3d-sistemas-lectura-90") || {} },
      pielLinea: leerJson(card, "cuerpo3d-piel-linea") || "",
      rutaPintor: leerJson(card, "cuerpo3d-ruta-pintor") || "",
    };
    var capasSistemaSet = {};
    CAPAS_SISTEMA.forEach(function (c) { if (datos.rutasMascarasSistema[c]) capasSistemaSet[c] = true; });
    var objetivoSet = {};
    datos.objetivo.forEach(function (r) { objetivoSet[r] = true; });
    var lesionSet = {};
    datos.lesion.forEach(function (r) { lesionSet[r] = true; });
    /* BODY-TENDENCIAS-ARREGLO-1 ruling 4: Tendencias carries its own window in `data-periodo-
       inicial` (its own range control is the only one, never this card's own giro-periodo-seg,
       which the template does not render there) -- read it instead of localStorage, so a person's
       stored pick on Hoy/Turnos never leaks into a screen whose own period control is gone. Every
       other screen carries no such attribute and keeps leerPeriodo()'s own stored-pick behaviour. */
    var periodoFijo = track.dataset.periodoInicial || "";
    var periodo = periodoFijo || leerPeriodo();
    function estadosActuales() { return periodo === "7" ? datos.estados : (datos.ventanas[periodo] || datos.estados); }
    function nivelSistemaActual(capaSistema) {
      var m = periodo === "7" ? datos.sistemaNivel : (datos.sistemaNivelVentanas[periodo] || datos.sistemaNivel);
      return (capaSistema in m) ? m[capaSistema] : null;
    }
    function lecturaSistemaActual(capaSistema) {
      var m = periodo === "7" ? datos.sistemaLectura : (datos.sistemaLecturaVentanas[periodo] || datos.sistemaLectura);
      return (capaSistema in m) ? m[capaSistema] : null;
    }

    var escena = track.querySelector(".giro-escena");
    var ca = track.querySelector(".giro-cuadro.a");
    var cb = track.querySelector(".giro-cuadro.b");
    var tinte = track.querySelector(".giro-tinte");
    var tinteB = track.querySelector(".giro-tinte-b");
    var meta = track.querySelector(".giro-meta");
    var metaB = track.querySelector(".giro-meta-b");
    var cargando = track.querySelector(".giro-cargando");
    var esfera = track.querySelector(".giro-esfera");
    var angulo = track.querySelector(".giro-angulo");
    var leyenda = track.querySelector(".giro-leyenda");
    var detalle = card.querySelector(".cuerpo3d-detalle");
    var sistemaInfo = track.querySelector(".giro-sistema-info");
    var sistemaLectura = track.querySelector(".giro-sistema-lectura");
    var sistemaMedidor = track.querySelector(".giro-sistema-medidor-barra");
    var sistemaFuente = track.querySelector(".giro-sistema-fuente");
    var objetivoCaption = track.querySelector(".giro-objetivo-caption");
    var periodoSeg = track.querySelector(".giro-periodo-seg");
    var periodoCaption = track.querySelector(".giro-periodo-caption");
    var dialogo = track.querySelector(".musculo-dialog");
    var dialogoCuerpo = dialogo ? dialogo.querySelector(".musculo-dialog-cuerpo") : null;
    var dialogoCerrar = track.querySelector(".musculo-dialog-cerrar");
    var botonesCapa = track.querySelectorAll(".giro-capa-btn");
    var botonesVista = track.querySelectorAll("[data-ir]");
    var botonesPeriodo = track.querySelectorAll("[data-periodo]");
    if (!escena || !ca || !cb || !tinte || !meta || !tinteB || !metaB) return;

    var ctxT = tinte.getContext("2d"), ctxM = meta.getContext("2d");
    var ctxTB = tinteB.getContext("2d"), ctxMB = metaB.getContext("2d");
    var quieto = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)");

    for (var j = 0; j < N; j++) esfera.appendChild(document.createElement("i"));

    /* BODY-TENDENCIAS-ARREGLO-1 finding: CAPA_TINTADA ("giro", the muscle layer) is not always one
       of this screen's own offered layers -- Tendencias' and Turnos' own capas_ids never include it
       (body/rutas/comun.py's giro_ctx_base, restricted per screen). Hardcoding the active layer to
       CAPA_TINTADA regardless left `capa` pointing at a layer with no frames in rutasCapas on those
       two screens: listaDe("giro") read an empty array, so ca/cb never got a src (the blank figure),
       while pintar() still believed a muscle layer was showing (tintar stayed true) and painted it
       from undefined frame/shadow sources (one of the two console 404s). The template already marks
       the first layer button "on" (loop.first) -- read that back instead of assuming "giro". */
    var botonCapaInicial = track.querySelector(".giro-capa-btn.on");
    var capa = (botonCapaInicial && botonCapaInicial.dataset.capa) || CAPA_TINTADA;
    var cargadas = {}, etiquetas = {};
    var pos = 0, animando = null;
    var resaltadas = null;  // null = no highlight active, else an array of region keys
    var pulsoAnim = null, pulsoPendiente = false;  // BODY-MUSCULO-ANIMACION-1 ruling 2
    var enfocado = false;  // BODY-MUSCULO-FOCO-1: true while the figure is zoomed on one muscle

    /* BODY-MUSCULO-FOCO-1: zoom toward a muscle's own centroid (musculoEnfocar), back to scale 1
       (musculoDesenfocar) -- the figure's own scene, `escena`, carries every layer together, so
       one transform moves them all. `.musculo-enfocado` only turns off pointer events (the
       keydown/pointerdown guards above handle the keyboard/drag paths); the transition itself
       lives on `.giro-escena` in body.css, switched off under prefers-reduced-motion by the
       existing global `*{transition:none}` rule. */
    function musculoEnfocar(region) {
      var foco = VISTA_FOCO[region];
      if (!foco) return;
      var cx = foco[1], cy = foco[2];
      var ty = (ZOOM_BANDA - cy) * 100 / ZOOM_FOCO;
      escena.style.transformOrigin = (cx * 100) + "% " + (cy * 100) + "%";
      escena.style.transform = "scale(" + ZOOM_FOCO + ") translateY(" + ty.toFixed(2) + "%)";
      escena.classList.add("musculo-enfocado");
      enfocado = true;
    }
    function musculoDesenfocar() {
      escena.style.transform = "";
      escena.style.transformOrigin = "";
      escena.classList.remove("musculo-enfocado");
      enfocado = false;
    }
    track.__musculoEnfocar = musculoEnfocar;
    track.__musculoDesenfocar = musculoDesenfocar;

    function listaDe(c) { return datos.rutasCapas[c] || []; }

    /* Ruling 5: a single view's frame image, decoded by the browser -- called once per index by
       `precargarVistas` below, which `precargarVistas(capa, vecinos(...))` uses for the at-rest
       neighbour set and the warm-up on layer switch. Never the old `precargar(c)`, which fetched
       a whole layer's 16 frames at once regardless of what was on screen. */
    function precargarUnaVista(c, i) {
      return new Promise(function (ok) {
        var src = listaDe(c)[i];
        if (!src) { ok(); return; }
        var img = new Image();
        img.onload = function () { (img.decode ? img.decode() : Promise.resolve()).then(ok, ok); };
        img.onerror = ok;
        img.src = src;
      });
    }

    function precargarVistas(c, indices) {
      return Promise.all(indices.map(function (i) { return precargarUnaVista(c, i); }));
    }

    /* Ruling 5: "the view on screen, then its two neighbours each side", nearest first. */
    function vecinos(k) {
      return [mod(k, N), mod(k - 1, N), mod(k + 1, N), mod(k - 2, N), mod(k + 2, N)];
    }

    function cargarMascara(k) {
      if (etiquetas[k]) return etiquetas[k];
      etiquetas[k] = new Promise(function (ok) {
        var src = datos.rutasMascaras[k];
        if (!src) { ok(null); return; }
        var im = new Image();
        im.onload = function () {
          var c = document.createElement("canvas");
          c.width = im.naturalWidth; c.height = im.naturalHeight;
          var x = c.getContext("2d");
          x.drawImage(im, 0, 0);
          var d = x.getImageData(0, 0, c.width, c.height).data;
          var a = GiroPintor.indicesDesdeMascara(d);
          ok({ a: a, w: c.width, h: c.height });
        };
        im.onerror = function () { ok(null); };
        im.src = src;
      });
      return etiquetas[k];
    }

    /* BODY-GIRO-COLOR-1 ruling 1: the muscle frame's own shading (luminance), read from the real
       artwork once per frame index and cached the same way the mask is -- the state colour is
       painted AT that shading, never flat, so the muscles keep their modelling instead of looking
       like flat stickers. The frame and mask share the same pixel grid (both 816x1432), so index p
       lines up between L.a and S.l without any scaling.
       BODY-GIRO-SISTEMAS-1 ruling 3b: the SAME read, generalised to any layer's own frame (never
       only CAPA_TINTADA) -- a system layer shades off its own artwork, cached per (capa, k).
       BODY-GIRO-FLUIDO-1 ruling 6: released (`delete sombras[clave]`) right after a paint uses it
       -- a view revisited later just redecodes from the browser's own HTTP cache, rather than this
       script holding every view's raw shading+RGBA (~9 MB each) for the life of the page. */
    var sombras = {};
    function cargarSombraCapa(capaSombra, k) {
      var clave = capaSombra + ":" + k;
      if (sombras[clave]) return sombras[clave];
      sombras[clave] = new Promise(function (ok) {
        var src = listaDe(capaSombra)[k];
        if (!src) { ok(null); return; }
        var im = new Image();
        im.onload = function () {
          var c = document.createElement("canvas");
          c.width = im.naturalWidth; c.height = im.naturalHeight;
          var x = c.getContext("2d");
          x.drawImage(im, 0, 0);
          var d = x.getImageData(0, 0, c.width, c.height).data;
          var a = GiroPintor.luminancia(d);
          /* BODY-GIRO-IMAGENES-1 ruling 0b: `d`, the frame's own raw RGBA, travels alongside the
             luminance array now -- every painter reads its alpha channel instead of hard-coding
             255, and the system fallback's unlit pixels read its colour channels instead of the
             grey `base` derived from `l` (fix 1/2, the same decode, no second image load). */
          ok({ l: a, d: d, w: c.width, h: c.height });
        };
        im.onerror = function () { ok(null); };
        im.src = src;
      });
      return sombras[clave];
    }
    function cargarSombra(k) { return cargarSombraCapa(CAPA_TINTADA, k); }

    /* BODY-GIRO-SISTEMAS-1 ruling 1: a system's own 16-mask set, loaded lazily on that layer's
       first choice, exactly like a layer's own frames (precargarUnaVista above), never before. The
       mask's grey value /10 is 0 (nothing), 1 (primary organ/structure) or 2 (secondary -- vessels
       for corazon, brain for nervios, mask value 20). The centroid of every primary pixel is
       computed once here too (cx/cy, pixel space) -- HALO_CAPAS' own radial halo needs no separate
       anchor table, since the mask already carries where the organ sits at this very rotation
       frame. */
    var mascarasSistema = {};
    function cargarMascaraSistema(capaSistema, k) {
      var clave = capaSistema + ":" + k;
      if (mascarasSistema[clave]) return mascarasSistema[clave];
      mascarasSistema[clave] = new Promise(function (ok) {
        var lista = datos.rutasMascarasSistema[capaSistema] || [];
        var src = lista[k];
        if (!src) { ok(null); return; }
        var im = new Image();
        im.onload = function () {
          var c = document.createElement("canvas");
          c.width = im.naturalWidth; c.height = im.naturalHeight;
          var x = c.getContext("2d");
          x.drawImage(im, 0, 0);
          var d = x.getImageData(0, 0, c.width, c.height).data;
          var m = GiroPintor.indicesDesdeMascaraSistema(d, c.width);
          ok({ a: m.a, w: c.width, h: c.height, cx: m.cx, cy: m.cy });
        };
        im.onerror = function () { ok(null); };
        im.src = src;
      });
      return mascarasSistema[clave];
    }

    /* BODY-GIRO-IMAGENES-1 ruling 0: a painted state image's own full RGBA, loaded lazily -- only
       for the (capa, estado, view) a painter is about to draw, cached by that same key, exactly
       the way cargarSombraCapa above loads a layer's own frame. Resolves to `null` when no
       manifest entry exists for that key (the painter then keeps today's code-tint path). */
    var imagenesEstado = {};
    function cargarImagenEstado(capa, estado, k) {
      var clave = capa + ":" + estado + ":" + k;
      if (imagenesEstado[clave]) return imagenesEstado[clave];
      imagenesEstado[clave] = new Promise(function (ok) {
        var src = datos.rutasImagenesEstado[capa + "|" + estado + "|" + pad2(k)];
        if (!src) { ok(null); return; }
        var im = new Image();
        im.onload = function () {
          var c = document.createElement("canvas");
          c.width = im.naturalWidth; c.height = im.naturalHeight;
          var x = c.getContext("2d");
          x.drawImage(im, 0, 0);
          ok(x.getImageData(0, 0, c.width, c.height));
        };
        im.onerror = function () { ok(null); };
        im.src = src;
      });
      return imagenesEstado[clave];
    }

    /* The tap reads a mask on the page's own thread (tocar), so it is decoded when the figure comes
       to rest on a view -- never while it turns, and never for a layer with nothing to tap. */
    function prepararToque() { if (capa === CAPA_TINTADA) cargarMascara(mod(Math.round(pos), N)); }

    /* BODY-GIRO-SISTEMAS-1 ruling 4: a lit system's own reading/meter/source line, shown under
       the figure in place of the muscle legend -- `piel` gets its own honest "never lit" line
       (ruling 2) through the same block, with no meter and no source.

       BODY-GIRO-SISTEMAS-VENTANA-WIRING-1 ruling 2: when the system has no level, that window's
       own `lectura` wins over the fixed fallback whenever it is a non-empty string (the honest
       marked-days reason comun.py's own map now carries for that case) -- only a genuinely empty
       `lectura` (no watch data at all) falls back to the one fixed line. */
    function actualizarSistemaInfo() {
      if (!sistemaInfo) return;
      if (capa === "piel") {
        sistemaInfo.hidden = !datos.pielLinea;
        if (sistemaLectura) sistemaLectura.textContent = datos.pielLinea || "";
        if (sistemaMedidor) sistemaMedidor.style.width = "0%";
        if (sistemaFuente) sistemaFuente.textContent = "";
        return;
      }
      if (!capasSistemaSet[capa]) { sistemaInfo.hidden = true; return; }
      var nivel = nivelSistemaActual(capa);
      var lectura = lecturaSistemaActual(capa);
      sistemaInfo.hidden = false;
      var sinDatos = nivel === null || nivel === undefined;
      if (sistemaLectura) sistemaLectura.textContent = sinDatos ? (lectura || datos.sistemaSinDatosTexto || "") : (lectura || "");
      if (sistemaMedidor) sistemaMedidor.style.width = (sinDatos ? 0 : Math.round(nivel * 100)) + "%";
      if (sistemaFuente) sistemaFuente.textContent = datos.sistemaFuente[capa] || "";
    }

    /* BODY-GIRO-FLUIDO-1 ruling 1: every painted view (muscle, system or vivid) is keyed, below, by
       layer + view + period + highlight + hatch scale -- a key already in `cachePintura` is only
       shown (`aplicarResultado`), never recomputed. `estadoCompartido()` and `calcularHatch()`
       below are the only two things `pintar`/`mostrar` compute before dispatching either frame's
       own paint (ruling 3: two independent canvas pairs, `vistas.a`/`vistas.b`). */
    var cachePintura = {};

    /* BODY-CUERPO-GIRO-LESION-2 ruling 1: the stripe/dash sizes are the 2D hatch's own CSS pixel
       sizes, converted into mask pixels through the mask's own scale against its DISPLAYED CSS
       width -- the fixed 6/2 mask-pixel stripe shrank to under one real pixel on a 375px phone
       and vanished. tinte.clientWidth is the canvas's displayed CSS width (object-fit:contain
       fills it exactly, since the mask's own 816/1432 ratio matches .giro-escena's); a width of 0
       (not yet laid out) falls back to the stage's own width, and if that is 0 too, escala is 1
       (mask px == CSS px, the old unscaled behaviour). `L` here is a fixed stand-in for the
       mask's own always-816 width, computed before any view has actually decoded (BODY-GIRO-
       FLUIDO-1 ruling 1 needs the key, and therefore the hatch scale, before the async decode
       that used to be the only place L.w came from). Returns a plain object -- `pintar`/`mostrar`
       compute it once and pass it down to both slots' own `pintarEn`, never a pair of outer
       variables two sibling closures would otherwise have to share. */
    function calcularHatch() {
      var L = { w: ANCHO_MASCARA };
      var anchoMostrado = tinte.clientWidth || escena.clientWidth || L.w;
      var escala = L.w / anchoMostrado;
      var anchoRaya = Math.max(2, Math.round(3 * escala));
      var periodoRaya = Math.max(anchoRaya + 1, Math.round(7 * escala));
      var onBorde = Math.max(1, Math.round(4 * escala));
      var offBorde = Math.max(1, Math.round(3 * escala));
      var periodoBorde = onBorde + offBorde;
      return {
        anchoRaya: anchoRaya, periodoRaya: periodoRaya, onBorde: onBorde, offBorde: offBorde,
        periodoBorde: periodoBorde,
        id: anchoRaya + "." + periodoRaya + "." + onBorde + "." + offBorde,
      };
    }

    function estadoCompartido() {
      var esMuscle = capa === CAPA_TINTADA;
      var esSistema = !!capasSistemaSet[capa];
      var tintar = esMuscle || esSistema;
      var hayResalte = esMuscle && !!(resaltadas && resaltadas.length);
      escena.classList.toggle("con-meta", (esMuscle && (datos.objetivo.length > 0 || datos.lesion.length > 0)) ||
        hayResalte || (esSistema && !!HALO_CAPAS[capa]));
      /* BODY-MUSCULO-ANIMACION-2 ruling 2: while a highlight is active, the meta canvas's own
         ambient breathing (giro-latido, body.css) is scoped off -- the two finite pulse cycles
         are the only motion, and the outline holds steady at full opacity after. With no
         highlight the goal ring/injury hatch/system halo keep breathing exactly as today. */
      escena.classList.toggle("con-resalte", hayResalte);
      if (leyenda) leyenda.hidden = !esMuscle;
      if (objetivoCaption) objetivoCaption.hidden = !esMuscle;
      if (detalle) detalle.hidden = !esMuscle;
      if (periodoSeg) periodoSeg.hidden = !tintar;
      if (periodoCaption) periodoCaption.hidden = !tintar;
      actualizarSistemaInfo();
      return { esMuscle: esMuscle, esSistema: esSistema, tintar: tintar, hayResalte: hayResalte };
    }

    /* BODY-GIRO-FLUIDO-1 ruling 2: a Worker built from the SAME giro_pintor.js, when the browser
       offers both Worker and OffscreenCanvas; a browser missing either falls straight to the
       plain-script path below, no Worker ever created. A Worker that errors falls back once and
       stays there (`workerFallo`). */
    var workerDisponible = (typeof Worker !== "undefined" && typeof OffscreenCanvas !== "undefined" && !!datos.rutaPintor);
    var workerFallo = false, trabajadores = [], workerIdSeq = 0, workerPendientes = {};
    /* Two workers when the machine has cores to spare: a view takes a few hundred ms to decode and
       paint, and the first full turn asks for all sixteen. */
    var N_TRABAJADORES = (navigator.hardwareConcurrency || 2) > 4 ? 2 : 1;

    function fallarTrabajadores() {
      workerFallo = true;
      var pendientes = workerPendientes;
      workerPendientes = {};
      trabajadores.forEach(function (t) { t.terminate(); });
      trabajadores = [];
      Object.keys(pendientes).forEach(function (id) { pendientes[id].reject(new Error("pintor")); });
    }

    function crearTrabajador() {
      var t = new Worker(datos.rutaPintor);
      t.onmessage = function (ev) {
        var msg = ev.data, p = workerPendientes[msg.id];
        if (!p) return;
        delete workerPendientes[msg.id];
        if (!msg.ok) { p.reject(new Error("pintor")); return; }
        var resultado = { w: msg.w, h: msg.h, tinteImagen: msg.tinteBitmap, cx: msg.cx, cy: msg.cy };
        if (msg.metaBitmap) resultado.metaImagen = msg.metaBitmap;
        if (msg.metaBuffer) {
          resultado.metaImageData = new ImageData(new Uint8ClampedArray(msg.metaBuffer), msg.w, msg.h);
          resultado.indicesResalte = msg.indicesResalte;
        }
        p.resolve(resultado);
      };
      t.onerror = fallarTrabajadores;
      return t;
    }

    function pedirAlWorker(mensaje) {
      return new Promise(function (resolve, reject) {
        if (trabajadores.length < N_TRABAJADORES) trabajadores.push(crearTrabajador());
        var id = ++workerIdSeq;
        mensaje.id = id;
        workerPendientes[id] = { resolve: resolve, reject: reject };
        trabajadores[id % trabajadores.length].postMessage(mensaje);
      });
    }

    function listaEstadosNecesariosPares(k, estadosActivos) {
      var mapa = {};
      REGION.forEach(function (nombre) {
        if (!nombre) return;
        var e = estadosActivos[nombre];
        if (e && datos.rutasImagenesEstado[CAPA_TINTADA + "|" + e + "|" + pad2(k)]) mapa[e] = true;
      });
      return Object.keys(mapa).map(function (e) {
        return [e, datos.rutasImagenesEstado[CAPA_TINTADA + "|" + e + "|" + pad2(k)]];
      });
    }

    /* Ruling 2: the main-thread fallback, used directly when no Worker is available and as the
       retry target once a Worker has failed. BODY-GIRO-FLUIDO-2: this runs once per PICTURE, not
       per slot -- `pedirCuadro` below owns the one-job-per-picture dispatch (`enCurso`) and keeps
       whatever it resolves in `cachePintura` for any slot still waiting on that exact key, even
       one a fast turn has since moved past; only a layer switch in between
       (`capaPedida !== capa`) throws an answer away. */
    function crearRutaPrincipalMusculo() {
      return function (k, ctx) {
        var estadosNecesarios = {};
        REGION.forEach(function (nombre) {
          if (!nombre) return;
          var e = ctx.estadosActivos[nombre];
          if (e && datos.rutasImagenesEstado[CAPA_TINTADA + "|" + e + "|" + pad2(k)]) estadosNecesarios[e] = true;
        });
        var listaEstados = Object.keys(estadosNecesarios);
        return Promise.all([cargarMascara(k), cargarSombra(k)].concat(
          listaEstados.map(function (e) { return cargarImagenEstado(CAPA_TINTADA, e, k); })
        )).then(function (res) {
          var L = res[0], S = res[1];
          if (!L || !S) return;
          var imagenes = {};
          listaEstados.forEach(function (e, idx) { imagenes[e] = res[2 + idx].data; });
          var resultado = GiroPintor.pintarMusculo({
            w: L.w, h: L.h, mascara: L.a, lum: S.l, frame: S.d,
            estadosActivos: ctx.estadosActivos, coloresPorEstado: ctx.coloresPorEstado,
            objetivoSet: ctx.objetivoSet, lesionSet: ctx.lesionSet, resaltadas: ctx.resaltadas,
            imagenesEstado: imagenes, anchoRaya: ctx.anchoRaya, periodoRaya: ctx.periodoRaya,
            onBorde: ctx.onBorde, offBorde: ctx.offBorde, periodoBorde: ctx.periodoBorde,
          });
          /* Ruling 6: the raw decode this view just used is released -- a later revisit redecodes
             from the browser's own cache rather than this script holding it for the page's life. */
          delete sombras[CAPA_TINTADA + ":" + k];
          listaEstados.forEach(function (e) { delete imagenesEstado[CAPA_TINTADA + ":" + e + ":" + k]; });
          return { w: L.w, h: L.h, tinteImagen: new ImageData(resultado.tinte, L.w, L.h),
                   metaImageData: new ImageData(resultado.meta, L.w, L.h), indicesResalte: resultado.indicesResalte };
        });
      };
    }
    var rutaPrincipalMusculo = crearRutaPrincipalMusculo();

    function crearRutaPrincipalSistema() {
      return function (k, capaSistema) {
        var rutaVivido = datos.rutasImagenesEstado[capaSistema + "|alto|" + pad2(k)];
        if (rutaVivido) {
          return Promise.all([cargarSombraCapa(capaSistema, k), cargarImagenEstado(capaSistema, "alto", k)]).then(function (res) {
            var S = res[0], V = res[1];
            if (!S || !V) return;
            var resultado = GiroPintor.pintarVivido({ w: S.w, h: S.h, frame: S.d, vivido: V.data, nivel: nivelSistemaActual(capaSistema) });
            delete sombras[capaSistema + ":" + k];
            delete imagenesEstado[capaSistema + ":alto:" + k];
            return { w: S.w, h: S.h, tinteImagen: new ImageData(resultado.tinte, S.w, S.h), cx: null, cy: null };
          });
        }
        return Promise.all([cargarMascaraSistema(capaSistema, k), cargarSombraCapa(capaSistema, k)]).then(function (res) {
          var L = res[0], S = res[1];
          if (!L || !S) return;
          var resultado = GiroPintor.pintarSistema({
            w: L.w, h: L.h, mascara: L.a, lum: S.l, frame: S.d,
            nivel: nivelSistemaActual(capaSistema), color: leerColorSistema(capaSistema), pesoMascara: PESO_MASCARA,
          });
          delete sombras[capaSistema + ":" + k];
          return { w: L.w, h: L.h, tinteImagen: new ImageData(resultado.tinte, L.w, L.h), cx: L.cx, cy: L.cy };
        });
      };
    }
    var rutaPrincipalSistema = crearRutaPrincipalSistema();

    function pedirMusculo(k, ctx) {
      if (workerDisponible && !workerFallo) {
        return pedirAlWorker({
          tarea: "musculo", srcMascara: datos.rutasMascaras[k], srcFrame: listaDe(CAPA_TINTADA)[k],
          estadosNecesarios: listaEstadosNecesariosPares(k, ctx.estadosActivos), estadosActivos: ctx.estadosActivos,
          coloresPorEstado: ctx.coloresPorEstado, objetivoSet: ctx.objetivoSet, lesionSet: ctx.lesionSet,
          resaltadas: ctx.resaltadas, anchoRaya: ctx.anchoRaya, periodoRaya: ctx.periodoRaya,
          onBorde: ctx.onBorde, offBorde: ctx.offBorde, periodoBorde: ctx.periodoBorde,
        }).catch(function () {
          workerFallo = true;
          return rutaPrincipalMusculo(k, ctx);
        });
      }
      return rutaPrincipalMusculo(k, ctx);
    }

    function pedirSistema(k, capaSistema) {
      if (workerDisponible && !workerFallo) {
        var rutaVivido = datos.rutasImagenesEstado[capaSistema + "|alto|" + pad2(k)];
        var mensaje = rutaVivido
          ? { tarea: "vivido", srcFrame: listaDe(capaSistema)[k], srcVivido: rutaVivido, nivel: nivelSistemaActual(capaSistema) }
          : { tarea: "sistema", srcMascara: (datos.rutasMascarasSistema[capaSistema] || [])[k], srcFrame: listaDe(capaSistema)[k],
              nivel: nivelSistemaActual(capaSistema), color: leerColorSistema(capaSistema), pesoMascara: PESO_MASCARA };
        return pedirAlWorker(mensaje).catch(function () {
          workerFallo = true;
          return rutaPrincipalSistema(k, capaSistema);
        });
      }
      return rutaPrincipalSistema(k, capaSistema);
    }

    /* BODY-GIRO-SISTEMAS-1 ruling 3/3b: a lit system's own mask, tinted by its own CSS colour
       (never colour-keying the real artwork). */
    function leerColorSistema(capaSistema) {
      var valor = getComputedStyle(document.documentElement).getPropertyValue("--sistema-" + capaSistema).trim();
      var partes = valor.split(",").map(function (s) { return parseInt(s, 10); });
      return (partes.length === 3 && partes.every(function (n) { return !isNaN(n); })) ? partes : [140, 140, 140];
    }

    function dibujarResplandor(v, capaSistema, resultado, nivel, color) {
      v.ctxM.clearRect(0, 0, v.meta.width, v.meta.height);
      if (!HALO_CAPAS[capaSistema] || nivel === null || nivel === undefined ||
          resultado.cx === null || resultado.cx === undefined) return;
      var radio = Math.max(resultado.w, resultado.h) * (0.07 + 0.11 * nivel);
      v.ctxM.save();
      if ("filter" in v.ctxM) v.ctxM.filter = "blur(" + Math.round(radio * 0.35) + "px)";
      var grad = v.ctxM.createRadialGradient(resultado.cx, resultado.cy, 0, resultado.cx, resultado.cy, radio);
      grad.addColorStop(0, "rgba(" + color[0] + "," + color[1] + "," + color[2] + "," + (0.5 * nivel).toFixed(2) + ")");
      grad.addColorStop(1, "rgba(" + color[0] + "," + color[1] + "," + color[2] + ",0)");
      v.ctxM.fillStyle = grad;
      v.ctxM.beginPath();
      v.ctxM.arc(resultado.cx, resultado.cy, radio, 0, Math.PI * 2);
      v.ctxM.fill();
      v.ctxM.restore();
    }

    /* BODY-GIRO-FLUIDO-1 ruling 6: closes every cached picture that belonged to the layer just
       left -- an ImageBitmap the Worker produced is explicitly `.close()`d (it holds its own
       off-heap memory the garbage collector would not otherwise reclaim promptly); a plain
       ImageData is just dropped. */
    function limpiarCacheCapa(capaVieja) {
      Object.keys(cachePintura).forEach(function (clave) {
        var r = cachePintura[clave];
        if (r.capa === capaVieja) {
          soltarCuadro(r);
          delete cachePintura[clave];
        }
      });
    }

    var vistas = {
      a: { tinte: tinte, meta: meta, ctxT: ctxT, ctxM: ctxM, img: ca, clave: null, pedido: null },
      b: { tinte: tinteB, meta: metaB, ctxT: ctxTB, ctxM: ctxMB, img: cb, clave: null, pedido: null },
    };

    function verColores(v, si) {
      v.tinte.style.visibility = v.meta.style.visibility = si ? "visible" : "hidden";
      v.img.classList.toggle("giro-sin-color", !si);
    }

    function aplicarResultado(slot, clave, resultado) {
      var v = vistas[slot];
      if (slot === "a" && pulso && pulso.clave !== clave) detenerPulso(true);
      v.clave = clave;
      if (v.tinte.width !== resultado.w || v.tinte.height !== resultado.h) {
        v.tinte.width = v.meta.width = resultado.w;
        v.tinte.height = v.meta.height = resultado.h;
      }
      if (resultado.tinteImagen instanceof ImageData) {
        v.ctxT.putImageData(resultado.tinteImagen, 0, 0);
      } else {
        v.ctxT.clearRect(0, 0, resultado.w, resultado.h);
        v.ctxT.drawImage(resultado.tinteImagen, 0, 0);
      }
      if (resultado.metaImageData) {
        v.ctxM.putImageData(resultado.metaImageData, 0, 0);
      } else {
        v.ctxM.clearRect(0, 0, resultado.w, resultado.h);
        if (resultado.metaImagen) v.ctxM.drawImage(resultado.metaImagen, 0, 0);
        if (capasSistemaSet[capa] && HALO_CAPAS[capa] && resultado.cx !== null && resultado.cx !== undefined) {
          dibujarResplandor(v, capa, resultado, nivelSistemaActual(capa), leerColorSistema(capa));
        }
      }
      verColores(v, true);
      if (slot === "a") intentarPulso();
    }

    /* ONE JOB PER PICTURE. `deseadas` is what the figure wants now, most urgent first: the two
       views on screen, then the ones the turn is heading to. A picture is asked for once (`enCurso`
       holds it until it answers), at most one per worker is out at a time -- so a fast drag can
       never bury the view it stopped on under requests for the ones it passed -- and an answer is
       ALWAYS kept, whether or not its view is still on screen: the work is done, the next pass
       shows it at once. Only a layer that was left drops its answers. */
    var enCurso = {}, nEnCurso = 0, deseadas = [];
    var tocada = false, sentido = 0;

    function variante(hatch) {
      return periodo + "|" + ((resaltadas && resaltadas.length) ? resaltadas.slice().sort().join(",") : "") + "|" + hatch.id;
    }
    function claveDe(k, hatch) { return capa + "|" + k + "|" + variante(hatch); }

    function planear(q, estado, hatch) {
      deseadas = [];
      if (!estado.tintar) return;
      var conWorker = workerDisponible && !workerFallo;
      var i = Math.floor(q), frente = q + sentido * 1.5, resto = [], k;
      var dist = function (a, b) { var d = mod(a - b, N); return Math.min(d, N - d); };
      for (k = 0; k < N; k++) {
        if (k === mod(i, N) || k === mod(i + 1, N)) continue;
        /* Without a worker every paint is the page's own time: only what is on screen. At rest,
           the two neighbours each side; the other views once the person touches the figure
           -- a highlight keeps to the neighbours: it is gone with the next tap. */
        if (conWorker && ((tocada && !estado.hayResalte) || dist(k, q) <= 2)) resto.push(k);
      }
      resto.sort(function (a, b) { return dist(a, frente) - dist(b, frente); });
      var cerca = mod(Math.round(q), N), otra = cerca === mod(i, N) ? mod(i + 1, N) : mod(i, N);
      deseadas = [cerca, otra].concat(resto).map(function (v) { return { k: v, clave: claveDe(v, hatch), hatch: hatch }; });
      despachar();
    }

    function despachar() {
      var cupo = workerDisponible && !workerFallo ? N_TRABAJADORES : 1;
      for (var n = 0; n < deseadas.length && nEnCurso < cupo; n++) {
        var d = deseadas[n];
        if (!cachePintura[d.clave] && !enCurso[d.clave] && !fallidas[d.clave]) pedirCuadro(d);
      }
    }

    function pedirCuadro(d) {
      var capaPedida = capa, h = d.hatch;
      enCurso[d.clave] = true;
      nEnCurso++;
      (capa === CAPA_TINTADA ? pedirMusculo(d.k, {
        estadosActivos: estadosActuales(), coloresPorEstado: datos.colores, objetivoSet: objetivoSet,
        lesionSet: lesionSet, resaltadas: resaltadas, anchoRaya: h.anchoRaya, periodoRaya: h.periodoRaya,
        onBorde: h.onBorde, offBorde: h.offBorde, periodoBorde: h.periodoBorde,
      }) : pedirSistema(d.k, capa)).then(function (resultado) {
        if (!resultado) { fallidas[d.clave] = true; return; }
        resultado.capa = capaPedida;
        if (capaPedida !== capa) { soltarCuadro(resultado); return; }
        cachePintura[d.clave] = resultado;
        podarCache();
        ["a", "b"].forEach(function (slot) {
          if (vistas[slot].pedido === d.clave && vistas[slot].clave !== d.clave) aplicarResultado(slot, d.clave, resultado);
        });
      }).catch(function () { fallidas[d.clave] = true; }).then(function () {
        delete enCurso[d.clave];
        nEnCurso--;
        despachar();
      });
    }
    var fallidas = {};

    function soltarCuadro(r) {
      [r.tinteImagen, r.metaImagen].forEach(function (b) { if (b && typeof b.close === "function") b.close(); });
    }

    /* A finished picture is ~9 MB. Kept: one full turn of the variant on screen (period, highlight,
       hatch) and a few of the last one; the oldest others go first. */
    var MAX_CUADROS = N + 5;
    function podarCache() {
      var claves = Object.keys(cachePintura), sobra = claves.length - MAX_CUADROS;
      if (sobra <= 0) return;
      var querida = {};
      deseadas.forEach(function (d) { querida[d.clave] = true; });
      var sinResalte = "|" + periodo + "||";
      claves.sort(function (a, b) { return (a.indexOf(sinResalte) >= 0) - (b.indexOf(sinResalte) >= 0); });
      claves.forEach(function (c) {
        if (sobra <= 0 || querida[c]) return;
        soltarCuadro(cachePintura[c]);
        delete cachePintura[c];
        sobra--;
      });
    }

    /* A slot shows its own view's colours or none: the moment its view changes, the colours of the
       view before are hidden (visibility, never a fade) and its frame goes grey until its own
       picture lands. */
    function pintarEn(slot, k, opacidadObjetivo, estado, hatch) {
      var v = vistas[slot];
      v.tinte.style.opacity = estado.tintar ? String(opacidadObjetivo) : "0";
      /* The outline at rest breathes (body.css) or holds .7; a highlight holds full strength. */
      v.meta.style.opacity = estado.tintar ? String(opacidadObjetivo * (estado.hayResalte ? 1 : 0.7)) : "0";
      if (!estado.tintar) {
        v.ctxM.clearRect(0, 0, v.meta.width, v.meta.height);
        v.clave = null; v.pedido = null;
        v.img.classList.remove("giro-sin-color");
        return;
      }
      var clave = claveDe(k, hatch);
      v.pedido = clave;
      if (v.clave === clave) return;
      var cacheada = cachePintura[clave];
      if (cacheada) { aplicarResultado(slot, clave, cacheada); return; }
      /* Same view, another period or highlight: the old colours are still this view's own, so they
         stay until the new ones land -- no grey blink on a tap. */
      if (v.clave && v.clave.split("|").slice(0, 2).join("|") === capa + "|" + k) return;
      /* Turning with a highlight on: this view without the highlight, until its own lands. */
      var claveSin = capa + "|" + k + "|" + periodo + "||" + hatch.id;
      if (cachePintura[claveSin]) { aplicarResultado(slot, claveSin, cachePintura[claveSin]); return; }
      v.clave = null;
      verColores(v, false);
    }

    /* What a turn cannot change -- the layer's own lines, the legend's visibility, the hatch scale
       (it reads the stage's width, a layout) -- is worked out here, when the layer, the period, the
       highlight or the size changes, and only read while the figure turns. */
    var estadoActual = null, hatchActual = null;
    function pintar() {
      estadoActual = estadoCompartido();
      hatchActual = calcularHatch();
      mostrar(pos);
    }

    /* BODY-MUSCULO-ANIMACION-1 ruling 2: 2 cycles over PULSO_DURACION_MS, starting and ending at
       the border's own steady alpha (PULSO_ALFA_MAX) -- only the resalte pixels' own alpha byte is
       mutated each frame, then re-blitted; the tint canvas and the rest of the meta canvas (an
       objetivo ring, a lesion hatch) are never touched by this loop. `pulsoPendiente` (reduced
       motion never sets it, ruling 4) is what makes this fire once per NEW highlight rather than
       on every repaint a rotation or resize triggers while the same region stays highlighted. */
    var pulso = null;
    function alfaPulso(p, alfa) {
      for (var i = 0; i < p.indices.length; i++) p.buffer.data[p.indices[i] * 4 + 3] = alfa;
    }
    /* The pulse belongs to ONE picture. If that picture leaves the slot mid-pulse, its outline is
       put back at full strength (the picture is cached) and the pulse waits for the view the
       figure settles on -- never one view's outline drawn over another. */
    function detenerPulso(repetir) {
      if (!pulso) return;
      cancelAnimationFrame(pulsoAnim);
      pulsoAnim = null;
      alfaPulso(pulso, PULSO_ALFA_MAX);
      pulso = null;
      if (repetir && resaltadas) pulsoPendiente = true;
    }
    function intentarPulso() {
      var v = vistas.a, r = cachePintura[v.clave];
      if (!pulsoPendiente || animando || x0 !== null || v.clave !== v.pedido) return;
      if (capa !== CAPA_TINTADA || !r || !r.indicesResalte || !r.indicesResalte.length) return;
      pulsoPendiente = false;
      detenerPulso(false);
      iniciarPulso(v.clave, r.indicesResalte, r.metaImageData, v.ctxM);
    }
    function iniciarPulso(clave, indices, buffer, ctx) {
      var t0 = performance.now();
      pulso = { clave: clave, indices: indices, buffer: buffer };
      (function paso(t) {
        var u = Math.min(1, (t - t0) / PULSO_DURACION_MS);
        var onda = (1 + Math.cos(2 * Math.PI * PULSO_CICLOS * u)) / 2;
        alfaPulso(pulso, u < 1 ? Math.round(PULSO_ALFA_MIN + (PULSO_ALFA_MAX - PULSO_ALFA_MIN) * onda) : PULSO_ALFA_MAX);
        ctx.putImageData(buffer, 0, 0);
        if (u < 1) pulsoAnim = requestAnimationFrame(paso);
        else { pulsoAnim = null; pulso = null; }
      })(t0);
    }

    var ultimoCerca = null;

    function mostrar(p) {
      if (p !== pos) sentido = p > pos ? 1 : -1;
      pos = p;
      var srcs = listaDe(capa);
      var q = mod(p, N), i = Math.floor(q), f = q - i;
      if (quieto && quieto.matches) { i = mod(Math.round(q), N); f = 0; }
      var s = mod(i + 1, N);
      if (srcs[i] && ca.getAttribute("src") !== srcs[i]) ca.src = srcs[i];
      if (srcs[s] && cb.getAttribute("src") !== srcs[s]) cb.src = srcs[s];
      var g = Math.min(1, Math.max(0, (f - 0.25) / 0.5));
      var gSuave = g * g * (3 - 2 * g);
      /* The incoming frame fades in over the outgoing one, and the outgoing one then leaves: fully
         drawn, it stayed visible around the new silhouette like a second body. 1 - g^3 keeps the
         part both share above 90 percent opaque all the way through. */
      var opSale = 1 - gSuave * gSuave * gSuave;
      ca.style.opacity = opSale.toFixed(3);
      cb.style.opacity = gSuave.toFixed(3);
      escena.classList.toggle("girando", gSuave > 0);
      var cerca = mod(Math.round(q), N);
      /* Ruling 3: TWO tint/outline canvases, one per crossfading frame -- `tinte`/`meta` (slot
         "a") always carry `ca`'s own view at ca's own opacity (1), `tinteB`/`metaB` (slot "b")
         `cb`'s own view at cb's own opacity (gSuave) -- the SAME formula `cb.style.opacity` above
         just used, so a blend of two views always shows each view's own colours over its own
         picture. */
      var estado = estadoActual, hatch = hatchActual;
      pintarEn("a", i, opSale, estado, hatch);
      pintarEn("b", s, gSuave, estado, hatch);
      planear(q, estado, hatch);
      /* Ruling 5: the settle point keeps its own neighbours warm as the person's own turn moves,
         not only at the very first rest. */
      if (cerca !== ultimoCerca) {
        ultimoCerca = cerca;
        [].forEach.call(esfera.children, function (el, k) { el.className = k === cerca ? "on" : ""; });
        var nombre = datos.vistasTexto[cerca] || "";
        if (angulo) angulo.textContent = nombre;
        var grados = Math.round(cerca * PASO);
        var texto = (cerca % 4 === 0) ? nombre
          : datos.anguloTexto.replace("{vista}", nombre).replace("{grados}", String(grados));
        escena.setAttribute("aria-valuenow", String(grados));
        escena.setAttribute("aria-valuetext", texto);
        botonesVista.forEach(function (b) {
          var on = +b.dataset.ir === cerca;
          b.setAttribute("aria-checked", String(on));
          b.classList.toggle("on", on);
        });
        precargarVistas(capa, vecinos(cerca));
      }
    }

    function ir(destino) {
      if (animando) cancelAnimationFrame(animando);
      tocada = true;
      if (quieto && quieto.matches) { mostrar(destino); return; }
      var desde = pos, t0 = performance.now(), dur = Math.min(520, 140 + 50 * Math.abs(destino - desde));
      (function paso(t) {
        var u = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - u, 3);
        mostrar(u < 1 ? desde + (destino - desde) * e : destino);
        animando = u < 1 ? requestAnimationFrame(paso) : null;
        if (!animando) { intentarPulso(); prepararToque(); }
      })(t0);
    }

    function cercano(destino) {
      var d = mod(destino - pos, N);
      if (d > N / 2) d -= N;
      return pos + d;
    }

    /* BODY-GIRO-FLUIDO-1 ruling 1: a pointer drag fires `pointermove` far more often than the
       display repaints -- `moveRAF` coalesces every move since the last animation frame into the
       single latest one, so at most one `mostrar()` (and so at most one paint attempt per slot)
       runs per frame, however many `pointermove` events arrived in between. */
    var x0 = null, p0 = 0, id = null, toque = null;
    var moveRAF = null, moveClientX = null;
    escena.addEventListener("pointerdown", function (e) {
      /* BODY-MUSCULO-FOCO-1: the sheet is modal while the figure is zoomed toward a muscle --
         drag-to-turn is inert for that whole stretch (`enfocado`, set by musculoEnfocar below). */
      if (enfocado) return;
      if (animando) { cancelAnimationFrame(animando); animando = null; }
      x0 = e.clientX; p0 = pos; id = e.pointerId;
      tocada = true;
      escena.setPointerCapture(id);
      escena.classList.add("arrastrando");
      toque = { x: e.clientX, y: e.clientY };
    });
    escena.addEventListener("pointermove", function (e) {
      if (x0 === null || e.pointerId !== id) return;
      moveClientX = e.clientX;
      if (moveRAF) return;
      moveRAF = requestAnimationFrame(function () {
        moveRAF = null;
        var porPaso = Math.max(24, escena.clientWidth / 10);
        mostrar(p0 - (moveClientX - x0) / porPaso);
      });
    });
    function soltar(e) {
      if (x0 === null || e.pointerId !== id) return;
      var xIni = x0;
      x0 = null;
      if (moveRAF) { cancelAnimationFrame(moveRAF); moveRAF = null; mostrar(p0 - (e.clientX - xIni) / Math.max(24, escena.clientWidth / 10)); }
      escena.classList.remove("arrastrando");
      if (toque && Math.abs(e.clientX - toque.x) < 6 && Math.abs(e.clientY - toque.y) < 6) tocar(e.clientX, e.clientY);
      toque = null;
      ir(Math.round(pos));
    }
    escena.addEventListener("pointerup", soltar);
    escena.addEventListener("pointercancel", soltar);
    escena.addEventListener("keydown", function (e) {
      if (enfocado) return;  // BODY-MUSCULO-FOCO-1: arrow keys are inert while the sheet is modal.
      if (e.key === "ArrowLeft") { ir(Math.round(pos) + 1); e.preventDefault(); }
      else if (e.key === "ArrowRight") { ir(Math.round(pos) - 1); e.preventDefault(); }
      else if (e.key === "Home") { ir(cercano(0)); e.preventDefault(); }
    });
    botonesVista.forEach(function (b) {
      b.addEventListener("click", function () { ir(cercano(+b.dataset.ir)); });
    });
    botonesCapa.forEach(function (b) {
      b.addEventListener("click", function () {
        var c = b.dataset.capa;
        if (c === capa) return;
        var capaAnterior = capa;
        botonesCapa.forEach(function (x) {
          var on = x === b;
          x.classList.toggle("on", on);
          x.setAttribute("aria-checked", String(on));
        });
        /* BODY-MUSCULO-ANIMACION-2 ruling 1: leaving the muscle layer clears a tap's own
           highlight -- it has nothing to show on another layer and would otherwise reappear
           stale if the person switches back. */
        precargarVistas(c, vecinos(Math.round(pos))).then(function () {
          if (capaAnterior === CAPA_TINTADA) track.__giroLimpiar();
          limpiarCacheCapa(capaAnterior);
          capa = c;
          pos = Math.round(pos);
          pintar();
          prepararToque();
        });
      });
    });

    /* BODY-GIRO-PERIODO-1 ruling 2: switching the window never reloads a frame, a mask or a shadow
       -- only the tint's own colour lookup (estadosActuales()) and the legend/caption change. */
    function pulsarPeriodo() {
      botonesPeriodo.forEach(function (b) {
        var on = b.dataset.periodo === periodo;
        b.classList.toggle("on", on);
        b.setAttribute("aria-checked", String(on));
      });
    }
    function actualizarCaptionPeriodo() {
      if (periodoCaption) periodoCaption.textContent = datos.periodoCaption.replace("{n}", periodo);
    }
    botonesPeriodo.forEach(function (b) {
      b.addEventListener("click", function () {
        var p = b.dataset.periodo;
        if (p === periodo) return;
        periodo = p;
        guardarPeriodo(p);
        pulsarPeriodo();
        actualizarCaptionPeriodo();
        construirLeyenda();
        /* BODY-MUSCULO-ANIMACION-2 ruling 1: a window switch repaints every region's own state
           colour, so a tap's highlight+caption (both period-dependent) would go stale if left
           lit -- cleared here, same hook, before the repaint it already triggers below. */
        track.__giroLimpiar();
        if (capa === CAPA_TINTADA || capasSistemaSet[capa]) pintar();
        else actualizarSistemaInfo();
      });
    });

    /* Ruling 1: the hatch/outline scale is fixed to the mask when it is painted, so a size change
       of the stage (the desktop two-column layout, a rotation, a window resize) needs its own
       repaint to stay at the 2D hatch's own pitch -- the same redraw pintar() already does on
       every frame change, just re-triggered on resize instead of on a view change. */
    if (window.ResizeObserver) {
      new ResizeObserver(function () {
        if (capa === CAPA_TINTADA || capasSistemaSet[capa]) pintar();
      }).observe(escena);
    } else if (window.addEventListener) {
      window.addEventListener("resize", function () {
        if (capa === CAPA_TINTADA || capasSistemaSet[capa]) pintar();
      });
    }

    function construirLeyenda() {
      var cuenta = {};
      var estadosActivos = estadosActuales();
      REGION.forEach(function (r) {
        if (!r) return;
        var e = estadosActivos[r];
        if (e) cuenta[e] = (cuenta[e] || 0) + 1;
      });
      if (!leyenda) return;
      leyenda.innerHTML = "";
      ORDEN_ESTADOS.forEach(function (e) {
        if (!cuenta[e]) return;
        var c = datos.colores[e];
        var sp = document.createElement("span"), i = document.createElement("i");
        if (c) { i.style.background = "rgb(" + c.join(",") + ")"; }
        else { i.style.background = "transparent"; i.style.borderStyle = "dashed"; }
        sp.appendChild(i);
        sp.appendChild(document.createTextNode((datos.estadosTexto[e] || e) + " · " + cuenta[e]));
        leyenda.appendChild(sp);
      });
      if (datos.lesion.length) {
        var spL = document.createElement("span"), iL = document.createElement("i");
        iL.className = "lesion";
        spL.appendChild(iL);
        spL.appendChild(document.createTextNode(datos.lesionLeyenda.replace("{n}", String(datos.lesion.length))));
        leyenda.appendChild(spL);
      }
    }

    /* BODY-MUSCULO-DETALLE-1 ruling 5: one fetch per tap, cancelled (AbortController) and
       superseded (the `pedido !== controlador` check) if a newer tap arrives before this one
       resolves -- never two fragments racing to fill the same dialog. */
    var pedidoDetalle = null;
    function abrirDetalle(clave) {
      if (!dialogo || !dialogoCuerpo) return;
      if (pedidoDetalle && pedidoDetalle.abort) pedidoDetalle.abort();
      var controlador = window.AbortController ? new AbortController() : null;
      pedidoDetalle = controlador;
      /* BODY-MUSCULO-ANIMACION-1 ruling 1: the figure answers the tap before the network -- the
         SAME highlight hook the training calendar already uses (track.__giroResaltar/limpiar),
         never a second path. A newer tap's own call here moves the highlight on its own, since
         `resaltadas` always holds only the latest region. */
      track.__giroResaltar([clave]);
      /* BODY-MUSCULO-FOCO-1 ruling 2: the zoom starts here too -- before the network, the same
         reason the highlight above does. */
      musculoEnfocar(clave);
      var url = "/cuerpo/musculo/" + encodeURIComponent(clave) + "?dias=" + encodeURIComponent(periodo);
      fetch(url, { credentials: "same-origin", signal: controlador ? controlador.signal : undefined })
        .then(function (r) { return r.ok ? r.text() : null; })
        .then(function (html) {
          if (pedidoDetalle !== controlador) return;
          pedidoDetalle = null;
          if (html === null) { track.__giroLimpiar(); return; }
          dialogoCuerpo.innerHTML = html;
          /* BODY-MUSCULO-FOCO-1: every element the fragment marks `data-rgb` paints in the SAME
             state colour the chip already did -- the chip's own dot, the verdict line's text and
             the chart's current-week bar fill, never a literal rgb() in server-built markup. */
          dialogoCuerpo.querySelectorAll("[data-rgb]").forEach(function (el) {
            var c = el.getAttribute("data-rgb");
            if (!c) return;
            if (el.classList.contains("musculo-chip")) {
              var punto = el.querySelector(".musculo-chip-dot");
              if (punto) punto.style.background = "rgb(" + c + ")";
            } else if (el.tagName === "rect") {
              el.style.fill = "rgb(" + c + ")";
            } else {
              el.style.color = "rgb(" + c + ")";
            }
          });
          /* BODY-MUSCULO-FOCO-1: the "this week" tile's own bar width -- a `data-pct` attribute,
             never a server-built inline width declaration (tests/test_seguridad.py's guard),
             the same `el.style.width = pct + "%"` idiom assistant.js's own progress bar already
             uses. */
          var barra = dialogoCuerpo.querySelector(".musculo-tile-barra-relleno");
          if (barra) barra.style.width = barra.getAttribute("data-pct") + "%";
          if (typeof dialogo.showModal === "function") dialogo.showModal();
        })
        .catch(function () {
          var vigente = pedidoDetalle === controlador;
          pedidoDetalle = null;
          if (vigente) track.__giroLimpiar();
        });
    }
    if (dialogoCerrar && dialogo) {
      dialogoCerrar.addEventListener("click", function () { dialogo.close(); });
    }
    if (dialogo) {
      /* BODY-MUSCULO-ANIMACION-2 ruling 1: closing the pop-up no longer clears the highlight --
         the caption under the figure still names this muscle, so the figure keeps it lit
         (supersedes ANIMACION-1 ruling 1 on this one point). Focus still returns to the figure
         on every way the dialog closes -- Escape, the close button -- since all of them fire
         this one native `close` event. BODY-MUSCULO-FOCO-1: the zoom DOES reset here (ruling 2 --
         it is this pop-up's own motion, not the highlight), back to scale 1. */
      dialogo.addEventListener("close", function () { musculoDesenfocar(); escena.focus(); });
      /* BODY-MUSCULO-FOCO-1: a tap on the backdrop closes the sheet, same as the close button. */
      dialogo.addEventListener("click", function (e) { if (e.target === dialogo) dialogo.close(); });
    }

    function tocar(cx, cy) {
      if (capa !== CAPA_TINTADA) return;
      var k = mod(Math.round(pos), N);
      cargarMascara(k).then(function (L) {
        if (!L) return;
        var b = tinte.getBoundingClientRect();
        var esc = Math.min(b.width / L.w, b.height / L.h);
        var ox = b.left + (b.width - L.w * esc) / 2, oy = b.top + (b.height - L.h * esc) / 2;
        var x = Math.floor((cx - ox) / esc), y = Math.floor((cy - oy) / esc);
        /* BODY-MUSCULO-ANIMACION-2 ruling 1: a tap that resolves to NO region -- off the mask
           entirely, or on the background within its bounds -- clears any highlight the figure
           is still showing, same hook the training calendar uses. */
        if (x < 0 || y < 0 || x >= L.w || y >= L.h) { track.__giroLimpiar(); return; }
        var votos = {}, mejor = 0, ganador = 0;
        for (var dy = -12; dy <= 12; dy += 3) {
          for (var dx = -12; dx <= 12; dx += 3) {
            var yy = y + dy, xx = x + dx;
            if (yy < 0 || xx < 0 || yy >= L.h || xx >= L.w) continue;
            var r = L.a[yy * L.w + xx];
            if (!r) continue;
            votos[r] = (votos[r] || 0) + 1;
            if (votos[r] > mejor) { mejor = votos[r]; ganador = r; }
          }
        }
        if (!ganador) { track.__giroLimpiar(); return; }
        if (!detalle) return;
        var clave = REGION[ganador];
        var estado = estadosActuales()[clave];
        /* BODY-MUSCULO-ANIMACION-2 ruling 1: the tap itself lights the muscle on the figure, at
           once -- the same highlight hook abrirDetalle already uses, so a later "See details"
           click on the SAME region is a no-op pulse-wise (the hook's own already-highlighted
           guard). A tap on a different region moves the highlight here too. */
        track.__giroResaltar([clave]);
        var nombreCrudo = datos.nombres[clave] || clave;
        /* Ruling 3: only the caption's own first character is upper-cased -- the
           cuerpo3d-nombres map itself stays as it is, since other places read it mid-sentence. */
        var nombre = nombreCrudo.charAt(0).toUpperCase() + nombreCrudo.slice(1);
        var textoEstado = estado ? (datos.estadosTexto[estado] || estado) : "";
        detalle.textContent = "";
        detalle.appendChild(document.createTextNode(nombre + " — " + textoEstado));
        if (lesionSet[clave]) {
          detalle.appendChild(document.createElement("br"));
          detalle.appendChild(document.createTextNode(datos.lesionDetalle));
        }
        /* Ruling 5: the caption's own keyboard control, once a region is chosen -- a native
           <button>, focusable, Enter/Space already open the same dialog through its click event. */
        detalle.appendChild(document.createElement("br"));
        var botonDetalle = document.createElement("button");
        botonDetalle.type = "button";
        botonDetalle.className = "cuerpo3d-ver-detalle";
        botonDetalle.textContent = datos.verDetalleTexto;
        botonDetalle.addEventListener("click", function () { abrirDetalle(clave); });
        detalle.appendChild(botonDetalle);
      });
    }

    /* BODY-HISTORIA-ENTRENO-CALENDARIO-1 ruling 3: the calendar's own highlight hook, reached
       through window.Giro.resaltar/limpiar below -- stored on `track` itself so those module-level
       functions can find this card's own closure without a second registry. Rotates to the view
       where most of the chosen regions sit (front/back, LADO_MUSCULO) only when the figure is not
       already close to that side; never rotates on limpiar. */
    track.__giroResaltar = function (regiones) {
      var nuevo = (regiones && regiones.length) ? regiones : null;
      /* BODY-MUSCULO-ANIMACION-2 ruling 1: a call naming the SAME region(s) already highlighted
         (abrirDetalle calling the hook again for the muscle tocar just lit) must not restart the
         pulse -- only a genuinely new highlight (a different region, or none active before) gets
         a fresh pulsoPendiente. */
      var mismo = !!(nuevo && mismaResalte(nuevo, resaltadas));
      resaltadas = nuevo;
      /* Ruling 4: prefers-reduced-motion never sets this, so the region still highlights at once,
         full strength, with no pulse. */
      pulsoPendiente = !!(resaltadas && !mismo && !(quieto && quieto.matches));
      if (resaltadas && capa === CAPA_TINTADA) {
        /* BODY-MUSCULO-FOCO-1 ruling 1: exactly one region turns to ITS OWN best view
           (VISTA_FOCO), through the same ir(cercano(...)) turn as any other move -- several
           regions (the training calendar's own call) keep the front/back majority rule below,
           untouched. */
        if (resaltadas.length === 1 && VISTA_FOCO[resaltadas[0]]) {
          var destinoFoco = VISTA_FOCO[resaltadas[0]][0];
          var distFoco = mod(destinoFoco - pos, N);
          distFoco = Math.min(distFoco, N - distFoco);
          if (distFoco > 0) ir(cercano(destinoFoco));
        } else {
          var cuentaEspalda = 0;
          resaltadas.forEach(function (r) { if (LADO_MUSCULO[r] === "espalda") cuentaEspalda++; });
          var ladoObjetivo = cuentaEspalda > resaltadas.length / 2 ? "espalda" : "frente";
          var destino = VISTA_LADO[ladoObjetivo];
          var dist = mod(destino - pos, N);
          dist = Math.min(dist, N - dist);
          if (dist > 2) ir(cercano(destino));
        }
      }
      if (capa === CAPA_TINTADA) pintar();
    };
    track.__giroLimpiar = function () {
      resaltadas = null;
      pulsoPendiente = false;
      detenerPulso(false);
      musculoDesenfocar();
      if (capa === CAPA_TINTADA) pintar();
    };

    /* Ruling 5: at rest, only the view on screen and its two neighbours each side -- never the
       old `precargar(capa)` (that layer's full 16 frames) followed by every OTHER layer's own 16,
       both gone. Switching layer (botonesCapa above) and the person's own turn (mostrar above)
       are the only two places that warm anything beyond this set. */
    precargarVistas(capa, vecinos(0)).then(function () {
      pintar();
      if (cargando) cargando.hidden = true;
      prepararToque();
    });

    construirLeyenda();
    pulsarPeriodo();
    actualizarCaptionPeriodo();
  }

  function resaltar(card, regiones) {
    var track = card && card.querySelector(".cuerpo3d-track");
    if (track && track.__giroResaltar) track.__giroResaltar(regiones);
  }
  function limpiar(card) {
    var track = card && card.querySelector(".cuerpo3d-track");
    if (track && track.__giroLimpiar) track.__giroLimpiar();
  }

  // BODY-REDISENO-2-METAS ruling 4: the Goals screen's own "this week" strip -- each day's muscle
  // dots coloured from the SAME cuerpo3d-colores blob the figure's own legend reads (never a
  // literal rgb() in server markup, the established convention entreno_calendario.js's own
  // calendar dots already follow), and a day's own regions previewed on the figure on hover/focus
  // through resaltar/limpiar above -- the day still LINKS to its Día either way (ruling 4: "else a
  // plain link"), this only ever adds a preview before the click, never changes the navigation.
  // A no-op on every other screen: both selectors are empty there, this file's own CSP forbids an
  // inline <script> in goals.html itself (test_ancho_completo.py's NoInlineStyleOrScriptTest), so
  // this lives here instead, the one static script every screen with a figure already loads.
  function inicializarMetasSemana() {
    var dias = document.querySelectorAll(".metas-dia[data-regiones]");
    var dots = document.querySelectorAll(".metas-dot[data-estado]");
    if (!dias.length && !dots.length) return;
    var card = document.querySelector(".metas-figura-col .cuerpo-card");
    var coloresEl = card && card.querySelector(".cuerpo3d-colores");
    var colores = null;
    if (coloresEl) {
      try { colores = JSON.parse(coloresEl.textContent); } catch (e) { colores = null; }
    }
    dots.forEach(function (dot) {
      var c = colores && colores[dot.dataset.estado];
      if (c) { dot.style.background = "rgb(" + c.join(",") + ")"; }
      else { dot.classList.add("sin-color"); }
    });
    dias.forEach(function (el) {
      var regiones = (el.dataset.regiones || "").split(",").filter(Boolean);
      if (!regiones.length) return;
      el.addEventListener("mouseenter", function () { resaltar(card, regiones); });
      el.addEventListener("mouseleave", function () { limpiar(card); });
      el.addEventListener("focus", function () { resaltar(card, regiones); });
      el.addEventListener("blur", function () { limpiar(card); });
    });
  }

  window.Giro = { iniciar: iniciar, resaltar: resaltar, limpiar: limpiar };
  // BODY-GIRO-SOLO-3D-2: self-init, replacing giro-interruptor.js's own click-triggered call --
  // every `.cuerpo-card` the page holds gets its spin wired as soon as this script runs; `iniciar`
  // itself already no-ops a card with no `.cuerpo3d-track` (Turnos' own separate brain card).
  document.querySelectorAll(".cuerpo-card").forEach(iniciar);
  inicializarMetasSemana();
})();
