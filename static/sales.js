const lines = document.querySelector("#lines");
const template = lines.rows[0].cloneNode(true);

function money(kopecks) {
  const rubles = (kopecks / 100n).toLocaleString("ru-RU");
  return rubles + "," + String(kopecks % 100n).padStart(2, "0");
}

function updateTotal() {
  let total = 0n;
  let warning = "";
  const selected = new Set();

  for (const row of lines.rows) {
    const option = row.querySelector("select").selectedOptions[0];
    const input = row.querySelector("input");
    const amount = /^[0-9]{1,19}$/.test(input.value) ? BigInt(input.value) : 0n;
    const price = BigInt(option.dataset.price || 0);
    row.querySelector(".available").textContent = option.dataset.available || "—";
    row.querySelector(".price").textContent = option.value ? money(price) : "—";
    row.querySelector(".subtotal").textContent = option.value && amount ? money(amount * price) : "—";
    row.querySelector(".remove").disabled = lines.rows.length === 1;
    total += amount * price;

    if (!option.value) continue;
    if (selected.has(option.value)) {
      warning = "Товар повторяется. Укажите его количество в одной строке.";
    } else if (amount > BigInt(option.dataset.available)) {
      warning = "Недостаточно товара на складе. Проверьте доступное количество.";
    }
    selected.add(option.value);
  }
  document.querySelector("#total").textContent = money(total) + " ₽";
  document.querySelector("#warning").textContent = warning;
}

document.querySelector("#add-line").addEventListener("click", () => {
  const row = template.cloneNode(true);
  row.querySelector("select").value = "";
  row.querySelector("input").value = "1";
  lines.append(row);
  row.querySelector("select").focus();
  updateTotal();
});

lines.addEventListener("click", (event) => {
  if (event.target.matches(".remove") && lines.rows.length > 1) {
    event.target.closest("tr").remove();
    updateTotal();
  }
});
lines.addEventListener("input", updateTotal);
window.addEventListener("pageshow", updateTotal);
updateTotal();
