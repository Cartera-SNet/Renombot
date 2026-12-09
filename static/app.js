/* RenomBot · SIS — pantalla v4.2
 * Una "Bot" por herramienta (RenomBot = prefijo "r", FURIPSBot = prefijo "f").
 * Flujo: cargar → «Renombrar y descargar ZIP» (sube por tandas y revisa) → si hay avisos se detiene para que los revises;
 * si no, pregunta con/sin guion (solo si hace falta) → descarga.
 * Los nombres que se muestran los calcula el SERVIDOR (/api/preview y /job/…/finish), así que
 * la vista previa y el resultado real siempre coinciden. */
'use strict';
(function () {

var $ = function (id) { return document.getElementById(id); };
var LS_KEY = 'renombot_modo_guion';

// ─── Utilidades ──────────────────────────────────────────────────────────────
function esc(s) {
  var el = document.createElement('span');
  el.textContent = String(s);
  return el.innerHTML;
}
function isZip(name) { return /\.zip$/i.test(name || ''); }
function fmtMB(b) { return (b / 1024 / 1024).toFixed(b > 10485760 ? 0 : 1) + ' MB'; }

function toast(msg, tipo) {
  tipo = tipo || 'info';
  var box = $('toastBox');
  while (box.children.length >= 4) box.removeChild(box.firstChild);
  var d = document.createElement('div');
  d.className = 'toast ' + tipo;
  var icons = { ok: 'fa-circle-check', error: 'fa-circle-xmark', warn: 'fa-triangle-exclamation', info: 'fa-circle-info' };
  var i = document.createElement('i');
  i.className = 'fa-solid ' + (icons[tipo] || icons.info);
  d.appendChild(i);
  d.appendChild(document.createTextNode(msg));
  box.appendChild(d);
  setTimeout(function () { if (d.parentNode) d.remove(); }, 6000);
}

// Estado general (esquina superior) y engranaje del robot
var _gearAngle = 0, _gearRaf = null, _working = 0;
function setWorking(delta) {
  _working = Math.max(0, _working + delta);
  var on = _working > 0;
  $('sLabel').textContent = on ? 'Trabajando…' : 'Listo';
  $('sdot').className = 'sdot' + (on ? ' running' : '');
  Array.prototype.forEach.call(document.querySelectorAll('.gearGroup'), function (gg) { gg.style.opacity = on ? '1' : '0'; });
  if (on && !_gearRaf) animGear();
}
function animGear() {
  if (_working <= 0) { _gearRaf = null; return; }
  _gearAngle = (_gearAngle + 2) % 360;
  Array.prototype.forEach.call(document.querySelectorAll('.gear'), function (g) { g.setAttribute('transform', 'rotate(' + _gearAngle + ',60,41)'); });
  _gearRaf = requestAnimationFrame(animGear);
}

// Llamadas al servidor
function api(method, url, body) {
  var opt = { method: method, headers: {} };
  if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
  return fetch(url, opt).then(function (r) {
    return r.text().then(function (t) {
      var data = null;
      try { data = JSON.parse(t); } catch (e) { data = null; }
      if (r.status === 401 && data && data.login) { window.location.href = '/login'; }
      return { status: r.status, ok: r.ok, data: data || {} };
    });
  }).catch(function () {
    return { status: 0, ok: false, data: { error: 'No hay conexión con el servidor. Revisa tu internet e inténtalo de nuevo.' } };
  });
}
function xhrPost(url, fd, onProg) {
  return new Promise(function (resolve) {
    var x = new XMLHttpRequest();
    x.open('POST', url);
    x.responseType = 'text';
    x.upload.onprogress = function (e) { if (onProg) onProg(e.loaded); };
    x.onload = function () {
      var data = null;
      try { data = JSON.parse(x.responseText); } catch (e) { data = null; }
      if (x.status === 401 && data && data.login) { window.location.href = '/login'; }
      resolve({ status: x.status, ok: x.status >= 200 && x.status < 300, data: data || {} });
    };
    x.onerror = function () {
      resolve({ status: 0, ok: false, data: { error: 'Se cortó la conexión mientras subía. Revisa tu internet y vuelve a pulsar «Renombrar y descargar ZIP».' } });
    };
    x.send(fd);
  });
}
function errText(r, fallback) {
  if (r.data && r.data.error) return r.data.error;
  if ([502, 503, 504].indexOf(r.status) >= 0) return 'El servidor no respondió (puede estar reiniciándose). Espera un minuto y vuelve a intentarlo.';
  return fallback || ('El servidor devolvió un error (' + r.status + ').');
}

// Ventana de confirmación
function confirmBox(title, text, yesLabel) {
  return new Promise(function (resolve) {
    $('confirmTitle').textContent = title;
    $('confirmText').textContent = text;
    $('confirmYes').textContent = yesLabel || 'Sí, continuar';
    var m = $('confirmModal');
    m.classList.remove('hidden');
    function done(v) {
      m.classList.add('hidden');
      $('confirmYes').onclick = null; $('confirmNo').onclick = null;
      resolve(v);
    }
    $('confirmYes').onclick = function () { done(true); };
    $('confirmNo').onclick = function () { done(false); };
  });
}

// ─── Una herramienta ─────────────────────────────────────────────────────────
function makeBot(p, kind) {
  var isFurips = kind === 'furips';
  var S = {
    files: [], keys: {}, jobId: null, dirty: true, summary: null,
    mode: (function () { try { return localStorage.getItem(LS_KEY) === 'sin' ? 'sin' : 'con'; } catch (e) { return 'con'; } })(),
    logNext: 0, busy: false, dlBusy: false, prevTimer: null, prevSeq: 0, previewRows: []
  };
  function el(s) { return $(p + '-' + s); }

  // --- registro ---
  function log(msg, tipo) {
    var box = el('log');
    var ts = new Date().toLocaleTimeString('es-CO', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    var row = document.createElement('div');
    row.className = 'll ' + (tipo || 'info');
    var a = document.createElement('span'); a.className = 'ts'; a.textContent = ts;
    var b = document.createElement('span'); b.className = 'lm'; b.textContent = msg;
    row.appendChild(a); row.appendChild(b);
    box.appendChild(row);
    box.scrollTop = box.scrollHeight;
    while (box.children.length > 400) box.removeChild(box.firstChild);
  }
  function logLines(lines) { (lines || []).forEach(function (l) { log(l.msg, l.tipo); }); }

  // --- archivos cargados ---
  function addFiles(list) {
    var added = 0;
    list.forEach(function (it) {
      var k = it.path + '|' + it.file.size + '|' + it.file.lastModified;
      if (S.keys[k]) return;
      S.keys[k] = 1; S.files.push(it); added++;
    });
    if (added) { markDirty(); renderChips(); schedulePreview(); }
    return added;
  }
  function markDirty() {
    S.dirty = true; S.summary = null;
    el('result').classList.add('hidden');
    el('prevTitle').textContent = 'Vista previa — carpetas renombradas';
    setStats(0, 0, 0);
  }
  function rootOf(it) { return isZip(it.file.name) && it.path.indexOf('/') < 0 ? it.file.name : it.path.split('/')[0]; }
  function renderChips() {
    var roots = {}, order = [];
    S.files.forEach(function (it) {
      var r = rootOf(it);
      if (!roots[r]) { roots[r] = { zip: isZip(it.file.name) && it.path.indexOf('/') < 0, n: 0 }; order.push(r); }
      roots[r].n++;
    });
    var box = el('chips');
    if (!order.length) { box.innerHTML = '<span class="chips-empty">Sin elementos</span>'; el('heroMsg').textContent = 'Esperando elementos'; return; }
    box.innerHTML = order.map(function (r) {
      var z = roots[r].zip;
      return '<div class="chip' + (z ? ' zip' : '') + '"><i class="fa-solid ' + (z ? 'fa-file-zipper' : 'fa-folder') + '" style="font-size:10px;color:' + (z ? '#8b5cf6' : '#f59e0b') + '"></i>' +
        '<span title="' + esc(r) + (z ? '' : ' (' + roots[r].n + ' archivos)') + '">' + esc(r) + '</span>' +
        '<button class="chip-x" type="button" data-root="' + esc(r) + '" title="Quitar">✕</button></div>';
    }).join('');
    el('heroMsg').textContent = order.length + (order.length === 1 ? ' elemento cargado' : ' elementos cargados');
  }
  el('chips').addEventListener('click', function (e) {
    var b = e.target.closest('.chip-x'); if (!b) return;
    var root = b.getAttribute('data-root');
    S.files = S.files.filter(function (it) { return rootOf(it) !== root; });
    S.keys = {}; S.files.forEach(function (it) { S.keys[it.path + '|' + it.file.size + '|' + it.file.lastModified] = 1; });
    markDirty(); renderChips(); schedulePreview(); log('Quitado: ' + root, 'warn');
  });

  function setStats(c, a, w) {
    el('sCar').textContent = c; el('sArc').textContent = a; el('sAvi').textContent = w;
  }
  // Total = carpetas · OK = carpetas sin nada raro · Avisos = cosas que conviene revisar
  function statsOf(sm, warnsLen) {
    var dup = (sm.rows || []).filter(function (r) { return r.repetida; }).length;
    setStats(sm.carpetas, Math.max(0, sm.carpetas - dup), warnsLen + (sm.errores || 0));
  }

  // --- vista previa (antes de subir) ---
  function schedulePreview() { clearTimeout(S.prevTimer); S.prevTimer = setTimeout(computePreview, 250); }

  function renderRows(rows, opts) {
    // rows: [{origen, con, sin, archivos, zip, repetida, ignorar}]
    opts = opts || {};
    var list = el('prevList');
    if (!rows.length) {
      list.innerHTML = '<div class="prev-empty"><i class="fa-solid fa-image"></i>Carga una carpeta para ver la vista previa</div>';
      el('prevCount').textContent = '0 archivos'; el('prevHead').classList.add('hidden'); return;
    }
    el('prevHead').classList.remove('hidden');
    var shown = rows.slice(0, 300);
    var html = shown.map(function (r) {
      var nuevo, cls = 'prev-new' + (isFurips ? ' purple' : '') + (r.repetida ? ' dup' : '');
      if (r.zip) {
        nuevo = '<span class="prev-new" style="color:var(--muted);font-weight:500">se lee al procesar</span>';
      } else {
        var main = opts.mode ? (opts.mode === 'sin' ? r.sin : r.con) : r.con;
        var extra = '';
        if (!opts.mode && r.con !== r.sin) extra = ' <small style="color:var(--faint);font-weight:500">(sin guion: ' + esc(r.sin) + ')</small>';
        nuevo = '<span class="' + cls + '" title="' + esc(main) + '">' + esc(main) + extra + '</span>';
      }
      var badge = r.zip ? '<span class="prev-badge zip">ZIP</span>' :
        '<span class="prev-badge' + (isFurips ? ' purple' : '') + '">' + esc(r.archivos) + '</span>';
      var warn = r.repetida ? '<span class="prev-badge warn" title="Otra carpeta traía el mismo número. Revísalo.">repetida</span>' : '<span></span>';
      return '<div class="prev-row"><span class="prev-old" title="' + esc(r.origen) + '">' + esc(r.origen) + '</span><span class="prev-arr">→</span>' + nuevo + badge + warn + '</div>';
    }).join('');
    if (rows.length > shown.length) html += '<div class="prev-more">… y ' + (rows.length - shown.length) + ' más</div>';
    list.innerHTML = html;
    var n = rows.length, hayZip = rows.some(function (r) { return r.zip; });
    var nf = rows.reduce(function (a, r) { return a + (r.zip ? 0 : (r.archivos || 0)); }, 0);
    el('prevCount').textContent = hayZip ? n + (n === 1 ? ' elemento' : ' elementos') : nf + (nf === 1 ? ' archivo' : ' archivos');
  }

  function computePreview() {
    if (!S.files.length) { S.previewRows = []; renderRows([]); return; }
    var seq = ++S.prevSeq;
    var segs = {};
    S.files.forEach(function (it) {
      if (isZip(it.file.name)) return;
      var parts = it.path.split('/').filter(Boolean);
      parts.slice(0, -1).forEach(function (s) { segs[s] = 1; });
    });
    var names = Object.keys(segs).slice(0, 5000);
    var pre = names.length ? api('POST', '/api/preview', { names: names }) : Promise.resolve({ ok: true, data: { items: [] } });
    pre.then(function (r) {
      if (seq !== S.prevSeq) return;
      var map = {};
      ((r.data && r.data.items) || []).forEach(function (i) { map[i.origen] = i; });
      var groups = {}, order = [];
      S.files.forEach(function (it) {
        if (isZip(it.file.name) && it.path.indexOf('/') < 0) {
          var k = 'zip:' + it.file.name;
          if (!groups[k]) { groups[k] = { origen: it.file.name, zip: true, archivos: 0 }; order.push(k); }
          return;
        }
        var parts = it.path.split('/').filter(Boolean);
        var dirs = parts.slice(0, -1), fname = parts[parts.length - 1];
        var leaf = -1;
        for (var i = dirs.length - 1; i >= 0; i--) { var m = map[dirs[i]]; if (m && !m.ignorar) { leaf = i; break; } }
        if (leaf < 0) return;
        if (isFurips && !/^FURIPS[12]/i.test(fname)) return;
        var key = dirs.slice(0, leaf + 1).join('/');
        if (!groups[key]) { var m2 = map[dirs[leaf]]; groups[key] = { origen: dirs[leaf], con: m2.con, sin: m2.sin, archivos: 0 }; order.push(key); }
        groups[key].archivos++;
      });
      S.previewRows = order.map(function (k) { return groups[k]; });
      if (!S.summary) renderRows(S.previewRows);
    });
  }

  // --- subir por tandas y revisar ---
  function makeBatches() {
    var MAXN = 100, MAXB = 50 * 1024 * 1024, out = [], cur = [], curB = 0;
    S.files.forEach(function (it) {
      if (cur.length && (cur.length >= MAXN || curB + it.file.size > MAXB)) { out.push(cur); cur = []; curB = 0; }
      cur.push(it); curB += it.file.size;
    });
    if (cur.length) out.push(cur);
    return out;
  }

  function newJob() {
    return api('POST', '/job/new', { kind: kind }).then(function (r) {
      if (!r.ok) throw new Error(errText(r));
      S.jobId = r.data.job_id; S.logNext = 0;
    });
  }
  function freshJob() {
    if (!S.jobId) return newJob();
    return api('POST', '/job/' + S.jobId + '/reset').then(function (r) {
      if (r.status === 410) return newJob();
      if (!r.ok) throw new Error(errText(r));
      S.logNext = 0;
    });
  }

  function uploadAll(retry) {
    var batches = makeBatches();
    var total = S.files.reduce(function (a, it) { return a + it.file.size; }, 0) || 1;
    var done = 0, idx = 0;
    var bar = el('upProg'); bar.classList.remove('hidden'); bar.firstElementChild.style.width = '0%';

    function next() {
      if (idx >= batches.length) return Promise.resolve();
      var batch = batches[idx], batchBytes = batch.reduce(function (a, it) { return a + it.file.size; }, 0);
      setRunBtn('Subiendo tanda ' + (idx + 1) + ' de ' + batches.length + '…', true);
      var fd = new FormData();
      batch.forEach(function (it, i) { fd.append('file_' + i, it.file, it.file.name); fd.append('path_' + i, it.path); });
      return xhrPost('/job/' + S.jobId + '/add', fd, function (loaded) {
        bar.firstElementChild.style.width = Math.min(100, Math.round((done + loaded) * 100 / total)) + '%';
      }).then(function (r) {
        if (r.status === 410 && !retry) {
          log('El servidor perdió tu trabajo (se reinició). Subiendo todo otra vez…', 'warn');
          S.jobId = null;
          return newJob().then(function () { return uploadAll(true); }).then(function () { idx = batches.length; });
        }
        if (r.data && r.data.log) logLines(r.data.log);
        if (!r.ok) throw new Error(errText(r));
        done += batchBytes; idx++;
        if (r.data.next !== undefined) S.logNext = r.data.next;
        return next();
      });
    }
    return next().then(function () { bar.firstElementChild.style.width = '100%'; });
  }

  function setRunBtn(label, busy) {
    var b = el('runBtn');
    b.innerHTML = '<i class="fa-solid ' + (busy ? 'fa-spinner fa-pulse' : 'fa-rocket') + '"></i> <span></span>';
    b.lastElementChild.textContent = label;
  }

  function run() {
    if (S.busy) return;
    if (!S.files.length) { toast('Primero carga al menos una carpeta o un ZIP.', 'warn'); return; }
    if (!S.dirty && S.summary && S.jobId) { showResult(S.summary); afterPrepare(); return; }   // ya estaba revisado
    S.busy = true; setWorking(1);
    var btn = el('runBtn'); btn.disabled = true;
    var okRun = false;
    setRunBtn('Preparando…', true);
    el('result').classList.add('hidden');
    log('Empezando: ' + S.files.length + ' archivo(s) para revisar…', 'head');

    return freshJob()
      .then(uploadAll.bind(null, false))
      .then(function () {
        setRunBtn('Revisando…', true);
        return api('POST', '/job/' + S.jobId + '/finish');
      })
      .then(function (r) {
        if (r.data && r.data.log) logLines(r.data.log);
        if (r.data && r.data.next !== undefined) S.logNext = r.data.next;
        if (r.status === 410) { S.jobId = null; throw new Error(errText(r)); }
        if (!r.ok) throw new Error(errText(r));
        S.summary = r.data; S.dirty = false;
        showResult(r.data);
        okRun = true;
      })
      .catch(function (e) {
        log('✗ ' + e.message, 'error');
        toast(e.message, 'error');
      })
      .then(function () {
        S.busy = false; setWorking(-1);
        btn.disabled = false;
        setRunBtn('Renombrar y descargar ZIP', false);
        setTimeout(function () { el('upProg').classList.add('hidden'); }, 600);
        if (okRun) afterPrepare();
      });
  }

  // Tras revisar: si hay avisos nos detenemos para que los veas; si no, sigue solo (pregunta con/sin guion si hace falta).
  function afterPrepare() {
    var sm = S.summary; if (!sm || S.dirty) return;
    if (!sm.carpetas) { toast('No encontré nada para renombrar en lo que cargaste.', 'warn'); return; }
    var av = sm.avisos || {};
    var n = ((av.con || []).length) + ((av.sin || []).length) + (sm.errores || 0);
    if (n) {
      toast('Hay avisos para revisar (abajo, en «Descargar»). Si todo está bien, pulsa «Descargar ZIP».', 'warn');
      return;
    }
    openModeModal();
  }

  // --- resultado y elección ---
  function showResult(sm) {
    var rows = sm.rows || [];
    var diff = rows.filter(function (r) { return r.con !== r.sin; })[0];
    var warns = (sm.avisos && sm.avisos[S.mode]) || [];
    statsOf(sm, warns.length);
    el('heroMsg').textContent = 'Listo: ' + sm.carpetas + (isFurips ? ' factura(s)' : ' carpeta(s)');
    el('resSummary').textContent = sm.archivos + ' archivo(s) en ' + sm.carpetas + (isFurips ? ' factura(s)' : ' carpeta(s)') +
      ' · ' + fmtMB(sm.bytes || 0) + (sm.ignorados ? ' · ' + sm.ignorados + ' archivo(s) ignorado(s) (no son FURIPS 1 ni 2 o venían sin carpeta)' : '') + '.' +
      (sm.hay_guion ? ' Al pulsar «Descargar ZIP» te preguntaremos cómo quieres escribir el número de factura.' : '');
    el('noHyphen').classList.toggle('hidden', !!sm.hay_guion);
    if (diff) { el('exCon').textContent = diff.con; el('exSin').textContent = diff.sin; }
    el('result').classList.remove('hidden');
    el('prevTitle').textContent = 'Resultado — carpetas renombradas';
    paintMode();
    el('result').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }

  function paintMode() {
    var sm = S.summary; if (!sm) return;
    var labels = el('choice').querySelectorAll('label');
    Array.prototype.forEach.call(labels, function (l) {
      var on = l.getAttribute('data-mode') === S.mode;
      l.classList.toggle('on', on);
      l.querySelector('input').checked = on;
    });
    renderRows(sm.rows || [], { mode: S.mode });
    el('prevColName').textContent = sm.hay_guion ? 'Quedará como (' + (S.mode === 'sin' ? 'sin guion' : 'con guion') + ')' : 'Quedará como';
    var warns = (sm.avisos && sm.avisos[S.mode]) || [];
    var wb = el('warns');
    if (warns.length) {
      wb.innerHTML = '<b><i class="fa-solid fa-triangle-exclamation"></i> Revisa esto antes de usar el ZIP (' + warns.length + ')</b>' + warns.slice(0, 40).map(function (w) { return '<div>• ' + esc(w) + '</div>'; }).join('');
      wb.classList.remove('hidden');
    } else { wb.classList.add('hidden'); }
    statsOf(sm, warns.length);
    el('modeGo').lastElementChild.textContent = 'Descargar ZIP ' + (S.mode === 'sin' ? 'sin guion' : 'con guion');
  }

  el('choice').addEventListener('click', function (e) {
    var l = e.target.closest('label'); if (!l) return;
    e.preventDefault();
    S.mode = l.getAttribute('data-mode');
    try { localStorage.setItem(LS_KEY, S.mode); } catch (er) { /* sin almacenamiento: no pasa nada */ }
    paintMode();
    el('again').classList.add('hidden');   // el enlace «bajar otra vez» era de la otra opción
  });

  // --- descargar ---
  function fileUrl() { return '/job/' + S.jobId + '/file?mode=' + S.mode; }
  function triggerDownload() {
    var a = document.createElement('a');
    a.href = fileUrl(); a.style.display = 'none';
    document.body.appendChild(a); a.click(); document.body.removeChild(a);
  }

  function download() {
    if (S.dlBusy || !S.summary || !S.jobId) return;
    S.dlBusy = true; setWorking(1);
    var btn = el('dl'), lab = btn.lastElementChild, bar = el('dlProg');
    var mode = S.mode;
    btn.disabled = true; lab.textContent = 'Armando el ZIP…';
    bar.classList.remove('hidden'); bar.firstElementChild.style.width = '3%';

    function poll() {
      return api('GET', '/job/' + S.jobId + '/state?since=' + S.logNext).then(function (r) {
        if (r.status === 410) throw new Error(errText(r));
        if (!r.ok) throw new Error(errText(r));
        logLines(r.data.log); S.logNext = r.data.next;
        var o = (r.data.outputs || {})[mode];
        if (!o) throw new Error('El servidor no empezó a armar el ZIP. Pulsa «Descargar» otra vez.');
        if (o.status === 'error') throw new Error(o.error || 'No se pudo armar el ZIP.');
        bar.firstElementChild.style.width = Math.max(3, o.progress || 0) + '%';
        if (o.status === 'ready') return o;
        return new Promise(function (res) { setTimeout(res, 800); }).then(poll);
      });
    }

    api('POST', '/job/' + S.jobId + '/prepare', { mode: mode })
      .then(function (r) {
        if (!r.ok) { if (r.status === 410) { markDirty(); S.jobId = null; } throw new Error(errText(r)); }
        return poll();
      })
      .then(function (o) {
        bar.firstElementChild.style.width = '100%';
        triggerDownload();
        toast('Descargando tu ZIP (' + fmtMB(o.size || 0) + ')', 'ok');
        el('again').classList.remove('hidden');
      })
      .catch(function (e) { log('✗ ' + e.message, 'error'); toast(e.message, 'error'); })
      .then(function () {
        S.dlBusy = false; setWorking(-1);
        btn.disabled = false;
        paintModeLabelOnly();
        setTimeout(function () { bar.classList.add('hidden'); }, 800);
      });
  }
  function paintModeLabelOnly() {
    if (!S.summary) { el('result').classList.add('hidden'); return; }
    el('dl').lastElementChild.textContent = 'Descargar ZIP';
  }
  // «Descargar ZIP»: si hay números con guion se abre la ventana para elegir; si no, baja directo.
  function openModeModal() {
    if (S.dlBusy || !S.summary || !S.jobId) return;
    if (!S.summary.hay_guion) { download(); return; }
    paintMode();
    $(p + '-modeModal').classList.remove('hidden');
    try { el('modeGo').focus(); } catch (e) { /* sin foco: no pasa nada */ }
  }
  el('dl').addEventListener('click', openModeModal);
  el('modeGo').addEventListener('click', function () { $(p + '-modeModal').classList.add('hidden'); download(); });
  el('againLink').addEventListener('click', function () { triggerDownload(); });

  // --- quitar todo ---
  function clearAll() {
    var jid = S.jobId;
    S.files = []; S.keys = {}; S.summary = null; S.dirty = true; S.previewRows = [];
    markDirty(); renderChips(); renderRows([]);
    if (jid) api('POST', '/job/' + jid + '/reset');   // libera el espacio del servidor
    log('Se quitó todo lo cargado.', 'info');
  }
  el('clearBtn').addEventListener('click', function () {
    if (!S.files.length) return;
    if (S.busy || S.dlBusy) { toast('Espera a que termine lo que está haciendo.', 'warn'); return; }
    clearAll();
  });
  el('runBtn').addEventListener('click', run);

  // --- cargar: botones y arrastrar ---
  el('folderInput').addEventListener('change', function () {
    var n = this.files.length; if (!n) return;
    var list = [];
    for (var i = 0; i < n; i++) list.push({ path: this.files[i].webkitRelativePath || this.files[i].name, file: this.files[i] });
    var added = addFiles(list);
    log('Carpeta agregada (' + added + ' archivos' + (added < n ? ', ' + (n - added) + ' ya estaban cargados' : '') + ')', 'ok');
    this.value = '';
  });
  el('zipInput').addEventListener('change', function () {
    var list = [];
    for (var i = 0; i < this.files.length; i++) if (isZip(this.files[i].name)) list.push({ path: this.files[i].name, file: this.files[i] });
    var added = addFiles(list);
    if (added) log(added + ' ZIP agregado(s)', 'ok');
    else if (list.length) log('Esos ZIP ya estaban cargados.', 'warn');
    this.value = '';
  });

  function readAll(reader) {
    return new Promise(function (resolve, reject) {
      var all = [];
      (function step() {
        reader.readEntries(function (batch) {
          if (!batch.length) return resolve(all);
          all = all.concat(batch); step();
        }, reject);
      })();
    });
  }
  function traverse(entry, rel, out) {
    var np = rel ? rel + '/' + entry.name : entry.name;
    if (entry.isDirectory) {
      return readAll(entry.createReader()).then(function (children) {
        return children.reduce(function (chain, c) { return chain.then(function () { return traverse(c, np, out); }); }, Promise.resolve());
      });
    }
    return new Promise(function (res) { entry.file(function (f) { out.push({ path: np, file: f }); res(); }, function () { res(); }); });
  }
  function handleDrop(e) {
    var items = e.dataTransfer.items, entries = [];
    for (var i = 0; i < items.length; i++) { var en = items[i].webkitGetAsEntry && items[i].webkitGetAsEntry(); if (en) entries.push(en); }
    var out = [], ignored = 0;
    entries.reduce(function (chain, en) {
      return chain.then(function () {
        if (en.isDirectory) return traverse(en, '', out);
        return new Promise(function (res) {
          en.file(function (f) { if (isZip(f.name)) out.push({ path: f.name, file: f }); else { ignored++; log('Ignorado (no es carpeta ni ZIP): ' + f.name, 'warn'); } res(); }, function () { res(); });
        });
      });
    }, Promise.resolve()).then(function () {
      var added = addFiles(out);
      if (added) log(added + ' archivo(s) agregado(s)', 'ok');
      else if (out.length) log('Eso ya estaba cargado.', 'warn');
    }).catch(function () { toast('No se pudo leer lo que soltaste. Prueba con los botones Carpeta o ZIP(s).', 'error'); });
  }
  var dz = el('drop');
  dz.addEventListener('dragover', function (e) { e.preventDefault(); dz.classList.add('over'); });
  dz.addEventListener('dragleave', function () { dz.classList.remove('over'); });
  dz.addEventListener('drop', function (e) { e.preventDefault(); dz.classList.remove('over'); handleDrop(e); });
  dz.addEventListener('click', function () { el('folderInput').click(); });

  // --- registro: limpiar y copiar ---
  $(p + 'App').addEventListener('click', function (e) {
    var b = e.target.closest('[data-act]'); if (!b) return;
    var box = el('log');
    if (b.getAttribute('data-act') === 'clearlog') {
      box.innerHTML = '<div class="ll info"><span class="ts">--:--:--</span><span class="lm">Registro borrado.</span></div>';
    } else {
      var text = Array.prototype.map.call(box.children, function (l) { return l.textContent; }).join('\n');
      (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject()).then(function () { toast('Registro copiado', 'ok'); }, function () { toast('No se pudo copiar', 'error'); });
    }
  });

  return { busy: function () { return S.busy || S.dlBusy; }, clearAll: clearAll };
}

// ─── Arranque ────────────────────────────────────────────────────────────────
var botR = makeBot('r', 'renom');
var botF = makeBot('f', 'furips');

// Cambiar de herramienta
Array.prototype.forEach.call(document.querySelectorAll('.app-tab'), function (t) {
  t.addEventListener('click', function () {
    var f = t.getAttribute('data-app') === 'f';
    $('rApp').classList.toggle('hidden', f);
    $('fApp').classList.toggle('hidden', !f);
    $('tabRenom').className = 'app-tab' + (f ? '' : ' active');
    $('tabFurips').className = 'app-tab' + (f ? ' active' : '');
  });
});

// Ayuda
$('helpBtn').addEventListener('click', function () { $('helpModal').classList.remove('hidden'); });
Array.prototype.forEach.call(document.querySelectorAll('[data-close]'), function (b) {
  b.addEventListener('click', function () { $(b.getAttribute('data-close')).classList.add('hidden'); });
});
var closable = ['helpModal', 'r-modeModal', 'f-modeModal'];
document.addEventListener('keydown', function (e) {
  if (e.key === 'Escape') closable.forEach(function (id) { $(id).classList.add('hidden'); });
});
closable.forEach(function (id) {
  $(id).addEventListener('click', function (e) { if (e.target === $(id)) $(id).classList.add('hidden'); });
});

// No cerrar la pestaña por accidente mientras sube o arma
window.addEventListener('beforeunload', function (e) {
  if (botR.busy() || botF.busy()) { e.preventDefault(); e.returnValue = ''; }
});

// Panel de respaldo en la nube (Backblaze B2): está en las dos herramientas y muestra lo mismo
var B2 = { on: false };
function b2Each(fn) { ['r', 'f'].forEach(fn); }
function refreshB2() {
  return api('GET', '/b2-status').then(function (r) {
    var ok = r.ok && r.data.configured;
    B2.on = !!(r.data && r.data.configured);
    b2Each(function (p) {
      $(p + '-b2Files').textContent = ok ? r.data.file_count : '0';
      $(p + '-b2Size').textContent = ok ? r.data.total_mb : '0';
    });
  });
}
function refreshB2Files() {
  return api('GET', '/b2-files').then(function (r) {
    var files = (r.ok && r.data.files) || [];
    b2Each(function (p) {
      var box = $(p + '-b2List');
      if (!files.length) { box.innerHTML = '<div class="b2-empty">No hay copias guardadas.</div>'; return; }
      box.innerHTML = files.map(function (f) {
        var age = f.hours < 1 ? 'hace menos de 1 h' : 'hace ' + Math.round(f.hours) + ' h';
        return '<div class="b2-file"><span title="' + esc(f.name) + '">' + esc(f.name) + '</span><span>' + esc(f.mb) + ' MB · ' + age + '</span></div>';
      }).join('');
    });
  });
}
b2Each(function (p) {
  var panel = $(p + '-b2');
  Array.prototype.forEach.call(panel.querySelectorAll('.b2-tab'), function (t) {
    t.addEventListener('click', function () {
      var tab = t.getAttribute('data-tab');
      Array.prototype.forEach.call(panel.querySelectorAll('.b2-tab'), function (x) { x.classList.toggle('on', x === t); });
      Array.prototype.forEach.call(panel.querySelectorAll('.b2-pane'), function (x) { x.classList.toggle('hidden', x.getAttribute('data-pane') !== tab); });
      if (tab === 'files') refreshB2Files();
    });
  });
  $(p + '-b2Clear').addEventListener('click', function () {
    var cloud = panel.getAttribute('data-state') !== 'off';
    if (botR.busy() || botF.busy()) { toast('Espera a que termine lo que está haciendo.', 'warn'); return; }
    confirmBox(cloud ? '¿Borrar todo?' : '¿Quitar todo lo cargado?',
      cloud ? 'Se borrarán las copias de respaldo guardadas en la nube (las de RenomBot y las de FURIPSBot) y se quitará lo que tienes cargado en pantalla en las dos herramientas. Los ZIP que ya descargaste en tu computador y tus archivos originales no se tocan. No se puede deshacer.'
            : 'Se quitará lo que tienes cargado en pantalla en las dos herramientas. Tus archivos originales no se tocan.',
      cloud ? 'Sí, borrar todo' : 'Sí, quitar todo').then(function (ok) {
      if (!ok) return;
      botR.clearAll(); botF.clearAll();
      if (!cloud) { toast('Listo: se quitó todo lo cargado.', 'ok'); return; }
      var btns = [$('r-b2Clear'), $('f-b2Clear')];
      btns.forEach(function (b) { b.disabled = true; });
      api('POST', '/clear-b2').then(function (r) {
        if (!r.ok && r.status !== 202) { toast(errText(r), 'error'); btns.forEach(function (b) { b.disabled = false; }); return; }
        (function poll() {
          api('GET', '/clear-b2/status').then(function (s) {
            if (s.data.running) { setTimeout(poll, 1500); return; }
            var res = s.data.last_result;
            if (res && res.ok) toast(res.deleted_count + ' copia(s) borrada(s)', 'ok');
            else toast('Se borró lo que se pudo, pero hubo errores. Avisa a soporte.', 'warn');
            btns.forEach(function (b) { b.disabled = false; });
            refreshB2(); refreshB2Files();
          });
        })();
      });
    });
  });
});
if ($('r-b2').getAttribute('data-state') !== 'off') refreshB2();

})();
