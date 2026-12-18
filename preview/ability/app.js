(function () {
  var data = JSON.parse(document.getElementById('ability-data').textContent);
  var NS = 'http://www.w3.org/2000/svg';

  function el(name, attrs, text) {
    var n = document.createElementNS(NS, name);
    if (attrs) Object.keys(attrs).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }

  function drawRadar() {
    var host = document.getElementById('radar');
    if (!host) return;
    var W = 440, H = 372, cx = 220, cy = 184, R = 116, RL = 142;
    var svg = el('svg', { viewBox: '0 0 ' + W + ' ' + H, role: 'img',
      'aria-label': '六维能力雷达：有氧、速度、爬升、耐力、后程维持、恢复' });
    var axes = data.radar.map(function (k) { return data.axes[k]; });
    var n = axes.length;

    function pt(i, r) {
      var a = (-90 + i * 360 / n) * Math.PI / 180;
      return [cx + Math.cos(a) * r, cy + Math.sin(a) * r];
    }
    function poly(r) {
      return axes.map(function (_, i) { var p = pt(i, r); return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' ');
    }

    // 底环
    [0.25, 0.5, 0.75, 1].forEach(function (f, idx) {
      svg.appendChild(el('polygon', {
        points: poly(R * f),
        fill: f === 1 ? 'rgba(13,21,29,.55)' : 'none',
        stroke: f === 0.5 ? 'rgba(217,164,65,.36)' : 'rgba(126,205,224,' + (f === 1 ? '.24' : '.11') + ')',
        'stroke-width': f === 0.5 ? 1 : 1,
        'stroke-dasharray': f === 0.5 ? '4 4' : ''
      }));
    });
    // 轴线
    axes.forEach(function (_, i) {
      var p = pt(i, R);
      svg.appendChild(el('line', { x1: cx, y1: cy, x2: p[0].toFixed(1), y2: p[1].toFixed(1),
        stroke: 'rgba(126,205,224,.14)', 'stroke-width': 1 }));
    });

    // 数据多边形
    var pts = axes.map(function (a, i) {
      var v = Math.max(0, Math.min(100, a.score || 0));
      var p = pt(i, R * v / 100);
      return { x: p[0], y: p[1], v: v, a: a, i: i };
    });
    svg.appendChild(el('polygon', {
      points: pts.map(function (p) { return p.x.toFixed(1) + ',' + p.y.toFixed(1); }).join(' '),
      fill: 'rgba(78,196,214,.20)', stroke: '#4EC4D6', 'stroke-width': 2.2,
      'stroke-linejoin': 'round'
    }));

    // 顶点与数值
    pts.forEach(function (p) {
      var weak = p.v < 45;
      svg.appendChild(el('circle', { cx: p.x.toFixed(1), cy: p.y.toFixed(1), r: weak ? 4.4 : 3.7,
        fill: weak ? '#E06A5F' : '#93E4EE', stroke: '#070C11', 'stroke-width': 1.6 }));
    });

    // 轴标签
    axes.forEach(function (a, i) {
      var p = pt(i, RL);
      var ang = -90 + i * 360 / n;
      var cos = Math.cos(ang * Math.PI / 180);
      var anchor = Math.abs(cos) < 0.25 ? 'middle' : (cos > 0 ? 'start' : 'end');
      var dx = Math.abs(cos) < 0.25 ? 0 : (cos > 0 ? 4 : -4);
      var weak = a.score < 45;
      var nameY = p[1] + (i === 0 ? -6 : (i === 3 ? 8 : 0));
      var scoreY = nameY + 15;
      var name = el('text', { x: (p[0] + dx).toFixed(1), y: nameY.toFixed(1),
        'text-anchor': anchor, 'font-size': 11.5, fill: weak ? '#FFB1A7' : '#C7D6E0',
        'font-weight': 600 });
      name.textContent = a.name;
      svg.appendChild(name);
      var sc = el('text', { x: (p[0] + dx).toFixed(1), y: scoreY.toFixed(1),
        'text-anchor': anchor, 'font-family': 'Consolas,monospace', 'font-size': 12.5,
        'font-weight': 700, fill: weak ? '#E06A5F' : '#93E4EE' });
      sc.textContent = a.score;
      svg.appendChild(sc);
    });

    // 中心说明
    var c1 = el('text', { x: cx, y: cy - 3, 'text-anchor': 'middle', 'font-size': 9,
      fill: 'rgba(169,189,203,.6)', 'letter-spacing': 1 });
    c1.textContent = '0 – 100';
    svg.appendChild(c1);
    var c2 = el('text', { x: cx, y: cy + 10, 'text-anchor': 'middle', 'font-size': 8.5,
      fill: 'rgba(114,136,154,.8)' });
    c2.textContent = '虚线 = 50';
    svg.appendChild(c2);

    host.appendChild(svg);
  }

  function setGoal(goal) {
    if (!data.profile) return;
    var road = goal !== 'trail';
    var val = road ? data.profile.overall_road : data.profile.overall_trail;
    var exact = road ? data.profile.overall_exact_road : data.profile.overall_exact_trail;
    var scoreEl = document.getElementById('hero-score');
    if (scoreEl) scoreEl.textContent = val;
    document.querySelectorAll('.goal-btn').forEach(function (b) {
      b.classList.toggle('on', b.getAttribute('data-goal') === (road ? 'road' : 'trail'));
    });
    var note = document.getElementById('goal-note');
    if (note) {
      note.textContent = road
        ? '路跑权重：有氧25 / 速度15 / 爬升5 / 耐力20 / 后程20 / 恢复15'
        : '越野权重：有氧20 / 速度10 / 爬升25 / 耐力15 / 后程15 / 恢复15';
    }
    var lbl = document.getElementById('hero-level');
    if (lbl && typeof exact === 'number') {
      lbl.textContent = exact >= 85 ? 'L5 突出' : exact >= 75 ? 'L4 强' : exact >= 60 ? 'L3 良好' : exact >= 45 ? 'L2 发展中' : 'L1 待补强';
    }
  }

  drawRadar();
  document.querySelectorAll('.goal-btn').forEach(function (b) {
    b.addEventListener('click', function () { setGoal(b.getAttribute('data-goal')); });
  });
})();
