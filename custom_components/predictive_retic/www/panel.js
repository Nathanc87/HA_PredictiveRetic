const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const num = (v, digits=1) => v == null || !Number.isFinite(Number(v)) ? "—" : Number(v).toFixed(digits).replace(/\.0+$/,"");
const date = v => v ? new Date(v*1000).toLocaleString([], {weekday:"short", day:"numeric", month:"short", hour:"2-digit", minute:"2-digit"}) : "—";
const id = () => "a"+Math.random().toString(36).slice(2,10);
const colors = ["#16a085", "#3688e5", "#aa78d8", "#e49c39", "#e06473", "#8aa849"];
const conditions = {
  sunny:["weather-sunny","Sunny","#e8a62a"],"clear-night":["weather-night","Clear","#819dd0"],
  partlycloudy:["weather-partly-cloudy","Partly cloudy","#dfad50"],cloudy:["weather-cloudy","Cloudy","#88a0b5"],
  fog:["weather-fog","Fog","#8b9ca8"],hail:["weather-hail","Hail","#6aa9d3"],lightning:["weather-lightning","Thunder","#b69ad9"],
  "lightning-rainy":["weather-lightning-rainy","Thunder & rain","#7d9ed8"],pouring:["weather-pouring","Heavy rain","#468de0"],
  rainy:["weather-rainy","Rain","#468de0"],snowy:["weather-snowy","Snow","#91bbd0"],
  "snowy-rainy":["weather-snowy-rainy","Sleet","#91bbd0"],windy:["weather-windy","Windy","#7da8b3"],
  "windy-variant":["weather-windy-variant","Windy","#7da8b3"],exceptional:["alert-circle-outline","Exceptional","#dc9268"]
};
const weatherInfo = c => conditions[c] || ["weather-cloudy-alert","Unknown","#95a3ab"];
const weatherIcon = c => {const [icon,label,color]=weatherInfo(c);return '<ha-icon class="weather-icon" icon="mdi:'+icon+'" style="color:'+color+'" aria-label="'+esc(label)+'"></ha-icon>';};
const clone = x => JSON.parse(JSON.stringify(x));
class PredictiveReticPanel extends HTMLElement {
  constructor() {
    super(); this.attachShadow({mode:"open"}); this.tab="overview"; this.busy=false; this.notice=""; this.importText=""; this.importFileName=""; this.importFront=""; this.importBack=""; this.importResult=null; this.weatherNotice=""; this.manualWeather=new Set();
    this.shadowRoot.addEventListener("click", e => this.click(e));
    this.shadowRoot.addEventListener("change", e => this.change(e));
    this.shadowRoot.addEventListener("input", e => this.change(e));
  }
  set hass(hass) {
    this._hass=hass;
    if (!this.loaded && !this.busy) this.load();
    else if(this.loaded&&!this.busy&&this.data?.mode_entities){
      const changed=Object.entries(this.data.mode_entities).some(([key,id])=>{
        const state=hass.states?.[id]?.state;
        return (state==="on"||state==="off")&&(state==="on")!==this.data.config[key];
      });
      if(changed){this.collectSettings();this.load();}
    }
  }
  set narrow(v) { this._narrow=v; }
  connectedCallback() {
    this.render();
    this.timer=setInterval(()=>{if(this.tab==="overview" && !this.busy) this.load();},30000);
    this.resize=new ResizeObserver(()=>this.draw()); this.resize.observe(this);
  }
  disconnectedCallback() { clearInterval(this.timer); this.resize?.disconnect(); }
  async call(type, data={}) { return this._hass.callWS({type:"predictive_retic/"+type,...data}); }
  async load(type="get") {
    if (!this._hass || this.busy) return;
    this.busy=true;
    try { this.data=await this.call(type); this.loaded=true; if(this.draft){this.draft.enabled=this.data.config.enabled;this.draft.predictive=this.data.config.predictive;this.draft.evening_enabled=this.data.config.evening_enabled;} }
    catch(e) { this.notice=e.message || String(e); }
    finally { this.busy=false; this.render(); }
  }
  options(domains, val, optional=true, multi=false) {
    let entries=Object.entries(this._hass?.states||{}).filter(([key])=>domains.includes(key.split(".")[0])&&!Object.values(this.data?.mode_entities||{}).includes(key));
    // Show moisture sensors first, but allow any numeric sensor.
    entries.sort((a,b)=> (a[1].attributes?.device_class==="moisture"?0:1)-(b[1].attributes?.device_class==="moisture"?0:1) || (a[1].attributes?.friendly_name||a[0]).localeCompare(b[1].attributes?.friendly_name||b[0]));
    const selected=multi?val||[]:[val];
    for(const key of selected) if(key && !entries.some(e=>e[0]===key)) entries.unshift([key,{attributes:{friendly_name:"Unavailable mapping"}}]);
    return (!multi?'<option value="">'+(optional?'Not assigned':'Select entity')+'</option>':"")+entries.map(([key,s])=>'<option value="'+esc(key)+'" '+(selected.includes(key)?"selected":"")+'>'+esc((s.attributes?.friendly_name||key)+" · "+key)+'</option>').join("");
  }
  field(label,path,type="text",extra="") {
    const v=this.value(path);
    return '<label>'+esc(label)+'<input data-path="'+esc(path)+'" type="'+type+'" value="'+esc(v)+'" '+extra+'></label>';
  }
  select(label,path,domains,optional=true,multi=false) {
    const rainfall=path==="rain_forecast"||path==="rain_actual";
    if(rainfall){
      const current=this.value(path)||"";
      const entries=Object.entries(this._hass?.states||{}).filter(([id,state])=>
        id.startsWith("sensor.") && (state.attributes?.unit_of_measurement||"").toLowerCase()==="mm");
      entries.sort((a,b)=>(a[1].attributes?.friendly_name||a[0]).localeCompare(b[1].attributes?.friendly_name||b[0]));
      if(current&&!entries.some(([id])=>id===current))entries.unshift([current,{attributes:{friendly_name:"Invalid selection (not a rainfall sensor)"}}]);
      return '<label>'+esc(label)+'<select data-path="'+esc(path)+'"><option value="" '+(!current?'selected':'')+'>Not assigned — use weather forecasts</option>'+
        entries.map(([id,state])=>'<option value="'+esc(id)+'" '+(id===current?'selected':'')+'>'+esc((state.attributes?.friendly_name||id)+' · '+id)+'</option>').join('')+
        '</select><button type="button" data-action="clear-optional" data-field="'+esc(path)+'" style="margin-top:6px">Clear selection</button></label>';
    }
    return '<label>'+esc(label)+'<select data-path="'+esc(path)+'" '+(multi?'multiple size="5"':'')+'>'+this.options(domains,this.value(path),optional,multi)+'</select></label>';
  }
  value(path) { return path.split(".").reduce((o,k)=>o?.[k],this.draft); }
  clearOptional(path) {
    if(!this.draft||!["rain_forecast","rain_actual","interlock","master"].includes(path))return;
    this.collectSettings();
    this.draft[path]="";
    this.render();
  }
  change(e) {
    const el=e.target,p=el.dataset?.path;
    if(el.id==="import-text"){this.importText=el.value;this.importFileName="";return;}
    if(el.id==="front"){this.importFront=el.value;return;}
    if(el.id==="back"){this.importBack=el.value;return;}
    if(el.id==="csv" && e.type==="change" && el.files?.[0]){this.readImportFile(el.files[0]);return;}
    if (p&&this.draft) {
      let v=el.multiple?Array.from(el.selectedOptions,o=>o.value):el.type==="checkbox"?el.checked:el.type==="number"?Number(el.value):el.value;
      let parts=p.split("."),key=parts.pop(),o=parts.reduce((a,k)=>a[k],this.draft);o[key]=v;
      if(p==="weather_mode"||p.startsWith("weather_sources.")){
        const label=this.shadowRoot.querySelector("#weather-save-state");
        if(label)label.textContent="Unsaved changes";
      }
    }
    if(el.dataset?.day!==undefined&&this.draft) {
      let day=Number(el.dataset.day);this.draft.days=this.draft.days.filter(d=>d!==day);
      if(el.checked)this.draft.days.push(day);
    }
  }
  collectSettings() {
    if(this.tab!=="settings"||!this.draft)return;
    for(const el of this.shadowRoot.querySelectorAll("[data-path], [data-day]")){
      this.change({target:el,type:"change"});
    }
    // Blank rows are placeholders, not actual providers.
    this.draft.weather_sources=this.draft.weather_sources.map(v=>String(v||"").trim());
  }
  async saveWeather() {
    this.collectSettings();
    const sources=this.draft.weather_sources.filter(Boolean),mode=this.draft.weather_mode;
    if(sources.some(s=>!/^weather\.[a-z0-9_]+$/.test(s))){this.weatherNotice="Use a valid weather entity ID (weather.example).";this.render();return;}
    if(new Set(sources).size!==sources.length){this.weatherNotice="Each weather entity can only be selected once.";this.render();return;}
    this.busy=true;this.weatherNotice="Saving weather sources and loading their forecasts…";this.render();
    try{
      const result=await this.call("configure_weather",{sources,mode});
      this.data=result;
      // Preserve unrelated form edits when saving only weather.
      this.draft.weather_sources=clone(result.config.weather_sources);
      this.draft.weather_mode=result.config.weather_mode;
      this.draft.weather=result.config.weather;
      this.manualWeather.clear();
      this.weatherNotice="Saved "+sources.length+" weather source"+(sources.length===1?"":"s")+".";
    }catch(e){this.weatherNotice="Weather settings could not be saved: "+(e.message||e.error?.message||String(e));}
    finally{this.busy=false;this.render();}
  }
  async click(e) {
    const clear=e.target.closest('[data-action="clear-optional"]');
    if(clear){this.clearOptional(clear.dataset.field);return;}
    const b=e.target.closest("button");if(!b||this.busy)return;
    const action=b.dataset.action, i=Number(b.dataset.index);
    if(!action)return;
    this.notice="";
    if(action==="tab") { this.tab=b.dataset.tab; if(this.tab==="settings"){this.draft=clone(this.data.config);this.weatherNotice="";this.settingsNotice="";this.manualWeather.clear();}this.render();return; }
    if(action==="refresh") {this.collectSettings();await this.load("refresh");return;}
    if(action==="retry"){await this.load();return;}
    if(action==="preset") {
      const c=this.draft;
      if(c.areas.length||c.zones.length)if(!confirm("Replace the current area and valve layout?"))return;
      c.days=[2,5];c.time="06:30";c.rain_limit=4;c.default_minutes=15;
      c.areas=[
        {id:"front",name:"Front lawn",sensors:[],minimum:65,evening_threshold:60,fallback_rate:4},
        {id:"backyard",name:"Backyard",sensors:[],minimum:50,evening_threshold:45,fallback_rate:6}
      ];
      c.zones=[["backyard","Backyard","2","backyard"],["front_top","Front top","3","front"],["front_bottom","Front bottom","4","front"]].map(([id,name,n,area])=>({id,name,valve:"",area,minimum_minutes:10,maximum_minutes:25,gain:1,fixed_minutes:0}));
      c.master="";this.notice="Three-zone layout loaded. Assign the local entities and verify the moisture targets and master relay before saving.";this.render();return;
    }
    if(action==="toggle-mode"){
      const key=b.dataset.key, enabled=!this.data.config[key];
      if(key==="enabled"&&enabled&&!confirm("Enable scheduled retic control? Confirm any other scheduled automation is disabled, the valve mapping is correct, and independent hardware auto-off is in place."))return;
      this.collectSettings();
      this.busy=true;this.notice=key==="enabled"&&!enabled?"Disabling control and stopping owned valves…":"Updating retic mode…";this.render();
      try{
        this.data=await this.call("mode",{key,enabled});
        if(this.draft){this.draft.enabled=this.data.config.enabled;this.draft.predictive=this.data.config.predictive;this.draft.evening_enabled=this.data.config.evening_enabled;}
        this.notice=key==="enabled"?(enabled?"Retic control enabled.":"Retic control disabled."):(key==="predictive"?(enabled?"Predictive mode enabled.":"Fixed schedule mode enabled."):(enabled?"Evening top-up enabled.":"Evening top-up disabled."));
      }catch(e){this.notice=e.message||e.error?.message||String(e);}
      finally{this.busy=false;this.render();}
      return;
    }
    if(action==="save-weather"){await this.saveWeather();return;}
    if(action==="manual-weather"){this.collectSettings();if(this.manualWeather.has(i))this.manualWeather.delete(i);else this.manualWeather.add(i);this.render();return;}
    if(action==="add-weather"){this.collectSettings();if(this.draft.weather_sources.length<5)this.draft.weather_sources.push("");this.render();return;}
    if(action==="remove-weather"){this.collectSettings();this.draft.weather_sources.splice(i,1);this.manualWeather.clear();this.render();return;}
    if(action==="weather-up"||action==="weather-down"){this.collectSettings();this.manualWeather.clear();const j=i+(action==="weather-up"?-1:1),a=this.draft.weather_sources;if(j>=0&&j<a.length)[a[i],a[j]]=[a[j],a[i]];this.render();return;}
    if(action==="add-area"){this.draft.areas.push({id:id(),name:"New area",sensors:[],minimum:60,evening_threshold:60,fallback_rate:5});this.render();return;}
    if(action==="add-zone"){this.draft.zones.push({id:id(),name:"New zone",valve:"",area:this.draft.areas[0]?.id||"",minimum_minutes:10,maximum_minutes:25,gain:1,fixed_minutes:0});this.render();return;}
    if(action==="remove-area"){const a=this.draft.areas[i];if(this.draft.zones.some(z=>z.area===a.id)){this.notice="Remove or reassign its valves before removing the moisture area.";this.render();return;}this.draft.areas.splice(i,1);this.render();return;}
    if(action==="remove-zone"){this.draft.zones.splice(i,1);this.render();return;}
    if(action==="move-up"||action==="move-down"){const j=i+(action==="move-up"?-1:1);if(j>=0&&j<this.draft.zones.length)[this.draft.zones[i],this.draft.zones[j]]=[this.draft.zones[j],this.draft.zones[i]];this.render();return;}
    if(action==="save") {
      this.collectSettings();
      this.busy=true;this.notice="Saving settings…";this.settingsNotice=this.notice;this.render();
      try{this.data=await this.call("configure",{config:this.draft});this.draft=clone(this.data.config);this.settingsNotice=this.notice="Settings saved.";this.weatherNotice="";}
      catch(e){this.settingsNotice=this.notice="Settings not saved: "+(e.message||e.error?.message||String(e));}
      finally{this.busy=false;this.render();}
      return;
    }
    if(action==="stop"){await this.perform(async()=>{this.data=await this.call("stop");this.notice=this.data.active?"Shutdown not confirmed. Check the valves locally now.":"Integration-owned valves stopped.";});return;}
    if(action==="clear-import"){this.importText="";this.importFileName="";this.importResult=null;this.render();return;}
    if(action==="import"){
      const front=this.shadowRoot.querySelector("#front")?.value,back=this.shadowRoot.querySelector("#back")?.value;
      this.importFront=front;this.importBack=back;
      // Paste or choose a file. Capture textarea contents directly as well
      // as via input events (some mobile WebViews swallow clipboard events).
      this.importText=this.shadowRoot.querySelector("#import-text")?.value??this.importText;
      if(!front||!back||front===back){this.notice="Select two different moisture areas.";this.render();return;}
      if(!this.importText.trim()){this.notice="Select a CSV file or paste your history into the text box.";this.render();return;}
      if(new Blob([this.importText]).size>4000000){this.notice="CSV exceeds 4 MB. Split the log into smaller files.";this.render();return;}
      this.busy=true;this.importResult=null;this.notice="Importing history and rebuilding the learning model…";this.render();
      try {
        const r=await this.call("import",{csv:this.importText,front,back});
        this.data=r.snapshot;this.importResult=r;
        this.notice=r.added+" hourly rows added · "+(r.duplicates||0)+" duplicates · "+r.rejected+" invalid rows · "+(r.outside||0)+" outside retention.";
      } catch(e){this.notice="Import failed: "+(e.message||e.error?.message||String(e));}
      finally{this.busy=false;this.render();}
      return;
    }
    if(action==="export"){const days=Number(this.shadowRoot.querySelector("#export-days").value);await this.perform(async()=>{const result=await this.call("export",{days});const url=URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:"application/json"}));let a=document.createElement("a");a.href=url;a.download="predictive_retic_"+days+"d.json";a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);this.notice="Export ready.";});}
  }
  async readImportFile(file) {
    if(this.busy)return;
    if(file.size>4000000){this.notice="CSV exceeds 4 MB. Split the log into smaller files.";this.render();return;}
    this.busy=true;this.notice="Reading "+file.name+"…";this.render();
    try{
      const content=typeof file.text==="function"?await file.text():await new Promise((resolve,reject)=>{
        const reader=new FileReader();reader.onload=()=>resolve(String(reader.result));reader.onerror=()=>reject(reader.error||new Error("Unable to read file"));reader.readAsText(file);
      });
      this.importText=content;this.importFileName=file.name;this.importResult=null;
      this.notice="Loaded "+file.name+". Select the moisture areas, then import.";
    }catch(e){this.notice="Unable to read the file: "+(e.message||String(e))+". You can paste the CSV instead.";}
    finally{this.busy=false;this.render();}
  }
  async perform(fn) {
    this.busy=true;
    try {await fn();}
    catch(e){this.notice=e.message||String(e);}
    finally {this.busy=false;this.render();}
  }
  render() {
    const d=this.data;
    this.shadowRoot.innerHTML=`<style>
    :host{display:block;min-height:100vh;background:var(--primary-background-color,#f5f7f8);color:var(--primary-text-color,#142b32);font-family:var(--paper-font-body1_-_font-family,Roboto,Arial,sans-serif);font-size:14px}
    *{box-sizing:border-box} .container{max-width:1280px;margin:auto;padding:26px 26px 60px} .top{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;margin-bottom:22px}
    h1,h2,h3,p{margin:0} h1{font-size:29px;font-weight:650;letter-spacing:-.7px} h2{font-size:18px;font-weight:600;margin-bottom:14px} h3{font-size:16px;margin-bottom:10px}
    .subtitle,.muted,.small{color:var(--secondary-text-color,#62767c)} .subtitle{margin-top:6px} .small{font-size:12px;line-height:1.55}.toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
    .tabs{display:flex;border-bottom:1px solid var(--divider-color,#dce4e5);gap:25px;margin-bottom:20px}.tabs button{border:0;border-bottom:3px solid transparent;background:none;border-radius:0;padding:10px 0;font-weight:550;color:var(--secondary-text-color,#687a80)}.tabs button.active{color:var(--primary-color,#008577);border-color:var(--primary-color,#008577)}
    button{cursor:pointer;color:var(--primary-text-color,#18333b);border:1px solid var(--divider-color,#cddbdd);background:var(--card-background-color,#fff);font:inherit;border-radius:8px;padding:9px 13px}button:hover{filter:brightness(.96)}button.primary{background:var(--primary-color,#008577);color:var(--text-primary-color,#fff);border-color:transparent}button.danger{border-color:#c75d62;color:#c75d62}button:disabled{opacity:.45;cursor:not-allowed}
    .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:14px}.card,.section{background:var(--ha-card-background,var(--card-background-color,#fff));border:1px solid var(--divider-color,#dce4e5);border-radius:13px;padding:19px;margin-bottom:15px}.grid .card{margin-bottom:0}
    .summary{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:17px}.summary .card{margin:0;padding:15px}.stat{font-size:25px;letter-spacing:-.7px;font-weight:600;margin:7px 0 3px}.big{font-size:40px;font-weight:600;letter-spacing:-1.5px;margin:9px 0}.row{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}.dot{width:9px;height:9px;border-radius:50%;display:inline-block;margin-right:7px}.badge{font-size:12px;border-radius:20px;background:var(--secondary-background-color,#eaf2f1);padding:6px 10px}
    .notice{border:1px solid var(--divider-color,#dce4e5);border-left:4px solid #d79b35;background:var(--card-background-color,#fff);padding:13px 16px;margin:0 0 16px;border-radius:7px;line-height:1.5}.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12px;margin:7px 0 12px}.line{display:inline-block;width:18px;height:0;border-top:2px dashed currentColor;vertical-align:middle;margin-right:5px}
    canvas{display:block;width:100%;height:305px}.pair{display:grid;grid-template-columns:1fr 1fr;gap:12px;padding-top:13px;margin-top:12px;border-top:1px solid var(--divider-color,#dce4e5)}.pair strong{display:block;font-size:21px;margin:4px 0}.spaced{margin-bottom:17px}.probe{font-size:12px;overflow-wrap:anywhere;margin-top:6px}
    table{border-collapse:collapse;width:100%;min-width:490px}th,td{text-align:left;padding:12px 9px;border-bottom:1px solid var(--divider-color,#dce4e5)}td:last-child,th:last-child{text-align:right}th{font-size:12px;color:var(--secondary-text-color,#687a80);font-weight:500}.tablewrap{overflow:auto}tr:last-child td{border:0}.runtime{font-size:20px;font-weight:600}
    .fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(225px,1fr));gap:15px}.fields label,label{display:flex;flex-direction:column;gap:7px;color:var(--secondary-text-color,#62767c);font-size:13px}input,select,textarea{width:100%;min-width:0;border:1px solid var(--divider-color,#ccdada);background:var(--secondary-background-color,#f6f8f8);color:var(--primary-text-color,#142b32);border-radius:7px;min-height:39px;padding:9px;font:inherit}select[multiple]{height:120px}input[type=checkbox]{width:18px;min-height:18px;accent-color:var(--primary-color,#008577)}.check{flex-direction:row;align-items:center;gap:7px;color:var(--primary-text-color,#142b32)}.days{display:flex;gap:13px;flex-wrap:wrap;margin:15px 0}.settings-card{border:1px solid var(--divider-color,#dce4e5);padding:15px;border-radius:9px;margin:12px 0}.empty{text-align:center;padding:48px 12px;color:var(--secondary-text-color,#62767c)}.help{line-height:1.6;margin:8px 0 14px}.error{color:#c75d62}.subtle{font-size:12px}
    .forecast-grid{display:grid;grid-template-columns:repeat(7,minmax(95px,1fr));gap:8px;overflow-x:auto;padding-bottom:6px}.forecast-day{border-radius:9px;padding:12px 6px;text-align:center;background:var(--secondary-background-color,#f2f6f7);display:flex;flex-direction:column;align-items:center;gap:7px;min-height:160px}.forecast-day .weather-icon{--mdc-icon-size:39px;margin:6px 0}.forecast-condition{min-height:31px;font-size:12px;line-height:1.25}.forecast-temp{font-size:18px;font-weight:600}.forecast-low{font-size:14px;font-weight:400;color:var(--secondary-text-color,#687a80)}.forecast-rain{font-size:12px;color:var(--secondary-text-color,#687a80)}.source-list{display:flex;gap:7px 16px;flex-wrap:wrap;margin-top:10px}.source-item{overflow-wrap:anywhere;font-size:12px}.weather-current{display:flex;align-items:center;gap:6px}.weather-current .weather-icon{--mdc-icon-size:26px;flex-shrink:0}.provider-row{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:end;gap:12px;margin:10px 0}.provider-row button{padding:9px}
    .mode-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px;margin-bottom:15px}.mode-card{display:flex;justify-content:space-between;gap:12px;align-items:center;min-width:0;background:var(--ha-card-background,var(--card-background-color,#fff));border:1px solid var(--divider-color,#dce4e5);border-radius:12px;padding:15px 18px}.mode-card h3{margin:0 0 6px}.mode-toggle{display:flex;align-items:center;gap:8px;border:0;padding:6px;background:transparent;white-space:nowrap;font-weight:600}.mode-track{display:inline-flex;align-items:center;width:42px;height:24px;border-radius:14px;background:#95a3a8;padding:3px}.mode-track:before{content:"";width:18px;height:18px;background:#fff;border-radius:50%;transition:transform .15s}.mode-toggle[aria-checked=true] .mode-track{background:var(--primary-color,#008577)}.mode-toggle[aria-checked=true] .mode-track:before{transform:translateX(18px)}.runtime-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px}.runtime-card{border:1px solid var(--divider-color,#dce4e5);border-radius:10px;padding:16px;background:var(--secondary-background-color,#f2f6f7)}.runtime-value{font-size:38px;font-weight:650;letter-spacing:-1.3px;line-height:1.18;margin:10px 0 5px}.runtime-value span{font-size:16px;font-weight:500;letter-spacing:0;color:var(--secondary-text-color,#62767c)}.runtime-detail{display:flex;justify-content:space-between;gap:8px;align-items:center;border-top:1px solid var(--divider-color,#dce4e5);margin-top:12px;padding-top:10px;font-size:13px}.runtime-detail strong{font-size:15px}.runtime-status{font-size:12px;line-height:1.4;margin-top:8px;color:var(--secondary-text-color,#62767c)}.runtime-status.blocked{color:#d28a44}.runtime-status.ready{color:#16a085}.runtime-total{font-size:13px;color:var(--secondary-text-color,#62767c)}
    #import-text{min-height:124px;resize:vertical;font-family:monospace;font-size:12px;line-height:1.4}input[type=file]{cursor:pointer}.import-source{margin:12px 0}.import-status{margin-top:10px;line-height:1.5}
    @media(max-width:720px){.container{padding:15px 10px 35px}.summary{grid-template-columns:1fr 1fr}.summary .stat{font-size:21px}.card,.section{padding:14px}h1{font-size:23px}.grid{grid-template-columns:1fr}.tabs{gap:20px}canvas{height:255px}.top{margin-bottom:12px}}
    </style><div class="container"><div class="top"><div><h1>Predictive Retic</h1><p class="subtitle">Irrigation planning &amp; soil moisture</p></div>${d?'<div class="toolbar"><span class="badge"><span class="dot" style="background:'+(d.config.enabled?"#e49c39":"#16a085")+'"></span>'+(d.config.enabled?(d.config.predictive===false?"Fixed schedule":"Predictive control"):"Monitoring only")+'</span><button data-action="refresh">Refresh forecast</button>'+(d.active?'<button class="danger" data-action="stop">Stop watering</button>':'')+'</div>':""}</div>
    ${this.notice?'<div class="notice">'+esc(this.notice)+'</div>':""}
    ${!d?'<div class="section empty">Connecting to Predictive Retic… <button data-action="retry">Retry</button></div>':`<div class="tabs">${[["overview","Overview"],["settings","Settings"],["data","Learning data"]].map(([key,label])=>'<button data-action="tab" data-tab="'+key+'" class="'+(this.tab===key?"active":"")+'">'+label+'</button>').join("")}</div>${this.tab==="overview"?this.overview():this.tab==="settings"?this.settings():this.learning()}`}
    </div>`;
    if(this.tab==="overview")requestAnimationFrame(()=>this.draw());
  }
  overview() {
    const d=this.data,p=d.plan,c=d.config,w=d.live.weather;
    if(!c.areas.length)return this.modeControls()+this.runtimeOverview()+this.eveningOverview()+this.forecastStrip()+'<div class="section empty"><h2>Configure your irrigation system</h2><p class="help">Assign moisture sensors, weather and retic valves. Recording and predictions will start automatically.</p><button class="primary" data-action="tab" data-tab="settings">Open settings</button></div>';
    return `<div class="summary"><div class="card"><div class="muted">Next watering window</div><div class="stat">${esc(date(p.next))}</div><div class="small">Following: ${esc(date(p.following))}</div></div><div class="card"><div class="muted">Forecast rain</div><div class="stat">${num(p.rain)} mm</div><div class="small">Skip at ${num(c.rain_limit)} mm; unknown blocks watering</div></div><div class="card"><div class="muted">Current weather</div><div class="stat weather-current">${weatherIcon(w.condition)} ${num(w.temperature)} °C</div><div class="small">${esc(weatherInfo(w.condition)[1])} · ${num(w.humidity,0)}% RH · ${num(w.wind)} km/h</div></div><div class="card"><div class="muted">Controller</div><div class="stat" style="font-size:19px">${esc(d.status)}</div><div class="small">${d.sample_count} hourly records</div></div></div>
    ${d.error?'<div class="notice error">'+esc(d.error)+'</div>':""}
    ${this.modeControls()}
    ${this.runtimeOverview()}
    ${this.gainOverview()}
    ${this.eveningOverview()}
    ${this.forecastStrip()}
    <div class="grid spaced">${c.areas.map((a,i)=>{let v=p.areas[a.id]||{},live=d.live.areas[a.id]||{};return `<article class="card"><div class="row"><h3><span class="dot" style="background:${colors[i%colors.length]}"></span>${esc(a.name)}</h3><span class="badge">${esc(v.confidence)}</span></div><div class="big">${num(v.moisture)} <span class="muted" style="font-size:20px">%</span></div><div class="muted">${num(v.rate,2)} pp/day estimated drying</div><div class="pair"><div class="small">Next window<strong>${num(v.at_watering)}%</strong></div><div class="small">Following, no watering<strong>${num(v.predicted)}%</strong></div></div><p class="small">${v.examples||0} accepted drying days · ${v.matches||0} weather matches<br>Forecast error: ${num(d.comparison?.[a.id]?.mae,2)} pp (${d.comparison?.[a.id]?.count||0} dry-hour comparisons)<br>${esc(v.method)} · minimum ${num(a.minimum)}%</p>${a.sensors.map(s=>'<div class="probe"><span class="muted">'+esc(this._hass?.states?.[s]?.attributes?.friendly_name||s)+'</span> · '+num(live.probes?.[s])+'%'+(live.probes?.[s]==null?' (unavailable/stale)':'')+'</div>').join("")}</article>`;}).join("")}</div>
    <section class="section"><h2>Moisture history &amp; projection</h2><div class="legend">${c.areas.map((a,i)=>'<span><span class="dot" style="background:'+colors[i%colors.length]+'"></span>'+esc(a.name)+'</span>').join("")}<span style="white-space:nowrap"><span style="display:inline-block;width:23px;border-top:2px dashed #aaa;vertical-align:middle;margin-right:5px"></span>Future forecast</span><span style="white-space:nowrap"><span style="display:inline-block;width:23px;border-top:3px dotted #aaa;vertical-align:middle;margin-right:5px"></span>Historical forecast</span></div><canvas id="graph" role="img" aria-label="Measured moisture over seven days and forecast to the following watering day"></canvas><p class="small">Faint dotted horizontal lines indicate area targets; vertical markers show watering windows. Historical predictions exclude detected watering and wetting. Rain is not credited as moisture. Forecast available through ${esc(date(p.forecast_until))}; missing weather uses current conditions or recent drying.</p></section>
`;
  }
  modeControls() {
    const c=this.data.config;
    return `<div class="mode-grid">${[["enabled","Retic control",c.enabled?"Scheduled watering enabled":"Monitoring only — no valve control"],["predictive","Predictive retic",c.predictive!==false?"Adaptive runtimes":"Fixed runtimes"],["evening_enabled","Evening top-up",c.evening_enabled?"Moisture check enabled":"Evening check disabled"]].map(([key,label,help])=>{const checked=key==="enabled"?!!c.enabled:key==="predictive"?c.predictive!==false:!!c.evening_enabled;return `<div class="mode-card"><div><h3>${label}</h3><p class="small">${help}</p></div><button role="switch" aria-checked="${checked}" aria-label="${label}" class="mode-toggle" data-action="toggle-mode" data-key="${key}" ${this.busy?"disabled":""}>${checked?"On":"Off"}<span class="mode-track"></span></button></div>`;}).join("")}</div>`;
  }
  gainOverview() {
    const zones=this.data.plan.zones||[];
    return '<section class="section"><h2>Watering effectiveness learning</h2><p class="small">Learns moisture gain from completed watering sessions and settled readings. Areas sharing probes learn a combined gain. Three valid sessions are required before learned values replace configured fallbacks.</p><div class="runtime-grid">'+zones.map(z=>{const g=z.gain_learning||{};return '<div class="runtime-card"><strong>'+esc(z.name)+'</strong><div class="runtime-value">'+num(g.gain,2)+' <span>pp/min</span></div><p class="small">'+(g.learned?'Learned':'Configured fallback')+' · '+(g.samples||0)+' accepted sessions · '+esc(g.confidence||'Learning')+' · '+esc(g.scope||'Zone')+'</p></div>';}).join('')+'</div></section>';
  }
  eveningOverview() {
    const d=this.data,c=d.config,areas=Object.fromEntries(c.areas.map(a=>[a.id,a]));
    return `<section class="section"><h2>Evening top-up · ${c.evening_enabled?"Enabled":"Disabled"}</h2><p class="small">Check at ${esc(c.evening_time)} on watering days. Last completed morning: ${esc(d.morning_completed||"none")}.</p><div class="runtime-grid">${c.zones.map(z=>{const a=areas[z.area],m=d.live.areas[z.area]?.moisture,t=a?.evening_threshold??a?.minimum,need=m!=null&&m<t;const mins=need?Math.min(c.evening_minutes,z.maximum_minutes,c.predictive?Math.max(1,Math.round((t-m)/(d.plan.zones.find(x=>x.id===z.id)?.gain_learning?.gain||z.gain))):30):0;return `<div class="runtime-card"><strong>${esc(z.name)}</strong><div class="runtime-value">${num(mins,0)} <span>min</span></div><p class="small">Moisture ${num(m)}% / threshold ${num(t)}% · ${m==null?"Unavailable":need?"Top-up suggested":"No top-up needed"}</p></div>`;}).join("")}</div></section>`;
  }
  runtimeOverview() {
    const d=this.data, zones=d.plan.zones||[], areas=d.config.areas||[], predictive=d.config.predictive!==false;
    if(!zones.length)return '<section class="section"><div class="row"><h2>Watering runtimes</h2><button data-action="tab" data-tab="settings">Assign valves</button></div><p class="small">No irrigation zones saved yet. Add each valve and its moisture area under Settings.</p></section>';
    const selected=z=>z.selected_minutes===undefined?z.estimated_minutes:z.selected_minutes;
    const total=zones.reduce((n,z)=>n+(selected(z)??0),0);
    const eligibleTotal=zones.reduce((n,z)=>n+(z.eligible_minutes??0),0);
    const missing=zones.some(z=>selected(z)==null);
    return `<section class="section"><div class="row"><h2>${predictive?"Predicted watering runtimes":"Fixed watering runtimes"}</h2><span class="runtime-total">${esc(date(d.plan.next))} · ${missing?"Known estimate":predictive?"Total estimate":"Total configured"}: ${num(total)} min</span></div>
    <div class="runtime-grid">${zones.map((z)=>{
      const name=areas.find(a=>a.id===z.area)?.name||"Moisture area";
      const estimate=selected(z),eligible=z.eligible_minutes??0;
      const statusClass=eligible>0?"ready":estimate>0||estimate==null?"blocked":"";
      return `<article class="runtime-card"><h3>${esc(z.name)}</h3><p class="small">${esc(name)}</p><div class="runtime-value">${num(estimate)} <span>min</span></div><div class="small">${esc(predictive?(z.estimate_reason||"Awaiting prediction"):"Configured fixed runtime")}</div>
      <div class="small">${predictive?"Fixed schedule: "+num(z.fixed_runtime)+" min":"Predictive estimate: "+num(z.estimated_minutes)+" min"}</div>
      <div class="runtime-detail"><span>${d.config.enabled?"Eligible runtime":"Would run (preview)"}</span><strong>${num(eligible)} min</strong></div><p class="runtime-status ${statusClass}">${esc(z.eligibility||"Awaiting prediction")}</p><p class="small">Maximum: ${num(z.maximum_minutes)} min</p></article>`;
    }).join("")}</div><div class="row" style="margin-top:14px"><strong>${d.config.enabled?"Eligible sequential total":"Sequential preview total"}: ${num(eligibleTotal)} min</strong><span class="badge">${d.config.enabled?(predictive?"Predictive control":"Fixed schedule"):"Monitoring only"}</span></div>
    <p class="small" style="margin-top:8px">${predictive?"Predictions reflect moisture demand and runtime limits before rain and learning checks.":"Fixed runtimes do not require valid moisture or learned drying rates; predictive estimates continue learning in the background."} Both modes require rain permission, safe valve feedback and the configured interlock at the scheduled time.</p></section>`;
  }
  forecastStrip() {
    const d=this.data, providers=d.weather_sources||[], days=d.weather_days||[];
    if(!providers.length)return '<section class="section"><div class="row"><h2>Weather forecast</h2><button data-action="tab" data-tab="settings">Configure weather</button></div><p class="small">Add a weather entity to see the forecast.</p></section>';
    const cards=days.map((day,i)=>{const info=weatherInfo(day.condition),label=i===0?"Today":new Date(day.date+"T12:00:00").toLocaleDateString([], {weekday:"short", day:"numeric",month:"short"});
      return '<div class="forecast-day"><strong>'+esc(label)+'</strong>'+weatherIcon(day.condition)+'<div class="forecast-condition">'+esc(day.sources?info[1]:"No forecast")+'</div><div class="forecast-temp">'+num(day.high,0)+(day.high!=null?"°":"")+' <span class="forecast-low">'+num(day.low,0)+(day.low!=null?"°":"")+'</span></div><div class="forecast-rain">'+(day.rain==null?"Rain unknown":num(day.rain)+" mm rain")+'</div><div class="small">'+(day.sources?day.sources+" source"+(day.sources===1?"":"s"):"")+'</div></div>';
    }).join("");
    return `<section class="section"><div class="row"><h2>7-day weather forecast</h2><span class="badge">${d.config.weather_mode==="priority"?"Priority / failover":"Average"} · ${providers.filter(s=>s.available).length}/${providers.length} online</span></div><div class="forecast-grid">${cards}</div><div class="source-list">${providers.map(p=>'<span class="source-item"><span class="dot" style="background:'+(p.available?"#16a085":"#c75d62")+'"></span>'+esc(this._hass?.states?.[p.entity]?.attributes?.friendly_name||p.entity)+' · '+(p.available?(p.hourly||p.daily?[p.hourly?"hourly":"",p.daily?"daily":""].filter(Boolean).join(" + "):"no forecast"):"unavailable")+'</span>').join("")}</div><p class="small" style="margin-top:9px">Rain shows the highest complete daily estimate across providers. Hourly-only temperature ranges may cover only part of a day.</p></section>`;
  }
  weatherOptions(selected) {
    const entities=new Map();
    for(const [id,s] of Object.entries(this._hass?.states||{})){
      if(id.startsWith("weather."))entities.set(id,{entity:id,name:s?.attributes?.friendly_name||id,state:s?.state});
    }
    for(const s of this.data.weather_entities||[])entities.set(s.entity,s);
    if(selected&&!entities.has(selected))entities.set(selected,{entity:selected,name:selected,state:"not found"});
    return '<option value="">Select weather entity</option>'+[...entities.values()].sort((a,b)=>a.name.localeCompare(b.name)).map(s=>'<option value="'+esc(s.entity)+'" '+(s.entity===selected?"selected":"")+'>'+esc(s.name+" · "+s.entity+(s.state==="unavailable"?" (unavailable)":""))+'</option>').join("");
  }
  weatherSettings() {
    const c=this.draft, sources=c.weather_sources, actual=this.data.config.weather_sources||[];
    const dirty=JSON.stringify(sources.filter(Boolean))!==JSON.stringify(actual)||c.weather_mode!==this.data.config.weather_mode;
    return `<section class="section"><div class="row"><h2>Weather sources</h2><button data-action="add-weather" ${sources.length>=5||this.busy?"disabled":""}>+ Add weather source</button></div>
    <p class="small help">Average combines available values. Priority uses the first valid value and falls back to the next. Rain always uses the highest complete forecast. Save weather here without changing any other settings.</p>
    <label>Weather combination<select data-path="weather_mode"><option value="average" ${c.weather_mode==="average"?"selected":""}>Average available sources</option><option value="priority" ${c.weather_mode==="priority"?"selected":""}>Priority / automatic failover</option></select></label>
    ${sources.map((e,i)=>`<div class="provider-row"><label>${i===0?"Primary source":"Backup source "+i}${this.manualWeather.has(i)?'<input type="text" data-path="weather_sources.'+i+'" value="'+esc(e)+'" placeholder="weather.example" autocapitalize="none" spellcheck="false">':'<select data-path="weather_sources.'+i+'">'+this.weatherOptions(e)+'</select>'}</label><div class="toolbar"><button data-action="manual-weather" data-index="${i}">${this.manualWeather.has(i)?"Use list":"Enter ID"}</button><button title="Move up" data-action="weather-up" data-index="${i}" ${i===0?"disabled":""}>↑</button><button title="Move down" data-action="weather-down" data-index="${i}" ${i===sources.length-1?"disabled":""}>↓</button><button class="danger" data-action="remove-weather" data-index="${i}">Remove</button></div></div>`).join("")}
    <div class="toolbar" style="margin-top:14px"><button class="primary" data-action="save-weather" ${this.busy?"disabled":""}>${this.busy?"Working…":"Save weather sources"}</button><span class="small" id="weather-save-state">${dirty?"Unsaved changes":actual.length+" saved source"+(actual.length===1?"":"s")}</span></div>
    ${this.weatherNotice?'<div class="notice import-status">'+esc(this.weatherNotice)+'</div>':""}</section>`;
  }
  settings() {
    const c=this.draft||=clone(this.data.config);
    c.weather_sources??=c.weather?[c.weather]:[];c.weather_mode??="average";if(!c.weather_sources.length)c.weather_sources.push("");c.default_minutes??=15;c.evening_time??="19:00";c.evening_minutes??=10;for(const a of c.areas)a.evening_threshold??=a.minimum;for(const z of c.zones)z.fixed_minutes??=0;
    return `<section class="section"><div class="row"><h2>Controller settings</h2><button data-action="preset">Load three-zone layout</button></div><p class="small help">Assign Home Assistant entities and select allowed watering days. The preset creates a backyard and two front zones, with separate front and rear moisture areas.</p><div class="fields">${this.field("Controller name","name")}${this.select("Today's forecast rainfall (optional)","rain_forecast",["sensor"])}${this.select("Measured rainfall in last hour (optional)","rain_actual",["sensor"])}${this.select("Control permission (optional)","interlock",["binary_sensor","switch","input_boolean"])}${this.select("Master / pump relay (optional)","master",["switch"])}${this.field("Rain skip limit (mm)","rain_limit","number",'min=".1" max="100" step=".1"')}${this.field("Maximum probe report age (hours)","stale_hours","number",'min="1" max="168"')}${this.field("Settling time after irrigation (hours)","settle_hours","number",'min="0" max="48"')}</div></section>
    <section class="section"><div class="row"><h2>Scheduling</h2><span class="badge">${this.data.config.predictive===false?"Fixed runtimes":"Predictive runtimes"}</span></div><p class="small help">Both modes run at the same permitted days and start time. The retic control switch enables scheduling; the predictive switch selects adaptive or fixed runtimes. Save settings before enabling control.</p>
    <div class="fields">${this.field("Start time","time","time")}${this.field("Default fixed runtime per valve (min)","default_minutes","number",'min="1" max="30" step="1"')}</div>
    <div class="fields">${this.field("Evening check time","evening_time","time")}${this.field("Evening maximum runtime per zone (min)","evening_minutes","number",'min="1" max="30"')}</div><p class="small help">Evening top-up is optional and checks fresh moisture after a completed morning cycle. Set per-area thresholds below.</p><div class="days">${["Mon","Tue","Wed","Thu","Fri","Sat","Sun"].map((name,i)=>'<label class="check"><input type="checkbox" data-day="'+i+'" '+(c.days.includes(i)?"checked":"")+'>'+name+'</label>').join("")}</div>
    <p class="small help">Fixed runtimes can be overridden per valve and never exceed its maximum limit. Predictive mode uses the same schedule and limits. Monitoring and learning continue with control off.</p>${this.modeControls()}<button class="primary" data-action="save" ${this.busy?"disabled":""}>${this.busy?"Working…":"Save settings"}</button>${this.settingsNotice?'<div class="notice import-status">'+esc(this.settingsNotice)+'</div>':""}</section>
    ${this.weatherSettings()}
    <section class="section"><div class="row"><h2>Moisture areas</h2><button data-action="add-area">+ Add area</button></div><p class="small help">Multiple valid probes are averaged. A missing or stale probe is excluded; learning rejects changes in sensor combinations.</p>${c.areas.map((a,i)=>`<div class="settings-card"><div class="row"><h3>${esc(a.name)}</h3><button class="danger" data-action="remove-area" data-index="${i}">Remove</button></div><div class="fields">${this.field("Name","areas."+i+".name")}${this.select("Moisture sensors (Ctrl / Cmd to select multiple)","areas."+i+".sensors",["sensor"],false,true)}${this.field("Minimum moisture (%)","areas."+i+".minimum","number",'min="0" max="100" step=".5"')}${this.field("Evening threshold (%)","areas."+i+".evening_threshold","number",'min="0" max="100" step=".5"')}${this.field("Fallback drying (pp/day)","areas."+i+".fallback_rate","number",'min="0" max="50" step=".1"')}</div></div>`).join("")}</section>
    <section class="section"><div class="row"><h2>Valves in run order</h2><button data-action="add-zone">+ Add valve</button></div><p class="small help">Zones sharing sensors can use different calibrated gain and runtime limits. They are run one at a time. Suggested gain is provisional.</p>${c.zones.map((z,i)=>`<div class="settings-card"><div class="row"><h3>${i+1}. ${esc(z.name)}</h3><div class="toolbar"><button data-action="move-up" data-index="${i}" ${i===0?"disabled":""}>↑</button><button data-action="move-down" data-index="${i}" ${i===c.zones.length-1?"disabled":""}>↓</button><button class="danger" data-action="remove-zone" data-index="${i}">Remove</button></div></div><div class="fields">${this.field("Name","zones."+i+".name")}${this.select("Valve relay","zones."+i+".valve",["switch"],false)}<label>Moisture area<select data-path="zones.${i}.area"><option value="">Select area</option>${c.areas.map(a=>'<option value="'+esc(a.id)+'" '+(a.id===z.area?"selected":"")+'>'+esc(a.name)+'</option>').join("")}</select></label>${this.field("Fixed runtime override (0 = default)","zones."+i+".fixed_minutes","number",'min="0" max="30" step="1"')}${this.field("Predictive minimum runtime (min)","zones."+i+".minimum_minutes","number",'min="1" max="30"')}${this.field("Maximum runtime (min)","zones."+i+".maximum_minutes","number",'min="1" max="30"')}${this.field("Effective watering gain (pp/min)","zones."+i+".gain","number",'min=".1" max="20" step=".1"')}</div></div>`).join("")}</section><button class="primary" data-action="save" ${this.busy?"disabled":""}>${this.busy?"Working…":"Save settings"}</button>${this.settingsNotice?'<div class="notice import-status">'+esc(this.settingsNotice)+'</div>':""}`;
  }
  learning() {
    const d=this.data,c=d.config,areas=c.areas;
    if(!areas.some(a=>a.id===this.importFront))this.importFront=areas.find(a=>a.id==="front")?.id||areas[0]?.id||"";
    if(!areas.some(a=>a.id===this.importBack)||this.importFront===this.importBack)this.importBack=areas.find(a=>a.id==="backyard"&&a.id!==this.importFront)?.id||areas.find(a=>a.id!==this.importFront)?.id||"";
    const areaOptions=selected=>areas.map(a=>'<option value="'+esc(a.id)+'" '+(a.id===selected?"selected":"")+'>'+esc(a.name)+'</option>').join("");
    const result=this.importResult;
    return `<section class="section"><h2>Learning records</h2><div class="grid"><div><div class="big">${d.sample_count}</div><div class="muted">Hourly samples retained</div></div><div><div class="big">${d.imported}</div><div class="muted">Imported CSV records</div></div><div><div class="big">${Object.values(d.plan.areas).reduce((n,a)=>n+a.examples,0)}</div><div class="muted">Accepted area-day training examples</div></div></div><p class="help small">Learning uses stable 24-hour intervals outside watering and settling periods. Suspected rain, large probe changes, invalid readings and sensor replacements break training intervals. Similar weather, moisture and recency determine the predicted daily loss. Records are retained locally for up to 3 years by hourly capacity, independently of HA recorder.</p></section>
    <section class="section"><h2>Import existing retic history</h2><p class="help small">Choose the original CSV or paste its contents directly. Headerless ten-column logs are also supported. Old drying rates are ignored and recalculated from observations. Duplicate hours are skipped.</p><div class="fields"><label>Front moisture column<select id="front">${areaOptions(this.importFront)}</select></label><label>Backyard moisture column<select id="back">${areaOptions(this.importBack)}</select></label></div>
    <label class="import-source">Choose CSV or text file<input type="file" id="csv" ${this.busy?"disabled":""} accept=".csv,.txt,.log,text/csv,text/plain"></label>
    <label>Or paste CSV data<textarea id="import-text" rows="6" ${this.busy?"readonly":""} placeholder="timestamp,temperature,humidity,wind_speed,front_moisture,...">${esc(this.importText)}</textarea></label>
    ${this.importFileName?'<div class="small import-status">File loaded: '+esc(this.importFileName)+'</div>':""}
    ${areas.length<2?'<div class="notice import-status">Configure two separate moisture areas in Settings before importing front and backyard history.</div>':""}
    <div class="toolbar spaced" style="margin-top:15px"><button class="primary" data-action="import" ${areas.length<2||this.busy?"disabled":""}>${this.busy?"Working…":"Import and retrain"}</button><button data-action="clear-import" ${this.busy?"disabled":""}>Clear input</button></div>
    ${result?'<div class="notice"><strong>Import complete</strong><div class="import-status">'+result.added+' added · '+(result.duplicates||0)+' duplicate · '+result.rejected+' invalid · '+(result.outside||0)+' outside retention<br>Log range: '+esc(date(result.first))+' to '+esc(date(result.last))+'<br>'+Object.entries(d.plan.areas).map(([key,a])=>esc(areas.find(x=>x.id===key)?.name||key)+': '+a.examples+' accepted drying days').join(' · ')+'</div></div>':""}
    </section>
    <section class="section"><h2>Export learning data</h2><p class="help small">JSON export includes raw sample values, per-probe data, weather, valve events and recorded runtimes for independent analysis or backup.</p><div class="toolbar"><select id="export-days" style="width:170px"><option value="30">Last 30 days</option><option value="90" selected>Last 90 days</option><option value="365">Last 12 months</option><option value="1098">All retained records</option></select><button data-action="export">Export JSON</button></div></section>
    <section class="section"><h2>Recent valve runs</h2><div class="tablewrap"><table><thead><tr><th>Time</th><th>Zone</th><th>Duration</th></tr></thead><tbody>${d.runs.map(r=>'<tr><td>'+esc(date(r.t))+'</td><td>'+esc(r.name)+'</td><td>'+num(r.minutes,2)+' min</td></tr>').join("")||'<tr><td colspan="3">No completed valve runs recorded yet.</td></tr>'}</tbody></table></div></section>`;
  }
  draw() {
    const canvas=this.shadowRoot.querySelector("#graph"),d=this.data;if(!canvas||!d)return;
    const w=canvas.clientWidth,h=canvas.clientHeight;if(!w||!h)return;
    const scale=window.devicePixelRatio||1;canvas.width=w*scale;canvas.height=h*scale;
    const ctx=canvas.getContext("2d");ctx.scale(scale,scale);
    const theme=getComputedStyle(this),muted=theme.getPropertyValue("--secondary-text-color").trim()||"#72868b",grid=theme.getPropertyValue("--divider-color").trim()||"#dce4e5";
    const l=38,r=w-13,t=15,b=h-33,now=d.live.t,start=now-7*86400,end=Math.max(d.plan.following,now+3600);
    const x=ts=>l+(ts-start)/(end-start)*(r-l),y=m=>b-m/100*(b-t);
    ctx.font="11px Roboto, Arial, sans-serif";ctx.fillStyle=muted;
    ctx.fillStyle=theme.getPropertyValue("--secondary-background-color").trim()||"rgba(120,150,160,.07)";ctx.globalAlpha=.45;ctx.fillRect(x(now),t,r-x(now),b-t);ctx.globalAlpha=1;
    for(let v=0;v<=100;v+=20){ctx.strokeStyle=grid;ctx.beginPath();ctx.moveTo(l,y(v));ctx.lineTo(r,y(v));ctx.stroke();ctx.fillStyle=muted;ctx.textAlign="right";ctx.fillText(v+"%",l-5,y(v)+4);}
    ctx.textAlign="center";let count=w<500?4:7;for(let i=0;i<=count;i++){let ts=start+(end-start)*i/count;ctx.fillText(new Date(ts*1000).toLocaleDateString([],{day:"numeric",month:"short"}),x(ts),h-12);}
    for(let ts of [d.plan.next,d.plan.following]){ctx.strokeStyle=muted;ctx.setLineDash([3,5]);ctx.beginPath();ctx.moveTo(x(ts),t);ctx.lineTo(x(ts),b);ctx.stroke();}ctx.setLineDash([]);
    ctx.save();ctx.beginPath();ctx.rect(l,t,r-l,b-t);ctx.clip();
    d.config.areas.forEach((a,i)=>{
      const color=colors[i%colors.length];ctx.strokeStyle=color;ctx.globalAlpha=.4;ctx.setLineDash([3,5]);ctx.beginPath();ctx.moveTo(l,y(a.minimum));ctx.lineTo(r,y(a.minimum));ctx.stroke();ctx.globalAlpha=1;ctx.setLineDash([]);
      const draw=(rows,dashed)=>{ctx.strokeStyle=color;ctx.lineWidth=2;ctx.setLineDash(dashed?[6,5]:[]);ctx.beginPath();let last=null;for(let p of rows){if(p.moisture==null){last=null;continue;}if(last==null||(!dashed&&p.t-last>2.5*3600))ctx.moveTo(x(p.t),y(p.moisture));else ctx.lineTo(x(p.t),y(p.moisture));last=p.t;}ctx.stroke();ctx.setLineDash([]);};
      draw(d.history.map(p=>({t:p.t,moisture:p.areas[a.id]})).concat([{t:now,moisture:d.live.areas[a.id]?.moisture}]),false);draw(d.plan.areas[a.id]?.curve||[],true);
      // Historical forecasts are recorded ahead of time and filtered server-side
      // for watering, rainfall and unexplained moisture increases.
      const past=d.comparison?.[a.id]?.points||[];
      ctx.strokeStyle=color;ctx.lineWidth=3;ctx.globalAlpha=.95;ctx.setLineDash([1,6]);ctx.lineCap="round";
      ctx.beginPath();let previous=null;
      for(const p of past){if(previous===null||p.t-previous>2.5*3600)ctx.moveTo(x(p.t),y(p.moisture));else ctx.lineTo(x(p.t),y(p.moisture));previous=p.t;}
      ctx.stroke();ctx.setLineDash([]);ctx.lineCap="butt";ctx.globalAlpha=1;
    });ctx.restore();
  }
}
if(!customElements.get("predictive-retic-panel"))customElements.define("predictive-retic-panel",PredictiveReticPanel);
