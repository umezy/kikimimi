// 作り物の Meet を手で開いて確かめるための配り役。
//   node extension/test/serve.mjs [ポート（初期値 8790）]
// 開く: http://127.0.0.1:8790/abc-defg-hij?shim=1&fast=1&scenario=auto
import { startStatic } from "./servers.mjs";

const port = Number(process.argv[2] || 8790);
const { port: p } = await startStatic({ port });
console.log(`作り物の Meet: http://127.0.0.1:${p}/abc-defg-hij?shim=1&fast=1&scenario=auto`);
