(function () {
  if (window.__mailboxInit) { return; }   // evita executar duas vezes
  window.__mailboxInit = true;

  var FIELD_CANDIDATES = {
    from: ['#email-from', '#emailFrom', '#email_from', '#from', '#remetente', '#email-remetente',
           '[name="from"]', '[name="remetente"]', '[name="sender"]'],
    to: ['#email-to', '#emailTo', '#email_to', '#to', '#destinatario', '#email-destinatario',
         '[name="to"]', '[name="destinatario"]', '[name="recipient"]'],
    subject: ['#email-subject', '#emailSubject', '#subject', '#assunto', '#email-assunto',
              '[name="subject"]', '[name="assunto"]'],
    body: ['#email-body', '#emailBody', '#body', '#mensagem', '#email-mensagem', '#corpo',
           '[name="body"]', '[name="mensagem"]', '[name="corpo"]', 'textarea[name="message"]']
  };
  var FIELD_LABELS = {
    from: /^\s*remetente\s*$/i,
    to: /^\s*destinat/i,
    subject: /^\s*assunto\s*$/i,
    body: /^\s*mensagem\s*$/i
  };

  var $ = function (s) { return document.querySelector(s); };
  var state = { account: null, folder: 'INBOX', seq: 0 };
  var cache = {};

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function findField(key) {
    var i, f;
    for (i = 0; i < FIELD_CANDIDATES[key].length; i++) {
      f = $(FIELD_CANDIDATES[key][i]);
      if (f && !f.closest('#mailbox')) return f;
    }
    var labels = document.querySelectorAll('label');
    for (i = 0; i < labels.length; i++) {
      if (!FIELD_LABELS[key].test(labels[i].textContent)) continue;
      var target = labels[i].htmlFor ? document.getElementById(labels[i].htmlFor) : null;
      if (!target && labels[i].parentElement) {
        target = labels[i].parentElement.querySelector('input, textarea, select');
      }
      if (target) return target;
    }
    return null;
  }

  function setStatus(text, isError) {
    var s = $('#mb-status');
    s.textContent = text;
    s.className = 'p-2 small ' + (isError ? 'text-danger' : 'text-muted');
  }

  function fmtDate(s) {
    var clean = String(s || '').replace(/\s*\([^)]*\)\s*$/, '').trim();
    var d = new Date(clean);
    if (isNaN(d.getTime())) return clean;
    return d.toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
  }

  function addr(s) {
    s = String(s || '');
    var m = s.match(/<([^>]+)>/);
    return (m ? m[1] : s).trim();
  }

  function msgId(m) {
    return (m.uid !== undefined && m.uid !== null) ? m.uid : m.id;
  }

  async function api(url) {
    var r = await fetch(url, { headers: { 'Accept': 'application/json' }, credentials: 'same-origin' });
    if (r.status === 401 || r.redirected) {
      window.location.href = '/login';
      throw new Error('Sessão expirada.');
    }
    var data = {};
    try { data = await r.json(); } catch (e) {}
    if (!r.ok) throw new Error(data.error || ('Erro ' + r.status));
    return data;
  }

  async function loadAccounts() {
    try {
      var data = await api('/api/mailbox/accounts');
      var sel = $('#mb-account');
      sel.replaceChildren();
      data.accounts.forEach(function (a) {
        var o = el('option', '', a);
        o.value = a;
        sel.appendChild(o);
      });
      state.account = data.accounts[0] || null;
      if (state.account) loadMessages();
    } catch (e) {
      setStatus('Seu perfil não tem acesso às caixas de e-mail.', true);
    }
  }

  async function loadMessages() {
    if (!state.account) return;
    var mySeq = ++state.seq;
    setStatus('Carregando...');
    try {
      var q = new URLSearchParams({ account: state.account, folder: state.folder, limit: 20 });
      var data = await api('/api/mailbox/messages?' + q);
      if (mySeq !== state.seq) return;          // resposta antiga: ignora
      var list = $('#mb-list');
      list.replaceChildren();
      cache = {};
      setStatus(data.messages.length ? data.messages.length + ' mensagem(ns).' : 'Nenhuma mensagem nesta pasta.');
      data.messages.forEach(function (m) {
        var id = msgId(m);
        cache[id] = m;
        var b = el('button', 'list-group-item list-group-item-action');
        b.type = 'button';
        var who = (state.folder === 'Sent' && m.to) ? 'Para: ' + m.to : (m.from || '(sem remetente)');
        b.appendChild(el('strong', 'text-truncate d-block', who));
        b.appendChild(el('small', 'text-muted d-block', fmtDate(m.date)));
        var sub = el('div', 'text-truncate', m.subject || '(sem assunto)');
        if (m.unseen && state.folder === 'INBOX') sub.prepend(el('span', 'badge bg-success me-1', 'Nova'));
        b.appendChild(sub);
        b.addEventListener('click', function () { openMessage(id); });
        list.appendChild(b);
      });
      var t = data.collected_at ? String(data.collected_at).slice(11, 19) : new Date().toLocaleTimeString('pt-BR');
      $('#mb-updated').textContent = 'Atualizado às ' + t;
    } catch (e) {
      if (mySeq !== state.seq) return;
      $('#mb-list').replaceChildren();
      setStatus('Falha ao carregar: ' + e.message, true);
    }
  }

  async function openMessage(id) {
    var item = cache[id];
    if (item && typeof item.body === 'string') {   // a lista já trouxe o corpo
      renderMessage(item);
      return;
    }
    var reader = $('#mb-reader');
    reader.replaceChildren(el('p', 'text-muted mb-0', 'Abrindo...'));
    try {
      var q = new URLSearchParams({ account: state.account, folder: state.folder, uid: String(id) });
      renderMessage(await api('/api/mailbox/message?' + q));
    } catch (e) {
      reader.replaceChildren(el('p', 'text-danger mb-0', 'Falha ao abrir a mensagem: ' + e.message));
    }
  }

  function renderMessage(m) {
    var reader = $('#mb-reader');
    reader.replaceChildren();
    reader.appendChild(el('h6', '', m.subject || '(sem assunto)'));
    reader.appendChild(el('div', 'small text-muted', 'De: ' + (m.from || '')));
    if (m.to) reader.appendChild(el('div', 'small text-muted', 'Para: ' + m.to));
    reader.appendChild(el('div', 'small text-muted mb-2', fmtDate(m.date)));
    var text = String(m.body || '').replace(/\r\n/g, '\n').trim() || '(mensagem vazia)';
    var pre = el('pre', 'border rounded p-2', text);
    pre.style.whiteSpace = 'pre-wrap';
    pre.style.maxHeight = '220px';
    pre.style.overflowY = 'auto';
    reader.appendChild(pre);
    if (state.folder === 'INBOX') {
      var btn = el('button', 'btn btn-success btn-sm', 'Responder');
      btn.type = 'button';
      btn.addEventListener('click', function () { reply(m); });
      reader.appendChild(btn);
    }
  }

  function setField(key, value) {
    var f = findField(key);
    if (!f) return false;
    f.value = value;
    f.dispatchEvent(new Event('input', { bubbles: true }));
    f.dispatchEvent(new Event('change', { bubbles: true }));
    return true;
  }

  function reply(m) {
    var subj = m.subject || '';
    var subject = /^re:/i.test(subj) ? subj : 'Re: ' + subj;
    var text = String(m.body || '').replace(/\r\n/g, '\n').trim();
    var quoted = '\n\nEm ' + fmtDate(m.date) + ', ' + (m.from || '') + ' escreveu:\n' +
      text.split('\n').map(function (l) { return '> ' + l; }).join('\n');
    setField('from', state.account);
    var okTo = setField('to', m.reply_to || addr(m.from));
    setField('subject', subject);
    var okBody = setField('body', quoted);
    window.mailReplyContext = { inReplyTo: m.message_id || '' };
    if (!okTo || !okBody) {
      setStatus('Não encontrei os campos do formulário de envio (destinatário/mensagem).', true);
      return;
    }
    setStatus('Resposta preenchida. Digite a senha IMAP de ' + state.account + ' e clique em Enviar.');
    var pass = document.querySelector('#sec-email input[type="password"]');
    var body = findField('body');
    var target = (pass && !pass.value) ? pass : body;
    target.scrollIntoView({ behavior: 'smooth', block: 'center' });
    target.focus();
    if (target === body && body.setSelectionRange) body.setSelectionRange(0, 0);
  }

  document.querySelectorAll('#mailbox [data-folder]').forEach(function (b) {
    b.addEventListener('click', function () {
      document.querySelectorAll('#mailbox [data-folder]').forEach(function (x) { x.classList.remove('active'); });
      b.classList.add('active');
      state.folder = b.dataset.folder;
      $('#mb-reader').replaceChildren(el('p', 'text-muted mb-0', 'Selecione uma mensagem para ler.'));
      loadMessages();
    });
  });
  $('#mb-account').addEventListener('change', function (e) { state.account = e.target.value; loadMessages(); });
  $('#mb-refresh').addEventListener('click', loadMessages);

  window.mailboxRefresh = loadMessages;   // chamar depois de um envio bem-sucedido
  loadAccounts();
})();
