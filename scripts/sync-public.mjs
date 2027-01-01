import { cp, mkdir, rm } from "node:fs/promises";

await rm("public", { recursive: true, force: true });
await mkdir("public/css", { recursive: true });
await mkdir("public/js", { recursive: true });
await cp("index.html", "public/index.html");
await cp("css/5tc.css", "public/css/5tc.css");
await cp("js/5tc.js", "public/js/5tc.js");
await cp("js/engine.js", "public/js/engine.js");
await cp("js/indicators.js", "public/js/indicators.js");
console.log("sync-public: mesa v1.11 copiada a public");
