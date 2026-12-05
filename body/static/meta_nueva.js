/* goal_new.html's metric-select change (BODY-SEGURIDAD-2, moved out of its inline <script> and
   inline onchange= attribute). Loaded with defer so #metric-select already exists; still runs
   once on load, as before. */
function bodyMetricChange(){
  var sel = document.getElementById('metric-select');
  var opt = sel && sel.selectedOptions[0];
  if(!opt) return;
  document.getElementById('direction-select').value = opt.dataset.direction;
  if(opt.dataset.baseline){document.getElementById('baseline-input').value = opt.dataset.baseline}
}
document.getElementById('metric-select') && document.getElementById('metric-select').addEventListener('change', bodyMetricChange);
bodyMetricChange();

/* BODY-HISTORIA-ENTRENO-CALENDARIO-1 ruling 4: a block-length preset fills `deadline` from TODAY's
   own Monday (a milestone always starts today, body/rutas/metas.py's goal_new_create) plus N weeks
   minus one day -- horizonte's own week rule, mirrored here since the deadline field must update
   the instant the person taps, with no round trip. The field stays editable after. */
function bodyLunesDe(d){
  var wd = (d.getDay() + 6) % 7;
  var r = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  r.setDate(r.getDate() - wd);
  return r;
}
function bodyPad2(n){ return (n < 10 ? '0' : '') + n; }
function bodyIso(d){ return d.getFullYear() + '-' + bodyPad2(d.getMonth() + 1) + '-' + bodyPad2(d.getDate()); }
document.querySelectorAll('.bloque-preset-btn').forEach(function(b){
  b.addEventListener('click', function(){
    var inicio = bodyLunesDe(new Date());
    var fin = new Date(inicio.getFullYear(), inicio.getMonth(), inicio.getDate() + (+b.dataset.semanas) * 7 - 1);
    var input = document.querySelector('input[name="deadline"]');
    if (input) input.value = bodyIso(fin);
  });
});
