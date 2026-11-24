(function () {
  if (window.__filelistInit) { return; }
  window.__filelistInit = true;

  var section = document.getElementById('sec-arquivos') || document.querySelector('[id*="arquivos"]');
  if (!section) { return; }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function humanSize(n) {
    if (n < 1024) return n + ' B';
    if (n < 1048576) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1048576).toFixed(1) + ' MB';
  }

  async function api(url) {
    var r = await fetch(url, { headers: { 'Accept': 'application/json' }, credentials: 'same-origin' });
    if (r.status === 401) { window.location.href = '/login'; throw new Error('Sessão expirada.'); }
    var data = {};
    try { data = await r.json(); } catch (e) {}
    if (!r.ok) throw new Error(data.error || ('Erro ' + r.status));
    return data;
  }


  // ---- estrutura da tabela ----
  var card = el('div', 'card mt-3');
  card.id = 'ftp-files';
  var head = el('div', 'card-header d-flex flex-wrap gap-2 align-items-center');
  head.appendChild(el('strong', 'me-2', 'Arquivos no servidor FTP'));
  var refresh = el('button', 'btn btn-sm btn-outline-secondary', 'Atualizar');
  refresh.type = 'button';
  head.appendChild(refresh);
  var updated = el('small', 'text-muted ms-auto', '');
  updated.setAttribute('role', 'status');
  head.appendChild(updated);
  card.appendChild(head);

  var status = el('div', 'p-2 small text-muted');
  status.setAttribute('role', 'status');
  card.appendChild(status);

  var wrap = el('div', 'table-responsive');
  wrap.style.maxHeight = '360px';
  wrap.style.overflowY = 'auto';
  var table = el('table', 'table table-sm align-middle mb-0');
  var thead = el('thead');
  var hr = el('tr');
  ['Arquivo', 'Tamanho', 'Modificado', 'Ações'].forEach(function (t) { hr.appendChild(el('th', '', t)); });
  thead.appendChild(hr);
  table.appendChild(thead);
  var tbody = el('tbody');
  table.appendChild(tbody);
  wrap.appendChild(table);
  card.appendChild(wrap);
  section.appendChild(card);

  function setStatus(text, isError) {
    status.textContent = text;
    status.className = 'p-2 small ' + (isError ? 'text-danger' : 'text-muted');
  }

  async function verify(name, out, button) {
    button.disabled = true;
    out.className = 'small text-muted';
    out.textContent = 'Verificando...';
    try {
      var d = await api('/api/ftp/verify?' + new URLSearchParams({ name: name }));
      if (d.ok) {
        out.className = 'small text-success';
        out.textContent = '✔ Íntegro: SHA-256 do FTP igual ao do HTTP (' + d.sha256_ftp.slice(0, 12) + '…)';
      } else {
        out.className = 'small text-danger';
        out.textContent = '✖ DIFERENTE: FTP ' + d.sha256_ftp.slice(0, 12) + '… / HTTP ' + d.sha256_http.slice(0, 12) + '…';
      }
    } catch (e) {
      out.className = 'small text-danger';
      out.textContent = 'Falha na verificação: ' + e.message;
    } finally {
      button.disabled = false;
    }
  }

  function row(f) {
    var tr = el('tr');
    var tdName = el('td');
    tdName.appendChild(el('div', 'text-break', f.name));
    var res = el('div', 'small');
    tdName.appendChild(res);
    tr.appendChild(tdName);
    tr.appendChild(el('td', 'text-nowrap', humanSize(f.size)));
    tr.appendChild(el('td', 'text-nowrap', f.modified || '-'));


    var tdAct = el('td', 'text-nowrap');
    var dl = el('a', 'btn btn-sm btn-outline-primary me-1', 'Baixar');
    dl.href = '/api/ftp/download?' + new URLSearchParams({ name: f.name });
    dl.setAttribute('download', f.name);
    var pub = el('a', 'btn btn-sm btn-outline-success me-1', 'Ver no site');
    pub.href = 'http://' + location.hostname + f.http_path;
    pub.target = '_blank';
    pub.rel = 'noopener';
    var ver = el('button', 'btn btn-sm btn-outline-secondary', 'Verificar');
    ver.type = 'button';
    ver.addEventListener('click', function () { verify(f.name, res, ver); });
    tdAct.appendChild(dl);
    tdAct.appendChild(pub);
    tdAct.appendChild(ver);
    tr.appendChild(tdAct);
    return tr;
  }


 var seq = 0;
  async function load() {
    var mine = ++seq;
    setStatus('Carregando...');
    try {
      var d = await api('/api/ftp/files');
      if (mine !== seq) return;
      tbody.replaceChildren();
      d.files.forEach(function (f) { tbody.appendChild(row(f)); });
      setStatus(d.files.length ? d.files.length + ' arquivo(s).' : 'Nenhum arquivo no servidor FTP.');
      updated.textContent = 'Atualizado às ' + String(d.collected_at).slice(11, 19);
    } catch (e) {
      if (mine !== seq) return;
      tbody.replaceChildren();
      setStatus('Falha ao listar: ' + e.message, true);
    }
  }

  refresh.addEventListener('click', load);

  // atualiza a lista quando um upload termina
  var origFetch = window.fetch;
  window.fetch = function () {
    var p = origFetch.apply(this, arguments);
    try {
      var a = arguments[0];
      var u = String(a && a.url ? a.url : a);
      if (u.indexOf('/api/ftp/upload') !== -1) {
        p.then(function () { setTimeout(load, 600); }, function () {});
      }
    } catch (e) {}
    return p;
  };


  window.addEventListener('hashchange', function () {
    if (location.hash === '#sec-arquivos') load();
  });
  window.filelistRefresh = load;
  load();
})();
