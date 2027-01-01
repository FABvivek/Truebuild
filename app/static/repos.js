// Counts the picks and stops a third one. The server checks this again on save.
const MAX_PICKS = 2;
const boxes = [...document.querySelectorAll("#repo-form input[type=checkbox]")];
const count = document.querySelector("#pick-count");

function update() {
  const picked = boxes.filter((box) => box.checked).length;
  for (const box of boxes) {
    box.disabled = !box.checked && picked >= MAX_PICKS;
  }
  count.textContent = `${picked} of ${MAX_PICKS} picked`;
}

boxes.forEach((box) => box.addEventListener("change", update));
window.addEventListener("pageshow", update); // Also runs after the Back button
