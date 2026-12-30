import test from "node:test";
import assert from "node:assert/strict";
import {throughPrivatePython} from "../deploy/cloudflare/gateway-integration/report_binding.ts";
const ts={asOf:"2026-12-30T12:00:00Z",failed:[],optionalFailed:[],rows:[{date:"2026-12-30",steps:0,batteryLatestAt:"2026-12-30T10:00:00.000Z",batteryLatest:35}]};
const sources={daily:{status:"ok",value:{data:[{calendarDate:"2026-12-30",privateMetadata:"not needed"}]}},sleep:{status:"empty",value:null},hrv:{status:"empty",value:null},bodyBattery:{status:"empty",value:null},activities:{status:"empty",value:[]}};
test("uses one binding call and accepts equivalent UTC timestamp",async()=>{
 let calls=0;
 const binding={fetch:async r=>{
  calls++;assert.equal(new URL(r.url).pathname,"/normalize");assert.equal(r.headers.has("Authorization"),false);
  const body=await r.json();assert.equal(body.sources.daily.value[0].calendarDate,"2026-12-30");assert.equal(JSON.stringify(body).includes("privateMetadata"),false);
  return Response.json({rows:[{...ts.rows[0],batteryLatestAt:"2026-12-30T10:00:00+00:00"}]});
 }};
 const result=await throughPrivatePython(binding,sources,ts);
 assert.equal(calls,1);assert.equal(result.processingBackend,"python");assert.equal(result.rows[0].steps,0);
});
test("fallback on no binding, HTTP error, mismatch, thrown error",async()=>{
 for(const b of [undefined,{fetch:async()=>new Response(null,{status:503})},{fetch:async()=>Response.json({rows:[{...ts.rows[0],steps:1}]})},{fetch:async()=>{throw Error("synthetic")}}]){
  const result=await throughPrivatePython(b,sources,ts);assert.equal(result.processingBackend,"typescript_fallback");assert.deepEqual(result.rows,ts.rows);
 }
});
