'use strict';

// Request each live model independently so one upstream failure never erases
// the other model's available point series.
async function independentSeries(region, load) {
 const names=region==='regional'?['regional','europe']:['europe'];
 const results=await Promise.allSettled(names.map(name=>load(name)));
 return Object.fromEntries(names.map((name,index)=>[name,results[index]]));
}
