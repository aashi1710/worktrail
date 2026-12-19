(() => {
  const svg = document.getElementById('graph-svg');
  const meta = document.getElementById('graph-meta');
  const detail = document.getElementById('graph-detail');
  const installPill = document.getElementById('install-pill');
  const installCmd = document.getElementById('install-cmd');
  const copyHint = document.getElementById('copy-hint');

  async function load() {
    try {
      const res = await fetch('./sample-graph.json', { cache: 'no-store' });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const graph = await res.json();
      render(graph);
    } catch (err) {
      meta.textContent = 'could not load sample';
      detail.textContent = 'Open this page via a local/static server to load sample-graph.json. (' + err.message + ')';
    }
  }

  function render(graph) {
    const threads = Object.entries(graph.threads || {}).map(([id, t]) => ({ id, ...t, kind: 'thread' }))
      .sort((a, b) => num(a.id) - num(b.id));
    const files = Object.entries(graph.files || {}).map(([name, f]) => ({ id: name, name, ...f, kind: 'file' }))
      .sort((a, b) => a.name.localeCompare(b.name));
    const issues = Object.entries(graph.issues || {}).map(([id, i]) => ({ id, ...i, kind: 'issue' }))
      .sort((a, b) => num(a.id) - num(b.id));

    meta.textContent = threads.length + ' threads · ' + files.length + ' files · ' + issues.length + ' issues';

    const W = 980, H = 520;
    const colX = { thread: 160, file: 500, issue: 830 };
    const nodeW = { thread: 240, file: 260, issue: 220 };
    const nodeH = 54;

    const pos = {};
    layout(threads, colX.thread, H, nodeH, pos);
    layout(files, colX.file, H, nodeH, pos);
    layout(issues, colX.issue, H, nodeH, pos);

    const edges = [];
    for (const t of threads) {
      for (const f of Object.keys(t.files || {})) {
        if (pos[fileKey(f)]) edges.push({ from: t.id, to: fileKey(f), kind: 'file' });
      }
      for (const iid of (t.issues || [])) {
        if (pos[iid]) edges.push({ from: t.id, to: iid, kind: 'issue' });
      }
    }

    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.innerHTML = '';

    // defs
    const defs = el('defs');
    defs.innerHTML = `
      <filter id="glow"><feDropShadow dx="0" dy="0" stdDeviation="3" flood-color="#7ee787" flood-opacity="0.25"/></filter>
      <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 0 L 10 5 L 0 10 z" fill="#3a566f" />
      </marker>
      <marker id="arrow-issue" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 0 L 10 5 L 0 10 z" fill="#6a5a2a" />
      </marker>
    `;
    svg.appendChild(defs);

    // column labels
    [['THREADS', colX.thread], ['FILES', colX.file], ['ISSUES', colX.issue]].forEach(([label, x]) => {
      const t = el('text', { x, y: 28, 'text-anchor': 'middle', fill: '#6f8399', 'font-family': 'IBM Plex Mono, monospace', 'font-size': '10', 'letter-spacing': '1.5' });
      t.textContent = label;
      svg.appendChild(t);
    });

    // edges
    const edgeGroup = el('g', { id: 'edges' });
    for (const e of edges) {
      const a = pos[e.from];
      const b = pos[e.to];
      if (!a || !b) continue;
      const x1 = a.x + nodeW[a.kind] / 2 - 6;
      const y1 = a.y;
      const x2 = b.x - nodeW[b.kind] / 2 + 6;
      const y2 = b.y;
      const dx = Math.max(60, (x2 - x1) * 0.45);
      const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
      const path = el('path', {
        d,
        class: 'edge ' + (e.kind === 'issue' ? 'edge-issue' : 'edge-file'),
        'data-from': e.from,
        'data-to': e.to,
        'marker-end': e.kind === 'issue' ? 'url(#arrow-issue)' : 'url(#arrow)'
      });
      edgeGroup.appendChild(path);
    }
    svg.appendChild(edgeGroup);

    // nodes
    const nodeGroup = el('g', { id: 'nodes' });
    for (const t of threads) drawThread(nodeGroup, t, pos[t.id], nodeW.thread, nodeH);
    for (const f of files) drawFile(nodeGroup, f, pos[fileKey(f.name)], nodeW.file, nodeH);
    for (const i of issues) drawIssue(nodeGroup, i, pos[i.id], nodeW.issue, nodeH);
    svg.appendChild(nodeGroup);

    // interaction
    const nodeEls = Array.from(svg.querySelectorAll('.node'));
    const edgeEls = Array.from(svg.querySelectorAll('.edge'));

    function clear() {
      nodeEls.forEach(n => n.classList.remove('dimmed', 'active'));
      edgeEls.forEach(e => e.classList.remove('dimmed'));
      detail.innerHTML = 'Hover or click a node to inspect it.';
    }

    function focus(id) {
      const connected = new Set([id]);
      edgeEls.forEach(e => {
        if (e.dataset.from === id || e.dataset.to === id) {
          connected.add(e.dataset.from);
          connected.add(e.dataset.to);
        }
      });
      nodeEls.forEach(n => n.classList.toggle('dimmed', !connected.has(n.dataset.id)));
      edgeEls.forEach(e => e.classList.toggle('dimmed', !(e.dataset.from === id || e.dataset.to === id)));
      showDetail(id, graph, threads, files, issues);
    }

    nodeEls.forEach(n => {
      n.addEventListener('mouseenter', () => focus(n.dataset.id));
      n.addEventListener('mouseleave', clear);
      n.addEventListener('click', (ev) => { ev.preventDefault(); focus(n.dataset.id); });
    });
    svg.addEventListener('mouseleave', clear);
  }

  function layout(items, x, H, nodeH, pos) {
    const n = Math.max(items.length, 1);
    const top = 80;
    const bottom = H - 40;
    const gap = n === 1 ? 0 : Math.min(110, (bottom - top) / (n - 1));
    const total = gap * (n - 1);
    const start = (top + bottom) / 2 - total / 2;
    items.forEach((item, i) => {
      const id = item.kind === 'file' ? fileKey(item.name) : item.id;
      pos[id] = { x, y: start + i * gap, kind: item.kind };
    });
  }

  function drawThread(g, t, p, w, h) {
    if (!p) return;
    const color = t.status === 'fixed' ? '#7ee787' : t.status === 'failed' ? '#ff8f8f' : '#6bc1ff';
    const bg = t.status === 'fixed' ? '#122018' : t.status === 'failed' ? '#201414' : '#111a24';
    const node = el('g', { class: 'node', 'data-id': t.id, transform: `translate(${p.x - w/2},${p.y - h/2})` });
    node.appendChild(el('rect', { x: 0, y: 0, width: w, height: h, rx: 10, fill: bg, stroke: color, 'stroke-width': 1.2 }));
    node.appendChild(el('rect', { x: 0, y: 0, width: 4, height: h, rx: 2, fill: color }));
    node.appendChild(textEl(16, 22, t.id + '  ' + t.status, 'node-label', color));
    node.appendChild(textEl(16, 40, trunc(t.title, 28), 'node-sub'));
    g.appendChild(node);
  }

  function drawFile(g, f, p, w, h) {
    if (!p) return;
    const node = el('g', { class: 'node', 'data-id': fileKey(f.name), transform: `translate(${p.x - w/2},${p.y - h/2})` });
    node.appendChild(el('rect', { x: 0, y: 0, width: w, height: h, rx: 10, fill: '#181427', stroke: '#a07ad8', 'stroke-width': 1.2 }));
    node.appendChild(textEl(16, 22, shortPath(f.name), 'node-label', '#e3d2ff'));
    const churn = '+' + (f.added || 0) + '/-' + (f.removed || 0) + '  ·  ' + (f.edits || 0) + ' edits';
    node.appendChild(textEl(16, 40, churn, 'node-sub'));
    g.appendChild(node);
  }

  function drawIssue(g, i, p, w, h) {
    if (!p) return;
    const color = i.status === 'recurring' ? '#f2cc60' : i.status === 'fixed' ? '#7ee787' : '#ffb86b';
    const node = el('g', { class: 'node', 'data-id': i.id, transform: `translate(${p.x - w/2},${p.y - h/2})` });
    node.appendChild(el('rect', { x: 0, y: 0, width: w, height: h, rx: 10, fill: '#1e1a10', stroke: color, 'stroke-width': 1.2 }));
    node.appendChild(textEl(16, 22, i.id + '  ' + i.status, 'node-label', color));
    node.appendChild(textEl(16, 40, trunc(i.title, 26), 'node-sub'));
    g.appendChild(node);
  }

  function showDetail(id, graph, threads, files, issues) {
    const t = threads.find(x => x.id === id);
    if (t) {
      detail.innerHTML = '<strong>' + esc(t.id) + '</strong>  ' + esc(t.status) + '  ·  ' + esc(t.title) +
        '<br>goal: ' + esc(t.goal || '-') +
        '<br>files: ' + esc(Object.keys(t.files || {}).join(', ') || '-') +
        '  ·  issues: ' + esc((t.issues || []).join(', ') || '-');
      return;
    }
    const f = files.find(x => fileKey(x.name) === id);
    if (f) {
      detail.innerHTML = '<strong>file</strong>  ' + esc(f.name) +
        '<br>touched by: ' + esc((f.threads || []).join(', ') || '-') +
        '  ·  issues: ' + esc((f.issues || []).join(', ') || '-') +
        '  ·  churn: +' + (f.added || 0) + '/-' + (f.removed || 0);
      return;
    }
    const i = issues.find(x => x.id === id);
    if (i) {
      detail.innerHTML = '<strong>' + esc(i.id) + '</strong>  ' + esc(i.status) + '  ·  seen ' + (i.occurrences || 0) + 'x' +
        '<br>' + esc(i.title) +
        '<br>threads: ' + esc((i.threads || []).join(', ') || '-') +
        '  ·  files: ' + esc((i.files || []).join(', ') || '-');
    }
  }

  function el(name, attrs) {
    const n = document.createElementNS('http://www.w3.org/2000/svg', name);
    for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v);
    return n;
  }
  function textEl(x, y, value, cls, fill) {
    const n = el('text', { x, y, class: cls });
    if (fill) n.setAttribute('fill', fill);
    n.textContent = value;
    return n;
  }
  function fileKey(name) { return 'file::' + name; }
  function num(id) { const m = String(id).match(/(\d+)/); return m ? parseInt(m[1], 10) : 0; }
  function trunc(s, n) { s = String(s || ''); return s.length > n ? s.slice(0, n - 1) + '…' : s; }
  function shortPath(p) { p = String(p || ''); return p.length > 32 ? '…/' + p.split('/').slice(-2).join('/') : p; }
  function esc(s) { return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }

  // copy install command
  if (installPill) {
    installPill.addEventListener('click', async () => {
      const text = installCmd.textContent.trim();
      try {
        await navigator.clipboard.writeText(text);
        copyHint.textContent = 'copied';
      } catch (_) {
        copyHint.textContent = 'copy failed';
      }
      setTimeout(() => { copyHint.textContent = 'copy'; }, 1400);
    });
  }

  load();
})();
