// Copies the key or share link. If the browser blocks copying, selects it to copy by hand.
const button = document.querySelector("#copy-key");
const key = document.querySelector("#key");
const status = document.querySelector("#copy-status");

button.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(key.textContent);
    status.textContent = "Copied";
  } catch {
    window.getSelection().selectAllChildren(key);
    status.textContent = "Selected. Copy it by hand.";
  }
});
