const lines = document.querySelector("#restock-lines");
const template = lines.rows[0].cloneNode(true);

function refresh() {
  const selected = new Set();
  for (const row of lines.rows) {
    const select = row.querySelector("select");
    const option = select.selectedOptions[0];
    row.querySelector(".supplier").textContent = option.dataset.supplier || "—";
    row.querySelector(".stock").textContent = option.dataset.stock || "—";
    row.querySelector(".remove").disabled = lines.rows.length === 1;
    select.setCustomValidity(select.value && selected.has(select.value)
      ? "Товар уже добавлен. Укажите количество в одной строке." : "");
    selected.add(select.value);
  }
}

document.querySelector("#add-line").addEventListener("click", () => {
  const row = template.cloneNode(true);
  row.querySelector("select").value = "";
  row.querySelector("input").value = "1";
  lines.append(row);
  row.querySelector("select").focus();
  refresh();
});
lines.addEventListener("change", refresh);
lines.addEventListener("click", event => {
  if (event.target.matches(".remove") && lines.rows.length > 1) {
    event.target.closest("tr").remove();
    refresh();
  }
});
window.addEventListener("pageshow", refresh);
refresh();
