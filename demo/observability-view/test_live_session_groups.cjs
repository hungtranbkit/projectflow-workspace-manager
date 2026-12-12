"use strict";
// Regression fixtures for the grouped RUNNING view of the public live dashboard.
// Offline: drives live-sse.js in a VM with a fake DOM and a fake EventSource.
const assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm");
class Element{
 constructor(tag){this.tag=tag;this.id="";this.textContent="";this.dataset={};this.children=[];this.events={};this.className="";this.attributes={};}
 addEventListener(k,f){this.events[k]=f;}
 replaceChildren(...items){this.children=items;}
 append(...items){this.children.push(...items);}
 appendChild(item){this.children.push(item);return item;}
 setAttribute(k,v){this.attributes[k]=String(v);}
}
const ids=["live-panel","live-health","live-time","live-nodes","live-open","live-signal",
 "live-one-minute","live-acceptance","live-ttl","live-transport","live-message",
 "live-node-list","live-sessions","live-sessions-note","live-projects","live-changes","live-refresh",
 "live-active-count","live-running-count","live-running-note","live-task-coverage","live-state-filters",
 "live-show-more","live-group-by"];
const els=Object.fromEntries(ids.map(i=>{const e=new Element("div");e.id=i;return [i,e]}));
const document={hidden:false,getElementById:i=>{assert.ok(els[i],"missing DOM #"+i);return els[i]},
 createElement:t=>new Element(t),addEventListener(){}};
let source;
class EventSource{
 constructor(url,o){assert.equal(o.withCredentials,false);source=this;this.l={};}
 addEventListener(t,f){this.l[t]=f;}
 emit(d){this.l.status({data:JSON.stringify(d)});}
}
const js=fs.readFileSync(process.argv[2]||__dirname+"/live-sse.js","utf8");
vm.runInNewContext(js,{document,window:{EventSource},EventSource,Date,Intl,Object,Array,Number,String,Map,Set,
 fetch:async()=>{throw new Error("no fallback while streaming")},setInterval:()=>1});

const NODES=["dell-linux","hp-linux","m910","nec1"];
const ACTIVE=new Set(["RUNNING_VERIFIED","BUSY_UNVERIFIED","STALLED"]);
let seq=0;
function row(project,state,o={}){
  seq++;
  const verified=state==="RUNNING_VERIFIED";
  return Object.assign({label:"Session "+String(seq).padStart(2,"0"),node:NODES[seq%NODES.length],
    agent_type:["claude","codex","shell","other"][seq%4],activity_bucket:"under_1m",
    running_verified:verified?true:null,session:null,project,task_hint:"Chưa có mô tả task được xác minh",
    task_source:"unavailable",task_conflict:false,git_dirty:null,execution_state:state,
    evidence:verified?"terminal_output_delta":state==="BUSY_UNVERIFIED"?"agent_ui_busy":"node_observed",
    commit_ref:null,branch_ref:null,last_activity_at:null,
    last_checkpoint_at:verified?new Date().toISOString():null,recent_actions:[]},o);
}
function snapshot(items,o={}){
  const open=o.open??items.length;
  const per=new Map();for(const s of items)per.set(s.project,(per.get(s.project)||0)+1);
  const nodeItems=NODES.map(label=>({label,status:"online",capacity:"healthy",heartbeat_age_seconds:2,
    open_sessions:items.filter(s=>s.node===label).length,recent_activity_signals:0,signals_last_minute:0,
    agent_types:{claude:0,codex:0,shell:0,other:0}}));
  if(o.open!==undefined)nodeItems[0].open_sessions+=open-items.length;
  return {schema_version:2,kind:"terminal-mcp-public-aggregate",observed_at:new Date().toISOString(),
    nodes:{total:4,online:4,degraded:0,offline:0,unknown:0,items:nodeItems},
    sessions:{open,recent_activity_signals:0,recent_last_minute:0,running_verified:null,
      agent_types:{claude:0,codex:0,shell:0,other:0},items,displayed_count:items.length,
      hidden_count:open-items.length,
      projects:[...per].map(([name,open_sessions])=>({name,open_sessions})),
      proven_running:items.filter(s=>s.execution_state==="RUNNING_VERIFIED").length,
      coverage:o.coverage??{covered_nodes:NODES,unreachable_nodes:[]}},
    acceptance:{percent:null,ttl_percent:null}};
}
const groups=()=>els["live-sessions"].children.filter(c=>c.className.startsWith("session-group"));
const groupCards=g=>g.children.find(x=>x.className.includes("session-group-list")).children;
const heading=g=>g.children.find(x=>x.tag==="h4").textContent;
const countsText=g=>g.children.find(x=>x.className==="session-group-counts").children.map(x=>x.textContent);
const cardName=c=>c.children[0].children[0].textContent;
const cardState=c=>c.children[0].children[1].textContent;
const click=(listId,prefix)=>{const b=els[listId].children.find(x=>x.textContent.startsWith(prefix));assert.ok(b,prefix);b.events.click();};
function shuffle(a,seed){a=[...a];let x=seed;for(let i=a.length-1;i>0;i--){x=(x*1103515245+12345)%2147483648;const j=x%(i+1);[a[i],a[j]]=[a[j],a[i]];}return a;}
function layout(){return groups().map(g=>[heading(g),groupCards(g).map(cardName)]);}

// --- 1. mixed fleet: grouping, ordering, counts ----------------------------------------
seq=0;
const mixed=[
  row("Chưa phân loại","BUSY_UNVERIFIED"),row("Chưa phân loại","IDLE"),row("Chưa phân loại","RUNNING_VERIFIED"),
  row("MESFlow","IDLE"),row("MESFlow","BUSY_UNVERIFIED",{activity_bucket:"1_to_5m"}),
  row("MESFlow","BUSY_UNVERIFIED",{session:"mesflow-alias-b"}),row("MESFlow","STALLED"),
  row("Zalo Group Hub","RUNNING_VERIFIED",{session:"zgh-alias"}),row("Zalo Group Hub","WAITING_INPUT"),
  row("ProjectFlow","IDLE"),row("ProjectFlow","OPEN_UNVERIFIED"),row("ProjectFlow","BLOCKED"),
  // Session name hints another project: grouping must still trust the published project field.
  row("ESP32 Kiosk / OTA","BUSY_UNVERIFIED",{session:"zgh-looks-like-zalo",task_source:"session_name_hint",task_hint:"Gợi ý"}),
];
source.emit(snapshot(mixed));
assert.equal(els["live-panel"].dataset.health,"fresh");
assert.equal(els["live-active-count"].textContent,"7","active counter keeps verified+busy+stalled semantics");
assert.equal(els["live-running-count"].textContent,"2","verified counter is proven_running only");
// default = active filter, grouped by project
let L=layout();
assert.deepEqual(L.map(x=>x[0]),[
  "Zalo Group Hub · 1 phiên","MESFlow · 3 phiên","ESP32 Kiosk / OTA · 1 phiên","Chưa phân loại · 2 phiên"],
  "groups with verified work first, then busy, unknown last; idle-only groups hidden in active view");
const mes=groups()[1];
assert.deepEqual(countsText(mes),["Có tiến triển 0","CLI bận 2"]);
assert.ok(mes.children.some(x=>x.className==="session-group-stalled"&&x.textContent.includes("1 phiên")&&x.textContent.includes("không tính là có tiến triển")),
  "stalled shown as separate warning, not as verified");
assert.deepEqual(groupCards(mes).map(cardState).map(t=>t.includes("nghi kẹt")),[false,false,true],"stalled after busy");
assert.equal(cardName(groupCards(mes)[0]),"mesflow-alias-b","fresher bucket + opaque alias breaks ties before ordinal");
const esp=groups()[2];
assert.equal(groupCards(esp)[0].children[1].textContent.startsWith("ESP32 Kiosk / OTA"),true,
  "never re-group by session name");
assert.equal(groups().at(-1).className,"session-group unknown");
// within the unknown group, verified progress sorts before busy
assert.ok(cardState(groupCards(groups().at(-1))[0]).includes("tiến triển"));

// --- 2. ordering is independent of input order --------------------------------------
for(const seed of [1,7,42,99,2026]){
  source.emit(snapshot(shuffle(mixed,seed)));
  assert.deepEqual(layout(),L,"shuffled input must render identically (seed "+seed+")");
}

// --- 3. "all" filter: every state accessible, counts match complete snapshot ---------
click("live-state-filters","Tất cả");
L=layout();
assert.equal(L.reduce((n,g)=>n+g[1].length,0),mixed.length);
assert.equal(L.at(-1)[0],"Chưa phân loại · 3 phiên","unknown last even in all view");
assert.equal(L[L.length-2][0],"ProjectFlow · 3 phiên","idle-only group after active groups");
for(const g of groups()){
  const name=heading(g).split(" · ")[0];
  const rows=mixed.filter(s=>s.project===name);
  assert.equal(heading(g),name+" · "+rows.length+" phiên");
  const t=countsText(g).join(" | ");
  assert.ok(t.includes("Có tiến triển "+rows.filter(s=>s.execution_state==="RUNNING_VERIFIED").length));
  assert.ok(t.includes("CLI bận "+rows.filter(s=>s.execution_state==="BUSY_UNVERIFIED").length));
}
assert.ok(countsText(groups()[L.length-2]).join(" ").includes("IDLE 1 · Chưa xác minh 1"));
assert.ok(countsText(groups()[L.length-2]).join(" ").includes("Bị chặn 1"));
const stateNames=groups().flatMap(groupCards).map(cardState);
for(const label of ["Có tín hiệu tiến triển","RUNNING · CLI đang thực thi","nghi kẹt","Chờ nhập liệu","Bị chặn","IDLE","MỞ · chưa xác minh"])
  assert.ok(stateNames.some(t=>t.includes(label)),"state label visible: "+label);
// state filters remain exact
for(const [prefix,states] of [["Chờ nhập liệu",["WAITING_INPUT"]],["IDLE",["IDLE"]],["Bị chặn",["BLOCKED","STALLED"]],
  ["Chưa xác minh",["OPEN_UNVERIFIED","EXITED"]],["Có tiến triển",["RUNNING_VERIFIED"]],["CLI bận/chờ nền",["BUSY_UNVERIFIED","STALLED"]]]){
  click("live-state-filters",prefix);
  const want=mixed.filter(s=>states.includes(s.execution_state)).length;
  assert.equal(groups().flatMap(groupCards).length,want,prefix);
  const btn=els["live-state-filters"].children.find(x=>x.textContent.startsWith(prefix));
  assert.ok(btn.textContent.endsWith(" · "+want),prefix+" button count");
}
// project filter: one group, accurate count
click("live-state-filters","Tất cả");
click("live-projects","MESFlow");
assert.deepEqual(layout().map(x=>x[0]),["MESFlow · 4 phiên"]);
click("live-projects","MESFlow");
assert.equal(groups().length,5);

// --- 4. empty: active filter with no active rows renders no empty groups --------------
click("live-state-filters","Đang hoạt động");
seq=0;
source.emit(snapshot([row("MESFlow","IDLE"),row("ProjectFlow","WAITING_INPUT")]));
assert.equal(groups().length,0,"no empty group headings");
assert.equal(els["live-sessions"].children.length,1);
assert.ok(els["live-sessions"].children[0].textContent.includes("chọn Tất cả"));
source.emit(snapshot([]));
assert.equal(groups().length,0);

// --- 5. more than 24 active rows are never paginated; quiet rows are -----------------
seq=0;
const busy=[];
for(let i=0;i<40;i++)busy.push(row(["MESFlow","ProjectFlow","Zalo Group Hub","Chưa phân loại"][i%4],i%5?"BUSY_UNVERIFIED":"RUNNING_VERIFIED"));
const quiet=[];for(let i=0;i<30;i++)quiet.push(row(["MESFlow","Chưa phân loại"][i%2],"IDLE"));
source.emit(snapshot(shuffle([...busy,...quiet],3)));
assert.equal(els["live-active-count"].textContent,"40");
assert.equal(groups().flatMap(groupCards).length,40,"all 40 active visible by default");
assert.equal(els["live-show-more"].hidden,true);
click("live-state-filters","Tất cả");
const shown=groups().flatMap(groupCards);
assert.equal(shown.length,40+24,"active rows plus first 24 quiet rows");
assert.equal(shown.filter(c=>!cardState(c).startsWith("IDLE")).length,40,"no active row buried behind idle");
assert.equal(els["live-show-more"].hidden,false);
assert.ok(els["live-show-more"].textContent.includes("6 phiên"));
const unk=groups().find(g=>heading(g).startsWith("Chưa phân loại"));
assert.ok(countsText(unk).some(t=>t.startsWith("Đang hiển thị ")),"partial group disclosed");
assert.ok(heading(unk).endsWith(" · 25 phiên"),"heading counts the complete filtered set");
els["live-show-more"].onclick();
assert.equal(groups().flatMap(groupCards).length,70);
assert.equal(els["live-show-more"].hidden,true);
assert.ok(els["live-sessions-note"].textContent.startsWith("Đang hiển thị 70/70 phiên mở trong 4 nhóm"));

// --- 6. partial fleet / partial public snapshot disclosure ----------------------------
seq=0;
source.emit(snapshot([row("MESFlow","BUSY_UNVERIFIED"),row("ProjectFlow","IDLE")],
  {open:5,coverage:{covered_nodes:["dell-linux","hp-linux"],unreachable_nodes:["win","nec1"]}}));
const note=els["live-sessions-note"].textContent;
assert.ok(note.includes("2 node chưa kết nối"),note);
assert.ok(note.includes("bản công khai chỉ có 2/5 phiên"),note);

// --- 7. SSE update moves groups when evidence changes ---------------------------------
click("live-state-filters","Đang hoạt động");
seq=0;
const a=[row("MESFlow","BUSY_UNVERIFIED"),row("ProjectFlow","BUSY_UNVERIFIED")];
source.emit(snapshot(a));
assert.deepEqual(layout().map(x=>x[0]),["MESFlow · 1 phiên","ProjectFlow · 1 phiên"]);
const b=JSON.parse(JSON.stringify(a));
Object.assign(b[1],{execution_state:"RUNNING_VERIFIED",running_verified:true,evidence:"terminal_output_delta",last_checkpoint_at:new Date().toISOString()});
source.emit(snapshot(b));
assert.deepEqual(layout().map(x=>x[0]),["ProjectFlow · 1 phiên","MESFlow · 1 phiên"],"verified group rises on update");
b[1].execution_state="IDLE";b[1].running_verified=null;b[1].evidence="node_observed";b[1].last_checkpoint_at=null;
source.emit(snapshot(b));
assert.deepEqual(layout().map(x=>x[0]),["MESFlow · 1 phiên"],"group disappears from active view when it goes idle");

// --- 8. group-by selector and accessibility -------------------------------------------
const modes=els["live-group-by"].children.filter(x=>x.tag==="button");
assert.deepEqual(modes.map(x=>x.textContent),["Dự án","Node","Agent"]);
assert.deepEqual(modes.map(x=>x.attributes["aria-pressed"]),["true","false","false"]);
assert.ok(modes.every(x=>x.attributes.type===undefined&&x.type==="button"));
for(const g of groups()){
  const h=g.children.find(x=>x.tag==="h4");
  assert.ok(h.id&&g.attributes["aria-labelledby"]===h.id,"group labelled by its heading");
}
assert.equal(new Set(groups().map(g=>g.attributes["aria-labelledby"])).size,groups().length,"heading ids unique");
seq=0;
const agentRows=[row("MESFlow","BUSY_UNVERIFIED",{agent_type:"other"}),row("MESFlow","BUSY_UNVERIFIED",{agent_type:"codex",node:"nec1"}),
  row("ProjectFlow","BUSY_UNVERIFIED",{agent_type:"claude",node:"dell-linux"})];
source.emit(snapshot(agentRows));
click("live-group-by","Agent");
assert.deepEqual(layout().map(x=>x[0]),["Claude · 1 phiên","Codex · 1 phiên","Khác · 1 phiên"],"unknown agent type last");
click("live-group-by","Node");
assert.deepEqual(layout().map(x=>x[0].split(" · ")[0]),[...new Set(agentRows.map(s=>s.node))].sort());
assert.equal(els["live-group-by"].children.find(x=>x.textContent==="Node").attributes["aria-pressed"],"true");
click("live-group-by","Dự án");

// --- 9. privacy: invalid or private-looking fields still fail closed -------------------
for(const bad of [{session:"/home/user/secret"},{project:"Private Customer"},{label:"zgh-raw-name"},
  {node:"10.0.0.5"},{task_hint:"x".repeat(121)}]){
  seq=0;
  source.emit(snapshot([row("MESFlow","BUSY_UNVERIFIED",bad)]));
  assert.equal(els["live-panel"].dataset.health,"unknown",JSON.stringify(bad));
  assert.equal(els["live-sessions"].children.length,0);
  assert.equal(els["live-group-by"].children.length,0,"selector cleared on UNKNOWN");
}
const rendered=JSON.stringify(els["live-sessions"]);
assert.ok(!/token|password|\/home\//.test(rendered));
assert.ok(!js.includes("innerHTML"),"DOM built with textContent only");

console.log("LIVE_SESSION_GROUPS_PASS grouped running view: order, counts, filters, >24 active, partial, SSE update, a11y, privacy");
