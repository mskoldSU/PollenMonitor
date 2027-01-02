// Deploy this entire file to the existing silam-proxy Worker.
const models = {
  regional: "silam_regional_pollen_v6_1",
  europe: "silam_europe_pollen_v6_1"
};
export default {
  async fetch(request) {
    const p = new URL(request.url).searchParams;
    const region = p.get("region") || "regional";
    const cors = {
      "Access-Control-Allow-Origin": "https://mskoldsu.github.io",
      "Access-Control-Allow-Methods": "GET",
      "Access-Control-Expose-Headers": "X-SILAM-Region, X-SILAM-Run",
      "X-SILAM-Region": region
    };
    const error = (text,status) => new Response(text,{status,headers:cors});
    const vars = p.get("var") || "";
    const requested = vars.split(",");
    const weatherNames = ["temp_2m","relat_humid_2m","prec_rate","windspeed_10m"];
    const weather = requested.length === weatherNames.length &&
      new Set(requested).size === weatherNames.length && weatherNames.every(v => requested.includes(v));
    const names = /^(cnc|heatsum|poll_left)_POLLEN_(ALDER_m22|BIRCH_m22|HAZEL_m23)$/;
    const lat = Number(p.get("latitude")), lon = Number(p.get("longitude"));
    if(request.method!=="GET" || !Object.hasOwn(models,region) ||
       (weather ? p.has("vertCoord") : !requested.every(v=>names.test(v)) || requested.length>3) ||
       !p.has("latitude") || !p.has("longitude") ||
       !Number.isFinite(lat) || Math.abs(lat)>90 || !Number.isFinite(lon) || Math.abs(lon)>180 ||
       (p.has("vertCoord") && p.get("vertCoord")!=="12.5"))
      return error("Invalid query",400);
    const model = models[region];
    const upstream = new URL("https://thredds.silam.fmi.fi/thredds/ncss/grid/"+model+"/"+model+"_best.ncd");
    for(const key of ["var","latitude","longitude","vertCoord"])
      if(p.has(key)) upstream.searchParams.set(key,p.get(key));
    upstream.searchParams.set("time","all");
    upstream.searchParams.set("timeStride","1");
    upstream.searchParams.set("accept","csv");
    try {
      // Best Time Series may contain rows from several runs and does not provide
      // per-row provenance. Expose the newest catalog run separately.
      const catalog=await fetch(upstream.origin+"/thredds/catalog/"+model+"/files/catalog.xml");
      if(!catalog.ok)return error("Forecast catalog unavailable",502);
      const pattern=new RegExp("SILAM-POLLEN-"+region+"_v6_1_[0-9]{10}[.]nc4","g");
      const file=(await catalog.text()).match(pattern)?.sort().at(-1);
      if(!file)return error("Missing forecast run",502);
      cors["X-SILAM-Run"]=file.slice(-14,-4);
      let target=upstream;
      for(let hop=0;hop<=5;hop++){
        const r=await fetch(target,{redirect:"manual"});
        if([301,302,303,307,308].includes(r.status)){
          const location=r.headers.get("Location");
          if(!location)return error("SILAM redirect without Location",502);
          const next=new URL(location,target);
          if(next.origin!==upstream.origin)return error("SILAM redirected to a different origin: "+next.origin,502);
          await r.body?.cancel();
          target=next;
          continue;
        }
        return new Response(r.body,{status:r.status,headers:{...cors,"Content-Type":"text/plain"}});
      }
      return error("SILAM returned too many redirects",502);
    } catch(e) { return error("SILAM request failed ("+region+"): "+String(e.message||e),502); }
  }
};
