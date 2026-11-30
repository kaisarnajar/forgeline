// Forgeline frontend: sends each message to the backend and shows the reply.
// Only the current message is sent; previous messages are not.

const messagesEl = document.getElementById("messages");
const form = document.getElementById("chat-form");
const input = document.getElementById("chat-input");
const button = form.querySelector("button");

function showMessage(role, text) {
  const el = document.createElement("div");
  el.className = `message ${role}`;
  el.textContent = text; // textContent, not innerHTML, so replies can't inject HTML
  messagesEl.appendChild(el);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return el;
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = input.value.trim();
  if (!text) return;

  input.value = "";
  button.disabled = true;
  showMessage("user", text);
  const pending = showMessage("assistant", "Thinking...");

  try {
    const response = await fetch("/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages: [{ role: "user", content: text }] }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);

    pending.textContent = data.reply;
  } catch (error) {
    pending.remove();
    showMessage("error", `Error: ${error.message}`);
  } finally {
    button.disabled = false;
    input.focus();
  }
});
