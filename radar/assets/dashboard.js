(() => {
  "use strict";
  const form = document.querySelector(".filters");
  const controls = Object.fromEntries(
    Array.from(form.querySelectorAll("select, input"), (field) => [field.id, field])
  );
  const list = document.querySelector("#notices");
  const items = Array.from(list.children);
  const count = document.querySelector("#count");
  const empty = document.querySelector("#empty");
  const normalize = (text) => text.normalize("NFKC").toLocaleLowerCase("ko-KR").trim();

  function compare(left, right, field) {
    const initialOrder = Number(left.order) - Number(right.order);
    if (field === "priority") return initialOrder;
    const a = left[field];
    const b = right[field];
    if (a === "" && b === "") return initialOrder;
    if (a === "") return 1;
    if (b === "") return -1;
    const difference = Number(a) - Number(b);
    return (field === "deadline" ? difference : -difference) || initialOrder;
  }

  function refresh() {
    const query = normalize(controls.query.value);
    const state = controls.state.value;
    const kind = controls.kind.value;
    const result = document.createDocumentFragment();
    items.sort((a, b) => compare(a.dataset, b.dataset, controls.sort.value));
    let shown = 0;
    for (const item of items) {
      const row = item.dataset;
      item.hidden = Boolean(
        (state && row.state !== state) || (kind && row.kind !== kind) ||
        (query && !normalize(row.search).includes(query))
      );
      if (!item.hidden) shown++;
      result.appendChild(item);
    }
    list.appendChild(result);
    count.textContent = shown + "건 표시";
    empty.hidden = shown !== 0;
  }

  form.addEventListener("submit", (event) => event.preventDefault());
  controls.query.addEventListener("input", refresh);
  for (const field of [controls.state, controls.kind, controls.sort]) {
    field.addEventListener("change", refresh);
  }
  form.addEventListener("reset", () => setTimeout(refresh, 0));
})();
