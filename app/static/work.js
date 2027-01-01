// Shows a message when a repo could not be loaded at all, and handles "Try again".
function showFailure(event) {
  const card = event.target.closest(".work");
  const status = card.querySelector(".loading");
  status.textContent = "This took too long or the connection failed. ";
  const button = document.createElement("button");
  button.type = "button";
  button.className = "retry";
  button.textContent = "Try again";
  status.append(button);
}

for (const name of ["htmx:responseError", "htmx:sendError", "htmx:timeout"]) {
  document.addEventListener(name, showFailure);
}

document.addEventListener("click", (event) => {
  if (!event.target.matches(".retry")) return;
  const card = event.target.closest(".work");
  const status = document.createElement("p");
  status.className = "loading";
  status.setAttribute("role", "status");
  status.textContent = "Reading from GitHub again.";
  card.replaceChildren(card.querySelector("h2"), status);
  htmx.trigger(card, "retry");
});
