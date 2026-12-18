// Deploy this entire file to the existing silam-proxy Worker.
const models = {
  regional: "silam_regional_pollen_v6_1",
  europe: "silam_europe_pollen_v6_1_1"
};
export default {
  async fetch(request) {
    const p = new URL(request.url).searchParams;
    const region = p.get("region") || "regional";
    const cors = {
      "Access-Control-Allow-Origin": "https://mskoldsu.github.io",
      "Access-Control-Allow-Methods": "GET",
      "Access-Control-Expose-Headers": "X-SILAM-Region",
      "X-SILAM-Region": region
    };
    const error = (text,status) => new Response(text,{status,headers:cors});
    const vars = p.get("var") || "";
    const names = /^(cnc|heatsum|poll_left)_POLLEN_(ALDER_m22|BIRCH_m22|HAZEL_m23)$/;
    const lat = Number(p.get("latitude")), lon = Number(p.get("longitude"));
    if(request.method!=="GET" || !Object.hasOwn(models,region) ||
       !vars.split(",").every(v=>names.test(v)) || vars.split(",").length>3 ||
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
