import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
let Panel;
const sandbox={HTMLElement:class{attachShadow(){this.shadowRoot={addEventListener(){}}}},customElements:{get(){return null},define(n,c){Panel=c}}};
vm.runInNewContext(fs.readFileSync(new URL("../custom_components/predictive_retic/www/panel.js",import.meta.url),"utf8"),sandbox);
const panel=new Panel();
panel.data={
  config:{enabled:false,areas:[{id:"front",name:"Front lawn"}],rain_limit:4},
  plan:{next:1797623400,following:1797882600,areas:{front:{}},zones:[
    {name:"Backyard",area:"backyard",estimated_minutes:25,eligible_minutes:0,estimate_reason:"Maximum runtime reached",eligibility:"Rain forecast unavailable",minimum_minutes:10,maximum_minutes:25},
    {name:"Front top",area:"front",estimated_minutes:19,eligible_minutes:19,estimate_reason:"Estimated moisture deficit",eligibility:"Eligible at next window",minimum_minutes:10,maximum_minutes:25},
    {name:"Front bottom",area:"front",estimated_minutes:null,eligible_minutes:0,estimate_reason:"Moisture unavailable",eligibility:"Moisture unavailable",minimum_minutes:10,maximum_minutes:25}
  ]},
  live:{weather:{},areas:{}},
  weather_sources:[],sample_count:5,status:"Monitoring"
};
panel.data.config.areas[0].sensors=[];
const runtime=panel.runtimeOverview();
assert(runtime.includes("Backyard"));
assert(runtime.includes('25 <span>min'));
assert(runtime.includes("Rain forecast unavailable"));
assert(runtime.includes("Sequential preview total: 19 min"));
assert(runtime.includes("Moisture unavailable"));
const overview=panel.overview();
assert(overview.indexOf("Predicted watering runtimes")<overview.indexOf("Moisture history"));
panel.data.plan.zones=[];
assert(panel.runtimeOverview().includes("No irrigation zones saved yet"));
console.log("Runtime cards, ordering, blocked and missing values passed");
