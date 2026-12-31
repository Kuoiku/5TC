import { cp, mkdir } from "node:fs/promises";

await mkdir("public/css", { recursive: true });
await mkdir("public/js", { recursive: true });
await cp("index.html", "public/index.html");
await cp("css/5tc.css", "public/css/5tc.css");
await cp("js/indicators.js", "public/js/indicators.js");
await cp("js/engine.js", "public/js/engine.js");
await cp("js/5tc.js", "public/js/5tc.js");
console.log("sync-public: static desk copied");
