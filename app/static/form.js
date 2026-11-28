(function () {
  var tbody = document.querySelector('#items tbody');
  if (!tbody) return;
  function renumber() {
    tbody.querySelectorAll('tr').forEach(function (tr, i) { tr.querySelector('.rowno').textContent = i + 1; });
  }
  document.getElementById('add-row').addEventListener('click', function () {
    var last = tbody.querySelector('tr:last-child');
    var row = last.cloneNode(true);
    row.querySelectorAll('input').forEach(function (inp) { inp.value = ''; });
    row.querySelectorAll('.field-error').forEach(function (e) { e.remove(); });
    row.querySelectorAll('.invalid').forEach(function (e) { e.classList.remove('invalid'); });
    tbody.appendChild(row);
    renumber();
  });
  tbody.addEventListener('click', function (e) {
    if (!e.target.classList.contains('remove-row')) return;
    var tr = e.target.closest('tr');
    if (tbody.querySelectorAll('tr').length > 1) { tr.remove(); }
    else { tr.querySelectorAll('input').forEach(function (inp) { inp.value = ''; }); }
    renumber();
  });
})();

(function () {
  function pad(n) { return n.length === 1 ? '0' + n : n; }
  document.querySelectorAll('[data-date-input]').forEach(function (el) {
    el.addEventListener('input', function (e) {
      if (!e.inputType || e.inputType !== 'insertText') return;
      var v = el.value, m;
      if (/^(\d{2}-|\d{2}-\d{2}-)[ ./-]$/.test(v)) v = v.slice(0, -1);  // separator after auto "-"
      else if ((m = v.match(/^(\d{1,2})[ ./-]$/))) v = pad(m[1]) + '-';
      else if ((m = v.match(/^(\d{2})-(\d{1,2})[ ./-]$/))) v = m[1] + '-' + pad(m[2]) + '-';
      else if ((m = v.match(/^(\d{2})-([A-Za-z]{3,9})[ ./-]$/))) v = m[1] + '-' + m[2] + '-';
      else if (/^\d{2}$/.test(v) || /^\d{2}-\d{2}$/.test(v)) v = v + '-';
      else if ((m = v.match(/^(\d{2})(\d)$/))) v = m[1] + '-' + m[2];          // "151" -> "15-1"
      else if ((m = v.match(/^(\d{2}-\d{2})(\d)$/))) v = m[1] + '-' + m[2];    // "15-112" -> "15-11-2"
      if (v !== el.value) el.value = v;
    });
  });
})();
