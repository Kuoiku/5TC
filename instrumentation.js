export async function register() {
  if (process.env.NEXT_RUNTIME !== "nodejs") return;
  const { startPaperLoop } = await import("./lib/desk.mjs");
  startPaperLoop();
}
