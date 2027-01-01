// Counts the picks, stops a third one, and searches the list by name.
// The server checks the picks again on save.
const MAX_PICKS = 2;
const boxes = [...document.querySelectorAll("#repo-form input[type=checkbox]")];
const rows = [...document.querySelectorAll(".repos li")];
const count = document.querySelector("#pick-count");
const search = document.querySelector("#search");

function update() {
  const picked = boxes.filter((box) => box.checked).length;
  for (const box of boxes) {
    box.disabled = !box.checked && picked >= MAX_PICKS;
  }
  count.textContent = `${picked} of ${MAX_PICKS} selected`;
}

function filter() {
  const text = search.value.trim().toLowerCase();
  for (const row of rows) {
    row.hidden = !row.dataset.name.includes(text);
  }
  document.querySelector("#no-match").hidden = rows.some((row) => !row.hidden);
}

boxes.forEach((box) => box.addEventListener("change", update));
search.addEventListener("input", filter);
document.querySelector("#search-box").hidden = false;

// Also runs after the Back button, when the browser fills the form in again
window.addEventListener("pageshow", () => {
  update();
  filter();
});
