/* comida_productos.html's "Leer etiqueta" button (BODY-ETIQUETA-FOTO-1, ruling 2): re-encodes the
   picked photo on the device before it ever leaves it, through the shared body/static/
   imagen_reducir.js's own window.bodyReencodeImagen (BODY-AGENTE-ADJUNTOS-1 ruling A -- the ONE
   downscale implementation this page and the assistant panel both call, neither keeping a private
   copy), refused outright over MAX_BYTES here. The visible preview uses a data: URL (CSP already
   allows it); the source image is decoded through FileReader too, so blob: never appears anywhere
   on this page. Posts the re-encoded bytes to the upload route, then navigates to the SAME picker
   page with the returned propuesta_id, which server-renders the editable confirm card (ruling 6)
   -- this script never builds that card itself. */
(function(){
  var MAX_BYTES = 1000000;

  var input = document.getElementById('etiqueta-input');
  var boton = document.getElementById('etiqueta-boton');
  if (!input || !boton) return;
  var estado = document.getElementById('etiqueta-estado');
  var preview = document.getElementById('etiqueta-preview');

  function bodyEtiquetaEstado(mensaje){
    if (!estado) return;
    if (mensaje) { estado.textContent = mensaje; estado.classList.remove('hidden'); }
    else { estado.textContent = ''; estado.classList.add('hidden'); }
  }

  function bodyEtiquetaRedirigir(propuestaId){
    var params = new URLSearchParams(window.location.search);
    params.set('propuesta_id', propuestaId);
    window.location.href = '/comida/productos?' + params.toString();
  }

  function bodyEtiquetaSubir(blob, dataUrl){
    if (preview) { preview.src = dataUrl; preview.classList.remove('hidden'); }
    bodyEtiquetaEstado(input.dataset.msgLeyendo || '');
    fetch(input.dataset.url, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'image/jpeg' }, body: blob,
    }).then(function(r){ return r.json().then(function(data){ return { ok: r.ok, data: data }; }); })
      .then(function(res){
        if (res.data && res.data.ok) { bodyEtiquetaRedirigir(res.data.propuesta_id); return; }
        var clave = res.data && res.data.error;
        var mensaje = (clave === 'muy_grande' && input.dataset.msgGrande)
          || (clave === 'no_imagen' && input.dataset.msgNoImagen)
          || input.dataset.msgNoLegible;
        bodyEtiquetaEstado(mensaje);
      })
      .catch(function(){ bodyEtiquetaEstado(input.dataset.msgNoLegible); });
  }

  boton.addEventListener('click', function(){ input.click(); });
  input.addEventListener('change', function(){
    var file = input.files && input.files[0];
    input.value = '';
    if (!file) return;
    bodyEtiquetaEstado('');
    window.bodyReencodeImagen(file, function(blob, dataUrl){
      if (blob.size > MAX_BYTES) { bodyEtiquetaEstado(input.dataset.msgGrande); return; }
      bodyEtiquetaSubir(blob, dataUrl);
    }, function(){ bodyEtiquetaEstado(input.dataset.msgNoImagen); });
  });
})();
