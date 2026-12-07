/* Body's own "Duna ▾" product switcher (ORCH-CARLOS-DELEGATES-TIER-1-1): open/close, Escape,
   a tap outside, and choosing a row (a plain <a>, left to navigate on its own). One listener set
   per menu found on the page -- nothing runs when the page carries none. */
(function () {
  "use strict";

  var menus = document.querySelectorAll(".duna-menu");
  if (!menus.length) return;

  Array.prototype.forEach.call(menus, function (menu) {
    var btn = menu.querySelector(".duna-menu-btn");
    var panel = menu.querySelector(".duna-menu-panel");
    if (!btn || !panel) return;

    function abierto() { return !panel.hidden; }

    function abrir() {
      panel.hidden = false;
      btn.setAttribute("aria-expanded", "true");
    }

    function cerrar(devolverFoco) {
      panel.hidden = true;
      btn.setAttribute("aria-expanded", "false");
      if (devolverFoco) { try { btn.focus(); } catch (e) {} }
    }

    btn.addEventListener("click", function () {
      if (abierto()) cerrar(false); else abrir();
    });
    document.addEventListener("click", function (e) {
      if (!abierto() || menu.contains(e.target)) return;
      var activo = document.activeElement;
      var foco = !activo || activo === document.body || menu.contains(activo);
      cerrar(foco);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && abierto()) cerrar(true);
    });
  });
})();
