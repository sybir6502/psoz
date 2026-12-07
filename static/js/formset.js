// Dodawanie wierszy do formsetów Django bez przeładowania strony.
// Użycie: <button data-formset-add="prefix">, <template id="prefix-empty"> z wierszem __prefix__,
// kontener wierszy z atrybutem data-formset-body="prefix".
document.addEventListener("click", function (event) {
  var button = event.target.closest("[data-formset-add]");
  if (!button) return;
  event.preventDefault();
  var prefix = button.getAttribute("data-formset-add");
  var total = document.getElementById("id_" + prefix + "-TOTAL_FORMS");
  var template = document.getElementById(prefix + "-empty");
  var body = document.querySelector('[data-formset-body="' + prefix + '"]');
  var index = parseInt(total.value, 10);
  var html = template.innerHTML.replace(/__prefix__/g, String(index));
  body.insertAdjacentHTML("beforeend", html);
  total.value = index + 1;
});
