/** Private Python aggregation. Never re-fetch Garmin or log payloads. */
type Row = Record<string, unknown>;
export type Binding = { fetch(input: Request): Promise<Response> };
type Sources = Record<string, {status: string; value: unknown}>;
export type Report = {asOf: string; failed: string[]; optionalFailed: string[]; rows: Row[]};
const fallback = (r:Report) => ({...r, processingBackend:"typescript_fallback" as const});

function equivalent(a:unknown,b:unknown,key=""):boolean {
  if(a===b) return true;
  if(key.endsWith("At") && typeof a==="string" && typeof b==="string")
    return Number.isFinite(Date.parse(a)) && Date.parse(a)===Date.parse(b);
  if(Array.isArray(a)&&Array.isArray(b))
    return a.length===b.length && a.every((v,i)=>equivalent(v,b[i]));
  if(a && b && typeof a==="object" && typeof b==="object" && !Array.isArray(a) && !Array.isArray(b)) {
    const x=a as Row, y=b as Row, keys=Object.keys(x);
    return keys.length===Object.keys(y).length && keys.every(k=>Object.hasOwn(y,k)&&equivalent(x[k],y[k],k));
  }
  return false;
}

/** Keep only fields consumed by the private normalization service. */
function pick(v:unknown,keys:string[]) {
  if(!v || typeof v!=="object" || Array.isArray(v)) return {};
  const obj=v as Row;
  return Object.fromEntries(keys.filter(k=>Object.hasOwn(obj,k)).map(k=>[k,obj[k]]));
}
function rows(value:unknown):Row[] {
  const arr=Array.isArray(value)?value:value&&typeof value==="object"&&Array.isArray((value as Row).data)?(value as Row).data as unknown[]:[];
  return arr.filter(v=>v!==null&&typeof v==="object"&&!Array.isArray(v)) as Row[];
}
export function minimalSources(sources:Sources):Sources {
  const transform=(name:string,fn:(v:unknown)=>unknown) => {
    const source=sources[name];
    return {status:source.status,value:source.value===null?null:fn(source.value)};
  };
  return {
    daily:transform("daily",v=>rows(v).map(d=>({
      ...pick(d,["calendarDate"]),
      movement:{steps:pick((d.movement as Row|null)?.steps,["value"])},
      heartRate:pick(d.heartRate,["restingValue"]),stress:pick(d.stress,["avgLevel"]),
      calories:pick(d.calories,["burnedTotal","burnedActive"]),
      bodyBattery:pick(d.bodyBattery,["atWakeValue","minValue","maxValue","chargedValue","drainedValue","endOfDayValue"]),
    }))),
    sleep:transform("sleep",v=>rows(v).map(s=>({
      ...pick(s,["calendarDate","sleepTimeSeconds","lightSleepSeconds","deepSleepSeconds","remSleepSeconds","awakeSleepSeconds","sleepStartTimestampGMT","sleepEndTimestampGMT","sleepScore"]),
      sleepScores:{overall:pick((s.sleepScores as Row|null)?.overall,["value"])},
    }))),
    hrv:transform("hrv",v=>rows(v).map(h=>pick(h,["calendarDate","lastNightAvg"]))),
    bodyBattery:transform("bodyBattery",v=>rows(v).flatMap(b=>{
      const descriptors=b.bodyBatteryValueDescriptorDTOList??b.bodyBatteryValueDescriptorsDTOList;
      const values=b.bodyBatteryValuesArray;
      if(!Array.isArray(descriptors)||!Array.isArray(values)) return [];
      const find=(name:string)=>descriptors.find(d=>typeof d?.bodyBatteryValueDescriptorKey==="string"&&d.bodyBatteryValueDescriptorKey.replace(/_/g,"").toLowerCase()===name)?.bodyBatteryValueDescriptorIndex;
      const stamp=find("timestamp"),level=find("bodybatterylevel");
      if(!Number.isInteger(stamp)||!Number.isInteger(level)||stamp<0||level<0||stamp===level) return [];
      return [{bodyBatteryValueDescriptorDTOList:[
        {bodyBatteryValueDescriptorIndex:0,bodyBatteryValueDescriptorKey:"timestamp"},
        {bodyBatteryValueDescriptorIndex:1,bodyBatteryValueDescriptorKey:"bodyBatteryLevel"}],
        bodyBatteryValuesArray:values.filter(a=>Array.isArray(a)&&a.length>Math.max(stamp,level)).map(a=>[a[stamp],a[level]])}];
    })),
    activities:transform("activities",v=>rows(v).map(a=>({
      ...pick(a,["startTimeGMT","startTimeLocal","duration","calories"]),
      activityType:pick(a.activityType,["typeKey"])
    }))),
  };
}

export async function throughPrivatePython(binding:Binding|undefined,sources:Sources,ts:Report) {
  if (!binding) return fallback(ts);
  try {
    const body=JSON.stringify({days:ts.rows.length,asOf:ts.asOf,sources:minimalSources(sources)});
    if (new TextEncoder().encode(body).length>2_000_000) return fallback(ts);
    const response=await binding.fetch(new Request("https://garmin-python.internal/normalize", {
      method:"POST",headers:{"Content-Type":"application/json"},body,
      signal:AbortSignal.timeout(10_000),
    }));
    if(!response.ok) return fallback(ts);
    const py=await response.json() as {rows?: unknown};
    // Stage 1 shadow check: use Python only when it matches the known TS behavior.
    // Respect provider failures and ordering from original transport.
    if(!Array.isArray(py.rows)||!equivalent(ts.rows,py.rows)) return fallback(ts);
    return {...ts,rows:py.rows as Row[],processingBackend:"python" as const};
  } catch { return fallback(ts); }
}
