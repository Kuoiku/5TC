import { cp, mkdir } from "node:fs/promises";

await mkdir("client/assets/desk/css", { recursive: true });
await mkdir("client/assets/desk/js", { recursive: true });
await cp("index.html", "client/assets/desk/index.html");
await cp("css/5tc.css", "client/assets/desk/css/5tc.css");
await cp("js/5tc.js", "client/assets/desk/js/5tc.js");
await cp("js/engine.js", "client/assets/desk/js/engine.js");
await cp("js/indicators.js", "client/assets/desk/js/indicators.js");
console.log("sync-desk-assets: mesa copiada a client/assets/desk");
