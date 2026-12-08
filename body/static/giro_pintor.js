/* BODY-GIRO-FLUIDO-1 ruling 2: the spin's own per-pixel painters (muscle tint with its outline
   canvas, the system tint, and the vivid blend), moved out of giro.js rule for rule, as pure
   functions over typed arrays -- no DOM, no `document`/`window` read anywhere below (checked by
   tests/test_giro_fluido.py). One copy of the rules, never two: both call sites below (the plain-
   script export used by giro.js's own main-thread fallback, and this same file's own Worker body,
   used when `new Worker()` and `OffscreenCanvas` both exist) reach the exact same functions.

   REGION mirrors giro.js's own copy (body/giro.py's GIRO_REGIONES byte for byte) -- duplicated
   data, not duplicated logic: a Worker runs with no access to giro.js's closures, so the one
   array both files need is the one thing this file keeps its own copy of. */
(function () {
  "use strict";

  var N = 16;
  var REGION = [null, "pecho", "hombros", "deltoides_post", "biceps", "triceps", "antebrazos", "abdomen",
                "oblicuos", "trapecio", "cuello", "espalda_alta", "dorsales", "lumbares", "gluteos",
                "cuadriceps", "aductores", "isquios", "gemelos", "tibiales"];

  function clamp01(x) { return Math.min(1, Math.max(0, x)); }

  /* BODY-GIRO-IMAGENES-1 ruling 0: the system blend's own "stay blue" weight -- measured against
     dev-protocol research/avatar-giro/banana/corazon-venas-azules.jpg, where the heart's painted
     blue vessels must survive the vivid-painting blend undimmed. `azul(r,g,b)` reads TODAY's own
     frame pixel (never the vivid painting) and returns how blue it already is, 0..1; the blend
     weight is nivel*(1-azul), so a fully blue pixel never moves toward the vivid colour. */
  var AZUL = { margenAlto: 12, anchoAlto: 16, margenBajo: 6, anchoBajo: 12, techoVerde: 195, anchoVerde: 30 };
  function azul(r, g, b) {
    return clamp01((b - Math.max(r, g) + AZUL.margenAlto) / AZUL.anchoAlto) *
      clamp01((Math.max(r, b) - g - AZUL.margenBajo) / AZUL.anchoBajo) *
      clamp01((AZUL.techoVerde - g) / AZUL.anchoVerde);
  }

  /* BODY-GIRO-ESTADO-HUECOS-1 ruling 1/2: the census (DECISIONS.md) read a painted state frame's
     own pixels at every region's mask, view and state, and found 29 holes left unpainted and
     reading as bare skin -- the neck amber of one view turning to pink skin at the next, while
     the mask agreed on the region the whole time. PIEL's five fields are the census's own skin
     test and its "more than half the region" cutoff, one copy, read by esPiel() and by
     pintarMusculo's own per-region decision below -- never duplicated. */
  var PIEL = { rMin: 190, difMin: 8, difMax: 40, gbMax: 12, umbral: 0.5 };
  function esPiel(r, g, b) {
    var dif = r - g;
    return r > PIEL.rMin && dif >= PIEL.difMin && dif <= PIEL.difMax && Math.abs(g - b) <= PIEL.gbMax;
  }

  /* Ruling 2 (one copy of the rules): the muscle frame's own shading, read from its raw RGBA --
     giro.js's main-thread fallback decode (cargarSombraCapa) and this file's own Worker decode
     both call this, rather than each keeping its own copy of the formula. */
  function luminancia(rgba) {
    var n = rgba.length / 4, a = new Float32Array(n), i;
    for (i = 0; i < n; i++) a[i] = (0.299 * rgba[i * 4] + 0.587 * rgba[i * 4 + 1] + 0.114 * rgba[i * 4 + 2]) / 255;
    return a;
  }

  /* The mask's own grey value, divided by 10, is the region/structure index -- the one extraction
     every mask (muscle region, or one of the four lit systems) shares. */
  function indicesDesdeMascara(rgba) {
    var n = rgba.length / 4, a = new Uint8Array(n), i;
    for (i = 0; i < n; i++) a[i] = Math.round(rgba[i * 4] / 10);
    return a;
  }

  /* Same extraction, plus the primary-pixel centroid (cx/cy, pixel space) HALO_CAPAS' radial halo
     anchors on -- computed once here, during mask decode, rather than a second pass over the mask
     later. */
  function indicesDesdeMascaraSistema(rgba, w) {
    var n = rgba.length / 4, a = new Uint8Array(n), i, v, sx = 0, sy = 0, cuenta = 0, xi, yi;
    for (i = 0; i < n; i++) {
      v = Math.round(rgba[i * 4] / 10);
      a[i] = v;
      if (v === 1) { xi = i % w; yi = (i - xi) / w; sx += xi; sy += yi; cuenta++; }
    }
    return { a: a, cx: cuenta ? sx / cuenta : null, cy: cuenta ? sy / cuenta : null };
  }

  /* BODY-GIRO-FLUIDO-1 ruling 2: the muscle layer's own tint, with its outline canvas (the
     objetivo ring / lesion hatch / resalte border share one pass, same as today). Pure over
     typed arrays: `o.mascara` is the region-index array (L.a), `o.lum`/`o.frame` the frame's own
     shading and raw RGBA (S.l/S.d), `o.estadosActivos` the region->estado map for the active
     period, `o.coloresPorEstado` the estado->rgb map (datos.colores), `o.imagenesEstado` the
     already-decoded estado->rgba map for every painted state this view can show, `o.objetivoSet`/
     `o.lesionSet`/`o.resaltadas` the region-key sets/array, and `o.anchoRaya`/`o.periodoRaya`/
     `o.onBorde`/`o.offBorde`/`o.periodoBorde` the hatch/dash sizes already scaled to the canvas's
     own displayed width (a DOM read, so giro.js computes these, never this file). */
  function pintarMusculo(o) {
    var L = { a: o.mascara }, S = { l: o.lum, d: o.frame };
    var w = o.w, h = o.h;
    var estadosActivos = o.estadosActivos;
    var colores = REGION.map(function (r) {
      if (!r) return null;
      var e = estadosActivos[r];
      return e ? (o.coloresPorEstado[e] || null) : null;
    });
    var objetivo = REGION.map(function (r) { return !!r && !!o.objetivoSet[r]; });
    var lesion = REGION.map(function (r) { return !!r && !!o.lesionSet[r]; });
    var resalteSet = {};
    if (o.resaltadas && o.resaltadas.length) o.resaltadas.forEach(function (rr) { resalteSet[rr] = true; });
    var resalteActivo = !!(o.resaltadas && o.resaltadas.length);
    var resalte = REGION.map(function (r) { return !!r && resalteActivo && !!resalteSet[r]; });
    var estadosPorRegion = REGION.map(function (nombre) { return nombre ? estadosActivos[nombre] : null; });
    var imagenes = o.imagenesEstado || {};
    var anchoRaya = o.anchoRaya, periodoRaya = o.periodoRaya, onBorde = o.onBorde, offBorde = o.offBorde,
        periodoBorde = o.periodoBorde;

    /* BODY-GIRO-ESTADO-HUECOS-1 ruling 1/3: measured once per call, before the per-pixel loop
       below -- giro.js's own cachePintura keeps whatever pintarMusculo returns for a (view,
       estado-combo) key, so this never re-runs per animation frame. For every region whose
       active estado has a painted frame in THIS view, count its mask pixels and how many of
       them read as skin (esPiel, alpha > 0) in that frame; when MORE than PIEL.umbral of them
       are skin -- a hole the painting left bare -- that region draws the code tint below
       instead of the painting (ruling 1). A region at exactly PIEL.umbral keeps the painting. */
    var usarPintura = [];
    (function calcularUsoPintura() {
      var total = [], piel = [], p0, r0, e0, IM0, n0 = L.a.length;
      for (p0 = 0; p0 < n0; p0++) {
        r0 = L.a[p0];
        if (!r0) continue;
        e0 = estadosPorRegion[r0];
        IM0 = e0 ? imagenes[e0] : null;
        if (!IM0) continue;
        total[r0] = (total[r0] || 0) + 1;
        if (IM0[p0 * 4 + 3] > 0 && esPiel(IM0[p0 * 4], IM0[p0 * 4 + 1], IM0[p0 * 4 + 2])) {
          piel[r0] = (piel[r0] || 0) + 1;
        }
      }
      for (r0 = 1; r0 < REGION.length; r0++) {
        usarPintura[r0] = !(total[r0] > 0 && piel[r0] > total[r0] * PIEL.umbral);
      }
    })();

    var d = new Uint8ClampedArray(w * h * 4), dm = new Uint8ClampedArray(w * h * 4);
    var W = w;
    var p, n = L.a.length, r, c, x, y, lum, s, g, e, IM, oculto;
    for (p = 0; p < n; p++) {
      r = L.a[p];
      lum = S.l[p];
      /* BODY-GIRO-IMAGENES-1 ruling 0: a region showing a painted state draws that state's own
         frame, clipped to the region's own mask value (checked first -- the mask's edge is
         the edge); BODY-GIRO-COLOR-1 rulings 1/2's code tint is the fallback for every other
         region, a tracked colour painted at the pixel's own shading (c * s, s clamped to a 1.1
         ceiling so a near-white highlight doesn't blow the colour out); a region with no
         reading (sin_datos/no_medido, colores[r] null) reads as quiet grey, same as a pixel in
         NO region at all (r === 0, ruling 0b) -- never the untinted green the real artwork is
         painted in or the frame's old paint, so an untracked region stands out rather than
         vanishing into whatever state colour is nearby.
         BODY-HISTORIA-ENTRENO-CALENDARIO-PULIDO-1 ruling 5: a region NOT in the current
         highlight (`oculto`) reads the SAME quiet grey, checked before the painted-state and
         tracked-colour paths so neither one ever runs for it -- never a darkened version of
         either, and only while a highlight is actually active. */
      e = r ? estadosPorRegion[r] : null;
      oculto = !!(resalteActivo && r && !resalteSet[REGION[r]]);
      IM = (!oculto && e && imagenes[e] && usarPintura[r]) ? imagenes[e] : null;
      if (IM) {
        d[p * 4] = IM[p * 4];
        d[p * 4 + 1] = IM[p * 4 + 1];
        d[p * 4 + 2] = IM[p * 4 + 2];
      } else if (oculto) {
        g = 0.3 + 0.7 * lum;
        d[p * 4] = Math.min(255, Math.round(232 * g));
        d[p * 4 + 1] = Math.min(255, Math.round(226 * g));
        d[p * 4 + 2] = Math.min(255, Math.round(218 * g));
      } else {
        c = colores[r];
        if (c) {
          s = Math.min(1.1, 0.32 + 0.86 * lum);
          d[p * 4] = Math.min(255, Math.round(c[0] * s));
          d[p * 4 + 1] = Math.min(255, Math.round(c[1] * s));
          d[p * 4 + 2] = Math.min(255, Math.round(c[2] * s));
        } else {
          g = 0.3 + 0.7 * lum;
          d[p * 4] = Math.min(255, Math.round(232 * g));
          d[p * 4 + 1] = Math.min(255, Math.round(226 * g));
          d[p * 4 + 2] = Math.min(255, Math.round(218 * g));
        }
      }
      /* ruling 0b fix 1: alpha comes from the layer frame's own alpha channel, never a
         hard-coded 255 -- outside the figure's own silhouette the frame is transparent, and
         painting it opaque there is what left a dark rectangle behind the panel (measured on
         pintarSistema, fixed here too for the same reason). */
      d[p * 4 + 3] = S.d[p * 4 + 3];
      /* BODY-CUERPO-GIRO-LESION-2 ruling 1/2: a diagonal hatch sized to read at the same pitch
         as the 2D `.limitada` hatch beside it, drawn above the tint set just above (overwriting
         it on its own stripe pixels), fully opaque (ruling 2 -- the old lower alpha read as a
         faint darkening once multiplied through the tint canvas's own 0.72 opacity) -- the
         stage's pinned --muted light value (#6B6358), never a CSS variable (a canvas pixel
         can't read one). */
      if (lesion[r]) {
        x = p % W; y = (p - x) / W;
        if ((x + y) % periodoRaya < anchoRaya) {
          d[p * 4] = 107; d[p * 4 + 1] = 99; d[p * 4 + 2] = 88; d[p * 4 + 3] = 255;
        }
      }
    }
    /* Ruling 3: the injured region's edge is also traced on the outline canvas, dashed at the
       same scale, same colour -- checked first, so a region that is both an objetivo target
       and an injury draws only the injury's outline (the objetivo's own colour never drawn
       there). */
    var H = h, R = 4, j2;
    var r2;
    /* BODY-MUSCULO-ANIMACION-1 ruling 2: every border pixel the resalte branch below actually
       draws, by its own flat index -- so the pulse can mutate just THOSE alpha bytes and
       re-blit, instead of re-running this whole W*H scan on every animation frame. */
    var indicesResalte = [];
    var RESALTE_BORDE = [34, 40, 52], PULSO_ALFA_MAX = 235;
    for (y = R; y < H - R; y++) {
      for (x = R; x < W - R; x++) {
        j2 = y * W + x;
        r2 = L.a[j2];
        if (!r2) continue;
        if (lesion[r2]) {
          if (lesion[L.a[j2 - R]] && lesion[L.a[j2 + R]] && lesion[L.a[j2 - R * W]] && lesion[L.a[j2 + R * W]]) continue;
          if ((x + y) % periodoBorde >= onBorde) continue;
          dm[j2 * 4] = 107; dm[j2 * 4 + 1] = 99; dm[j2 * 4 + 2] = 88; dm[j2 * 4 + 3] = 255;
        } else if (objetivo[r2]) {
          if (objetivo[L.a[j2 - R]] && objetivo[L.a[j2 + R]] && objetivo[L.a[j2 - R * W]] && objetivo[L.a[j2 + R * W]]) continue;
          dm[j2 * 4] = 34; dm[j2 * 4 + 1] = 40; dm[j2 * 4 + 2] = 52; dm[j2 * 4 + 3] = 235;
        } else if (resalte[r2]) {
          if (resalte[L.a[j2 - R]] && resalte[L.a[j2 + R]] && resalte[L.a[j2 - R * W]] && resalte[L.a[j2 + R * W]]) continue;
          dm[j2 * 4] = RESALTE_BORDE[0]; dm[j2 * 4 + 1] = RESALTE_BORDE[1]; dm[j2 * 4 + 2] = RESALTE_BORDE[2]; dm[j2 * 4 + 3] = PULSO_ALFA_MAX;
          indicesResalte.push(j2);
        }
      }
    }
    return { tinte: d, meta: dm, indicesResalte: indicesResalte };
  }

  /* Ruling 2: when a vivid painting exists for this (capaSistema, view), it -- never the
     mask/colour tint below -- is the whole layer: a per-pixel blend of today's own frame and the
     painting, weighted by nivel and held back from any pixel that is already blue in today's
     frame (azul() above), so the heart's own painted veins survive undimmed. Never clipped to the
     organ mask (the painting carries its own soft glow); no code tint, no halo. */
  function pintarVivido(o) {
    var w = o.w, h = o.h, nivelCrudo = o.nivel;
    var nivel = (nivelCrudo === null || nivelCrudo === undefined) ? 0 : nivelCrudo;
    var img = new Uint8ClampedArray(w * h * 4), d = img;
    var sd = o.frame, vd = o.vivido, n = sd.length, p, r, g, b, peso;
    for (p = 0; p < n; p += 4) {
      r = sd[p]; g = sd[p + 1]; b = sd[p + 2];
      peso = nivel * (1 - azul(r, g, b));
      d[p] = Math.round(r * (1 - peso) + vd[p] * peso);
      d[p + 1] = Math.round(g * (1 - peso) + vd[p + 1] * peso);
      d[p + 2] = Math.round(b * (1 - peso) + vd[p + 2] * peso);
      d[p + 3] = sd[p + 3];
    }
    return { tinte: d };
  }

  /* Ruling 2: a lit system's own mask, tinted by its own CSS colour -- `t` blends the frame's own
     neutral shading toward that colour, weighted by the mask's own primary/secondary split
     (o.pesoMascara) times the system's own `nivel` (0 at no reading, so a sin_datos frame paints
     exactly like the quiet grey an untracked muscle region already does). */
  function pintarSistema(o) {
    var L = { a: o.mascara }, S = { l: o.lum, d: o.frame };
    var w = o.w, h = o.h, nivel = o.nivel, color = o.color, pesoMascara = o.pesoMascara;
    var img = new Uint8ClampedArray(w * h * 4), d = img, sd = S.d;
    var n = L.a.length, p, idx, lum, s, g, base0, base1, base2, t, col0, col1, col2;
    for (p = 0; p < n; p++) {
      idx = L.a[p];
      /* ruling 0b fix 2: an unlit pixel (outside the organ, or no reading at all) shows the
         layer frame's own real colours now, never the grey `base` derived from luminance --
         that grey was hiding the heart's painted red/blue outside the lit organ (fix 1 reads
         alpha the same way, from the frame, not a hard-coded 255). */
      if (!idx || nivel === null) {
        d[p * 4] = sd[p * 4]; d[p * 4 + 1] = sd[p * 4 + 1]; d[p * 4 + 2] = sd[p * 4 + 2]; d[p * 4 + 3] = sd[p * 4 + 3];
        continue;
      }
      lum = S.l[p];
      g = 0.3 + 0.7 * lum;
      base0 = Math.min(255, Math.round(232 * g));
      base1 = Math.min(255, Math.round(226 * g));
      base2 = Math.min(255, Math.round(218 * g));
      t = Math.min(1, pesoMascara[idx] * nivel);
      s = Math.min(1.1, 0.32 + 0.86 * lum);
      col0 = Math.min(255, Math.round(color[0] * s));
      col1 = Math.min(255, Math.round(color[1] * s));
      col2 = Math.min(255, Math.round(color[2] * s));
      d[p * 4] = Math.round(base0 + (col0 - base0) * t);
      d[p * 4 + 1] = Math.round(base1 + (col1 - base1) * t);
      d[p * 4 + 2] = Math.round(base2 + (col2 - base2) * t);
      d[p * 4 + 3] = sd[p * 4 + 3];
    }
    return { tinte: d };
  }

  var GiroPintor = {
    luminancia: luminancia,
    indicesDesdeMascara: indicesDesdeMascara,
    indicesDesdeMascaraSistema: indicesDesdeMascaraSistema,
    azul: azul,
    pintarMusculo: pintarMusculo,
    pintarSistema: pintarSistema,
    pintarVivido: pintarVivido,
  };

  /* Ruling 2: this file is a Web Worker when loaded as one (`self` with no `window`) and a plain
     script otherwise -- `window.GiroPintor` is the plain-script export giro.js's own main-thread
     fallback calls directly; the Worker body below calls the exact same functions, never a second
     copy of the rules. */
  if (typeof window !== "undefined") {
    window.GiroPintor = GiroPintor;
    return;
  }

  /* Worker body: fetches and decodes every image a paint request names, itself -- `fetch` +
     `createImageBitmap` + `OffscreenCanvas`, never the DOM `Image`/`<canvas>` the main thread's
     own fallback decode uses (none of that exists in a Worker). A message answers the key it was
     asked (`msg.id`, echoed back unchanged); giro.js drops a stale answer itself (ruling 1), so
     this file does not track "the current request" on its own side. */
  function decodir(url) {
    return fetch(url, { credentials: "same-origin" }).then(function (r) { return r.blob(); })
      .then(function (blob) { return createImageBitmap(blob); })
      .then(function (bitmap) {
        var c = new OffscreenCanvas(bitmap.width, bitmap.height);
        var ctx = c.getContext("2d", { willReadFrequently: true });
        ctx.drawImage(bitmap, 0, 0);
        bitmap.close();
        return ctx.getImageData(0, 0, c.width, c.height);
      });
  }

  function aBitmapTransferible(rgba, w, h) {
    var c = new OffscreenCanvas(w, h);
    var ctx = c.getContext("2d");
    ctx.putImageData(new ImageData(rgba, w, h), 0, 0);
    return c.transferToImageBitmap();
  }

  self.onmessage = function (ev) {
    var msg = ev.data;
    var tarea = msg.tarea;
    if (tarea === "musculo") {
      Promise.all([decodir(msg.srcMascara), decodir(msg.srcFrame)].concat(
        (msg.estadosNecesarios || []).map(function (par) { return decodir(par[1]); })
      )).then(function (res) {
        var mascaraImg = res[0], frameImg = res[1];
        var imagenesEstado = {};
        (msg.estadosNecesarios || []).forEach(function (par, idx) { imagenesEstado[par[0]] = res[2 + idx].data; });
        var mascara = indicesDesdeMascara(mascaraImg.data);
        var lum = luminancia(frameImg.data);
        var resultado = pintarMusculo({
          w: frameImg.width, h: frameImg.height, mascara: mascara, lum: lum, frame: frameImg.data,
          estadosActivos: msg.estadosActivos, coloresPorEstado: msg.coloresPorEstado,
          objetivoSet: msg.objetivoSet, lesionSet: msg.lesionSet, resaltadas: msg.resaltadas,
          imagenesEstado: imagenesEstado, anchoRaya: msg.anchoRaya, periodoRaya: msg.periodoRaya,
          onBorde: msg.onBorde, offBorde: msg.offBorde, periodoBorde: msg.periodoBorde,
        });
        var tinteBitmap = aBitmapTransferible(resultado.tinte, frameImg.width, frameImg.height);
        /* The raw outline goes back only with a highlight: the pulse rewrites its alpha. */
        var conResalte = !!(resultado.indicesResalte && resultado.indicesResalte.length);
        var metaBitmap = conResalte ? null : aBitmapTransferible(resultado.meta, frameImg.width, frameImg.height);
        var metaBuffer = conResalte ? resultado.meta.buffer : null;
        self.postMessage({
          id: msg.id, ok: true, w: frameImg.width, h: frameImg.height, tinteBitmap: tinteBitmap,
          metaBitmap: metaBitmap, metaBuffer: metaBuffer, indicesResalte: resultado.indicesResalte,
        }, [tinteBitmap, conResalte ? metaBuffer : metaBitmap]);
      }).catch(function () { self.postMessage({ id: msg.id, ok: false }); });
    } else if (tarea === "sistema") {
      Promise.all([decodir(msg.srcMascara), decodir(msg.srcFrame)]).then(function (res) {
        var mascaraImg = res[0], frameImg = res[1];
        var m = indicesDesdeMascaraSistema(mascaraImg.data, mascaraImg.width);
        var lum = luminancia(frameImg.data);
        var resultado = pintarSistema({
          w: frameImg.width, h: frameImg.height, mascara: m.a, lum: lum, frame: frameImg.data,
          nivel: msg.nivel, color: msg.color, pesoMascara: msg.pesoMascara,
        });
        var tinteBitmap = aBitmapTransferible(resultado.tinte, frameImg.width, frameImg.height);
        self.postMessage({
          id: msg.id, ok: true, w: frameImg.width, h: frameImg.height, tinteBitmap: tinteBitmap,
          cx: m.cx, cy: m.cy,
        }, [tinteBitmap]);
      }).catch(function () { self.postMessage({ id: msg.id, ok: false }); });
    } else if (tarea === "vivido") {
      Promise.all([decodir(msg.srcFrame), decodir(msg.srcVivido)]).then(function (res) {
        var frameImg = res[0], vividImg = res[1];
        var resultado = pintarVivido({
          w: frameImg.width, h: frameImg.height, frame: frameImg.data, vivido: vividImg.data, nivel: msg.nivel,
        });
        var tinteBitmap = aBitmapTransferible(resultado.tinte, frameImg.width, frameImg.height);
        self.postMessage({ id: msg.id, ok: true, w: frameImg.width, h: frameImg.height, tinteBitmap: tinteBitmap }, [tinteBitmap]);
      }).catch(function () { self.postMessage({ id: msg.id, ok: false }); });
    }
  };
})();
