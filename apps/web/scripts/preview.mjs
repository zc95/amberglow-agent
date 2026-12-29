// 开发机预览入口。只绑定指定的 Wi-Fi 地址，保留原有本机服务和访问控制。
import { createServer, request } from "node:http";
import { networkInterfaces } from "node:os";
import { BlockList } from "node:net";
import { randomBytes } from "node:crypto";
import { mkdirSync, writeFileSync } from "node:fs";

const network = process.argv[2];
const ip = process.argv[3];
const local = networkInterfaces()[network]?.find(
  (a) => a.family === "IPv4" && a.address === ip,
);
if (!local?.cidr || !/^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(ip)) {
  throw new Error("请指定本机的局域网接口和私有 IPv4 地址");
}
const port = 8765;
const origin = `http://${ip}:${port}`;
const peers = new BlockList();
peers.addSubnet(ip, Number(local.cidr.split("/")[1]));
// 入口凭据与会话 Cookie 分开生成，预览进程重启后旧链接失效。
const ticket = randomBytes(18).toString("base64url");
const cookie = "amberglow_preview=" + randomBytes(24).toString("hex");
const entry = "/preview/" + ticket;

const server = createServer((req, res) => {
  function reject(status, text) {
    res.writeHead(status, {
      "content-type": "text/plain; charset=utf-8",
      "cache-control": "no-store",
    });
    res.end(text);
  }
  if (
    !peers.check(req.socket.remoteAddress) ||
    req.headers.host !== `${ip}:${port}`
  ) {
    return reject(403, "仅支持当前局域网");
  }
  if (req.method === "GET" && req.url === entry) {
    res.writeHead(303, {
      location: "/",
      "cache-control": "no-store",
      "referrer-policy": "no-referrer",
      "set-cookie": cookie + "; HttpOnly; SameSite=Lax; Path=/",
    });
    return res.end();
  }
  if (
    !["GET", "HEAD", "POST", "DELETE"].includes(req.method) ||
    !/^\/(?!\/)/.test(req.url)
  ) {
    return reject(405, "不支持此请求");
  }
  const write = req.method === "POST" || req.method === "DELETE";
  if (write || req.url.startsWith("/api/plans")) {
    if (
      (write && req.headers.origin !== origin) ||
      !req.headers.cookie?.split(/;\s*/).includes(cookie)
    ) {
      return reject(403, "请从本次手机预览链接进入，启用拍摄助手。");
    }
  }
  // 固定上游，逐块传送预报和助手 SSE，浏览器的预览凭据不进入业务服务。
  const headers = {};
  for (const name of [
    "accept",
    "accept-encoding",
    "content-type",
    "content-length",
    "if-none-match",
    "if-modified-since",
    "sec-fetch-site",
  ]) {
    if (req.headers[name]) headers[name] = req.headers[name];
  }
  // 仅转发助手的匿名 Cookie。预览凭据和其他站点数据不进入业务服务。
  const session = req.headers.cookie?.split(/;\s*/).find((item) =>
    /^amberglow-plan=[A-Za-z0-9_-]{43}$/.test(item),
  );
  if (session) headers.cookie = session;
  const upstream = request(
    { hostname: "127.0.0.1", port, path: req.url, method: req.method, headers },
    (response) => {
      res.writeHead(response.statusCode, response.headers);
      response.on("error", () => res.destroy());
      response.pipe(res);
    },
  );
  res.on("close", () => upstream.destroy());
  upstream.on("error", () => {
    if (!res.headersSent && !res.destroyed)
      reject(502, "本机服务正在启动，请稍后刷新");
    else res.destroy();
  });
  req.pipe(upstream);
});
server.listen(port, ip, () => {
  mkdirSync(new URL("../../../.cache/", import.meta.url), { recursive: true });
  writeFileSync(
    new URL("../../../.cache/preview-url", import.meta.url),
    origin + entry + "\n",
    { mode: 0o600 },
  );
});
