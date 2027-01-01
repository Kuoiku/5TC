import { cp, mkdir, rm } from "node:fs/promises";
import { existsSync } from "node:fs";

const source = existsSync("webdist/index.html")
  ? "webdist"
  : existsSync("client/build/web/index.html")
    ? "client/build/web"
    : null;
if (!source) {
  throw new Error("Falta la mesa Flutter. Ejecuta flutter build web.");
}
await rm("public", { recursive: true, force: true });
await mkdir("public", { recursive: true });
await cp(source, "public", { recursive: true });
console.log("sync-public: Flutter web copied from " + source);
