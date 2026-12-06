/* The training calendar's own day-tap behaviour (BODY-HISTORIA-ENTRENO-CALENDARIO-1): colours
   each dot from the SAME state->rgb map the figure's own legend reads (never a literal colour
   in the server-rendered markup, the established convention giro.js's own legend already follows
   -- a data attribute, coloured here, in JS), fetches the day panel fragment in place, and lights
   the tapped day's own muscles on the figure through window.Giro.resaltar/limpiar. */
(function () {
  "use strict";

  function leerJson(id) {
    var el = document.getElementById(id);
    if (!el) return null;
    try { return JSON.parse(el.textContent); } catch (e) { return null; }
  }

  var colores = leerJson("cal-colores") || {};
  var textoVerFigura = leerJson("cal-ver-figura") || "";

  document.querySelectorAll(".cal-dot[data-estado]").forEach(function (dot) {
    var c = colores[dot.dataset.estado];
    if (c) {
      dot.style.background = "rgb(" + c.join(",") + ")";
    } else {
      dot.classList.add("sin-color");
    }
  });

  var card = document.querySelector(".cuerpo-card");
  var panel = document.getElementById("cal-panel");
  var botones = document.querySelectorAll(".cal-d");
  var activo = null;

  function limpiarSeleccion() {
    botones.forEach(function (b) { b.classList.remove("on"); b.setAttribute("aria-pressed", "false"); });
    if (card && window.Giro) window.Giro.limpiar(card);
    if (panel) { panel.hidden = true; panel.innerHTML = ""; }
    activo = null;
  }

  botones.forEach(function (boton) {
    boton.addEventListener("click", function () {
      var day = boton.dataset.day;
      if (activo === day) { limpiarSeleccion(); return; }
      botones.forEach(function (b) { b.classList.remove("on"); b.setAttribute("aria-pressed", "false"); });
      boton.classList.add("on");
      boton.setAttribute("aria-pressed", "true");
      activo = day;
      var regiones = (boton.dataset.regiones || "").split(",").filter(Boolean);
      if (card && window.Giro) {
        if (regiones.length) window.Giro.resaltar(card, regiones);
        else window.Giro.limpiar(card);
      }
      if (!panel) return;
      panel.hidden = false;
      panel.setAttribute("aria-busy", "true");
      fetch("/entreno/calendario/dia/" + encodeURIComponent(day), { credentials: "same-origin" })
        .then(function (r) { return r.ok ? r.text() : ""; })
        .then(function (texto) {
          panel.removeAttribute("aria-busy");
          panel.innerHTML = texto;
          var cerrar = panel.querySelector(".cal-panel-cerrar");
          if (cerrar) cerrar.addEventListener("click", limpiarSeleccion);
          /* BODY-HISTORIA-ENTRENO-CALENDARIO-PULIDO-1 ruling 3: below 760px the figure column
             sits AFTER the calendar in DOM order (so the month grid is the phone's first
             screen) -- this link is how a day tap still reaches it, scrolling the figure card
             into view instead of leaving the connection off screen. */
          if (textoVerFigura && card && window.matchMedia && window.matchMedia("(max-width: 759.98px)").matches) {
            var verFigura = document.createElement("button");
            verFigura.type = "button";
            verFigura.className = "cal-ver-figura";
            verFigura.textContent = textoVerFigura;
            verFigura.addEventListener("click", function () {
              var reducido = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
              card.scrollIntoView({ block: "start", behavior: reducido ? "auto" : "smooth" });
            });
            panel.appendChild(verFigura);
          }
        })
        .catch(function () { panel.removeAttribute("aria-busy"); });
    });
  });
})();
