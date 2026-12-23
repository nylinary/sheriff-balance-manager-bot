document.addEventListener("change", (e) => {
  if (e.target.matches("[data-autosubmit]")) e.target.form.requestSubmit();
});
document.addEventListener("submit", (e) => {
  const question = e.target.dataset.confirm;
  if (question && !confirm(question)) e.preventDefault();
});

// Keeps the session counter live and marks this session as online
const sessionsLink = document.getElementById("sessions");
async function refreshSessions() {
  try {
    const response = await fetch("/sessions/count", { cache: "no-store" });
    if (response.redirected) return location.assign("/login"); // session was ended
    if (!response.ok) return;
    const { count } = await response.json();
    const shown = sessionsLink.querySelector("[data-session-count]");
    if (location.pathname === "/sessions" && shown.textContent !== String(count)) {
      return location.reload();
    }
    shown.textContent = count;
    sessionsLink.classList.toggle("alarm", count > 1);
  } catch {
    // offline or the bot is restarting: try again next time
  }
}
if (sessionsLink) {
  setInterval(refreshSessions, 30000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refreshSessions();
  });
}
