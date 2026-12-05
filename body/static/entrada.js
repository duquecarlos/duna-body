// BODY-ENTRADA-DUNA-1: the dune band, translated from Tienda's DuneLines.tsx (tienda-de352073) --
// same 15 lines, same per-line sine formula, same 1.2s left-to-right draw-on with easeInOutCubic.
// Under prefers-reduced-motion: reduce it draws once, still, and never requests an animation
// frame at all (Main's correction point 4 -- this is a deliberate deviation from the source,
// which calls requestAnimationFrame unconditionally; Body never animates for a person who asked
// not to see motion).
(function () {
  "use strict";
  var POINTS = 241;
  var TOP = 845;

  function easeInOutCubic(x) {
    return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
  }

  function init() {
    var svg = document.querySelector(".entrada-lineas");
    if (!svg) return;
    var paths = svg.querySelectorAll("path");

    function draw(t, reveal) {
      var W = svg.clientWidth;
      for (var i = 0; i < paths.length; i++) {
        var d = "";
        for (var j = 0; j < POINTS; j++) {
          var u = j / (POINTS - 1);
          if (u > reveal) break;
          var x = u * W;
          var y = 905 + i * 11 +
            Math.sin(u * 5.2 + t * 1.2 + i * 0.3) * (18 + i * 1.5) +
            Math.sin(u * 11 - t * 0.8 + i * 0.5) * 6 -
            TOP;
          d += (d ? " L" : "M") + x.toFixed(1) + " " + y.toFixed(1);
        }
        paths[i].setAttribute("d", d || "M0 0");
      }
    }

    var reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduce) {
      draw(0, 1);
      return;
    }

    var start = performance.now();
    var raf = 0;
    function frame(now) {
      var t = (now - start) / 1000;
      var reveal = easeInOutCubic(Math.min(1, t / 1.2));
      draw(t, reveal);
      raf = requestAnimationFrame(frame);
    }
    raf = requestAnimationFrame(frame);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
