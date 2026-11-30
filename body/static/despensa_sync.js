/* BODY-DESPENSA-LECTOR-1 ruling 5b: fires once, on load, a fire-and-forget POST that refreshes
   the household's own despensa cache (at most once per 10 minutes per household -- the route's
   own throttle, never this script's). Never touches the DOM: the picker already rendered from
   whatever was cached when the page loaded, and shows anything new on its NEXT open. */
(function(){
  fetch('/comida/despensa/sincronizar', { method: 'POST', credentials: 'same-origin' }).catch(function(){});
})();
