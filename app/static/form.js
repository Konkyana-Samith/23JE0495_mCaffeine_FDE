// Small progressive enhancement: add/remove line-item rows. The form works
// without it, and all validation happens on the server.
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
