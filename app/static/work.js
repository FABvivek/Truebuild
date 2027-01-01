// Shows a message when a report could not be loaded at all, and handles "Try again".
const cards = [...document.querySelectorAll(".work[hx-get]")];
// Keep a copy of each loading layout, to show it again on a retry.
const layouts = new Map(cards.map((card) => [card, [...card.cloneNode(true).childNodes]]));

function showFailure(event) {
  const card = event.target.closest(".work");
  const message = document.createElement("p");
  message.className = "message error";
  message.setAttribute("role", "alert");
  message.textContent = "This took too long or the connection failed.";
  const button = document.createElement("button");
  button.type = "button";
  button.className = "retry";
  button.textContent = "Try again";
  card.replaceChildren(card.querySelector("h2"), message, button);
}

for (const name of ["htmx:responseError", "htmx:sendError", "htmx:timeout"]) {
  document.addEventListener(name, showFailure);
}

document.addEventListener("click", (event) => {
  if (!event.target.matches(".retry")) return;
  const card = event.target.closest(".work");
  card.replaceChildren(...layouts.get(card).map((node) => node.cloneNode(true)));
  htmx.trigger(card, "retry");
});
