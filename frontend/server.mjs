// Runs the application. Used in place of `next start` and `next dev` for one
// reason: here the address a connection came from is known, and it is not
// known inside the application. It is written into a header of our own for the
// /api forwarder (src/app/api/[...path]/route.ts), after removing whatever the
// caller put there.
//
//   PORT, HOSTNAME                 where to listen (default 3000, localhost)
//   GTF_API_URL                    where the API is (default http://127.0.0.1:8000)
//   GTF_FRONTEND_FORWARDED_HOPS    proxies in front of this server (default 0)
//   GTF_ENVIRONMENT                development or production; in production at least one proxy must be in front

import { createServer } from "node:http";
import next from "next";
import { CALLER_HEADER, callerAddress, startFindings } from "./caller-address.mjs";

const dev = process.env.NODE_ENV !== "production";
const hostname = process.env.HOSTNAME || "localhost";
const port = Number.parseInt(process.env.PORT || "3000", 10);
const refused = startFindings(process.env);
if (refused.length > 0) {
  console.error("The web application will not start:");
  for (const finding of refused) console.error(`  - ${finding}`);
  process.exit(1);
}
const hops = Number.parseInt(process.env.GTF_FRONTEND_FORWARDED_HOPS || "0", 10);

const app = next({ dev, hostname, port });
const handle = app.getRequestHandler();
await app.prepare();

createServer((request, response) => {
  request.headers[CALLER_HEADER] = callerAddress(request.socket.remoteAddress, request.headers["x-forwarded-for"], hops);
  handle(request, response).catch((error) => {
    console.error("Request failed", error);
    if (!response.headersSent) response.statusCode = 500;
    response.end();
  });
}).listen(port, hostname, () => {
  console.log(`Graph Task Factory on http://${hostname}:${port} (${dev ? "development" : "production"})`);
});
