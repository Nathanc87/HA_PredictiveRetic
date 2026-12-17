import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
let Panel;
const sandbox={
  HTMLElement:class{attachShadow(){this.shadowRoot={addEventListener(){},querySelector(){return null},querySelectorAll(){return []}}}},
  customElements:{get(){return null},define(n,c){Panel=c}}
};
vm.runInNewContext(fs.readFileSync(new URL("../custom_components/predictive_retic/www/panel.js",import.meta.url),"utf8"),sandbox);
const p=new Panel();
p.tab="settings";
p.render=()=>{};
p._hass={states:{}}; // Frontend may not have populated its weather states yet.
p.data={config:{weather_sources:[],weather_mode:"average",weather:"",areas:[],zones:[],enabled:false},weather_entities:[{entity:"weather.a",name:"Provider A",state:"sunny"},{entity:"weather.b",name:"Provider B",state:"cloudy"}]};
p.draft={...p.data.config,weather_sources:["",""],zones:[{name:"Unsaved draft zone"}]};
assert(p.weatherSettings().includes("weather.a"));
assert(p.weatherSettings().includes("Save weather sources"));
// Simulate a browser that didn't emit change events; direct DOM collection must still save.
p.shadowRoot.querySelectorAll=()=>[
  {dataset:{path:"weather_sources.0"},value:"weather.a"},
  {dataset:{path:"weather_sources.1"},value:"weather.b"},
  {dataset:{path:"weather_mode"},value:"priority"}
];
p.call=async(type,payload)=>{
  assert.equal(type,"configure_weather");
  assert.deepEqual(JSON.parse(JSON.stringify(payload)),{sources:["weather.a","weather.b"],mode:"priority"});
  assert(p.busy);
  return {...p.data,config:{...p.data.config,weather_sources:["weather.a","weather.b"],weather_mode:"priority",weather:"weather.a"}};
};
await p.saveWeather();
assert.equal(p.weatherNotice,"Saved 2 weather sources.");
assert.deepEqual(JSON.parse(JSON.stringify(p.draft.weather_sources)),["weather.a","weather.b"]);
assert.equal(p.draft.zones[0].name,"Unsaved draft zone");
assert.equal(p.data.config.zones.length,0);
assert.equal(p.busy,false);
assert(p.weatherSettings().includes("2 saved sources"));
p.call=async()=>{throw new Error("Unknown entities: weather.a")};
await p.saveWeather();
assert(p.weatherNotice.includes("Unknown entities: weather.a"));
console.log("Weather selection, save, unrelated draft preservation and error feedback tests passed");
