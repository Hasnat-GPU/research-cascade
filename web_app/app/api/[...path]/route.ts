import { proxy } from "../../../lib/auth";
async function handler(
  request: Request,
  context: { params: Promise<{ path: string[] }> },
) {
  return proxy(request, (await context.params).path, {
    supabase: process.env.NEXT_PUBLIC_SUPABASE_URL,
    publicKey: process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY,
    controller: process.env.CONTROLLER_URL,
    hostToken: process.env.CONTROLLER_SERVICE_TOKEN,
  });
}
export { handler as GET, handler as POST };
