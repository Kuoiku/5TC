import { handleApi } from "../../../lib/desk.mjs";

export const dynamic = "force-dynamic";
export const runtime = "nodejs";

export async function GET(request) {
  return handleApi(request);
}

export async function POST(request) {
  return handleApi(request);
}
