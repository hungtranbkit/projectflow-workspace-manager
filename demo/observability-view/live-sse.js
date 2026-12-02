"use strict";
/* Public read-only fleet display. No commands, user credentials, or raw logs. */
(() => {
  const STREAM="https://terminal-bootstrap.mesflow.net/projectflow-live/events";
  const DIRECT="https://terminal-bootstrap.mesflow.net/projectflow-live/snapshot";
  const ARCHIVE="https://raw.githubusercontent.com/hungtranbkit/projectflow-workspace-manager/live-data/live-status.json";
  const $=id=>document.getElementById(id);
  const set=(id,value)=>{const e=$(id);if(e)e.textContent=String(value)};
  const int=x=>Number.isSafeInteger(x)&&x>=0&&x<=100000;
  const publicNodeNames=new Set(["dell-5530","dell-linux","hp-linux","local","m910",
    "mac17-macbook-pro","macbook","nec1","win"]);
  const isNodeLabel=value=>typeof value==="string" &&
    (/^Node \d{2}$/.test(value)||publicNodeNames.has(value));
  const labels={online:"Online",degraded:"Degraded",offline:"Offline",unknown:"Unknown"};
  const caps={healthy:"Khỏe",overloaded:"Quá tải",draining:"Đang drain",unknown:"Chưa rõ"};
  const agents={claude:"Claude",codex:"Codex",shell:"Shell",other:"Khác"};
  const activity={under_1m:"Mới trong 1 phút", "1_to_5m":"1–5 phút trước",over_5m:"Trên 5 phút",unknown:"Chưa có thời điểm"};
  const publicActivityLabels=new Set([
    "Có dòng báo đang chạy kiểm thử",
    "Có dòng lệnh kiểm thử Python",
    "Có dòng lệnh kiểm thử JavaScript",
    "Có dòng báo thu thập bài kiểm thử",
    "Có dòng báo kết quả kiểm thử PASS",
    "Có dòng báo kiểm thử thất bại",
    "Có dòng báo build hoặc biên dịch",
    "Có dòng báo thao tác chỉnh sửa file",
    "Có dòng báo đọc hoặc phân tích mã nguồn",
    "Có dòng báo thực thi công cụ",
    "Có dòng thông báo lỗi cần kiểm tra"
  ]);
  const execNames={RUNNING_VERIFIED:"Có tín hiệu tiến triển",BUSY_UNVERIFIED:"RUNNING · CLI đang thực thi",IDLE:"IDLE",WAITING_INPUT:"Chờ nhập liệu",BLOCKED:"Bị chặn",EXITED:"Đã dừng",STALLED:"Chờ nền lâu · nghi kẹt",OPEN_UNVERIFIED:"MỞ · chưa xác minh"};
  const projects=new Set(["Zalo Group Hub","MESFlow","ESP32 Kiosk / OTA","ProjectFlow","Brand Agent","Screen Remote","RemoteOps","Chưa phân loại"]);
  let activeProject="all";
  // Busy/stalled agent turns should be visible even without code-progress proof.
  let activeState="active";
  let displayLimit=24;
  // Visual grouping only re-arranges fields already in the public payload.
  // It never derives a task, project or identity from a session name.
  let groupBy="project";
  const UNCLASSIFIED="Chưa phân loại";
  const groupModes=[["project","Dự án"],["node","Node"],["agent","Agent"]];
  const groupKey=(s)=>groupBy==="node"?s.node:groupBy==="agent"?s.agent_type:s.project;
  const groupName=(key)=>groupBy==="agent"?agents[key]:key;
  const groupIsUnknown=(key)=>groupBy==="project"?key===UNCLASSIFIED:groupBy==="agent"?key==="other":false;
  const bucketRank={under_1m:0,"1_to_5m":1,over_5m:2,unknown:3};
  const checkpointMs=(s)=>s.running_verified===true&&typeof s.last_checkpoint_at==="string"&&
    Number.isFinite(Date.parse(s.last_checkpoint_at))?Date.parse(s.last_checkpoint_at):null;
  const cmp=(a,b)=>a<b?-1:a>b?1:0;
  // Deterministic order: evidence state, then a reliable checkpoint time
  // (verified rows only), then the coarse public activity bucket, then the
  // opaque public alias where one exists. "Session NN" is only a
  // last-resort tiebreak inside one snapshot; it is not a stable identity.
  function sessionOrder(a,b){
    const ca=checkpointMs(a),cb=checkpointMs(b);
    return (stateRank[a.execution_state]??9)-(stateRank[b.execution_state]??9)||
      (ca!==null&&cb!==null?cb-ca:(ca===null)-(cb===null))||
      (bucketRank[a.activity_bucket]??9)-(bucketRank[b.activity_bucket]??9)||
      (a.session===null)-(b.session===null)||cmp(a.session||"",b.session||"")||
      cmp(a.node,b.node)||cmp(a.agent_type,b.agent_type)||cmp(String(a.label),String(b.label));
  }
  function groupSessions(rows){
    const groups=new Map();
    for(const s of rows){
      const key=groupKey(s);
      if(!groups.has(key))groups.set(key,{key,name:groupName(key),unknown:groupIsUnknown(key),rows:[],
        verified:0,busy:0,stalled:0,waiting:0,blocked:0,idle:0,unverified:0});
      const g=groups.get(key);g.rows.push(s);
      const e=s.execution_state;
      if(e==="RUNNING_VERIFIED")g.verified++;else if(e==="BUSY_UNVERIFIED")g.busy++;else if(e==="STALLED")g.stalled++;
      else if(e==="WAITING_INPUT")g.waiting++;else if(e==="BLOCKED")g.blocked++;else if(e==="IDLE")g.idle++;else g.unverified++;
    }
    const list=[...groups.values()];
    for(const g of list)g.rows.sort(sessionOrder);
    // Groups with verified/busy work first; the unknown bucket is always last.
    return list.sort((a,b)=>(a.unknown-b.unknown)||
      ((b.verified+b.busy+b.stalled>0)-(a.verified+a.busy+a.stalled>0))||
      (b.verified-a.verified)||(b.busy-a.busy)||(b.stalled-a.stalled)||
      String(a.name).localeCompare(String(b.name),"vi")||cmp(String(a.key),String(b.key)));
  }
  const stateRank={RUNNING_VERIFIED:0,BUSY_UNVERIFIED:1,STALLED:2,WAITING_INPUT:3,BLOCKED:4,IDLE:5,OPEN_UNVERIFIED:6,EXITED:7};
  const activeStates=new Set(["RUNNING_VERIFIED","BUSY_UNVERIFIED","STALLED"]);
  const stateFilters=[["active","Đang hoạt động"],["all","Tất cả"],["running","Có tiến triển"],["busy","CLI bận/chờ nền"],["waiting","Chờ nhập liệu"],["blocked","Bị chặn"],["idle","IDLE"],["unverified","Chưa xác minh"]];
  const stateMatch=(s)=>activeState==="all"||
    (activeState==="active"&&activeStates.has(s.execution_state))||
    (activeState==="running"&&s.execution_state==="RUNNING_VERIFIED")||
    (activeState==="busy"&&["BUSY_UNVERIFIED","STALLED"].includes(s.execution_state))||
    (activeState==="waiting"&&s.execution_state==="WAITING_INPUT")||
    (activeState==="blocked"&&["BLOCKED","STALLED"].includes(s.execution_state))||
    (activeState==="idle"&&s.execution_state==="IDLE")||
    (activeState==="unverified"&&["OPEN_UNVERIFIED","EXITED"].includes(s.execution_state));
  const st={last:null,lastStreamAt:0,lastRenderedAt:0,source:"none",archiveBusy:false,stream:null,previous:null,events:[]};
  function validate(d){
    if(!d||![1,2].includes(d.schema_version)||d.kind!=="terminal-mcp-public-aggregate")return false;
    if(!d.nodes||!Array.isArray(d.nodes.items)||!d.sessions||!d.acceptance||typeof d.observed_at!=="string")return false;
    if(!Number.isFinite(Date.parse(d.observed_at))||d.nodes.items.length>25)return false;
    for(const name of ["total","online","offline","unknown"])if(!int(d.nodes[name]))return false;
    const degraded=d.schema_version===2?d.nodes.degraded:0;
    if(!int(degraded)||d.nodes.total!==d.nodes.online+d.nodes.offline+d.nodes.unknown+degraded||d.nodes.items.length!==d.nodes.total)return false;
    if(!int(d.sessions.open)||!int(d.sessions.recent_activity_signals)||d.sessions.recent_activity_signals>d.sessions.open)return false;
    if(d.sessions.running_verified!==null||d.acceptance.percent!==null||d.acceptance.ttl_percent!==null)return false;
    if(d.schema_version===2&&(!int(d.sessions.recent_last_minute)||!Array.isArray(d.sessions.items)||d.sessions.items.length>100||
      !Array.isArray(d.sessions.projects)||d.sessions.projects.length>12||!int(d.sessions.proven_running)))return false;
    const allowed=["online","offline","unknown","degraded"];
    if(!d.nodes.items.every(n=>isNodeLabel(n.label)&&allowed.includes(n.status)&&int(n.open_sessions)&&int(n.recent_activity_signals)))return false;
    if(d.schema_version===2){
      for(const s of d.sessions.items){
        if(!/^Session \d{2,3}$/.test(s.label)||!isNodeLabel(s.node)||!Object.hasOwn(agents,s.agent_type)||
           !Object.hasOwn(activity,s.activity_bucket)||!Object.hasOwn(execNames,s.execution_state)||
           !projects.has(s.project)||typeof s.task_hint!=="string"||s.task_hint.length>120||
           (s.git_dirty!==undefined&&s.git_dirty!==null&&typeof s.git_dirty!=="boolean")||
           !["session_name_hint","unavailable","trusted_task_label"].includes(s.task_source)||
           !["registry_only","verified_recent_checkpoint","node_observed","terminal_output_delta","terminal_screen_delta","agent_ui_busy","terminal_content_delta"].includes(s.evidence)||
           !(s.running_verified===null||(s.running_verified===true&&s.execution_state==="RUNNING_VERIFIED"))||
           (s.task_conflict!==undefined&&typeof s.task_conflict!=="boolean")||
           (s.commit_ref!==null&&!/^[a-f0-9]{7,12}$/.test(s.commit_ref))||
           (s.branch_ref!==null&&!/^[a-zA-Z0-9][a-zA-Z0-9._/-]{0,69}$/.test(s.branch_ref))||
           (s.session!==null&&!(typeof s.session==="string"&&/^[a-z0-9][a-z0-9._-]{2,89}$/.test(s.session)))||
           (s.recent_actions!==undefined&&(!Array.isArray(s.recent_actions)||
             s.recent_actions.length>3||
             !s.recent_actions.every(x=>typeof x==="string"&&publicActivityLabels.has(x))||
             (s.running_verified!==true&&s.recent_actions.length>0))))return false;
      }
      if(!d.sessions.projects.every(p=>projects.has(p.name)&&int(p.open_sessions)))return false;
      if(d.sessions.proven_running>d.sessions.open)return false;
      if(d.sessions.task_label_verified!==undefined&&
         (!int(d.sessions.task_label_verified)||d.sessions.task_label_verified>d.sessions.open))return false;
      if(d.sessions.agent_identified!==undefined&&
         (!int(d.sessions.agent_identified)||d.sessions.agent_identified>d.sessions.open))return false;
      if(d.sessions.displayed_count!==undefined&&d.sessions.displayed_count!==d.sessions.items.length)return false;
      if(d.sessions.hidden_count!==undefined&&!int(d.sessions.hidden_count))return false;
      if(d.sessions.coverage!==undefined&&d.sessions.coverage!==null){
        const c=d.sessions.coverage;
        if(!c||!Array.isArray(c.covered_nodes)||!Array.isArray(c.unreachable_nodes)||
           c.covered_nodes.length>25||c.unreachable_nodes.length>25||
           !c.covered_nodes.every(isNodeLabel)||!c.unreachable_nodes.every(isNodeLabel))return false;
      }
    }
    return true;
  }
  const format=(iso)=>new Intl.DateTimeFormat("vi-VN",{timeZone:"Asia/Ho_Chi_Minh",hour:"2-digit",minute:"2-digit",second:"2-digit",day:"2-digit",month:"2-digit"}).format(new Date(iso));
  function element(tag,cl,content){
    const e=document.createElement(tag);if(cl)e.className=cl;if(content!==undefined)e.textContent=String(content);return e;
  }
  function statusUnknown(reason){
    $("live-panel").dataset.health="unknown";set("live-health","UNKNOWN · Chưa xác minh");set("live-time","Không có bản ghi hợp lệ");
    for(const id of ["live-nodes","live-open","live-signal","live-one-minute"])set(id,"—");
    set("live-acceptance","UNKNOWN");set("live-ttl","UNKNOWN");set("live-transport","Chưa kết nối");
    set("live-message",reason||"Không suy diễn dữ liệu nếu nguồn không hợp lệ.");
    set("live-active-count","—");set("live-running-count","—");set("live-running-note","Không có dữ liệu được xác minh");set("live-task-coverage","Nhãn task và agent chưa xác minh.");
    const states=$("live-state-filters");if(states)states.replaceChildren();
    const grouping=$("live-group-by");if(grouping)grouping.replaceChildren();
    const more=$("live-show-more");if(more)more.hidden=true;
    $("live-node-list").replaceChildren();$("live-sessions").replaceChildren();$("live-changes").replaceChildren();$("live-projects").replaceChildren();set("live-sessions-note","Không có dữ liệu phiên xác minh.");
  }
  function noteChange(d){
    const before=st.previous;
    if(before){
      const m=[];
      if(before.sessions.open!==d.sessions.open)m.push("Phiên mở: "+before.sessions.open+" → "+d.sessions.open);
      if(before.nodes.online!==d.nodes.online)m.push("Node online: "+before.nodes.online+" → "+d.nodes.online);
      if(before.nodes.offline!==d.nodes.offline)m.push("Node offline: "+before.nodes.offline+" → "+d.nodes.offline);
      if(m.length)st.events.unshift({at:d.observed_at,text:m.join(" · ")});
    }
    st.previous=d;st.events=st.events.slice(0,6);
    const list=$("live-changes");list.replaceChildren();
    for(const entry of st.events){
      const li=element("li"),detail=element("span","",entry.text),time=element("time","",format(entry.at));
      li.append(detail,time);list.appendChild(li);
    }
    if(!st.events.length)list.appendChild(element("li","", "Chưa thấy biến động tổng hợp từ lúc mở trang."));
  }
  function sessionCard(s){
    const li=element("li","session-card"+(s.execution_state==="RUNNING_VERIFIED"?" running-first":""));
    const line=element("div","session-card-heading");
    line.appendChild(element("strong","",s.session||s.label));
    line.appendChild(element("span","session-state "+(s.execution_state==="RUNNING_VERIFIED"?"verified":"unverified"),
      s.evidence==="terminal_content_delta"&&s.execution_state==="BUSY_UNVERIFIED"?"RUNNING · Nội dung terminal thay đổi":execNames[s.execution_state]));
    li.appendChild(line);
    li.appendChild(element("div","session-context",s.project+" · "+s.node+" · "+agents[s.agent_type]));
    li.appendChild(element("p","session-work",s.task_source==="trusted_task_label"
      ?(s.running_verified===true?"Đang thực thi: ":"Task được gắn gần nhất: ")+s.task_hint
      :s.task_source==="session_name_hint"
      ?"Task gợi ý theo tên phiên: "+s.task_hint
      :"Chưa có task được xác minh"));
    if(s.task_conflict) li.appendChild(element("small","session-source","Nhãn task được gắn không khớp dự án của phiên; đã bỏ nhãn sai."));
    li.appendChild(element("small","session-source",
      (s.task_source==="trusted_task_label"?"Nhãn task gắn qua Terminal MCP":s.task_source==="session_name_hint"?"Mục tiêu suy ra từ tên session":"Chưa có mô tả task")
      +" · tín hiệu: "+activity[s.activity_bucket]));
    if(s.git_dirty===true)li.appendChild(element("small","session-code",
      "Git có thay đổi chưa commit · chưa chứng minh agent ở lượt hiện tại tạo ra các thay đổi đó"));
    if(s.commit_ref||s.branch_ref)li.appendChild(element("small","session-code",
      "Git tham chiếu: "+(s.branch_ref||"không rõ nhánh")
      +(s.commit_ref?" @ "+s.commit_ref:"")+
      " · chưa xác minh commit mới"));
    li.appendChild(element("small","session-proof",
      s.evidence==="terminal_output_delta"?"Đã quan sát nội dung terminal thay đổi khi tiến trình chạy · chưa xác minh sửa code":
      s.evidence==="terminal_screen_delta"?"Toàn màn hình terminal thay đổi khi tiến trình foreground chạy · không đồng nghĩa sửa code":
      s.evidence==="terminal_content_delta"?"Có nội dung terminal mới trong 30 giây · chưa xác minh tiến triển code":
      s.execution_state==="STALLED"?"Tiến trình nền chờ trên 15 phút · nghi kẹt, chưa có tiến triển mới":
      s.execution_state==="BUSY_UNVERIFIED"?(s.evidence==="agent_ui_busy"?"Claude/Codex đang thực thi một lượt lệnh; chưa có output mới chứng minh task tiến triển":"Node báo RUNNING; chưa có bằng chứng tiến triển của task"):
      s.evidence==="agent_ui_busy"?"CLI foreground bận · không phải bằng chứng sửa code":
      s.execution_state==="IDLE"?"Đã xác minh agent đang chờ lệnh":
      s.execution_state==="WAITING_INPUT"?"Agent đang chờ nhập liệu":
      s.running_verified===true?"RUNNING được xác minh bằng checkpoint mới":"Chưa có bằng chứng code mới / chưa xác minh RUNNING"));
    if(s.running_verified===true&&Array.isArray(s.recent_actions)&&s.recent_actions.length){
      const hints=element("div","session-activity-hints");
      hints.appendChild(element("small","session-activity-title",
        "Tín hiệu trong 8 dòng cuối · đã lọc, chưa xác minh kết quả"));
      for(const hint of s.recent_actions){
        hints.appendChild(element("small","session-activity-line","• "+hint));
      }
      li.appendChild(hints);
    }
    if(s.running_verified===true&&typeof s.last_checkpoint_at==="string"&&
       Number.isFinite(Date.parse(s.last_checkpoint_at))){
      li.appendChild(element("small","session-proof-time",
        "Bằng chứng hoạt động: "+format(s.last_checkpoint_at)+" · chưa suy diễn code/test/deploy"));
    }
    return li;
  }
  function render(d,source){
    if(!validate(d)){statusUnknown("Nguồn SSE trả dữ liệu không hợp lệ. Không giữ trạng thái LIVE cũ.");return false;}
    const age=(Date.now()-Date.parse(d.observed_at))/1000;
    if(!Number.isFinite(age)||age < -120||age>900){
      statusUnknown("Bản ghi quá cũ hoặc sai thời gian. Không hiển thị số liệu như đang hoạt động.");
      st.source="stale";
      return false;
    }
    const stream=source==="sse",fallback=source==="direct";
    st.source=source;st.last=d;st.lastRenderedAt=Date.now();
    $("live-panel").dataset.health=stream?"fresh":"stale";
    set("live-health",stream?"LIVE · Có luồng cập nhật trực tiếp":fallback?"DỮ LIỆU NHANH · Đang dự phòng":"BẢN LƯU · Không realtime");
    set("live-time","Xác minh lúc "+format(d.observed_at));
    set("live-nodes",d.nodes.online+" / "+d.nodes.total);
    set("live-open",d.sessions.open);
    set("live-signal",d.sessions.recent_activity_signals);
    set("live-one-minute",d.schema_version===2?d.sessions.recent_last_minute:"—");
    set("live-acceptance","UNKNOWN");set("live-ttl","UNKNOWN");
    set("live-transport",stream?"SSE · khoảng 3 giây":fallback?"HTTP · khoảng 15 giây":"GitHub archive · có cache");
    const coverage=d.sessions.coverage;
    const coverageText=coverage&&coverage.covered_nodes.length
      ?" Đang xác minh "+coverage.covered_nodes.length+" node, "+
       coverage.unreachable_nodes.length+" node chưa liên lạc."
      :"";
    set("live-message",stream?
      "Dữ liệu thật đang nhận qua SSE."+coverageText+
      " Chỉ báo RUNNING khi có output thực thi mới, không suy từ heartbeat.":
      "Luồng trực tiếp chưa được xác minh; đây là bản dự phòng. Không suy diễn RUNNING hay tiến độ nghiệm thu từ hoạt động phiên.");
    const grid=$("live-node-list");grid.replaceChildren();
    // Display reachable nodes first regardless of their registry order.
    // Do not mutate the incoming SSE payload; keep cards stable by name.
    const nodeStatusRank={online:0,degraded:1,unknown:2,offline:3};
    const orderedNodes=[...d.nodes.items].sort((a,b)=>
      (nodeStatusRank[a.status]??4)-(nodeStatusRank[b.status]??4)||
      a.label.localeCompare(b.label,"vi"));
    for(const n of orderedNodes){
      const li=element("li"),head=element("strong","",n.label),pill=element("span","live-pill "+n.status,labels[n.status]);
      const details=element("span","live-node-detail",
        n.open_sessions+" phiên · "+n.recent_activity_signals+" tín hiệu ≤5 phút");
      li.append(head,pill,details);
      if(d.schema_version===2){
        li.appendChild(element("span","live-node-detail",
          "Sức tải: "+(caps[n.capacity]||"Chưa rõ")+" · tín hiệu ≤1 phút: "+n.signals_last_minute));
        const types=n.agent_types||{};
        li.appendChild(element("span","live-node-detail",
          "Claude "+(types.claude||0)+" · Codex "+(types.codex||0)+" · Shell "+(types.shell||0)));
        const rows=d.sessions.items.filter(s=>s.node===n.label);
        const running=rows.filter(s=>activeStates.has(s.execution_state)).length;
        const verified=rows.filter(s=>s.execution_state==="RUNNING_VERIFIED").length;
        const idle=rows.filter(s=>s.execution_state==="IDLE").length;
        const partial=rows.length<n.open_sessions?" (danh sách chưa đủ)":"";
        li.appendChild(element("span","live-node-detail","RUNNING/chờ nền "+running+" · Có tiến triển "+verified+" · IDLE "+idle+partial));
      }
      grid.appendChild(li);
    }
    const list=$("live-sessions");list.replaceChildren();
    const projectList=$("live-projects");projectList.replaceChildren();
    if(d.schema_version===2){
      const all=[...d.sessions.items].sort(sessionOrder);
      const activeCount=all.filter(s=>activeStates.has(s.execution_state)).length;
      const busyCount=all.filter(s=>["BUSY_UNVERIFIED","STALLED"].includes(s.execution_state)).length;
      set("live-active-count",activeCount);
      set("live-running-count",d.sessions.proven_running);
      set("live-task-coverage",int(d.sessions.task_label_verified)&&int(d.sessions.agent_identified)
        ?"Task có nhãn chính thức: "+d.sessions.task_label_verified+"/"+d.sessions.open+
         " · Loại agent xác định: "+d.sessions.agent_identified+"/"+d.sessions.open
        :"Đang chờ số liệu xác minh nguồn task và agent.");
      set("live-running-note",activeCount
        ?busyCount+" phiên CLI bận/chờ nền chưa xác minh · "+d.sessions.proven_running+" phiên có tín hiệu tiến triển · "+all.filter(s=>s.execution_state==="OPEN_UNVERIFIED").length+" phiên chưa rõ trạng thái; chưa đồng nghĩa đã sửa code"
        :"Không có agent đang chạy/chờ nền được xác minh; các phiên IDLE vẫn xem được trong Tất cả");
      const stateList=$("live-state-filters");
      if(stateList){
        stateList.replaceChildren();
        for(const [key,label] of stateFilters){
          const count=key==="active"?activeCount:key==="running"?d.sessions.proven_running:
            all.filter(s=>key==="all"||
              (key==="busy"&&["BUSY_UNVERIFIED","STALLED"].includes(s.execution_state))||
              (key==="waiting"&&s.execution_state==="WAITING_INPUT")||
              (key==="blocked"&&["BLOCKED","STALLED"].includes(s.execution_state))||
              (key==="idle"&&s.execution_state==="IDLE")||
              (key==="unverified"&&["OPEN_UNVERIFIED","EXITED"].includes(s.execution_state))).length;
          const btn=element("button","live-state-filter"+(activeState===key?" selected":""),label+" · "+count);
          btn.type="button";btn.setAttribute("aria-pressed",String(activeState===key));
          btn.addEventListener("click",()=>{activeState=key;displayLimit=24;render(d,source)});
          stateList.appendChild(btn);
        }
      }
      const title=element("span","", "Dự án · "+d.sessions.projects.length+" nhóm");
      projectList.appendChild(title);
      for(const p of d.sessions.projects){
        const btn=element("button","live-project-filter"+(activeProject===p.name?" selected":""),
          p.name+" · "+p.open_sessions);
        btn.type="button";
        btn.setAttribute("aria-pressed",String(activeProject===p.name));
        btn.addEventListener("click",()=>{activeProject=activeProject===p.name?"all":p.name;displayLimit=24;render(d,source)});
        projectList.appendChild(btn);
      }
      const groupList=$("live-group-by");
      if(groupList){
        groupList.replaceChildren(element("span","","Nhóm theo"));
        for(const [key,label] of groupModes){
          const btn=element("button","live-group-mode"+(groupBy===key?" selected":""),label);
          btn.type="button";btn.setAttribute("aria-pressed",String(groupBy===key));
          btn.addEventListener("click",()=>{groupBy=key;displayLimit=24;render(d,source)});
          groupList.appendChild(btn);
        }
      }
      const matches=all.filter(s=>
        (activeProject==="all"||activeProject===s.project)&&stateMatch(s));
      const groups=groupSessions(matches);
      // Active rows (verified, busy, stalled) are never paginated away; the
      // page limit only applies to idle/waiting/blocked/unverified rows.
      let quiet=0;
      for(const g of groups){
        g.visible=g.rows.filter(s=>activeStates.has(s.execution_state)||quiet++<displayLimit);
      }
      const showing=groups.reduce((n,g)=>n+g.visible.length,0);
      if(!showing){
        const explanation=activeState==="active"
          ?"Không có agent đang chạy/chờ nền được xác minh. "+d.sessions.open+" phiên vẫn đang mở; chọn Tất cả để xem phiên IDLE/chưa xác minh."
          :"Không có phiên khớp bộ lọc. Chọn Tất cả để xem những phiên còn mở.";
        list.appendChild(element("li","session-empty",explanation));
      }
      groups.forEach((g,index)=>{
        if(!g.visible.length)return;
        const group=element("li","session-group"+(g.unknown?" unknown":""));
        const headingId="live-group-"+index;
        group.setAttribute("aria-labelledby",headingId);
        const heading=element("h4","session-group-heading",g.name+" · "+g.rows.length+" phiên");
        heading.id=headingId;
        group.appendChild(heading);
        const counts=element("p","session-group-counts");
        counts.appendChild(element("span","group-count verified","Có tiến triển "+g.verified));
        counts.appendChild(element("span","group-count busy","CLI bận "+g.busy));
        const other=g.waiting+g.blocked+g.idle+g.unverified;
        if(other)counts.appendChild(element("span","group-count other",
          [g.waiting?"Chờ nhập "+g.waiting:"",g.blocked?"Bị chặn "+g.blocked:"",
           g.idle?"IDLE "+g.idle:"",g.unverified?"Chưa xác minh "+g.unverified:""].filter(Boolean).join(" · ")));
        if(g.visible.length<g.rows.length)counts.appendChild(element("span","group-count partial",
          "Đang hiển thị "+g.visible.length+"/"+g.rows.length));
        group.appendChild(counts);
        if(g.stalled)group.appendChild(element("p","session-group-stalled",
          "⚠ "+g.stalled+" phiên chờ nền lâu · nghi kẹt, không tính là có tiến triển"));
        const cards=element("ol","live-session-list session-group-list");
        for(const s of g.visible)cards.appendChild(sessionCard(s));
        group.appendChild(cards);
        list.appendChild(group);
      });
      const more=$("live-show-more");
      if(more){
        more.hidden=showing>=matches.length;
        more.textContent="Xem thêm "+Math.min(24,matches.length-showing)+" phiên";
        more.onclick=()=>{displayLimit+=24;render(d,source)};
      }
      const scoped=activeProject==="all"&&activeState==="all"
        ?d.sessions.open+" phiên mở":matches.length+" phiên khớp bộ lọc";
      const incomplete=coverage&&coverage.unreachable_nodes.length
        ?" · "+coverage.unreachable_nodes.length+" node chưa kết nối":"";
      const published=d.sessions.items.length<d.sessions.open
        ?" · bản công khai chỉ có "+d.sessions.items.length+"/"+d.sessions.open+" phiên":"";
      set("live-sessions-note","Đang hiển thị "+showing+"/"+scoped+" trong "+groups.length+" nhóm"+
        incomplete+published+". Tiến triển xác minh và CLI bận/chờ nền là hai trạng thái riêng; tên phiên chỉ là gợi ý.");
    }else{
      projectList.appendChild(element("span","","Bản lưu chưa có tên dự án/task."));
      list.appendChild(element("li","","Bản lưu chưa có chi tiết phiên. Chỉ đang hiển thị tổng hợp."));
      set("live-sessions-note","Dữ liệu chi tiết đang chờ SSE.");
    }
    noteChange(d);
    return true;
  }
  async function directFallback(){
    if(st.archiveBusy)return;st.archiveBusy=true;
    try{
      for(const [url,mode] of [[DIRECT,"direct"],[ARCHIVE,"archive"]]){
        try{
          const response=await fetch(url,{cache:"no-store",credentials:"omit"});
          if(!response.ok)continue;
          const d=await response.json();
          if(Date.now()-st.lastStreamAt<12000)return;
          if(render(d,mode))return;
        }catch(_){/* Try next trusted public source. */}
      }
      if(Date.now()-st.lastStreamAt>=12000)statusUnknown("Không có nguồn LIVE hoặc dự phòng hợp lệ.");
    }finally{st.archiveBusy=false}
  }
  function connect(){
    if(!("EventSource" in window)){directFallback();return;}
    try{
      const stream=new EventSource(STREAM,{withCredentials:false});
      st.stream=stream;
      stream.addEventListener("status",ev=>{
        try{
          const d=JSON.parse(ev.data);
          if(render(d,"sse"))st.lastStreamAt=Date.now();
        }catch(_){statusUnknown("SSE trả dữ liệu không hợp lệ.")}
      });
      stream.addEventListener("unavailable",()=>{statusUnknown("Nguồn registry chưa sẵn sàng.");directFallback()});
      stream.onerror=()=>{if(Date.now()-st.lastStreamAt>=12000)directFallback()};
    }catch(_){directFallback()}
  }
  $("live-refresh").addEventListener("click",()=>{if(Date.now()-st.lastStreamAt>=12000)directFallback()});
  document.addEventListener("visibilitychange",()=>{if(!document.hidden && Date.now()-st.lastStreamAt>=12000)directFallback()});
  connect();
  setInterval(()=>{if(document.hidden)return;if(Date.now()-st.lastStreamAt>12000)directFallback()},15000);
})();
