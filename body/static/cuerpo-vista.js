/* Turnos' own brain figure (BODY-GIRO-SOLO-3D-2): the one 2D view left anywhere in the app --
   every other screen moved to the 3D spin, Carlos's own ruling; this one stays until
   BODY-GIRO-SISTEMAS-1 gives the brain a 3D (nervios) layer. A single static view, never a
   crossfade or a swipe target any more, so this positions its own highlight ellipses only --
   percentages read off `data-*` attributes rather than an inline style attribute, which the
   page's style-src 'self' CSP would drop. */
(function(){
document.querySelectorAll('.cuerpo-vista-glow').forEach(function(g){
  g.style.left=g.dataset.left+'%'
  g.style.top=g.dataset.top+'%'
  g.style.width=g.dataset.w+'%'
  g.style.height=g.dataset.h+'%'
})
})();
