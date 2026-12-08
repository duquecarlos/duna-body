/* BODY-DESPENSA-EN-CASA-1 ruling 2: the picker's own "¿Dónde?" segmented control -- two plain
   buttons that set the hidden `donde` field and their own `.on`/aria-pressed state, never a
   round trip (the server already pre-selected Casa, in `donde-input`'s own initial value, when
   the draft named a pantry product). */
(function () {
  var input = document.getElementById('donde-input');
  var botones = document.querySelectorAll('.donde-btn');
  if (!input || !botones.length) return;
  botones.forEach(function (btn) {
    btn.addEventListener('click', function () {
      input.value = btn.getAttribute('data-donde');
      botones.forEach(function (otro) {
        var activo = otro === btn;
        otro.classList.toggle('on', activo);
        otro.setAttribute('aria-pressed', activo ? 'true' : 'false');
      });
    });
  });
})();
