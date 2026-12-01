/* BODY-AGENTE-ADJUNTOS-1 ruling A: the ONE downscale implementation both body/static/
   etiqueta_foto.js's "Leer etiqueta" button and body/static/assistant.js's own attach button
   call -- defined here so neither page keeps a private copy. Same constants BODY-ETIQUETA-FOTO-1
   measured: a long edge capped at MAX_LADO_PX, JPEG at CALIDAD (which also drops EXIF/GPS by
   construction). Refused outright over a byte ceiling by the caller, not here. */
(function () {
  "use strict";
  var MAX_LADO_PX = 1568;
  var CALIDAD = 0.85;

  window.bodyReencodeImagen = function (file, listo, fallo) {
    var lector = new FileReader();
    lector.onerror = fallo;
    lector.onload = function () {
      var img = new Image();
      img.onerror = fallo;
      img.onload = function () {
        var escala = Math.min(1, MAX_LADO_PX / Math.max(img.width, img.height));
        var w = Math.max(1, Math.round(img.width * escala));
        var h = Math.max(1, Math.round(img.height * escala));
        var canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        canvas.getContext("2d").drawImage(img, 0, 0, w, h);
        var dataUrl = canvas.toDataURL("image/jpeg", CALIDAD);
        canvas.toBlob(function (blob) {
          if (!blob) { fallo(); return; }
          listo(blob, dataUrl);
        }, "image/jpeg", CALIDAD);
      };
      img.src = lector.result;
    };
    lector.readAsDataURL(file);
  };
})();
